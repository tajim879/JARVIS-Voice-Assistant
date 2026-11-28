"""Local AI: model discovery, honest hardware assessment, import and resumable download of model files.

JARVIS does not bundle an inference engine. Local chat works through a local runtime the user runs (Ollama, LM Studio,
llama.cpp server, vLLM ...) that speaks the OpenAI-style API; this module finds those runtimes and the model files."""
import hashlib
import os
import platform
import shutil
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .providers import host_is_local
from .transport import ProviderError, UrllibTransport

MODEL_EXTENSIONS = {".gguf", ".onnx", ".tflite", ".safetensors"}
GIB = 1024 ** 3


# ------------------------------------------------------------------ hardware
def hardware_info(path: str = ".") -> Dict[str, Any]:
    """RAM and free disk where the OS exposes them; unknown values are None (never guessed). GPU is not probed."""
    info: Dict[str, Any] = {"os": platform.system(), "cpu_count": os.cpu_count(), "ram_total": None, "ram_available": None,
                            "disk_free": None, "gpu": "not probed"}
    try:
        info["disk_free"] = shutil.disk_usage(path).free
    except OSError:
        pass
    try:
        if platform.system() == "Linux":
            with open("/proc/meminfo") as fh:
                kv = {l.split(":")[0]: int(l.split()[1]) * 1024 for l in fh if l.split(":")[0] in ("MemTotal", "MemAvailable")}
            info["ram_total"], info["ram_available"] = kv.get("MemTotal"), kv.get("MemAvailable")
        elif platform.system() == "Windows":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
            m = MS()
            m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))     # type: ignore[attr-defined]
            info["ram_total"], info["ram_available"] = m.total, m.avail
        elif platform.system() == "Darwin":
            info["ram_total"] = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5).stdout.strip())
    except Exception:
        pass
    return info


def assess_model(size_bytes: int, hw: Optional[Dict[str, Any]] = None, models_dir: str = ".") -> Dict[str, Any]:
    """Verdict ok | warning | insufficient | unknown with reasons. Rule of thumb: RAM needed ~ file size x 1.2 + 1 GiB."""
    hw = hw or hardware_info(models_dir)
    need = int(size_bytes * 1.2) + GIB
    reasons: List[str] = []
    verdict = "ok"
    total, avail = hw.get("ram_total"), hw.get("ram_available")
    if total is None:
        return {"verdict": "unknown", "required_ram": need, "reasons": ["This system does not report its RAM, so compatibility cannot be confirmed."]}
    if need > total:
        verdict = "insufficient"
        reasons.append("Needs about %.1f GB of RAM but the device has %.1f GB." % (need / GIB, total / GIB))
    elif avail is not None and need > avail * 0.9:
        verdict = "warning"
        reasons.append("Needs about %.1f GB of RAM but only %.1f GB is free now; close other apps or expect slowness." % (need / GIB, avail / GIB))
    if hw.get("disk_free") is not None and size_bytes > hw["disk_free"]:
        verdict = "insufficient"
        reasons.append("Not enough free storage (%.1f GB needed)." % (size_bytes / GIB))
    reasons.append("Speed depends on CPU/GPU acceleration, which JARVIS cannot verify.")
    return {"verdict": verdict, "required_ram": need, "reasons": reasons}


# ------------------------------------------------------------------ discovery
def discover_runtimes(endpoints: Optional[List[str]] = None, transport=None, timeout: float = 2.0) -> List[Dict[str, Any]]:
    """Probes local runtimes (Ollama native API, then OpenAI-style /models). Only local/private addresses are probed."""
    t = transport or UrllibTransport()
    out = []
    for ep in endpoints or ["http://127.0.0.1:11434", "http://127.0.0.1:1234", "http://127.0.0.1:8080"]:
        if not host_is_local(ep):
            continue
        base = ep.rstrip("/")
        try:
            d = t.get_json(base + "/api/tags", {}, timeout)
            names = sorted(m["name"] for m in d.get("models", []) if isinstance(m, dict) and "name" in m)
            out.append({"runtime": "ollama", "endpoint": base + "/v1", "models": names})
            continue
        except ProviderError:
            pass
        try:
            d = t.get_json(base + "/v1/models", {}, timeout)
            out.append({"runtime": "openai-compatible", "endpoint": base + "/v1", "models": sorted(m["id"] for m in d.get("data", []) if isinstance(m, dict) and "id" in m)})
        except ProviderError:
            continue
    return out


def scan_model_files(folder: str) -> List[Dict[str, Any]]:
    out = []
    p = Path(folder)
    if p.is_dir():
        for f in sorted(p.rglob("*")):
            if f.is_file() and f.suffix.lower() in MODEL_EXTENSIONS:
                out.append({"path": str(f), "name": f.name, "size": f.stat().st_size, "assessment": assess_model(f.stat().st_size, models_dir=str(p))})
    return out


# ------------------------------------------------------------------ import / download
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_model_file(path: Path) -> None:
    if path.suffix.lower() not in MODEL_EXTENSIONS:
        raise ValueError("unsupported model file type %r (supported: %s)" % (path.suffix, ", ".join(sorted(MODEL_EXTENSIONS))))
    if path.suffix.lower() == ".gguf":
        with open(path, "rb") as fh:
            if fh.read(4) != b"GGUF":
                raise ValueError("this file is not a valid GGUF model (bad header)")


def import_model(src: str, models_dir: str, expected_sha256: Optional[str] = None) -> Dict[str, Any]:
    s, dest_dir = Path(src), Path(models_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    _check_model_file(s)
    size = s.stat().st_size
    free = shutil.disk_usage(dest_dir).free
    if size > free:
        raise ValueError("not enough free storage: %.1f GB needed, %.1f GB free" % (size / GIB, free / GIB))
    name = os.path.basename(s.name)
    dest, tmp = dest_dir / name, dest_dir / (name + ".part")
    shutil.copyfile(s, tmp)
    digest = _sha256(tmp)
    if expected_sha256 and digest != expected_sha256.lower():
        tmp.unlink()
        raise ValueError("checksum mismatch: the file is damaged or not the expected model")
    os.replace(tmp, dest)
    return {"path": str(dest), "size": size, "sha256": digest, "assessment": assess_model(size, models_dir=str(dest_dir))}


def download_model(url: str, models_dir: str, expected_sha256: Optional[str] = None, max_bytes: int = 64 * GIB,
                   progress: Optional[Callable[[int, Optional[int]], None]] = None, opener=None, allow_local_http: bool = False) -> Dict[str, Any]:
    """Resumable HTTPS download (uses a .part file and Range requests). A checksum is verified when given."""
    import urllib.request
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" and not (allow_local_http and u.scheme == "http" and host_is_local(url)):
        raise ValueError("model downloads must use https")
    name = os.path.basename(urllib.parse.unquote(u.path)) or "model.gguf"
    if Path(name).suffix.lower() not in MODEL_EXTENSIONS:
        raise ValueError("unsupported model file type in URL")
    dest_dir = Path(models_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest, part = dest_dir / name, dest_dir / (name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"Range": "bytes=%d-" % have} if have else {})
    try:
        r = (opener or urllib.request.urlopen)(req, timeout=30)
    except Exception as exc:
        raise ProviderError("unreachable", "download failed to start: %s" % exc)
    with r:
        status = getattr(r, "status", 200)
        total_hdr = r.headers.get("Content-Range", "").split("/")[-1] if status == 206 else r.headers.get("Content-Length")
        total = int(total_hdr) if total_hdr and total_hdr.isdigit() else None
        if status == 200 and have:
            have = 0                                              # server ignored Range: start over
        if (total or 0) > max_bytes:
            raise ValueError("file is larger than the allowed %d GB" % (max_bytes // GIB))
        if total and total - have > shutil.disk_usage(dest_dir).free:
            raise ValueError("not enough free storage for this download")
        with open(part, "ab" if have else "wb") as fh:
            done = have
            for chunk in iter(lambda: r.read(1 << 20), b""):
                fh.write(chunk)
                done += len(chunk)
                if done > max_bytes:
                    raise ValueError("download exceeded the size limit")
                if progress:
                    progress(done, total)
    if total is not None and part.stat().st_size != total:
        raise ProviderError("unreachable", "download interrupted at %d of %d bytes; run it again to resume" % (part.stat().st_size, total))
    if part.stat().st_size >= 4 and name.lower().endswith(".gguf"):
        with open(part, "rb") as fh:
            if fh.read(4) != b"GGUF":
                part.unlink()
                raise ValueError("the downloaded file is not a valid GGUF model")
    digest = _sha256(part)
    if expected_sha256 and digest != expected_sha256.lower():
        part.unlink()
        raise ValueError("checksum mismatch: the download was corrupted or is not the expected model")
    os.replace(part, dest)
    return {"path": str(dest), "size": dest.stat().st_size, "sha256": digest, "assessment": assess_model(dest.stat().st_size, models_dir=str(dest_dir))}
