"""Extension store: install / update / rollback / uninstall / enable / permissions / logs / integrity re-check.

Layout under `root`:
  registry.json                       installed extensions (atomic writes)
  extensions/<id>/<version>/...       extracted files (never executable: modes 0644)
  packages/<id>-<version>.jsr         original package (used for export and rollback)
  data/<id>/                          the extension's private data directory
  logs/<id>.log                       execution + security log
  trust.json                          trusted signer fingerprints
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

from . import spec
from .permissions import review
from .validator import PackageReport, inspect_package

HASHES_FILE = ".jsr-hashes.json"


class InstallError(Exception):
    def __init__(self, message, issues=None):
        super().__init__(message)
        self.issues = issues or []


@dataclass
class InstallPlan:
    report: PackageReport
    permissions: List[Dict[str, str]]
    is_update: bool
    from_version: Optional[str]
    trust: str                      # trusted-signer | untrusted-signer | unsigned
    warnings: List[str] = field(default_factory=list)

    @property
    def manifest(self):
        return self.report.manifest


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def default_available_runtimes() -> set:
    from .runtime_js import node_info
    rts = set(spec.ALWAYS_AVAILABLE_RUNTIMES)
    if node_info().get("available"):
        rts.add("js-sandbox")
    return rts


class Store:
    def __init__(self, root, platform: str = "linux", jarvis_version: str = spec.JARVIS_VERSION,
                 available_runtimes: Optional[Iterable[str]] = None,
                 hook_runner: Optional[Callable[[str, dict, str], None]] = None):
        self.root = Path(root)
        self.platform = platform
        self.jarvis_version = jarvis_version
        self.available_runtimes = set(available_runtimes) if available_runtimes is not None else default_available_runtimes()
        self.hook_runner = hook_runner         # (ext_dir, manifest, hook_name) -> raises on failure
        self._lock = threading.RLock()
        for d in ("extensions", "packages", "data", "logs", ".staging"):
            (self.root / d).mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ registry
    @property
    def _reg_path(self):
        return self.root / "registry.json"

    def _load(self) -> Dict[str, dict]:
        try:
            return json.loads(self._reg_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except Exception:
            bad = self._reg_path.with_suffix(".corrupt")
            shutil.copy(self._reg_path, bad)
            return {}

    def _save(self, reg: Dict[str, dict]) -> None:
        _atomic_write(self._reg_path, json.dumps(reg, indent=2, sort_keys=True))

    def list(self) -> List[dict]:
        return sorted(self._load().values(), key=lambda r: r["name"].lower())

    def get(self, ext_id: str) -> Optional[dict]:
        return self._load().get(ext_id)

    def granted(self, ext_id: str) -> List[str]:
        r = self.get(ext_id)
        return list(r["granted"]) if r else []

    def ext_dir(self, ext_id: str) -> Path:
        r = self.get(ext_id)
        if r is None:
            raise KeyError(ext_id)
        return self.root / "extensions" / ext_id / r["version"]

    def data_dir(self, ext_id: str) -> Path:
        d = self.root / "data" / ext_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def search(self, query: str) -> List[dict]:
        q = query.lower().strip()
        out = []
        for r in self.list():
            m = self.manifest(r["id"])
            hay = " ".join([r["id"], r["name"], m.get("description", ""), m.get("category", "")] + m.get("voiceCommands", [])).lower()
            if all(w in hay for w in q.split()):
                out.append(r)
        return out

    def manifest(self, ext_id: str) -> dict:
        return json.loads((self.ext_dir(ext_id) / spec.MANIFEST_NAME).read_text(encoding="utf-8"))

    # ------------------------------------------------------------------ trust
    def trusted_signers(self) -> List[str]:
        try:
            return json.loads((self.root / "trust.json").read_text())
        except Exception:
            return []

    def trust_signer(self, fingerprint: str) -> None:
        t = set(self.trusted_signers())
        t.add(fingerprint)
        _atomic_write(self.root / "trust.json", json.dumps(sorted(t)))

    def untrust_signer(self, fingerprint: str) -> None:
        _atomic_write(self.root / "trust.json", json.dumps(sorted(set(self.trusted_signers()) - {fingerprint})))

    # ------------------------------------------------------------------ compatibility
    def compatibility(self, manifest: dict) -> List[str]:
        problems = []
        if spec.parse_semver(manifest.get("minJarvisVersion", "12.0.0")) > spec.parse_semver(self.jarvis_version):
            problems.append("needs JARVIS %s or newer (this is %s)" % (manifest["minJarvisVersion"], self.jarvis_version))
        if self.platform not in manifest.get("platforms", []):
            problems.append("does not support %s (supports: %s)" % (self.platform, ", ".join(manifest.get("platforms", []))))
        rt = (manifest.get("entry") or {}).get("runtime")
        if rt not in self.available_runtimes:
            problems.append("runtime %r is not available on this device" % rt)
        reg = self._load()
        for d in manifest.get("dependencies", []):
            have = reg.get(d["id"])
            if have is None:
                problems.append("missing dependency %s" % d["id"])
            elif not spec.satisfies(have["version"], d.get("version", "*")):
                problems.append("dependency %s %s is installed but %s is required" % (d["id"], have["version"], d.get("version")))
        return problems

    # ------------------------------------------------------------------ install
    def plan(self, package_path: str, allow_downgrade: bool = False) -> InstallPlan:
        rep = inspect_package(package_path)
        if not rep.ok:
            raise InstallError("The package is not valid: " + "; ".join(str(i) for i in rep.errors[:5]), rep.issues)
        m = rep.manifest
        existing = self.get(m["id"])
        warnings = [str(i) for i in rep.warnings]
        if existing and not allow_downgrade and spec.parse_semver(m["version"]) <= spec.parse_semver(existing["version"]):
            raise InstallError("Version %s is not newer than the installed %s." % (m["version"], existing["version"]))
        trust = "unsigned"
        if rep.signature == "valid":
            trust = "trusted-signer" if rep.signer in self.trusted_signers() else "untrusted-signer"
        elif rep.signature == "unsigned":
            warnings.append("Unsigned package: its author cannot be verified.")
        return InstallPlan(rep, review(m), existing is not None, existing["version"] if existing else None, trust, warnings)

    def install(self, package_path: str, grant: Optional[Iterable[str]] = None, allow_downgrade: bool = False) -> dict:
        """Install or update. `grant` = permission ids the user approved (must be a subset of what the manifest asks)."""
        with self._lock:
            plan = self.plan(package_path, allow_downgrade)
            m = plan.manifest
            problems = self.compatibility(m)
            if problems:
                raise InstallError("Incompatible: " + "; ".join(problems))
            asked = {p["id"] for p in m.get("permissions", [])}
            grant = set(grant or [])
            if not grant <= asked:
                raise InstallError("Cannot grant permissions the extension did not request: %s" % sorted(grant - asked))
            ext_id, version = m["id"], m["version"]
            staging = self.root / ".staging" / uuid.uuid4().hex
            final = self.root / "extensions" / ext_id / version
            pkg_copy = self.root / "packages" / ("%s-%s.jsr" % (ext_id, version))
            reg_before = self._load()
            created_final = created_pkg = False
            try:
                staging.mkdir(parents=True)
                hashes = self._extract(package_path, staging, plan.report)
                (staging / HASHES_FILE).write_text(json.dumps(hashes, indent=2))
                if final.exists():
                    raise InstallError("Version %s is already installed." % version)
                final.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staging, final)
                created_final = True
                shutil.copyfile(package_path, pkg_copy)
                created_pkg = True
                if self.hook_runner and (m.get("hooks") or {}).get("onInstall"):
                    self.hook_runner(str(final), m, "onInstall")          # may raise -> rollback below
                reg = self._load()
                prev = reg.get(ext_id)
                now = time.strftime("%Y-%m-%dT%H:%M:%S")
                reg[ext_id] = {
                    "id": ext_id, "name": m["name"], "version": version, "enabled": True,
                    "granted": sorted(grant if not prev else (set(prev["granted"]) & asked) | grant),
                    "installedAt": prev["installedAt"] if prev else now, "updatedAt": now,
                    "signature": plan.report.signature, "signer": plan.report.signer, "trust": plan.trust,
                    "integrity": plan.report.integrity, "sha256": plan.report.sha256,
                    "previousVersion": prev["version"] if prev else None, "legacy": bool(m.get("legacy")),
                }
                self._save(reg)
                self.log(ext_id, "info", "installed version %s (trust: %s, granted: %s)" % (version, plan.trust, sorted(grant)))
                return reg[ext_id]
            except BaseException as exc:
                shutil.rmtree(staging, ignore_errors=True)
                if created_final:
                    shutil.rmtree(final, ignore_errors=True)
                    try:
                        final.parent.rmdir()          # remove the id folder if this was the first version
                    except OSError:
                        pass
                if created_pkg:
                    pkg_copy.unlink(missing_ok=True)
                self._save(reg_before)
                if isinstance(exc, InstallError):
                    raise
                raise InstallError("Installation failed and was rolled back: %s" % exc) from exc

    def _extract(self, package_path: str, dest: Path, report: PackageReport) -> Dict[str, str]:
        hashes: Dict[str, str] = {}
        limit = spec.LIMITS["max_file_bytes"]
        dest_root = dest.resolve()
        with zipfile.ZipFile(package_path) as zf:
            for zi in zf.infolist():
                if zi.filename.endswith("/"):
                    continue
                target = (dest / zi.filename).resolve()
                if dest_root not in target.parents:                       # defence in depth after inspect_package
                    raise InstallError("unsafe path in package: %s" % zi.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                h, n = hashlib.sha256(), 0
                with zf.open(zi) as src, open(target, "wb") as out:
                    for chunk in iter(lambda: src.read(1 << 16), b""):
                        n += len(chunk)
                        if n > limit or n > zi.file_size + 1024:
                            raise InstallError("%s expands beyond its declared size" % zi.filename)
                        h.update(chunk)
                        out.write(chunk)
                os.chmod(target, 0o644)
                if h.hexdigest() != report.files[zi.filename]["sha256"]:
                    raise InstallError("%s changed while installing" % zi.filename)
                hashes[zi.filename] = h.hexdigest()
        return hashes

    # ------------------------------------------------------------------ lifecycle
    def rollback(self, ext_id: str) -> dict:
        with self._lock:
            reg = self._load()
            rec = reg.get(ext_id)
            if not rec or not rec.get("previousVersion"):
                raise InstallError("There is no previous version to roll back to.")
            prev_dir = self.root / "extensions" / ext_id / rec["previousVersion"]
            if not prev_dir.exists():
                raise InstallError("The previous version files are no longer on disk.")
            cur = rec["version"]
            rec["version"], rec["previousVersion"] = rec["previousVersion"], None
            self._save(reg)
            shutil.rmtree(self.root / "extensions" / ext_id / cur, ignore_errors=True)
            self.log(ext_id, "info", "rolled back from %s to %s" % (cur, rec["version"]))
            return rec

    def uninstall(self, ext_id: str, keep_data: bool = False) -> None:
        with self._lock:
            reg = self._load()
            if ext_id not in reg:
                raise KeyError(ext_id)
            dependents = [r["id"] for r in reg.values() if r["id"] != ext_id and ext_id in
                          [d["id"] for d in self._safe_manifest(r["id"]).get("dependencies", [])]]
            if dependents:
                raise InstallError("Cannot uninstall: required by %s" % ", ".join(dependents))
            m = self._safe_manifest(ext_id)
            if self.hook_runner and (m.get("hooks") or {}).get("onUninstall"):
                try:
                    self.hook_runner(str(self.ext_dir(ext_id)), m, "onUninstall")
                except Exception as exc:
                    self.log(ext_id, "warn", "onUninstall hook failed: %s" % exc)
            del reg[ext_id]
            self._save(reg)
            shutil.rmtree(self.root / "extensions" / ext_id, ignore_errors=True)
            for p in (self.root / "packages").glob(ext_id + "-*.jsr"):
                p.unlink(missing_ok=True)
            if not keep_data:
                shutil.rmtree(self.root / "data" / ext_id, ignore_errors=True)
            self.log(ext_id, "info", "uninstalled")

    def _safe_manifest(self, ext_id: str) -> dict:
        try:
            return self.manifest(ext_id)
        except Exception:
            return {}

    def set_enabled(self, ext_id: str, enabled: bool) -> None:
        with self._lock:
            reg = self._load()
            reg[ext_id]["enabled"] = bool(enabled)
            self._save(reg)
            self.log(ext_id, "info", "enabled" if enabled else "disabled")

    def grant(self, ext_id: str, permission: str) -> None:
        with self._lock:
            reg = self._load()
            if permission not in {p["id"] for p in self._safe_manifest(ext_id).get("permissions", [])}:
                raise InstallError("The extension never requested %s" % permission)
            reg[ext_id]["granted"] = sorted(set(reg[ext_id]["granted"]) | {permission})
            self._save(reg)
            self.log(ext_id, "info", "permission granted: " + permission)

    def revoke(self, ext_id: str, permission: str) -> None:
        with self._lock:
            reg = self._load()
            reg[ext_id]["granted"] = sorted(set(reg[ext_id]["granted"]) - {permission})
            self._save(reg)
            self.log(ext_id, "info", "permission revoked: " + permission)

    def export(self, ext_id: str, out_path: str) -> str:
        r = self.get(ext_id)
        if r is None:
            raise KeyError(ext_id)
        src = self.root / "packages" / ("%s-%s.jsr" % (ext_id, r["version"]))
        shutil.copyfile(src, out_path)
        return out_path

    def verify(self, ext_id: str) -> List[str]:
        """Re-hash installed files against the hashes recorded at install time (Security Center integrity check)."""
        d = self.ext_dir(ext_id)
        try:
            recorded = json.loads((d / HASHES_FILE).read_text())
        except Exception:
            return ["integrity record is missing"]
        problems = []
        for name, digest in recorded.items():
            f = d / name
            if not f.is_file():
                problems.append("missing: " + name)
            elif hashlib.sha256(f.read_bytes()).hexdigest() != digest:
                problems.append("modified: " + name)
        on_disk = {str(p.relative_to(d)).replace(os.sep, "/") for p in d.rglob("*") if p.is_file()} - {HASHES_FILE}
        problems += ["unexpected file: " + n for n in sorted(on_disk - set(recorded))]
        return problems

    # ------------------------------------------------------------------ logs
    def log(self, ext_id: str, level: str, message: str) -> None:
        if not re.fullmatch(r"[a-z0-9.-]+", ext_id or ""):
            return
        path = self.root / "logs" / (ext_id + ".log")
        try:
            if path.exists() and path.stat().st_size > 512_000:
                path.replace(path.with_suffix(".log.1"))
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("%s [%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), level.upper(), message.replace("\n", " ")[:1000]))
        except OSError:
            pass

    def read_log(self, ext_id: str, tail: int = 200) -> List[str]:
        try:
            return (self.root / "logs" / (ext_id + ".log")).read_text(encoding="utf-8").splitlines()[-tail:]
        except FileNotFoundError:
            return []
