#!/usr/bin/env python3
"""JSR developer tool.
    python scripts/jsr_tool.py validate  my-ext.jsr
    python scripts/jsr_tool.py build     ./my-ext-src  my-ext.jsr [--key private.key]
    python scripts/jsr_tool.py keygen    mykey            # writes mykey.private (keep secret) and mykey.public
    python scripts/jsr_tool.py install   my-ext.jsr [--grant ai.ask,notification.send] [--store DIR]
    python scripts/jsr_tool.py list      [--store DIR]
    python scripts/jsr_tool.py migrate   ./part11-plugins-folder  ./out-folder
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "jsr"), os.path.join(ROOT, "shared")]
from jarvis_jsr.builder import build_package, generate_keypair, key_fingerprint   # noqa: E402
from jarvis_jsr.legacy import migrate_directory                                    # noqa: E402
from jarvis_jsr.store import InstallError, Store                                   # noqa: E402
from jarvis_jsr.validator import inspect_package                                   # noqa: E402


def default_store(path):
    base = path or os.environ.get("JARVIS_HOME") or os.path.join(os.path.expanduser("~"), ".jarvis_part12")
    plat = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    return Store(os.path.join(base, "extensions") if not path else path, platform=plat)


def main(argv=None):
    ap = argparse.ArgumentParser(description="JSR developer tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate"); p.add_argument("package")
    p = sub.add_parser("build"); p.add_argument("source"); p.add_argument("output"); p.add_argument("--key")
    p = sub.add_parser("keygen"); p.add_argument("name")
    p = sub.add_parser("install"); p.add_argument("package"); p.add_argument("--grant", default=""); p.add_argument("--store")
    p = sub.add_parser("list"); p.add_argument("--store")
    p = sub.add_parser("migrate"); p.add_argument("plugins_dir"); p.add_argument("out_dir")
    a = ap.parse_args(argv)
    if a.cmd == "validate":
        rep = inspect_package(a.package)
        for i in rep.issues:
            print(i)
        print("RESULT:", "valid" if rep.ok else "INVALID", "| integrity:", rep.integrity, "| signature:", rep.signature, ("(signer %s)" % rep.signer[:16]) if rep.signer else "")
        return 0 if rep.ok else 1
    if a.cmd == "build":
        key = open(a.key).read().strip() if a.key else None
        out = build_package(a.source, a.output, key)
        rep = inspect_package(out)
        print("built", out, "->", "valid" if rep.ok else "INVALID: " + "; ".join(str(i) for i in rep.errors))
        return 0 if rep.ok else 1
    if a.cmd == "keygen":
        priv, pub = generate_keypair()
        open(a.name + ".private", "w").write(priv)
        os.chmod(a.name + ".private", 0o600)
        open(a.name + ".public", "w").write(pub)
        print("public key fingerprint:", key_fingerprint(pub), "\nKeep %s.private secret; never commit it." % a.name)
        return 0
    if a.cmd == "install":
        store = default_store(a.store)
        try:
            plan = store.plan(a.package)
            print("Installing %s %s (trust: %s)" % (plan.manifest["name"], plan.manifest["version"], plan.trust))
            for perm in plan.permissions:
                print("  [%s] %s - %s" % (perm["risk"], perm["id"], perm["reason"]))
            rec = store.install(a.package, grant=[g for g in a.grant.split(",") if g])
            print("installed; granted:", rec["granted"] or "nothing")
            return 0
        except InstallError as exc:
            print("FAILED:", exc)
            return 1
    if a.cmd == "list":
        for r in default_store(a.store).list():
            print("%-45s %-8s %-8s granted=%s" % (r["id"], r["version"], "on" if r["enabled"] else "off", r["granted"]))
        return 0
    if a.cmd == "migrate":
        rep = migrate_directory(a.plugins_dir, a.out_dir)
        print(json.dumps(rep, indent=2))
        return 0 if all(v["status"] == "migrated" for v in rep.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
