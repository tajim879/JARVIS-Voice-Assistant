#!/usr/bin/env python3
"""Runs every automated Python test suite of the project and prints a summary. Exit code 1 if anything fails.
    python scripts/run_tests.py            # all suites
Android (Kotlin) tests are NOT run by this script; they need Gradle + the Android SDK."""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITES = [("JSR + core + integration", "tests", "test_*.py"), ("Desktop agent + GUI smoke", "desktop/tests", "test_*.py")]
env = dict(os.environ, PYTHONPATH=os.pathsep.join(os.path.join(ROOT, p) for p in ("jsr", "shared", "desktop", "tests")), PYTHONDONTWRITEBYTECODE="1")
failed = False
for name, folder, pattern in SUITES:
    t = time.time()
    proc = subprocess.run([sys.executable, "-W", "error::ResourceWarning", "-m", "unittest", "discover", "-s", os.path.join(ROOT, folder), "-p", pattern],
                          cwd=ROOT, env=env, capture_output=True, text=True)
    tail = [l for l in proc.stderr.strip().splitlines() if l.strip()][-3:]
    print("%-28s %s  (%.0fs)\n    %s" % (name, "PASS" if proc.returncode == 0 else "FAIL", time.time() - t, "\n    ".join(tail)))
    if proc.returncode != 0:
        failed = True
        print(proc.stderr[-3000:])
sys.exit(1 if failed else 0)
