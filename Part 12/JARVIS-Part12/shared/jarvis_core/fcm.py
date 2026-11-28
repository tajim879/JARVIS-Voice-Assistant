"""Optional remote push through Firebase Cloud Messaging HTTP v1. Nothing here is hard-coded: the user supplies their own
service-account JSON. Without it, is_configured() is False and local notifications keep working."""
import base64
import json
import time
from typing import Any, Callable, Dict, Optional, Tuple

TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


class NotConfigured(Exception):
    pass


class PushError(Exception):
    def __init__(self, message, unregistered: bool = False):
        super().__init__(message)
        self.unregistered = unregistered


def load_service_account(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except Exception as exc:
        raise NotConfigured("cannot read the service-account file: %s" % exc)
    missing = [k for k in ("type", "project_id", "private_key", "client_email") if not d.get(k)]
    if missing or d.get("type") != "service_account":
        raise NotConfigured("not a Firebase service-account key (missing %s)" % ", ".join(missing or ["type=service_account"]))
    return d


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class FcmClient:
    def __init__(self, service_account: Optional[Dict[str, Any]], post: Callable[[str, Dict[str, str], bytes], Tuple[int, dict]], clock=time.time):
        self.sa, self.post, self.clock = service_account, post, clock
        self._tok: Optional[Tuple[str, float]] = None

    def is_configured(self) -> bool:
        return bool(self.sa and self.sa.get("private_key") and self.sa.get("project_id"))

    def _jwt(self) -> str:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        now = int(self.clock())
        head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        claims = _b64(json.dumps({"iss": self.sa["client_email"], "scope": SCOPE, "aud": TOKEN_URL, "iat": now, "exp": now + 3600}).encode())
        key = serialization.load_pem_private_key(self.sa["private_key"].encode(), password=None)
        sig = key.sign((head + "." + claims).encode(), padding.PKCS1v15(), hashes.SHA256())
        return "%s.%s.%s" % (head, claims, _b64(sig))

    def access_token(self) -> str:
        if not self.is_configured():
            raise NotConfigured("remote push is not configured: add a Firebase service-account file in Settings > Notifications")
        if self._tok and self.clock() < self._tok[1] - 60:
            return self._tok[0]
        body = ("grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer&assertion=" + self._jwt()).encode()
        status, d = self.post(TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, body)
        if status != 200 or "access_token" not in d:
            raise PushError("Google rejected the service-account credentials (HTTP %s)" % status)
        self._tok = (d["access_token"], self.clock() + int(d.get("expires_in", 3600)))
        return self._tok[0]

    def send(self, device_token: str, title: str, body: str = "", data: Optional[Dict[str, str]] = None, high_priority: bool = False) -> bool:
        token = self.access_token()               # raises NotConfigured first when no service account is set
        msg = {"message": {"token": device_token, "notification": {"title": title[:120], "body": body[:500]},
                           "data": {str(k): str(v) for k, v in (data or {}).items()},
                           "android": {"priority": "HIGH" if high_priority else "NORMAL"}}}
        url = "https://fcm.googleapis.com/v1/projects/%s/messages:send" % self.sa["project_id"]
        status, d = self.post(url, {"Authorization": "Bearer " + token, "Content-Type": "application/json"}, json.dumps(msg).encode())
        if status == 200:
            return True
        err = (d.get("error") or {}) if isinstance(d, dict) else {}
        raise PushError("FCM error %s: %s" % (status, err.get("message", "")[:120]), unregistered=status == 404 or err.get("status") == "NOT_FOUND")
