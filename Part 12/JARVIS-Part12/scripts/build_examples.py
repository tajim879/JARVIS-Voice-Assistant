#!/usr/bin/env python3
"""Builds jsr/examples/*.jsr from jsr/examples/src/*  (and migrates the real Part 11 example plugins if given)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "jsr"), os.path.join(ROOT, "shared")]
from jarvis_jsr.builder import build_package           # noqa: E402
from jarvis_jsr.validator import inspect_package        # noqa: E402

src = os.path.join(ROOT, "jsr", "examples", "src")
for name in sorted(os.listdir(src)):
    out = build_package(os.path.join(src, name), os.path.join(ROOT, "jsr", "examples", name + ".jsr"))
    rep = inspect_package(out)
    print("%-14s %s  integrity=%s  %s" % (name, "OK " if rep.ok else "BAD", rep.integrity, [str(i) for i in rep.errors]))
