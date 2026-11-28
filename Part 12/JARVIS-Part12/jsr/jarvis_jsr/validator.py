"""Manifest validation and hostile-input-safe inspection of .jsr archives. Nothing is extracted here."""
import base64
import hashlib
import json
import os
import re
import stat
import zipfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import spec

ERROR, WARNING = "error", "warning"


@dataclass
class Issue:
    level: str
    path: str
    message: str

    def __str__(self):
        return "[%s] %s: %s" % (self.level, self.path, self.message)


@dataclass
class PackageReport:
    path: str = ""
    sha256: str = ""
    manifest: Optional[Dict[str, Any]] = None
    issues: List[Issue] = field(default_factory=list)
    files: Dict[str, Dict[str, Any]] = field(default_factory=dict)      # name -> {size, kind, sha256}
    integrity: str = "none"           # none | verified | failed
    signature: str = "unsigned"       # unsigned | valid | invalid
    signer: str = ""                  # hex sha256 of the signer's public key

    @property
    def errors(self):
        return [i for i in self.issues if i.level == ERROR]

    @property
    def warnings(self):
        return [i for i in self.issues if i.level == WARNING]

    @property
    def ok(self) -> bool:
        return not self.errors and self.manifest is not None


# --------------------------------------------------------------------------- manifest
def _err(issues, path, msg):
    issues.append(Issue(ERROR, path, msg))


def _warn(issues, path, msg):
    issues.append(Issue(WARNING, path, msg))


def validate_manifest(m: Any) -> List[Issue]:
    issues: List[Issue] = []
    if not isinstance(m, dict):
        return [Issue(ERROR, "manifest", "must be a JSON object")]
    known = {"formatVersion", "id", "name", "version", "description", "author", "icon", "minJarvisVersion",
             "platforms", "entry", "category", "runtimeRequirements", "dependencies", "permissions", "network",
             "capabilities", "ui", "tools", "voiceCommands", "hooks", "homepage", "license", "locales", "legacy"}
    for k in m:
        if k not in known:
            _warn(issues, k, "unknown manifest field (ignored)")
    fv = m.get("formatVersion", spec.FORMAT_VERSION)
    if fv != spec.FORMAT_VERSION:
        _err(issues, "formatVersion", "unsupported format version %r (this JARVIS reads version %d)" % (fv, spec.FORMAT_VERSION))
    if not isinstance(m.get("id"), str) or not spec.ID_RE.match(m.get("id", "")) or len(m["id"]) > 100:
        _err(issues, "id", "must be a reverse-DNS id such as com.example.weather (lowercase letters, digits, '-')")
    for key, limit in (("name", 60), ("description", 500), ("author", 100)):
        v = m.get(key)
        if not isinstance(v, str) or not v.strip():
            _err(issues, key, "is required")
        elif len(v) > limit:
            _err(issues, key, "is longer than %d characters" % limit)
    if spec.parse_semver(m.get("version", "")) is None:
        _err(issues, "version", "must be a semantic version like 1.0.0")
    mj = m.get("minJarvisVersion", "12.0.0")
    if spec.parse_semver(mj) is None:
        _err(issues, "minJarvisVersion", "must be a semantic version")
    plats = m.get("platforms")
    if not isinstance(plats, list) or not plats or not set(plats) <= spec.PLATFORMS:
        _err(issues, "platforms", "must be a non-empty list drawn from %s" % sorted(spec.PLATFORMS))
    if m.get("category") not in spec.CATEGORIES:
        _err(issues, "category", "must be one of %s" % sorted(spec.CATEGORIES))
    entry = m.get("entry")
    if not isinstance(entry, dict):
        _err(issues, "entry", "is required: {\"runtime\": ..., \"file\": ...}")
    else:
        rt = entry.get("runtime")
        if rt not in spec.RUNTIMES:
            _err(issues, "entry.runtime", "must be one of %s" % sorted(spec.RUNTIMES))
        elif rt != "resource":
            f = entry.get("file")
            suffixes = spec.RUNTIMES[rt][0]
            if not isinstance(f, str) or not f.lower().endswith(suffixes):
                _err(issues, "entry.file", "runtime %s needs an entry file ending in %s" % (rt, "/".join(suffixes)))
    # permissions
    perms = m.get("permissions", [])
    seen = set()
    if not isinstance(perms, list):
        _err(issues, "permissions", "must be a list")
        perms = []
    for i, p in enumerate(perms):
        where = "permissions[%d]" % i
        if not isinstance(p, dict) or p.get("id") not in spec.PERMISSIONS:
            _err(issues, where, "unknown permission %r (known: %s)" % (p.get("id") if isinstance(p, dict) else p, sorted(spec.PERMISSIONS)))
            continue
        if p["id"] in seen:
            _err(issues, where, "duplicate permission %s" % p["id"])
        seen.add(p["id"])
        if not isinstance(p.get("reason"), str) or len(p["reason"].strip()) < 5:
            _err(issues, where, "every permission needs a reason (shown to the user)")
    net = m.get("network", {})
    if "network.http" in seen:
        hosts = net.get("hosts") if isinstance(net, dict) else None
        if not isinstance(hosts, list) or not hosts or not all(isinstance(h, str) and spec.HOST_RE.match(h) for h in hosts):
            _err(issues, "network.hosts", "network.http requires a list of literal host names (no IP addresses; '*.example.com' allowed)")
    elif net:
        _warn(issues, "network", "network section ignored because network.http is not requested")
    # tools
    tools = m.get("tools", [])
    if not isinstance(tools, list):
        _err(issues, "tools", "must be a list")
        tools = []
    names = set()
    for i, t in enumerate(tools):
        where = "tools[%d]" % i
        if not isinstance(t, dict) or not spec.TOOL_NAME_RE.match(str(t.get("name", ""))):
            _err(issues, where, "tool name must match [a-z][a-z0-9_]{1,31}")
            continue
        if t["name"] in names:
            _err(issues, where, "duplicate tool name")
        names.add(t["name"])
        if not isinstance(t.get("description"), str) or not t["description"].strip():
            _err(issues, where, "tool description is required (it tells the AI when to use the tool)")
        params = t.get("parameters", {})
        if not isinstance(params, dict) or len(params) > 8:
            _err(issues, where, "parameters must be an object with at most 8 entries")
        else:
            for pn, ps in params.items():
                if not re.fullmatch(r"\w{1,32}", pn) or not isinstance(ps, dict) or ps.get("type", "string") not in ("string", "number", "integer", "boolean"):
                    _err(issues, where + ".parameters." + pn, "invalid parameter definition")
    vc = m.get("voiceCommands", [])
    if not isinstance(vc, list) or len(vc) > 10 or not all(isinstance(x, str) and 0 < len(x) <= 80 for x in vc):
        _err(issues, "voiceCommands", "must be a list of at most 10 phrases (1-80 characters)")
    hooks = m.get("hooks", {})
    if not isinstance(hooks, dict) or not set(hooks) <= {"onInstall", "onEnable", "onDisable", "onUninstall", "onLaunch"}:
        _err(issues, "hooks", "allowed hooks: onInstall, onEnable, onDisable, onUninstall, onLaunch")
    elif hooks and (entry or {}).get("runtime") != "js-sandbox":
        _err(issues, "hooks", "lifecycle hooks are only supported by the js-sandbox runtime")
    deps = m.get("dependencies", [])
    if not isinstance(deps, list) or not all(isinstance(d, dict) and spec.ID_RE.match(str(d.get("id", ""))) for d in deps):
        _err(issues, "dependencies", "must be a list of {\"id\": ..., \"version\": \">=1.0.0\"}")
    icon = m.get("icon")
    if icon is not None and (not isinstance(icon, str) or not icon.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".svg"))):
        _err(issues, "icon", "must be an image file path inside the package")
    return issues


# --------------------------------------------------------------------------- archive
def _safe_member_name(name: str) -> Optional[str]:
    if not name or "\x00" in name or "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return "unsafe path"
    parts = name.rstrip("/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "path traversal or empty segment"
    if len(name) > spec.LIMITS["max_path_length"] or len(parts) > spec.LIMITS["max_depth"]:
        return "path too long or too deep"
    return None


def _entry_validators(report: PackageReport, zf: zipfile.ZipFile) -> None:
    m = report.manifest or {}
    entry = m.get("entry") or {}
    rt, f = entry.get("runtime"), entry.get("file")
    if rt in ("declarative-http", "workflow") and f in report.files:
        try:
            data = json.loads(zf.read(f).decode("utf-8"))
        except Exception as exc:
            _err(report.issues, f, "entry file is not valid JSON: %s" % exc)
            return
        try:
            if rt == "declarative-http":
                from .declarative import parse_tools
                tools = parse_tools(data)
                declared = {t["name"] for t in m.get("tools", []) if isinstance(t, dict)}
                missing = {t.name for t in tools} - declared
                if missing:
                    _warn(report.issues, "tools", "manifest does not list tools defined in %s: %s" % (f, sorted(missing)))
                hosts = {h for t in tools for h in [t.host]}
                allowed = set((m.get("network") or {}).get("hosts", []))
                for h in hosts:
                    if not any(h == a or (a.startswith("*.") and h.endswith(a[1:])) for a in allowed):
                        _err(report.issues, "network.hosts", "tool calls host %s which is not declared in network.hosts" % h)
            else:
                from jarvis_core.workflow import validate_workflow
                for p in validate_workflow(data):
                    _err(report.issues, f, p)
        except Exception as exc:
            _err(report.issues, f, str(exc))


def inspect_package(path: str) -> PackageReport:
    """Validate a .jsr file without extracting it. Never raises for hostile input; problems become issues."""
    L = spec.LIMITS
    rep = PackageReport(path=str(path))
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        _err(rep.issues, "package", "cannot open: %s" % exc)
        return rep
    if size > L["max_package_bytes"]:
        _err(rep.issues, "package", "file is larger than %d MB" % (L["max_package_bytes"] // 1048576))
        return rep
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    rep.sha256 = h.hexdigest()
    if not zipfile.is_zipfile(path):
        _err(rep.issues, "package", "not a valid .jsr archive (corrupt or not a ZIP file)")
        return rep
    try:
        zf = zipfile.ZipFile(path)
    except Exception as exc:
        _err(rep.issues, "package", "archive cannot be read: %s" % exc)
        return rep
    with zf:
        infos = zf.infolist()
        if len(infos) > L["max_entries"]:
            _err(rep.issues, "package", "too many entries (%d > %d)" % (len(infos), L["max_entries"]))
            return rep
        total, lower_names = 0, set()
        for zi in infos:
            name = zi.filename
            bad = _safe_member_name(name)
            if bad:
                _err(rep.issues, name, bad)
                continue
            key = name.lower()
            if key in lower_names:
                _err(rep.issues, name, "duplicate entry (case-insensitive)")
                continue
            lower_names.add(key)
            if name.endswith("/"):
                continue
            if zi.flag_bits & 0x1:
                _err(rep.issues, name, "encrypted entries are not allowed")
                continue
            mode = (zi.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                _err(rep.issues, name, "symbolic links are not allowed")
                continue
            if zi.file_size > L["max_file_bytes"]:
                _err(rep.issues, name, "file larger than %d MB" % (L["max_file_bytes"] // 1048576))
                continue
            if zi.file_size > 1048576 and zi.file_size / max(zi.compress_size, 1) > L["max_ratio"]:
                _err(rep.issues, name, "suspicious compression ratio (possible zip bomb)")
                continue
            total += zi.file_size
            if total > L["max_total_bytes"]:
                _err(rep.issues, "package", "uncompressed size exceeds %d MB" % (L["max_total_bytes"] // 1048576))
                return rep
            ext = os.path.splitext(name)[1].lower()
            if ext in spec.FORBIDDEN_EXTENSIONS:
                _err(rep.issues, name, "executable/installer file types (%s) are never allowed in a .jsr" % ext)
                continue
            if name not in spec.RESERVED_NAMES:
                if ext not in spec.FILE_TYPES:
                    _err(rep.issues, name, "unapproved file type %r" % ext)
                    continue
                if spec.FILE_TYPES[ext][0] == "binary" and not name.startswith(spec.BINARY_ONLY_DIRS):
                    _err(rep.issues, name, "%s files are only allowed under assets/, models/ or data/" % ext)
                    continue
            sha = hashlib.sha256()
            head = b""
            read = 0
            try:
                with zf.open(zi) as src:
                    for chunk in iter(lambda: src.read(1 << 16), b""):
                        if not head:
                            head = chunk[:8]
                        sha.update(chunk)
                        read += len(chunk)
                        if read > zi.file_size + 1024:
                            raise ValueError("entry is larger than declared")
            except Exception as exc:
                _err(rep.issues, name, "cannot be read (corrupt entry): %s" % exc)
                continue
            for magic, label in spec.EXECUTABLE_MAGIC:
                if head.startswith(magic):
                    _err(rep.issues, name, "file content is a %s, which is not allowed even if renamed" % label)
                    break
            else:
                if head.startswith(b"#!") and ext != ".py":
                    _warn(rep.issues, name, "starts with a shebang; it will be stored but never executed")
                rep.files[name] = {"size": zi.file_size, "kind": spec.FILE_TYPES.get(ext, ("meta", True))[0], "sha256": sha.hexdigest()}
        # manifest
        if spec.MANIFEST_NAME not in rep.files:
            _err(rep.issues, spec.MANIFEST_NAME, "missing")
            return rep
        if rep.files[spec.MANIFEST_NAME]["size"] > L["max_manifest_bytes"]:
            _err(rep.issues, spec.MANIFEST_NAME, "too large")
            return rep
        try:
            manifest = json.loads(zf.read(spec.MANIFEST_NAME).decode("utf-8"))
        except Exception as exc:
            _err(rep.issues, spec.MANIFEST_NAME, "not valid UTF-8 JSON: %s" % exc)
            return rep
        rep.issues.extend(validate_manifest(manifest))
        if not isinstance(manifest, dict):
            return rep
        rep.manifest = manifest
        # referenced files
        entry = manifest.get("entry") if isinstance(manifest.get("entry"), dict) else {}
        refs = [("entry.file", entry.get("file")), ("icon", manifest.get("icon"))]
        refs += [("hooks." + k, None) for k in ()]
        for label, ref in refs:
            if ref and ref not in rep.files:
                _err(rep.issues, label, "references %s which is not in the package" % ref)
        if entry.get("runtime") == "wasm":
            _warn(rep.issues, "entry.runtime", "the wasm runtime is not available in this JARVIS release; the extension can be installed but not launched")
        _entry_validators(rep, zf)
        # integrity + signature
        if spec.INTEGRITY_NAME in rep.files:
            try:
                integ = json.loads(zf.read(spec.INTEGRITY_NAME).decode("utf-8"))
                listed = integ["files"]
                assert integ.get("algorithm") == "sha256" and isinstance(listed, dict)
                actual = {n: i["sha256"] for n, i in rep.files.items() if n not in (spec.INTEGRITY_NAME, spec.SIGNATURE_NAME)}
                if listed != actual:
                    rep.integrity = "failed"
                    diff = sorted(set(listed) ^ set(actual) | {n for n in actual if n in listed and listed[n] != actual[n]})
                    _err(rep.issues, spec.INTEGRITY_NAME, "package contents do not match integrity.json: %s" % diff[:5])
                else:
                    rep.integrity = "verified"
            except Exception:
                rep.integrity = "failed"
                _err(rep.issues, spec.INTEGRITY_NAME, "malformed integrity file")
        else:
            _warn(rep.issues, spec.INTEGRITY_NAME, "package has no integrity manifest (cannot detect tampering)")
        if spec.SIGNATURE_NAME in rep.files:
            if rep.integrity != "verified":
                rep.signature = "invalid"
                _err(rep.issues, spec.SIGNATURE_NAME, "a signature requires a verified integrity.json")
            else:
                try:
                    sig = json.loads(zf.read(spec.SIGNATURE_NAME).decode("utf-8"))
                    pub = base64.b64decode(sig["publicKey"], validate=True)
                    raw_sig = base64.b64decode(sig["signature"], validate=True)
                    assert sig.get("algorithm") == "ed25519" and len(pub) == 32
                    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
                    Ed25519PublicKey.from_public_bytes(pub).verify(raw_sig, zf.read(spec.INTEGRITY_NAME))
                    rep.signature, rep.signer = "valid", hashlib.sha256(pub).hexdigest()
                except Exception:
                    rep.signature = "invalid"
                    _err(rep.issues, spec.SIGNATURE_NAME, "signature verification failed")
    return rep
