"""Secure device connection (Android <-> PC, PC <-> PC).

Design (transport = HTTPS with certificate pinning, already provided by the desktop agent):
  1. PC starts a pairing session: one-time 6-digit code, 120 s lifetime, 5 attempts.
  2. The new device sends its Ed25519 PUBLIC key + the code; the user must APPROVE it on the PC screen.
  3. The PC stores only the public key. Every later request carries an Ed25519 signature over
     method | path | timestamp | nonce | SHA-256(body) | device id, with a 60 s window and a replay cache.
  4. Each device has scopes (notify, tasks, run_command, ...). Default scopes are minimal; run_command is never default.
  5. Devices can be removed individually; unknown or revoked devices get 401 and cannot execute anything.
No shared bearer token is used for paired devices, so removing one device does not affect the others."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

SCOPES = {"notify": "Send notifications to this computer", "tasks": "Hand tasks to JARVIS on this computer",
          "run_command": "Run approved commands on this computer", "files": "Read/write files in the workspace", "info": "Read system information"}
DEFAULT_SCOPES = ["notify", "tasks", "info"]


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def canonical(method: str, path: str, ts: str, nonce: str, body: bytes, device_id: str) -> bytes:
    return "\n".join([method.upper(), path, ts, nonce, hashlib.sha256(body).hexdigest(), device_id]).encode()


class DeviceRegistry:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _load(self) -> Dict[str, dict]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _save(self, d):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def add(self, name: str, platform: str, public_key_b64: str, scopes: Optional[List[str]] = None) -> Dict[str, Any]:
        raw = base64.b64decode(public_key_b64, validate=True)
        if len(raw) != 32:
            raise ValueError("public key must be a 32-byte Ed25519 key")
        did = uuid.uuid4().hex[:12]
        rec = {"id": did, "name": name[:60], "platform": platform[:20], "public_key": public_key_b64, "scopes": list(scopes or DEFAULT_SCOPES),
               "created": time.time(), "last_seen": None, "fingerprint": hashlib.sha256(raw).hexdigest()[:16]}
        with self._lock:
            d = self._load()
            d[did] = rec
            self._save(d)
        return rec

    def get(self, did: str) -> Optional[Dict[str, Any]]:
        return self._load().get(did)

    def list(self) -> List[Dict[str, Any]]:
        return sorted(self._load().values(), key=lambda r: r["created"])

    def remove(self, did: str) -> bool:
        with self._lock:
            d = self._load()
            ok = d.pop(did, None) is not None
            self._save(d)
        return ok

    def rename(self, did: str, name: str) -> None:
        with self._lock:
            d = self._load()
            d[did]["name"] = name[:60]
            self._save(d)

    def set_scopes(self, did: str, scopes: List[str]) -> None:
        if not set(scopes) <= set(SCOPES):
            raise ValueError("unknown scope")
        with self._lock:
            d = self._load()
            d[did]["scopes"] = list(scopes)
            self._save(d)

    def touch(self, did: str, now: float) -> None:
        with self._lock:
            d = self._load()
            if did in d:
                d[did]["last_seen"] = now
                self._save(d)


class PairingManager:
    def __init__(self, registry: DeviceRegistry, approve: Callable[[str, str, str], bool], clock: Callable[[], float] = time.time,
                 ttl: float = 120.0, max_attempts: int = 5):
        self.registry, self.approve, self.clock, self.ttl, self.max_attempts = registry, approve, clock, ttl, max_attempts
        self._code: Optional[str] = None
        self._expires = 0.0
        self._attempts = 0
        self._lock = threading.Lock()

    def start(self) -> Dict[str, Any]:
        with self._lock:
            self._code = "%06d" % secrets.randbelow(10 ** 6)
            self._expires, self._attempts = self.clock() + self.ttl, 0
            return {"code": self._code, "expires": self._expires}

    def cancel(self) -> None:
        with self._lock:
            self._code = None

    def active(self) -> bool:
        return self._code is not None and self.clock() < self._expires

    def request(self, name: str, platform: str, public_key_b64: str, code: str) -> Dict[str, Any]:
        with self._lock:
            if not self.active():
                raise AuthError(403, "no pairing is in progress; start pairing on the computer first")
            self._attempts += 1
            if self._attempts > self.max_attempts:
                self._code = None
                raise AuthError(429, "too many wrong codes; start pairing again")
            if not hmac.compare_digest(str(code), self._code):
                raise AuthError(403, "wrong pairing code")
            self._code = None                         # single use
        try:
            raw = base64.b64decode(public_key_b64, validate=True)
            assert len(raw) == 32
        except Exception:
            raise AuthError(400, "invalid public key")
        fp = hashlib.sha256(raw).hexdigest()[:16]
        if not self.approve(name[:60], platform[:20], fp):
            raise AuthError(403, "the user declined the pairing request")
        rec = self.registry.add(name, platform, public_key_b64)
        return {"device_id": rec["id"], "scopes": rec["scopes"], "fingerprint": rec["fingerprint"]}


class RequestVerifier:
    def __init__(self, registry: DeviceRegistry, clock: Callable[[], float] = time.time, window: float = 60.0):
        self.registry, self.clock, self.window = registry, clock, window
        self._seen: Dict[Tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def verify(self, method: str, path: str, headers: Dict[str, str], body: bytes) -> Dict[str, Any]:
        h = {k.lower(): v for k, v in headers.items()}
        did, ts, nonce, sig = h.get("x-jarvis-device"), h.get("x-jarvis-ts"), h.get("x-jarvis-nonce"), h.get("x-jarvis-sig")
        if not (did and ts and nonce and sig) or len(nonce) > 64:
            raise AuthError(401, "missing device authentication headers")
        dev = self.registry.get(did)
        if dev is None:
            raise AuthError(401, "unknown or removed device")
        try:
            skew = abs(self.clock() - float(ts))
        except ValueError:
            raise AuthError(401, "bad timestamp")
        if skew > self.window:
            raise AuthError(401, "request is too old or the clocks differ by more than %d seconds" % self.window)
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(dev["public_key"])).verify(base64.b64decode(sig), canonical(method, path, ts, nonce, body, did))
        except (InvalidSignature, ValueError):
            raise AuthError(401, "bad signature")
        with self._lock:
            now = self.clock()
            self._seen = {k: t for k, t in self._seen.items() if now - t < self.window * 2}
            if (did, nonce) in self._seen:
                raise AuthError(401, "replayed request")
            self._seen[(did, nonce)] = now
        self.registry.touch(did, now)
        return dev


class DeviceGateway:
    """Framework-free request handler for the /v2 routes. handle() returns (http_status, json_dict)."""

    def __init__(self, registry: DeviceRegistry, pairing: PairingManager, notify: Optional[Callable[[dict, dict], Any]] = None,
                 task: Optional[Callable[[dict, dict], Any]] = None, run: Optional[Callable[[dict, dict], dict]] = None,
                 info: Optional[Callable[[], dict]] = None, clock: Callable[[], float] = time.time, on_event: Optional[Callable[[str, dict], None]] = None):
        self.registry, self.pairing, self.clock = registry, pairing, clock
        self.verifier = RequestVerifier(registry, clock)
        self.notify, self.task, self.run, self.info, self.on_event = notify, task, run, info, on_event
        self._fails: Dict[str, deque] = defaultdict(lambda: deque(maxlen=30))

    def _event(self, kind: str, data: dict) -> None:
        if self.on_event:
            try:
                self.on_event(kind, data)
            except Exception:
                pass

    def handle(self, method: str, path: str, headers: Dict[str, str], body: bytes, client_ip: str = "") -> Tuple[int, Dict[str, Any]]:
        try:
            now = self.clock()
            if len([t for t in self._fails[client_ip] if now - t < 60]) >= 15:
                return 429, {"ok": False, "error": "too many failed attempts; wait a minute"}
            data: Dict[str, Any] = {}
            if body:
                data = json.loads(body.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("body must be a JSON object")
            if (method, path) == ("POST", "/v2/pair/request"):
                try:
                    res = self.pairing.request(str(data.get("name", "")), str(data.get("platform", "")), str(data.get("public_key", "")), str(data.get("code", "")))
                except AuthError:
                    self._fails[client_ip].append(now)
                    raise
                self._event("device_connected", {"name": data.get("name"), "id": res["device_id"]})
                return 200, {"ok": True, **res}
            try:
                dev = self.verifier.verify(method, path, headers, body)
            except AuthError:
                self._fails[client_ip].append(now)
                raise
            scopes = set(dev["scopes"])

            def need(scope: str):
                if scope not in scopes:
                    raise AuthError(403, "this device was not granted the %r permission" % scope)
            if (method, path) == ("POST", "/v2/ping"):
                return 200, {"ok": True, "device": dev["name"], "scopes": dev["scopes"]}
            if (method, path) == ("POST", "/v2/info"):
                need("info")
                return 200, {"ok": True, **(self.info() if self.info else {})}
            if (method, path) == ("POST", "/v2/notify"):
                need("notify")
                if not self.notify:
                    return 501, {"ok": False, "error": "notifications are not available on this computer"}
                return 200, {"ok": True, "notification": self.notify(dev, data)}
            if (method, path) == ("POST", "/v2/task"):
                need("tasks")
                if not self.task:
                    return 501, {"ok": False, "error": "task sharing is not available on this computer"}
                return 200, {"ok": True, "task": self.task(dev, data)}
            if (method, path) == ("POST", "/v2/run"):
                need("run_command")
                if not self.run:
                    return 501, {"ok": False, "error": "remote commands are not available on this computer"}
                return 200, self.run(dev, data)
            if (method, path) == ("POST", "/v2/unpair"):
                self.registry.remove(dev["id"])
                self._event("device_disconnected", {"name": dev["name"], "id": dev["id"]})
                return 200, {"ok": True}
            return 404, {"ok": False, "error": "not found"}
        except AuthError as e:
            return e.status, {"ok": False, "error": str(e)}
        except (ValueError, UnicodeDecodeError) as e:
            return 400, {"ok": False, "error": "bad request: %s" % str(e)[:120]}


class DeviceClient:
    """Reference implementation of the device side (used by tests; the Android app must implement the same signing)."""

    def __init__(self, name: str = "Test phone", platform: str = "android"):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.key = Ed25519PrivateKey.generate()
        self.name, self.platform, self.device_id = name, platform, None
        self.public_key = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()

    def pair_body(self, code: str) -> bytes:
        return json.dumps({"name": self.name, "platform": self.platform, "public_key": self.public_key, "code": code}).encode()

    def headers(self, method: str, path: str, body: bytes = b"", ts: Optional[float] = None, nonce: Optional[str] = None, device_id: Optional[str] = None) -> Dict[str, str]:
        ts_s, nonce = str(ts if ts is not None else time.time()), nonce or secrets.token_hex(12)
        did = device_id or self.device_id
        return {"X-JARVIS-Device": did, "X-JARVIS-Ts": ts_s, "X-JARVIS-Nonce": nonce,
                "X-JARVIS-Sig": base64.b64encode(self.key.sign(canonical(method, path, ts_s, nonce, body, did))).decode()}
