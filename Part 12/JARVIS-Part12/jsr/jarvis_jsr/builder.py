"""Build (and optionally sign) .jsr packages from a source folder. Used by the SDK, examples and tests."""
import base64
import hashlib
import json
import os
import time
import zipfile
from typing import Optional, Tuple

from . import spec

_EPOCH = (1980, 1, 1, 0, 0, 0)


def generate_keypair() -> Tuple[str, str]:
    """Returns (private_key_b64, public_key_b64) for Ed25519 package signing. Keep the private key secret."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def key_fingerprint(public_key_b64: str) -> str:
    return hashlib.sha256(base64.b64decode(public_key_b64)).hexdigest()


def build_package(src_dir: str, out_path: str, private_key_b64: Optional[str] = None, with_integrity: bool = True) -> str:
    files = {}
    for root, dirs, names in os.walk(src_dir):
        dirs.sort()
        for n in sorted(names):
            full = os.path.join(root, n)
            rel = os.path.relpath(full, src_dir).replace(os.sep, "/")
            if rel in (spec.INTEGRITY_NAME, spec.SIGNATURE_NAME) or os.path.islink(full):
                continue
            with open(full, "rb") as fh:
                files[rel] = fh.read()
    extra = {}
    if with_integrity or private_key_b64:
        integ = json.dumps({"algorithm": "sha256", "files": {n: hashlib.sha256(b).hexdigest() for n, b in sorted(files.items())}},
                           indent=2, sort_keys=True).encode()
        extra[spec.INTEGRITY_NAME] = integ
        if private_key_b64:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_key_b64))
            from cryptography.hazmat.primitives import serialization
            pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
            extra[spec.SIGNATURE_NAME] = json.dumps({
                "algorithm": "ed25519", "publicKey": base64.b64encode(pub).decode(),
                "signature": base64.b64encode(key.sign(integ)).decode()}, indent=2).encode()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in list({**files, **extra}.items()):
            zi = zipfile.ZipInfo(name, _EPOCH)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, data)
    return out_path
