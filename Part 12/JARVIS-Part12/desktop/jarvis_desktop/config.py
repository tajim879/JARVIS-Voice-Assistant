"""Settings, token, certificate and pairing code.

Uses the SAME folder and files as the Part 11 console agent (~/.jarvis_pc_agent: config.json,
cert.pem, key.pem) so a phone that is already paired stays paired after upgrading. The Part 11
agent only reads config.json["token"], so the extra keys written here do not break it.
"""
import datetime
import hashlib
import json
import os
import secrets
import socket
import ssl
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULTS: Dict[str, Any] = {
    "port": 8765,
    "root": str(Path.home() / "JarvisWorkspace"),
    "unsafe": False,          # allow commands the policy would DENY (not recommended)
    "confirm_mode": "ask",    # "ask": risky commands need approval on this PC; "allow": phone approval is enough
    "bind": "lan",            # "lan" (this PC's LAN address), "all" (0.0.0.0) or an explicit IP
    "private_only": True,     # reject clients that are not on a private / loopback / link-local address
    "approval_timeout": 30,
    "legacy_token_enabled": True,   # Part 11 phones use the shared token; turn off once every device is paired with its own key
}


def _restrict(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass  # best effort (Windows ignores most POSIX modes)


class Store:
    def __init__(self, app_dir: Optional[Path] = None):
        env = os.environ.get("JARVIS_AGENT_HOME")
        self.app_dir = Path(app_dir or env or (Path.home() / ".jarvis_pc_agent"))
        self.config_file = self.app_dir / "config.json"
        self.cert_file = self.app_dir / "cert.pem"
        self.key_file = self.app_dir / "key.pem"
        self.pairing_file = self.app_dir / "pairing.txt"
        self.audit_file = self.app_dir / "audit.log"

    # ---------------------------------------------------------------- settings
    def load(self) -> Dict[str, Any]:
        self.app_dir.mkdir(parents=True, exist_ok=True)
        data: Dict[str, Any] = {}
        if self.config_file.exists():
            try:
                data = json.loads(self.config_file.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        merged = dict(DEFAULTS)
        merged.update({k: v for k, v in data.items() if k in DEFAULTS or k in ("token", "version")})
        if not merged.get("token"):
            merged["token"] = secrets.token_urlsafe(18)
            self.save(merged)
        return merged

    def save(self, settings: Dict[str, Any]) -> None:
        self.app_dir.mkdir(parents=True, exist_ok=True)
        out = {k: settings[k] for k in list(DEFAULTS) + ["token"] if k in settings}
        out["version"] = 2
        tmp = self.config_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=2), encoding="utf-8")
        _restrict(tmp)
        os.replace(tmp, self.config_file)
        _restrict(self.config_file)

    def update(self, **changes: Any) -> Dict[str, Any]:
        s = self.load()
        for k, v in changes.items():
            if k in DEFAULTS:
                s[k] = v
        self.save(s)
        return s

    def new_token(self) -> str:
        s = self.load()
        s["token"] = secrets.token_urlsafe(18)
        self.save(s)
        return s["token"]

    # ---------------------------------------------------------------- certificate
    def ensure_certificate(self) -> None:
        if self.cert_file.exists() and self.key_file.exists():
            return
        self.app_dir.mkdir(parents=True, exist_ok=True)
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.x509.oid import NameOID

            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS-PC-Agent")])
            now = datetime.datetime.now(datetime.timezone.utc)
            cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                    .public_key(key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now - datetime.timedelta(days=1))
                    .not_valid_after(now + datetime.timedelta(days=3650))
                    .sign(key, hashes.SHA256()))
            self.key_file.write_bytes(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption()))
            _restrict(self.key_file)
            self.cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            return
        except ImportError:
            pass
        try:
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-keyout", str(self.key_file), "-out", str(self.cert_file),
                            "-days", "3650", "-subj", "/CN=JARVIS-PC-Agent"],
                           check=True, capture_output=True)
            _restrict(self.key_file)
        except Exception as exc:
            raise RuntimeError("Cannot create the certificate. Install the 'cryptography' package "
                               "(pip install cryptography) or OpenSSL.") from exc

    def reset_certificate(self) -> None:
        """Delete the certificate; the phone must be paired again afterwards."""
        for f in (self.cert_file, self.key_file):
            try:
                f.unlink()
            except FileNotFoundError:
                pass

    def fingerprint(self) -> str:
        self.ensure_certificate()
        der = ssl.PEM_cert_to_DER_cert(self.cert_file.read_text(encoding="ascii"))
        return hashlib.sha256(der).hexdigest()

    # ---------------------------------------------------------------- pairing
    def pairing_code(self, host: str, port: int) -> str:
        """Same format the Part 11 phone parses:  host:port|token|sha256hex"""
        code = "%s:%d|%s|%s" % (host, port, self.load()["token"], self.fingerprint())
        self.pairing_file.write_text(code, encoding="utf-8")
        _restrict(self.pairing_file)
        return code


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))   # no packet is sent
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"
