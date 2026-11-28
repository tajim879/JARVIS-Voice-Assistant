#!/usr/bin/env python3
"""Creates the release ZIP of the whole project (excluding caches). Usage: python scripts/package_release.py OUTPUT.zip"""
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(ROOT), "JARVIS-Part12.zip")
SKIP_DIRS = {"__pycache__", ".gradle", "build", ".git", ".idea", ".staging"}
SKIP_EXT = {".pyc", ".pyo", ".part", ".tmp"}
count = 0
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for dirpath, dirs, files in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            if os.path.splitext(f)[1] in SKIP_EXT or f == "local.properties":
                continue
            full = os.path.join(dirpath, f)
            z.write(full, os.path.join("JARVIS-Part12", os.path.relpath(full, ROOT)))
            count += 1
print("wrote", out, "with", count, "files,", round(os.path.getsize(out) / 1048576, 1), "MB")
