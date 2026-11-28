"""Constants of the .jsr format (see jsr/specification/JSR_SPECIFICATION.md - keep both in sync)."""
import re

FORMAT_VERSION = 1
JARVIS_VERSION = "12.0.0"
MANIFEST_NAME = "manifest.json"
INTEGRITY_NAME = "integrity.json"
SIGNATURE_NAME = "signature.json"
RESERVED_NAMES = {MANIFEST_NAME, INTEGRITY_NAME, SIGNATURE_NAME}

PLATFORMS = {"android", "windows", "linux", "macos"}
CATEGORIES = {"productivity", "utilities", "ai", "media", "devices", "developer", "education", "automation", "other"}

ID_RE = re.compile(r"^[a-z0-9]+(\.[a-z0-9][a-z0-9-]*)+$")          # reverse-DNS, e.g. com.example.weather
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?$")
TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
HOST_RE = re.compile(r"^(\*\.)?([a-z0-9-]+\.)+[a-z]{2,}$")

# runtime id -> (allowed entry-file suffixes, description)
RUNTIMES = {
    "js-sandbox": ((".js",), "JavaScript in an isolated Node.js process (needs Node 20+; see SECURITY notes)"),
    "html-ui": ((".html",), "HTML/CSS/JS user interface served locally with a strict CSP and a permission-checked API bridge"),
    "workflow": ((".json",), "Declarative JSON workflow executed by the JARVIS workflow engine"),
    "declarative-http": ((".json",), "Declarative HTTPS tools (Part 11 plugin model, hardened)"),
    "wasm": ((".wasm",), "WebAssembly - declared in the spec, NOT available in this release"),
    "resource": ((), "Documents/media/data only; nothing is executed"),
}
ALWAYS_AVAILABLE_RUNTIMES = {"html-ui", "workflow", "declarative-http", "resource"}

LIMITS = {
    "max_package_bytes": 100 * 1024 * 1024,
    "max_entries": 2000,
    "max_total_bytes": 200 * 1024 * 1024,
    "max_file_bytes": 50 * 1024 * 1024,
    "max_ratio": 100,              # uncompressed/compressed, applied to files > 1 MiB
    "max_path_length": 200,
    "max_depth": 12,
    "max_manifest_bytes": 256 * 1024,
}

# permission id -> (risk, description). Risk: low | medium | high
PERMISSIONS = {
    "ai.ask": ("medium", "Send prompts to the AI provider you configured (the text may leave your device if a cloud provider is used)"),
    "ui.show": ("low", "Show its own window/page"),
    "notification.send": ("low", "Send you notifications"),
    "voice.speak": ("low", "Speak text aloud"),
    "memory.read": ("low", "Read its own private memory space"),
    "memory.write": ("low", "Write to its own private memory space"),
    "memory.user.read": ("high", "Search your personal JARVIS memories"),
    "memory.user.write": ("high", "Add entries to your personal JARVIS memories"),
    "device.info": ("low", "Read basic device information (OS, name, battery/CPU/RAM class)"),
    "workflow.run": ("medium", "Start JARVIS workflows"),
    "files.select": ("medium", "Ask you to pick files, then read only the files you picked"),
    "events.subscribe": ("low", "Receive and emit JARVIS events"),
    "network.http": ("high", "Make HTTPS requests to the hosts it declares"),
}

# extension -> (kind, inert). inert=True means JARVIS never executes the file type directly.
FILE_TYPES = {
    ".js": ("script", False), ".mjs": ("script", False),
    ".html": ("markup", True), ".htm": ("markup", True), ".css": ("markup", True),
    ".json": ("data", True), ".xml": ("data", True), ".txt": ("data", True), ".md": ("data", True),
    ".csv": ("data", True), ".yaml": ("data", True), ".yml": ("data", True), ".toml": ("data", True),
    ".png": ("image", True), ".jpg": ("image", True), ".jpeg": ("image", True), ".svg": ("image", True),
    ".webp": ("image", True), ".gif": ("image", True), ".ico": ("image", True),
    ".wav": ("audio", True), ".mp3": ("audio", True), ".ogg": ("audio", True), ".flac": ("audio", True),
    ".m4a": ("audio", True), ".aac": ("audio", True),
    ".mp4": ("video", True), ".webm": ("video", True),
    ".pdf": ("document", True),
    ".ttf": ("font", True), ".otf": ("font", True), ".woff": ("font", True), ".woff2": ("font", True),
    ".wasm": ("wasm", False),
    ".py": ("source", True),          # stored as data; never executed by any JSR runtime
    ".gguf": ("model", True), ".onnx": ("model", True), ".tflite": ("model", True), ".safetensors": ("model", True),
    ".bin": ("binary", True), ".dat": ("binary", True),
}
BINARY_ONLY_DIRS = ("assets/", "models/", "data/")      # where .bin/.dat are tolerated
FORBIDDEN_EXTENSIONS = {
    ".exe", ".dll", ".so", ".dylib", ".jar", ".apk", ".aab", ".msi", ".bat", ".cmd", ".sh", ".ps1", ".vbs",
    ".scr", ".com", ".lnk", ".app", ".dmg", ".pkg", ".deb", ".rpm", ".class", ".pyc", ".pyd", ".dex", ".bash",
    ".zsh", ".command", ".jse", ".wsf", ".hta", ".cpl", ".msc", ".reg",
}
EXECUTABLE_MAGIC = (
    (b"MZ", "Windows executable"), (b"\x7fELF", "Linux executable"),
    (b"\xfe\xed\xfa\xce", "macOS executable"), (b"\xfe\xed\xfa\xcf", "macOS executable"),
    (b"\xce\xfa\xed\xfe", "macOS executable"), (b"\xcf\xfa\xed\xfe", "macOS executable"),
    (b"\xca\xfe\xba\xbe", "Java class / macOS universal binary"),
    (b"dex\n", "Android DEX"),
)


def parse_semver(text: str):
    m = SEMVER_RE.match(text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def satisfies(version: str, spec: str) -> bool:
    """Tiny range syntax: '*', '1.2.3', '>=1.2.3', '^1.2.3' (same major, >= given)."""
    v = parse_semver(version)
    if v is None:
        return False
    spec = (spec or "*").strip()
    if spec in ("*", ""):
        return True
    if spec.startswith(">="):
        s = parse_semver(spec[2:].strip())
        return s is not None and v >= s
    if spec.startswith("^"):
        s = parse_semver(spec[1:].strip())
        return s is not None and v[0] == s[0] and v >= s
    s = parse_semver(spec)
    return s is not None and v == s
