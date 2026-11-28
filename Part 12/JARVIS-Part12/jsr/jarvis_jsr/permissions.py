"""Permission catalog access and the per-extension gate used by every API call."""
from typing import Dict, Iterable, List

from . import spec


class PermissionDenied(Exception):
    code = "permission_denied"


class CapabilityUnavailable(Exception):
    code = "capability_unavailable"


def describe(permission_id: str) -> Dict[str, str]:
    risk, text = spec.PERMISSIONS[permission_id]
    return {"id": permission_id, "risk": risk, "description": text}


def review(manifest: dict) -> List[Dict[str, str]]:
    """What the install dialog shows: every requested permission with its risk and the extension's own reason."""
    out = []
    for p in manifest.get("permissions", []):
        d = describe(p["id"])
        d["reason"] = p.get("reason", "")
        d["optional"] = bool(p.get("optional", False))
        if p["id"] == "network.http":
            d["hosts"] = ", ".join((manifest.get("network") or {}).get("hosts", []))
        out.append(d)
    return sorted(out, key=lambda d: {"high": 0, "medium": 1, "low": 2}[d["risk"]])


class Gate:
    """Checks a permission against what the user granted (read live from the store, so revocation is immediate)."""

    def __init__(self, store, ext_id: str):
        self.store, self.ext_id = store, ext_id

    def granted(self) -> List[str]:
        return self.store.granted(self.ext_id)

    def require(self, permission_id: str) -> None:
        rec = self.store.get(self.ext_id)
        if rec is None or not rec["enabled"]:
            raise PermissionDenied("extension %s is not installed or is disabled" % self.ext_id)
        if permission_id not in rec["granted"]:
            self.store.log(self.ext_id, "warn", "denied: %s not granted" % permission_id)
            raise PermissionDenied("permission %r is not granted to this extension" % permission_id)
