import json
import os
import stat
import unittest
from pathlib import Path

from helpers import EXAMPLES, TmpCase, make_pkg, make_zip, manifest

from jarvis_jsr import spec
from jarvis_jsr.builder import build_package, generate_keypair, key_fingerprint
from jarvis_jsr.validator import inspect_package, validate_manifest


def msgs(rep):
    return " | ".join(str(i) for i in rep.errors)


class ManifestTests(unittest.TestCase):
    def errs(self, **over):
        return [str(i) for i in validate_manifest(manifest(**over)) if i.level == "error"]

    def test_valid_manifest_has_no_errors(self):
        self.assertEqual(self.errs(), [])

    def test_bad_fields_are_rejected(self):
        self.assertTrue(self.errs(id="Bad Id"))
        self.assertTrue(self.errs(id="nodots"))
        self.assertTrue(self.errs(version="1.0"))
        self.assertTrue(self.errs(platforms=["amiga"]))
        self.assertTrue(self.errs(category="weird"))
        self.assertTrue(self.errs(entry={"runtime": "exe", "file": "a.exe"}))
        self.assertTrue(self.errs(entry={"runtime": "js-sandbox", "file": "a.py"}))
        self.assertTrue(self.errs(formatVersion=2))
        self.assertTrue(self.errs(name=""))
        self.assertTrue(self.errs(icon="icon.exe"))

    def test_permission_rules(self):
        self.assertTrue(self.errs(permissions=[{"id": "root.everything", "reason": "give me all"}]))
        self.assertTrue(self.errs(permissions=[{"id": "ai.ask"}]), "a reason is mandatory")
        self.assertTrue(self.errs(permissions=[{"id": "ai.ask", "reason": "x"}]), "reason too short")
        dup = [{"id": "ai.ask", "reason": "because"}] * 2
        self.assertTrue(self.errs(permissions=dup))
        self.assertTrue(self.errs(permissions=[{"id": "network.http", "reason": "fetch things"}]), "needs network.hosts")
        self.assertTrue(self.errs(permissions=[{"id": "network.http", "reason": "fetch things"}], network={"hosts": ["192.168.1.5"]}))
        self.assertTrue(self.errs(permissions=[{"id": "network.http", "reason": "fetch things"}], network={"hosts": ["localhost"]}))
        self.assertEqual(self.errs(permissions=[{"id": "network.http", "reason": "fetch things"}], network={"hosts": ["api.example.com", "*.example.org"]}), [])

    def test_tools_voice_hooks_dependencies(self):
        self.assertTrue(self.errs(tools=[{"name": "Bad-Name", "description": "x"}]))
        self.assertTrue(self.errs(tools=[{"name": "ok_tool"}]), "description required")
        self.assertTrue(self.errs(tools=[{"name": "ok_tool", "description": "d"}, {"name": "ok_tool", "description": "d"}]))
        self.assertTrue(self.errs(voiceCommands=["x"] * 11))
        self.assertTrue(self.errs(hooks={"onInstall": "f"}), "hooks need js-sandbox")
        self.assertTrue(self.errs(hooks={"onBoot": "f"}, entry={"runtime": "js-sandbox", "file": "a.js"}))
        self.assertTrue(self.errs(dependencies=[{"id": "bad id"}]))

    def test_non_object_manifest(self):
        self.assertEqual(validate_manifest([1, 2])[0].level, "error")


class ExamplePackageTests(unittest.TestCase):
    def test_all_shipped_examples_validate_with_verified_integrity(self):
        pkgs = sorted(EXAMPLES.glob("*.jsr"))
        self.assertEqual(len(pkgs), 4)
        for p in pkgs:
            rep = inspect_package(str(p))
            self.assertTrue(rep.ok, "%s: %s" % (p.name, msgs(rep)))
            self.assertEqual(rep.integrity, "verified", p.name)


class HostileArchiveTests(TmpCase):
    def inspect(self, files, infos=None, name="x.jsr", with_manifest=True):
        if with_manifest and "manifest.json" not in files:
            files = {"manifest.json": json.dumps(manifest()), **files}
        return inspect_package(make_zip(os.path.join(self.tmp, name), files, infos))

    def assertRejected(self, rep, fragment):
        self.assertFalse(rep.ok)
        self.assertIn(fragment, msgs(rep).lower())

    def test_path_traversal_and_absolute_and_backslash(self):
        for evil in ["../evil.txt", "a/../../evil.txt", "/etc/cron.d/x.txt", "..\\evil.txt", "C:/evil.txt", "a//b.txt"]:
            rep = self.inspect({evil: "x"})
            self.assertFalse(rep.ok, evil)

    def test_symlink_entry_rejected(self):
        def link(zi):
            zi.external_attr = (0o120777 << 16)
        self.assertRejected(self.inspect({"data/link.txt": "/etc/passwd"}, {"data/link.txt": link}), "symbolic")

    def test_executables_and_installers_rejected_by_name(self):
        for n in ["run.exe", "lib.dll", "a.so", "tool.sh", "x.bat", "x.ps1", "app.apk", "x.jar", "x.msi", "x.dylib", "x.pyc", "x.cmd"]:
            self.assertRejected(self.inspect({"assets/" + n: "x"}), "never allowed")

    def test_executable_content_rejected_even_when_renamed(self):
        self.assertRejected(self.inspect({"assets/readme.txt": b"MZ\x90\x00" + b"\0" * 20}), "windows executable")
        self.assertRejected(self.inspect({"assets/a.png": b"\x7fELF" + b"\0" * 20}), "linux executable")
        self.assertRejected(self.inspect({"assets/b.json": b"\xcf\xfa\xed\xfe" + b"\0" * 20}), "macos executable")

    def test_unapproved_types_and_binary_placement(self):
        self.assertRejected(self.inspect({"assets/x.weird": "x"}), "unapproved file type")
        self.assertRejected(self.inspect({"ui/blob.bin": b"abc"}), "only allowed under")
        self.assertTrue(self.inspect({"models/blob.bin": b"abc"}).ok)

    def test_python_source_is_stored_inert_and_shebang_warns(self):
        rep = self.inspect({"scripts/x.py": "#!/usr/bin/env python\nprint(1)", "data/n.txt": "#!/bin/sh\nrm -rf /"})
        self.assertTrue(rep.ok)
        self.assertTrue(any("shebang" in str(w) for w in rep.warnings))

    def test_zip_bomb_rejected(self):
        rep = self.inspect({"data/zeros.txt": b"\0" * (30 * 1024 * 1024)})
        self.assertRejected(rep, "compression ratio")

    def test_oversized_file_and_too_many_entries(self):
        files = {"manifest.json": json.dumps(manifest())}
        files.update({"data/f%d.txt" % i: "x" for i in range(spec.LIMITS["max_entries"] + 5)})
        self.assertRejected(self.inspect(files), "too many entries")

    def test_duplicate_case_insensitive(self):
        self.assertRejected(self.inspect({"data/A.txt": "1", "data/a.txt": "2"}), "duplicate")

    def test_corrupt_and_non_zip_inputs(self):
        junk = os.path.join(self.tmp, "junk.jsr")
        Path(junk).write_bytes(b"this is not a zip at all")
        self.assertRejected(inspect_package(junk), "not a valid")
        good = make_pkg(self.tmp, "good.jsr")
        data = Path(good).read_bytes()
        trunc = os.path.join(self.tmp, "trunc.jsr")
        Path(trunc).write_bytes(data[: len(data) // 2])
        self.assertFalse(inspect_package(trunc).ok)
        self.assertFalse(inspect_package(os.path.join(self.tmp, "missing.jsr")).ok)
        empty = os.path.join(self.tmp, "empty.jsr")
        Path(empty).write_bytes(b"")
        self.assertFalse(inspect_package(empty).ok)

    def test_missing_or_bad_manifest(self):
        self.assertRejected(self.inspect({"a.txt": "x"}, with_manifest=False), "missing")
        self.assertRejected(self.inspect({"manifest.json": "{not json"}, with_manifest=False), "not valid")
        self.assertRejected(self.inspect({"manifest.json": json.dumps([1])}, with_manifest=False), "object")

    def test_entry_and_icon_must_exist(self):
        m = manifest(entry={"runtime": "js-sandbox", "file": "scripts/main.js"}, icon="icon.png")
        rep = self.inspect({"manifest.json": json.dumps(m)}, with_manifest=False)
        self.assertRejected(rep, "not in the package")

    def test_wasm_runtime_is_flagged_unavailable(self):
        m = manifest(entry={"runtime": "wasm", "file": "a.wasm"})
        rep = self.inspect({"manifest.json": json.dumps(m), "a.wasm": b"\0asm\1\0\0\0"}, with_manifest=False)
        self.assertTrue(rep.ok)
        self.assertTrue(any("wasm" in str(w) for w in rep.warnings))

    def test_declarative_entry_is_validated_deeply(self):
        m = manifest(entry={"runtime": "declarative-http", "file": "tools.json"},
                     permissions=[{"id": "network.http", "reason": "call the service"}], network={"hosts": ["api.example.com"]})
        bad_http = {"tools": [{"name": "t1", "description": "d", "method": "GET", "url": "http://api.example.com/x"}]}
        self.assertRejected(self.inspect({"manifest.json": json.dumps(m), "tools.json": json.dumps(bad_http)}, with_manifest=False), "https")
        other = {"tools": [{"name": "t1", "description": "d", "url": "https://evil.example.net/x"}]}
        self.assertRejected(self.inspect({"manifest.json": json.dumps(m), "tools.json": json.dumps(other)}, with_manifest=False), "not declared")
        ip = {"tools": [{"name": "t1", "description": "d", "url": "https://{{host}}/x"}]}
        self.assertFalse(self.inspect({"manifest.json": json.dumps(m), "tools.json": json.dumps(ip)}, with_manifest=False).ok)

    def test_workflow_entry_is_validated_deeply(self):
        m = manifest(entry={"runtime": "workflow", "file": "w.json"})
        bad = {"id": "w", "name": "w", "steps": [{"type": "shell", "cmd": "rm -rf /"}]}
        self.assertRejected(self.inspect({"manifest.json": json.dumps(m), "w.json": json.dumps(bad)}, with_manifest=False), "unknown step type")


class IntegrityAndSignatureTests(TmpCase):
    def pkg_files(self, path):
        import zipfile
        with zipfile.ZipFile(path) as z:
            return {n: z.read(n) for n in z.namelist()}

    def test_unsigned_with_integrity_is_verified(self):
        rep = inspect_package(make_pkg(self.tmp, files={"data/a.txt": "hello"}))
        self.assertEqual((rep.integrity, rep.signature), ("verified", "unsigned"))

    def test_no_integrity_manifest_warns(self):
        rep = inspect_package(make_pkg(self.tmp, files={"data/a.txt": "hello"}, with_integrity=False))
        self.assertEqual(rep.integrity, "none")
        self.assertTrue(rep.ok)
        self.assertTrue(any("integrity" in str(w) for w in rep.warnings))

    def test_tampered_file_detected(self):
        p = make_pkg(self.tmp, files={"data/a.txt": "hello"})
        files = self.pkg_files(p)
        files["data/a.txt"] = b"hello (modified)"
        rep = inspect_package(make_zip(os.path.join(self.tmp, "t.jsr"), files))
        self.assertEqual(rep.integrity, "failed")
        self.assertFalse(rep.ok)

    def test_added_or_removed_file_detected(self):
        p = make_pkg(self.tmp, files={"data/a.txt": "hello"})
        files = self.pkg_files(p)
        files["data/extra.txt"] = b"sneaky"
        self.assertFalse(inspect_package(make_zip(os.path.join(self.tmp, "a.jsr"), files)).ok)
        files = self.pkg_files(p)
        del files["data/a.txt"]
        self.assertFalse(inspect_package(make_zip(os.path.join(self.tmp, "r.jsr"), files)).ok)

    def test_valid_signature_and_signer_fingerprint(self):
        priv, pub = generate_keypair()
        rep = inspect_package(make_pkg(self.tmp, files={"data/a.txt": "x"}, private_key_b64=priv))
        self.assertTrue(rep.ok)
        self.assertEqual((rep.signature, rep.signer), ("valid", key_fingerprint(pub)))

    def test_signature_from_other_key_over_modified_integrity_fails(self):
        priv, _ = generate_keypair()
        p = make_pkg(self.tmp, files={"data/a.txt": "x"}, private_key_b64=priv)
        files = self.pkg_files(p)
        integ = json.loads(files["integrity.json"])
        integ["files"]["data/a.txt"] = "0" * 64
        files["integrity.json"] = json.dumps(integ, indent=2, sort_keys=True).encode()
        rep = inspect_package(make_zip(os.path.join(self.tmp, "s.jsr"), files))
        self.assertFalse(rep.ok)

    def test_forged_signature_rejected(self):
        priv, _ = generate_keypair()
        _, other_pub = generate_keypair()
        p = make_pkg(self.tmp, files={"data/a.txt": "x"}, private_key_b64=priv)
        files = self.pkg_files(p)
        sig = json.loads(files["signature.json"])
        sig["publicKey"] = other_pub
        files["signature.json"] = json.dumps(sig).encode()
        rep = inspect_package(make_zip(os.path.join(self.tmp, "f.jsr"), files))
        self.assertEqual(rep.signature, "invalid")
        self.assertFalse(rep.ok)

    def test_signature_without_integrity_rejected(self):
        priv, _ = generate_keypair()
        p = make_pkg(self.tmp, files={"data/a.txt": "x"}, private_key_b64=priv)
        files = self.pkg_files(p)
        del files["integrity.json"]
        self.assertFalse(inspect_package(make_zip(os.path.join(self.tmp, "n.jsr"), files)).ok)


if __name__ == "__main__":
    unittest.main()
