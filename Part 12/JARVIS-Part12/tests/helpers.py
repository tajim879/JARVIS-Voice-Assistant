import io
import json
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("jsr", "shared", "desktop"):
    sys.path.insert(0, str(ROOT / sub))

from jarvis_jsr import spec                                   # noqa: E402
from jarvis_jsr.builder import build_package                  # noqa: E402

EXAMPLES = ROOT / "jsr" / "examples"
FIXTURES = ROOT / "tests" / "fixtures"


def manifest(**over):
    m = {"formatVersion": 1, "id": "com.test.sample", "name": "Sample", "version": "1.0.0", "description": "A test extension",
         "author": "tester", "minJarvisVersion": "12.0.0", "platforms": ["android", "windows", "linux", "macos"],
         "category": "utilities", "entry": {"runtime": "resource"}, "permissions": []}
    m.update(over)
    return m


def make_zip(path, files, infos=None):
    """files: {name: bytes|str}; infos: {name: ZipInfo-callback(zi)} to tweak attributes."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zi = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            if infos and name in infos:
                infos[name](zi)
            zf.writestr(zi, data if isinstance(data, bytes) else data.encode())
    return path


def make_pkg(tmpdir, name="pkg.jsr", man=None, files=None, **kw):
    """Builds a real package from a source folder (integrity.json included)."""
    src = Path(tmpdir) / ("src_" + name)
    src.mkdir(parents=True, exist_ok=True)
    (src / "manifest.json").write_text(json.dumps(man if man is not None else manifest()))
    for n, d in (files or {}).items():
        f = src / n
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(d if isinstance(d, bytes) else d.encode())
    return build_package(str(src), str(Path(tmpdir) / name), **kw)


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()
