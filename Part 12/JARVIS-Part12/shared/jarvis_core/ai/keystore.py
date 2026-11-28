"""API-key storage. Keys are NEVER written to source, config or logs.

Backends (best available first): OS keyring (if the `keyring` package is installed) -> passphrase-encrypted file ->
environment variables (read-only). The encrypted file needs a passphrase that is not stored next to it; without
one, use the keyring or environment variables. `describe()` tells the Security Center what is really in use."""
import base64
import json
import os
import re
from pathlib import Path
from typing import Dict, List, Optional


class SecretStore:
    name = "abstract"
    secure = False

    def get(self, key: str) -> Optional[str]: raise NotImplementedError
    def set(self, key: str, value: str) -> None: raise NotImplementedError
    def delete(self, key: str) -> None: raise NotImplementedError
    def names(self) -> List[str]: raise NotImplementedError

    def describe(self) -> Dict[str, object]:
        return {"backend": self.name, "secure": self.secure}


_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def _check(key: str) -> str:
    if not _KEY.match(key or ""):
        raise ValueError("bad secret name")
    return key


class MemorySecrets(SecretStore):
    name, secure = "memory (not persisted)", False

    def __init__(self): self._d: Dict[str, str] = {}
    def get(self, key): return self._d.get(key)
    def set(self, key, value): self._d[_check(key)] = value
    def delete(self, key): self._d.pop(key, None)
    def names(self): return sorted(self._d)


class EnvSecrets(SecretStore):
    """Read-only: JARVIS_KEY_<NAME> environment variables."""
    name, secure = "environment variables (read-only)", True

    def __init__(self, environ=None, prefix="JARVIS_KEY_"):
        self.env, self.prefix = environ if environ is not None else os.environ, prefix

    def get(self, key): return self.env.get(self.prefix + key.upper().replace("-", "_").replace(".", "_"))
    def set(self, key, value): raise PermissionError("environment secrets are read-only")
    def delete(self, key): raise PermissionError("environment secrets are read-only")
    def names(self): return sorted(k[len(self.prefix):].lower() for k in self.env if k.startswith(self.prefix))


class EncryptedFileSecrets(SecretStore):
    name, secure = "passphrase-encrypted file", True

    def __init__(self, path, passphrase: str, iterations: int = 200_000):
        if not passphrase:
            raise ValueError("a passphrase is required")
        self.path, self.passphrase, self.iterations = Path(path), passphrase, iterations

    def _fernet(self, salt: bytes):
        from cryptography.fernet import Fernet
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        return Fernet(base64.urlsafe_b64encode(PBKDF2HMAC(hashes.SHA256(), 32, salt, self.iterations).derive(self.passphrase.encode())))

    def _read(self) -> Dict[str, str]:
        if not self.path.exists():
            return {}
        from cryptography.fernet import InvalidToken
        raw = self.path.read_bytes()
        try:
            return json.loads(self._fernet(raw[:16]).decrypt(raw[16:]).decode())
        except InvalidToken:
            raise ValueError("wrong passphrase or damaged secrets file")

    def _write(self, d: Dict[str, str]) -> None:
        salt = os.urandom(16)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(salt + self._fernet(salt).encrypt(json.dumps(d).encode()))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def get(self, key): return self._read().get(key)

    def set(self, key, value):
        d = self._read()
        d[_check(key)] = value
        self._write(d)

    def delete(self, key):
        d = self._read()
        d.pop(key, None)
        self._write(d)

    def names(self): return sorted(self._read())


class KeyringSecrets(SecretStore):
    name, secure = "operating-system keyring", True
    SERVICE = "jarvis-part12"

    def __init__(self):
        import keyring            # raises ImportError when not installed
        self.kr = keyring

    def _index(self) -> List[str]:
        raw = self.kr.get_password(self.SERVICE, "__index__")
        return json.loads(raw) if raw else []

    def get(self, key): return self.kr.get_password(self.SERVICE, key)

    def set(self, key, value):
        self.kr.set_password(self.SERVICE, _check(key), value)
        self.kr.set_password(self.SERVICE, "__index__", json.dumps(sorted(set(self._index()) | {key})))

    def delete(self, key):
        try:
            self.kr.delete_password(self.SERVICE, key)
        except Exception:
            pass
        self.kr.set_password(self.SERVICE, "__index__", json.dumps([k for k in self._index() if k != key]))

    def names(self): return self._index()


class ChainedSecrets(SecretStore):
    """Reads from the first store that has the key; writes go to the first writable store."""
    def __init__(self, stores: List[SecretStore]):
        self.stores = stores
        self.name = " > ".join(s.name for s in stores)
        self.secure = all(s.secure for s in stores)

    def get(self, key):
        for s in self.stores:
            v = s.get(key)
            if v is not None:
                return v
        return None

    def set(self, key, value):
        for s in self.stores:
            try:
                return s.set(key, value)
            except PermissionError:
                continue
        raise PermissionError("no writable secret store")

    def delete(self, key):
        for s in self.stores:
            try:
                s.delete(key)
            except PermissionError:
                pass

    def names(self): return sorted({n for s in self.stores for n in s.names()})


def keyring_available() -> bool:
    try:
        KeyringSecrets()
        return True
    except Exception:
        return False


def redact(text: str, secrets: List[str]) -> str:
    for s in secrets:
        if s and len(s) >= 6:
            text = text.replace(s, "[redacted]")
    return re.sub(r"(?i)(bearer\s+|x-api-key[:=]\s*|key=)[A-Za-z0-9._-]{12,}", r"\1[redacted]", text)
