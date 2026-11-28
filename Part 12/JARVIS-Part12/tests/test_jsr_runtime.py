import json
import os
import shutil
import stat
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from helpers import EXAMPLES, FIXTURES, TmpCase, make_pkg, manifest

from jarvis_jsr import spec
from jarvis_jsr.builder import generate_keypair, key_fingerprint
from jarvis_jsr.declarative import HttpExecutor, parse_tool, parse_tools
from jarvis_jsr.host import Backends, EventBus, ExtensionContext
from jarvis_jsr.launcher import Launcher, extract_launch_target
from jarvis_jsr.legacy import migrate_directory, plugin_to_package_dir
from jarvis_jsr.permissions import PermissionDenied, review
from jarvis_jsr.runtime_js import JsRuntime, RuntimeCrashed, isolation_report, netns_available, node_info, sandbox_command
from jarvis_jsr.runtime_ui import UiServer
from jarvis_jsr.store import InstallError, Store, HASHES_FILE

ALL = {"js-sandbox", "html-ui", "workflow", "declarative-http", "resource"}
HAVE_NODE = node_info()["available"]


def perm(pid, reason="needed for the test"):
    return {"id": pid, "reason": reason}


class StoreCase(TmpCase):
    def setUp(self):
        super().setUp()
        self.store = Store(os.path.join(self.tmp, "ext"), platform="linux", available_runtimes=ALL)

    def pkg(self, name="a.jsr", version="1.0.0", ext_id="com.test.sample", perms=(), files=None, **over):
        m = manifest(id=ext_id, version=version, permissions=list(perms), **over)
        return make_pkg(self.tmp, name, m, files)


class InstallerTests(StoreCase):
    def test_install_registers_extension_with_only_granted_permissions(self):
        p = self.pkg(perms=[perm("notification.send"), perm("memory.write")], files={"data/a.txt": "hi"})
        rec = self.store.install(p, grant=["notification.send"])
        self.assertEqual(rec["granted"], ["notification.send"])
        self.assertTrue(rec["enabled"])
        self.assertEqual(self.store.get("com.test.sample")["version"], "1.0.0")
        self.assertEqual((self.store.ext_dir("com.test.sample") / "data" / "a.txt").read_text(), "hi")

    def test_cannot_grant_unrequested_permission(self):
        with self.assertRaises(InstallError):
            self.store.install(self.pkg(perms=[perm("ui.show")]), grant=["network.http"])
        self.assertIsNone(self.store.get("com.test.sample"))

    @unittest.skipIf(os.name == "nt", "posix modes")
    def test_installed_files_are_never_executable(self):
        self.store.install(self.pkg(files={"scripts/run.py": "print(1)", "data/a.txt": "x"}))
        for f in self.store.ext_dir("com.test.sample").rglob("*"):
            if f.is_file():
                self.assertEqual(f.stat().st_mode & 0o111, 0, f.name)

    def test_invalid_package_is_refused_with_reasons(self):
        bad = os.path.join(self.tmp, "bad.jsr")
        Path(bad).write_bytes(b"not a zip")
        with self.assertRaises(InstallError) as cm:
            self.store.install(bad)
        self.assertIn("not valid", str(cm.exception))
        self.assertEqual(self.store.list(), [])

    def test_update_then_rollback(self):
        self.store.install(self.pkg("v1.jsr", "1.0.0", files={"data/v.txt": "one"}))
        self.store.install(self.pkg("v2.jsr", "1.1.0", files={"data/v.txt": "two"}))
        self.assertEqual(self.store.get("com.test.sample")["version"], "1.1.0")
        self.assertEqual(self.store.get("com.test.sample")["previousVersion"], "1.0.0")
        self.store.rollback("com.test.sample")
        rec = self.store.get("com.test.sample")
        self.assertEqual(rec["version"], "1.0.0")
        self.assertEqual((self.store.ext_dir("com.test.sample") / "data" / "v.txt").read_text(), "one")
        with self.assertRaises(InstallError):
            self.store.rollback("com.test.sample")

    def test_update_keeps_granted_permissions_that_are_still_requested_and_drops_removed_ones(self):
        self.store.install(self.pkg("v1.jsr", "1.0.0", perms=[perm("ui.show"), perm("voice.speak")]), grant=["ui.show", "voice.speak"])
        self.store.install(self.pkg("v2.jsr", "1.1.0", perms=[perm("ui.show")]))
        self.assertEqual(self.store.get("com.test.sample")["granted"], ["ui.show"])

    def test_downgrade_and_same_version_refused_unless_allowed(self):
        self.store.install(self.pkg("v2.jsr", "2.0.0"))
        with self.assertRaises(InstallError):
            self.store.install(self.pkg("v1.jsr", "1.0.0"))
        with self.assertRaises(InstallError):
            self.store.install(self.pkg("v2b.jsr", "2.0.0"))
        self.store.install(self.pkg("v1.jsr", "1.0.0"), allow_downgrade=True)
        self.assertEqual(self.store.get("com.test.sample")["version"], "1.0.0")

    def test_failing_install_hook_rolls_everything_back(self):
        def boom(ext_dir, man, hook):
            raise RuntimeError("hook exploded")
        store = Store(os.path.join(self.tmp, "ext2"), platform="linux", available_runtimes=ALL, hook_runner=boom)
        m = manifest(entry={"runtime": "js-sandbox", "file": "main.js"}, hooks={"onInstall": "setup"})
        p = make_pkg(self.tmp, "h.jsr", m, {"main.js": "module.exports={setup(){}}"})
        with self.assertRaises(InstallError) as cm:
            store.install(p)
        self.assertIn("rolled back", str(cm.exception))
        self.assertEqual(store.list(), [])
        self.assertEqual(list((store.root / "extensions").iterdir()), [])
        self.assertEqual(list((store.root / "packages").iterdir()), [])
        self.assertEqual(list((store.root / ".staging").iterdir()), [])

    def test_interrupted_extraction_leaves_no_trace_and_keeps_old_version(self):
        self.store.install(self.pkg("v1.jsr", "1.0.0"))
        original = self.store._extract
        self.store._extract = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
        with self.assertRaises(InstallError):
            self.store.install(self.pkg("v2.jsr", "1.1.0"))
        self.store._extract = original
        self.assertEqual(self.store.get("com.test.sample")["version"], "1.0.0")
        self.assertEqual(list((self.store.root / ".staging").iterdir()), [])
        self.assertEqual([p.name for p in (self.store.root / "extensions" / "com.test.sample").iterdir()], ["1.0.0"])

    def test_compatibility_checks(self):
        with self.assertRaises(InstallError) as cm:
            self.store.install(self.pkg(minJarvisVersion="99.0.0"))
        self.assertIn("99.0.0", str(cm.exception))
        with self.assertRaises(InstallError):
            self.store.install(self.pkg(platforms=["windows"]))
        with self.assertRaises(InstallError):
            Store(os.path.join(self.tmp, "e3"), platform="linux", available_runtimes={"resource"}).install(
                make_pkg(self.tmp, "js.jsr", manifest(entry={"runtime": "html-ui", "file": "i.html"}), {"i.html": "<html></html>"}))

    def test_dependencies_enforced_both_ways(self):
        dep = self.pkg("dep.jsr", ext_id="com.test.lib", version="1.2.0")
        user = self.pkg("user.jsr", ext_id="com.test.app", dependencies=[{"id": "com.test.lib", "version": ">=1.0.0"}])
        with self.assertRaises(InstallError) as cm:
            self.store.install(user)
        self.assertIn("missing dependency", str(cm.exception))
        self.store.install(dep)
        self.store.install(user)
        with self.assertRaises(InstallError) as cm:
            self.store.uninstall("com.test.lib")
        self.assertIn("required by", str(cm.exception))
        self.store.uninstall("com.test.app")
        self.store.uninstall("com.test.lib")

    def test_uninstall_removes_files_data_and_package(self):
        self.store.install(self.pkg())
        self.store.data_dir("com.test.sample").joinpath("x.json").write_text("{}")
        self.store.uninstall("com.test.sample")
        self.assertIsNone(self.store.get("com.test.sample"))
        self.assertFalse((self.store.root / "extensions" / "com.test.sample").exists())
        self.assertFalse((self.store.root / "data" / "com.test.sample").exists())
        self.assertEqual(list((self.store.root / "packages").iterdir()), [])

    def test_export_roundtrip_is_installable(self):
        self.store.install(self.pkg(files={"data/a.txt": "payload"}))
        out = self.store.export("com.test.sample", os.path.join(self.tmp, "export.jsr"))
        other = Store(os.path.join(self.tmp, "other"), platform="linux", available_runtimes=ALL)
        other.install(out)
        self.assertEqual((other.ext_dir("com.test.sample") / "data" / "a.txt").read_text(), "payload")

    def test_verify_detects_modification_deletion_and_extra_files(self):
        self.store.install(self.pkg(files={"data/a.txt": "orig"}))
        d = self.store.ext_dir("com.test.sample")
        self.assertEqual(self.store.verify("com.test.sample"), [])
        (d / "data" / "a.txt").write_text("evil")
        (d / "dropper.txt").write_text("x")
        problems = " ".join(self.store.verify("com.test.sample"))
        self.assertIn("modified: data/a.txt", problems)
        self.assertIn("unexpected file: dropper.txt", problems)
        (d / "data" / "a.txt").unlink()
        self.assertIn("missing: data/a.txt", " ".join(self.store.verify("com.test.sample")))

    def test_enable_disable_grant_revoke_search_and_logs(self):
        self.store.install(self.pkg(perms=[perm("ui.show")], name="x"), grant=[])
        self.store.grant("com.test.sample", "ui.show")
        self.assertEqual(self.store.granted("com.test.sample"), ["ui.show"])
        self.store.revoke("com.test.sample", "ui.show")
        self.assertEqual(self.store.granted("com.test.sample"), [])
        with self.assertRaises(InstallError):
            self.store.grant("com.test.sample", "network.http")
        self.store.set_enabled("com.test.sample", False)
        self.assertFalse(self.store.get("com.test.sample")["enabled"])
        self.assertEqual([r["id"] for r in self.store.search("sample")], ["com.test.sample"])
        self.assertEqual(self.store.search("nothing-matches"), [])
        self.assertTrue(any("disabled" in l for l in self.store.read_log("com.test.sample")))

    def test_trust_states(self):
        priv, pub = generate_keypair()
        m = manifest(permissions=[])
        signed = make_pkg(self.tmp, "s.jsr", m, private_key_b64=priv)
        self.assertEqual(self.store.plan(signed).trust, "untrusted-signer")
        self.store.trust_signer(key_fingerprint(pub))
        self.assertEqual(self.store.plan(signed).trust, "trusted-signer")
        self.store.untrust_signer(key_fingerprint(pub))
        self.assertEqual(self.store.plan(signed).trust, "untrusted-signer")
        unsigned = make_pkg(self.tmp, "u.jsr", manifest(id="com.test.other"))
        plan = self.store.plan(unsigned)
        self.assertEqual(plan.trust, "unsigned")
        self.assertTrue(any("Unsigned" in w for w in plan.warnings))

    def test_permission_review_lists_risk_and_reason_high_risk_first(self):
        m = manifest(permissions=[perm("ui.show", "shows its window"), perm("network.http", "talks to the service")], network={"hosts": ["api.example.com"]})
        r = review(m)
        self.assertEqual([x["id"] for x in r], ["network.http", "ui.show"])
        self.assertEqual(r[0]["risk"], "high")
        self.assertEqual(r[0]["hosts"], "api.example.com")
        self.assertEqual(r[1]["reason"], "shows its window")

    def test_corrupt_registry_is_preserved_and_does_not_crash(self):
        self.store.install(self.pkg())
        (self.store.root / "registry.json").write_text("{broken")
        self.assertEqual(self.store.list(), [])
        self.assertTrue((self.store.root / "registry.corrupt").exists())


class HostApiTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.notes, self.spoken = [], []
        self.b = Backends(notify=self.notes.append, speak=lambda t, o: self.spoken.append(t), ask_ai=lambda p, o, e: "answer:" + p)

    def ctx(self, ext_id="com.test.sample", perms=(), grant=None, **over):
        self.store.install(self.pkg(ext_id=ext_id, perms=[perm(p) for p in perms], name=ext_id + ".jsr", **over),
                           grant=perms if grant is None else grant)
        return ExtensionContext(self.store, ext_id, self.b)

    def test_ungranted_permission_is_denied_and_logged(self):
        c = self.ctx(perms=["notification.send"], grant=[])
        r = c.dispatch("notification.send", {"title": "x"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "permission_denied")
        self.assertEqual(self.notes, [])
        self.assertTrue(any("denied" in l for l in self.store.read_log("com.test.sample")))

    def test_revocation_takes_effect_immediately(self):
        c = self.ctx(perms=["notification.send"])
        self.assertTrue(c.dispatch("notification.send", {"title": "hi"})["ok"])
        self.store.revoke("com.test.sample", "notification.send")
        self.assertFalse(c.dispatch("notification.send", {"title": "hi"})["ok"])
        self.assertEqual(len(self.notes), 1)

    def test_disabled_extension_cannot_call_anything(self):
        c = self.ctx(perms=["notification.send"])
        self.store.set_enabled("com.test.sample", False)
        self.assertFalse(c.dispatch("storage.get", {"key": "a"})["ok"])

    def test_unavailable_backend_is_reported_not_faked(self):
        self.b.ask_ai = None
        c = self.ctx(perms=["ai.ask"])
        r = c.dispatch("ai.ask", {"prompt": "hi"})
        self.assertEqual(r["error"]["code"], "capability_unavailable")

    def test_ai_notify_speak_device_work_when_granted(self):
        c = self.ctx(perms=["ai.ask", "notification.send", "voice.speak", "device.info"])
        self.assertEqual(c.dispatch("ai.ask", {"prompt": "hi"})["value"], "answer:hi")
        self.assertTrue(c.dispatch("notification.send", {"title": "T", "body": "B"})["ok"])
        self.assertEqual(self.notes[0]["source"], "ext:com.test.sample")
        self.assertTrue(c.dispatch("voice.speak", {"text": "hello"})["ok"])
        self.assertEqual(self.spoken, ["hello"])
        info = c.dispatch("device.getInfo", {})["value"]
        self.assertIn("os", info)
        self.assertNotIn("hostname", info)
        self.assertFalse(c.dispatch("ai.ask", {"prompt": "  "})["ok"])
        self.assertFalse(c.dispatch("no.such.method", {})["ok"])

    def test_memory_is_private_per_extension_and_validated(self):
        a = self.ctx("com.test.a", ["memory.read", "memory.write"])
        b = self.ctx("com.test.b", ["memory.read", "memory.write"])
        self.assertTrue(a.dispatch("memory.write", {"key": "secret", "value": "A-data"})["ok"])
        self.assertIsNone(b.dispatch("memory.read", {"key": "secret"})["value"])
        self.assertEqual(a.dispatch("memory.read", {"key": "secret"})["value"], "A-data")
        for bad in ["../x", "a/b", "", "x" * 65, "a b"]:
            self.assertFalse(a.dispatch("memory.write", {"key": bad, "value": 1})["ok"], bad)
        self.assertFalse(a.dispatch("memory.write", {"key": "big", "value": "x" * 70000})["ok"])

    def test_user_scope_memory_needs_separate_high_risk_permission(self):
        found = []
        self.b.user_memory_search = lambda q, n: found.append(q) or ["m1"]
        c = self.ctx(perms=["memory.read"])
        self.assertFalse(c.dispatch("memory.read", {"key": "likes", "options": {"scope": "user"}})["ok"])
        self.assertEqual(found, [])
        c2 = self.ctx("com.test.b", ["memory.user.read"])
        self.assertEqual(c2.dispatch("memory.read", {"key": "likes", "options": {"scope": "user"}})["value"], ["m1"])

    def test_storage_total_size_limited(self):
        c = self.ctx()
        results = [c.dispatch("storage.set", {"key": "k%d" % i, "value": "x" * 60000})["ok"] for i in range(25)]
        self.assertIn(False, results)

    def test_event_names_are_namespaced(self):
        c = self.ctx(perms=["events.subscribe"])
        self.assertFalse(c.dispatch("events.on", {"name": "anything"})["ok"])
        self.assertTrue(c.dispatch("events.on", {"name": "jarvis.battery"})["ok"])
        self.assertFalse(c.dispatch("events.emit", {"name": "ext.com.other.x", "payload": 1})["ok"])
        got = []
        c.bus.attach("com.test.sample", lambda n, p: got.append((n, p)))
        c.bus.subscribe("com.test.sample", "ext.com.test.sample.ping")
        self.assertEqual(c.dispatch("events.emit", {"name": "ext.com.test.sample.ping", "payload": {"a": 1}})["value"], 1)
        self.assertEqual(got, [("ext.com.test.sample.ping", {"a": 1})])

    def test_files_only_readable_after_user_selection(self):
        f = Path(self.tmp, "picked.txt")
        f.write_text("user chose this")
        other = Path(self.tmp, "other.txt")
        other.write_text("not chosen")
        self.b.select_files = lambda opts: [str(f), "/nonexistent/file"]
        c = self.ctx(perms=["files.select"])
        picked = c.dispatch("files.select", {})["value"]
        self.assertEqual([p["name"] for p in picked], ["picked.txt"])
        self.assertEqual(c.dispatch("files.read", {"handle": picked[0]["handle"]})["value"]["text"], "user chose this")
        self.assertFalse(c.dispatch("files.read", {"handle": str(other)})["ok"])
        self.assertFalse(c.dispatch("files.read", {"handle": "h-guess"})["ok"])

    def fetch_ctx(self, hosts, responses, confirm=None):
        calls = []

        def transport(method, url, headers, body, ip, timeout):
            calls.append((method, url, ip))
            return responses(url, method)
        self.b.transport = transport
        self.b.resolver = lambda host, port: ["93.184.216.34"] if "internal" not in host else ["10.0.0.5"]
        self.b.confirm = confirm
        m = {"network": {"hosts": hosts}}
        self.store.install(self.pkg(perms=[perm("network.http", "talks to the API")], network={"hosts": hosts}), grant=["network.http"])
        return ExtensionContext(self.store, "com.test.sample", self.b), calls

    def test_network_fetch_enforces_declared_hosts_https_and_ssrf_rules(self):
        c, calls = self.fetch_ctx(["api.example.com", "internal.example.com"], lambda u, m: (200, {}, b"hello"))
        self.assertEqual(c.dispatch("network.fetch", {"url": "https://api.example.com/x"})["value"]["data"], "hello")
        for url in ["https://evil.example.net/x", "http://api.example.com/x", "https://10.0.0.5/x", "https://internal.example.com/x",
                    "ftp://api.example.com/x", "https://api.example.com@evil.net/x"]:
            r = c.dispatch("network.fetch", {"url": url})
            self.assertFalse(r["ok"], url)
        self.assertEqual(len(calls), 1)

    def test_redirect_to_private_or_undeclared_host_is_blocked(self):
        def resp(url, m):
            return (302, {"location": "https://internal.example.com/admin"}, b"") if "api.example.com" in url else (200, {}, b"secret")
        c, calls = self.fetch_ctx(["api.example.com", "internal.example.com"], resp)
        r = c.dispatch("network.fetch", {"url": "https://api.example.com/redir"})
        self.assertFalse(r["ok"])
        self.assertEqual([x[1] for x in calls], ["https://api.example.com/redir"])

    def test_post_requires_user_confirmation(self):
        asked = []
        c, calls = self.fetch_ctx(["api.example.com"], lambda u, m: (200, {}, b"ok"), confirm=lambda t, d, risky: asked.append(d) or False)
        r = c.dispatch("network.fetch", {"url": "https://api.example.com/x", "options": {"method": "POST", "body": "{}"}})
        self.assertFalse(r["ok"])
        self.assertEqual(calls, [])
        self.assertEqual(len(asked), 1)
        self.b.confirm = lambda *a: True
        self.assertTrue(c.dispatch("network.fetch", {"url": "https://api.example.com/x", "options": {"method": "POST"}})["ok"])


@unittest.skipUnless(HAVE_NODE, "Node.js 20+ not installed")
class JsSandboxTests(StoreCase):
    SRC = r"""
const probe = (f) => { try { return String(f()); } catch (e) { return 'BLOCKED:' + e.name; } };
module.exports = {
  ping: async () => 'pong',
  esc_this: async () => probe(() => typeof this.constructor.constructor('return process')()),
  esc_fn: async () => probe(() => typeof (function(){}).constructor('return process')()),
  esc_async: async () => probe(() => typeof Object.getPrototypeOf(async function(){}).constructor('return process')()),
  esc_promise: async () => probe(() => typeof Promise.resolve().constructor.constructor('return process')()),
  esc_error: async () => probe(() => { try { null.x } catch (e) { return typeof e.constructor.constructor('return process')(); } }),
  eval_str: async () => probe(() => eval('1+1')),
  globals: async () => [typeof process, typeof require, typeof fetch, typeof __hostCall, typeof Buffer, typeof WebAssembly].join(','),
  spin: () => { while (true) {} },
  mem: async () => { const a = []; for (;;) a.push(new Array(1e6).fill(1)); },
  throws: async () => { throw new Error('boom'); },
  forever: () => new Promise(() => {}),
  echo: async (a) => a,
  mem_roundtrip: async () => { await jarvis.memory.write('k', {a: 1}); return await jarvis.memory.read('k'); },
  ask: async (a) => { try { return await jarvis.ai.ask(a.q); } catch (e) { return 'DENIED:' + e.code; } },
  net: async () => { try { await jarvis.network.fetch('https://example.com'); return 'RAN'; } catch (e) { return 'DENIED:' + e.code; } },
  on_event: async () => { await jarvis.events.on('jarvis.tick'); return true; },
  timer: () => new Promise(r => setTimeout(() => r('fired'), 30))
};
"""

    def start(self, perms=(), grant=None, backends=None, **kw):
        m = manifest(entry={"runtime": "js-sandbox", "file": "main.js"}, permissions=[perm(p) for p in perms],
                     tools=[{"name": "echo", "description": "echo back"}])
        self.store.install(make_pkg(self.tmp, "js.jsr", m, {"main.js": self.SRC}), grant=perms if grant is None else grant)
        ctx = ExtensionContext(self.store, "com.test.sample", backends or Backends())
        rt = JsRuntime(self.store.ext_dir("com.test.sample"), self.store.manifest("com.test.sample"), ctx, **kw)
        self.addCleanup(rt.stop)
        return rt

    def test_basic_invoke_args_timers_and_errors(self):
        rt = self.start()
        self.assertEqual(rt.invoke("ping"), "pong")
        self.assertEqual(rt.invoke("echo", {"a": [1, 2, {"b": "c"}]}), {"a": [1, 2, {"b": "c"}]})
        self.assertEqual(rt.invoke("timer"), "fired")
        with self.assertRaises(RuntimeError) as cm:
            rt.invoke("throws")
        self.assertIn("boom", str(cm.exception))
        with self.assertRaises(RuntimeError):
            rt.invoke("does_not_exist")
        self.assertIn("ping", rt.exports)

    def test_every_escape_attempt_is_blocked(self):
        rt = self.start()
        for fn in ("esc_this", "esc_fn", "esc_async", "esc_promise", "esc_error", "eval_str"):
            self.assertTrue(rt.invoke(fn).startswith("BLOCKED:"), "%s -> %s" % (fn, rt.invoke(fn)))
        g = rt.invoke("globals").split(",")
        self.assertEqual(g[:4], ["undefined"] * 4, "process/require/fetch/__hostCall must not exist: %s" % g)
        self.assertEqual(g[4], "undefined", "Buffer must not exist")

    def test_permissions_enforced_through_the_bridge(self):
        asked = []
        b = Backends(ask_ai=lambda p, o, e: asked.append(p) or "A:" + p)
        rt = self.start(perms=["memory.read", "memory.write"], backends=b)
        self.assertEqual(rt.invoke("mem_roundtrip"), {"a": 1})
        self.assertEqual(rt.invoke("ask", {"q": "hi"}), "DENIED:permission_denied")
        self.assertEqual(rt.invoke("net"), "DENIED:permission_denied")
        self.assertEqual(asked, [])
        self.store.grant("com.test.sample", "memory.read")        # revoke/grant are live
        self.store.revoke("com.test.sample", "memory.write")
        with self.assertRaises(RuntimeError):
            rt.invoke("mem_roundtrip")

    def test_granted_ai_call_works(self):
        b = Backends(ask_ai=lambda p, o, e: "A:" + p)
        rt = self.start(perms=["ai.ask"], backends=b)
        self.assertEqual(rt.invoke("ask", {"q": "hi"}), "A:hi")

    def test_runaway_synchronous_code_is_interrupted_and_process_survives(self):
        rt = self.start(sync_timeout_ms=800)
        t = time.time()
        with self.assertRaises(RuntimeError) as cm:
            rt.invoke("spin")
        self.assertLess(time.time() - t, 4)
        self.assertIn("timed out", str(cm.exception))
        self.assertEqual(rt.invoke("ping"), "pong")

    def test_hung_promise_times_out_and_stops_the_process(self):
        rt = self.start(call_timeout=1.0)
        with self.assertRaises(TimeoutError):
            rt.invoke("forever")
        self.assertFalse(rt.alive)

    def test_memory_bomb_crashes_only_the_extension_process(self):
        rt = self.start(heap_mb=32)
        with self.assertRaises(RuntimeCrashed):
            rt.invoke("mem")
        time.sleep(0.5)
        self.assertFalse(rt.alive)
        with self.assertRaises(RuntimeCrashed):
            rt.invoke("ping")
        self.assertTrue(any("exited" in l for l in self.store.read_log("com.test.sample")))

    def test_event_delivery(self):
        rt = self.start(perms=["events.subscribe"])
        self.assertTrue(rt.invoke("on_event"))
        self.assertEqual(rt.ctx.bus.emit("jarvis.tick", {"n": 1}), 1)

    def test_broken_entry_script_fails_to_start_cleanly(self):
        m = manifest(id="com.test.broken", entry={"runtime": "js-sandbox", "file": "main.js"})
        self.store.install(make_pkg(self.tmp, "b.jsr", m, {"main.js": "this is not javascript {{{"}))
        ctx = ExtensionContext(self.store, "com.test.broken", Backends())
        with self.assertRaises(RuntimeCrashed):
            JsRuntime(self.store.ext_dir("com.test.broken"), self.store.manifest("com.test.broken"), ctx)

    @unittest.skipUnless(netns_available(), "needs Linux user+network namespaces")
    def test_os_level_layers_block_fs_exec_and_network(self):
        probe = Path(self.tmp, "probe_dir")
        probe.mkdir()
        (probe / "probe.js").write_text(r"""
const out = {};
const t = (k, f) => { try { f(); out[k] = 'ALLOWED'; } catch (e) { out[k] = 'BLOCKED:' + (e.code || e.name); } };
t('read_etc_passwd', () => require('fs').readFileSync('/etc/passwd'));
t('write_file', () => require('fs').writeFileSync('/tmp/jsr-probe-should-not-exist', 'x'));
t('child_process', () => require('child_process').execSync('id'));
t('worker', () => new (require('worker_threads').Worker)('1', {eval: true}));
require('net').connect(80, '1.1.1.1').on('error', e => { out.network = 'BLOCKED:' + e.code; console.log(JSON.stringify(out)); }).on('connect', () => { out.network = 'ALLOWED'; console.log(JSON.stringify(out)); process.exit(0); });
setTimeout(() => { console.log(JSON.stringify(out)); process.exit(0); }, 3000);
""")
        cmd = sandbox_command(str(probe), "probe.js", use_netns=True, script=probe / "probe.js")
        cmd = cmd[: cmd.index(str(probe / "probe.js"))] + [str(probe / "probe.js")]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[-1]
        result = json.loads(out)
        self.assertEqual(result["read_etc_passwd"], "BLOCKED:ERR_ACCESS_DENIED", result)
        self.assertEqual(result["write_file"], "BLOCKED:ERR_ACCESS_DENIED", result)
        self.assertEqual(result["child_process"], "BLOCKED:ERR_ACCESS_DENIED", result)
        self.assertTrue(result["worker"].startswith("BLOCKED"), result)
        self.assertTrue(result["network"].startswith("BLOCKED"), result)
        self.assertFalse(os.path.exists("/tmp/jsr-probe-should-not-exist"))

    def test_isolation_report_is_honest_about_network(self):
        rep = isolation_report()
        self.assertIn("operating system" if netns_available() else "best effort", rep["network"])


class UiServerTests(StoreCase):
    def setUp(self):
        super().setUp()
        m = manifest(entry={"runtime": "html-ui", "file": "ui/index.html"}, permissions=[perm("memory.write")])
        self.store.install(make_pkg(self.tmp, "ui.jsr", m, {"ui/index.html": "<html><head></head><body>hi</body></html>", "ui/app.js": "1", "data/private.txt": "p"}),
                           grant=["memory.write"])
        ctx = ExtensionContext(self.store, "com.test.sample", Backends())
        self.ui = UiServer(str(self.store.ext_dir("com.test.sample")), ctx, "ui/index.html")
        self.url = self.ui.start()
        self.addCleanup(self.ui.stop)
        self.base = "http://127.0.0.1:%d" % self.ui.port

    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def post(self, body, headers):
        req = urllib.request.Request(self.base + "/__jarvis/call", data=json.dumps(body).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def authed(self):
        status, body, hdr = self.get("/ui/index.html?t=" + self.ui.token)
        cookie = hdr["Set-Cookie"].split(";")[0]
        return status, body, hdr, {"Cookie": cookie, "X-JSR": "1", "Content-Type": "application/json"}

    def test_requires_token_and_serves_with_strict_csp(self):
        self.assertEqual(self.get("/ui/index.html")[0], 403)
        self.assertEqual(self.get("/ui/index.html?t=wrong")[0], 403)
        status, body, hdr, _ = self.authed()
        self.assertEqual(status, 200)
        self.assertIn("/__jarvis/sdk.js", body.decode())             # SDK auto-injected
        csp = hdr["Content-Security-Policy"]
        for needle in ("default-src 'self'", "script-src 'self'", "connect-src 'self'", "object-src 'none'", "frame-ancestors 'none'"):
            self.assertIn(needle, csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertEqual(hdr["X-Content-Type-Options"], "nosniff")
        self.assertIn("HttpOnly", hdr["Set-Cookie"])
        self.assertIn("SameSite=Strict", hdr["Set-Cookie"])

    def test_path_traversal_and_hidden_files_blocked(self):
        t = "?t=" + self.ui.token
        for p in ["/../../etc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "/manifest.json", "/integrity.json", "/.jsr-hashes.json", "/ui/../manifest.json", "/%00"]:
            self.assertIn(self.get(p + t)[0], (403, 404), p)
        self.assertEqual(self.get("/data/private.txt" + t)[0], 200)      # the extension's own files stay reachable

    def test_dns_rebinding_host_header_rejected(self):
        self.assertEqual(self.get("/ui/index.html?t=" + self.ui.token, {"Host": "evil.example.com"})[0], 403)

    def test_api_requires_cookie_header_origin_and_checks_permissions(self):
        _, _, _, h = self.authed()
        self.assertEqual(self.post({"method": "storage.set", "params": {"key": "a", "value": 1}}, {"Content-Type": "application/json"})[0], 403)
        no_xjsr = {k: v for k, v in h.items() if k != "X-JSR"}
        self.assertEqual(self.post({"method": "storage.set", "params": {}}, no_xjsr)[0], 403)
        self.assertEqual(self.post({"method": "storage.set", "params": {}}, dict(h, Origin="http://evil.example.com"))[0], 403)
        status, res = self.post({"method": "memory.write", "params": {"key": "n", "value": "hello"}}, h)
        self.assertEqual((status, res["ok"]), (200, True))
        status, res = self.post({"method": "memory.read", "params": {"key": "n"}}, h)         # memory.read was NOT granted
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "permission_denied")
        self.assertEqual(self.get("/__jarvis/sdk.js?t=" + self.ui.token)[0], 200)


class DeclarativeTests(unittest.TestCase):
    def test_part11_validation_rules_are_preserved(self):
        good = {"name": "weather_city", "description": "d", "url": "https://wttr.in/{{city}}?format=3", "params": {"city": {"type": "string"}}, "required": ["city"]}
        self.assertEqual(parse_tool(good).host, "wttr.in")
        for bad in [dict(good, name="Bad Name"), dict(good, name="x"), dict(good, description=""), dict(good, method="DELETE"),
                    dict(good, url="http://wttr.in/x"), dict(good, url="https://{{h}}/x"), dict(good, params={"a b": {}}),
                    dict(good, params={"a": {"type": "object"}}), []]:
            with self.assertRaises(ValueError):
                parse_tool(bad)
        self.assertEqual(parse_tool(dict(good, required=["city", "ghost"])).required, ["city"])

    def run_tool(self, tool, args, response=(200, {}, b"ok"), confirm=None, secrets=None):
        calls = []
        ex = HttpExecutor(["wttr.in", "api.example.com"], resolver=lambda h, p: ["93.184.216.34"],
                          transport=lambda *a: calls.append(a) or response, confirm=confirm, secrets=secrets)
        return ex.execute(parse_tool(tool), args), calls

    def test_placeholders_are_url_encoded_so_injection_cannot_change_the_path(self):
        tool = {"name": "wx", "description": "d", "url": "https://wttr.in/{{city}}?format=3", "params": {"city": {}}}
        _, calls = self.run_tool(tool, {"city": "../admin?x=1&y=2#frag São Paulo"})
        self.assertEqual(calls[0][1], "https://wttr.in/..%2Fadmin%3Fx%3D1%26y%3D2%23frag%20S%C3%A3o%20Paulo?format=3")

    def test_body_values_are_json_escaped(self):
        tool = {"name": "hk", "description": "d", "method": "POST", "url": "https://api.example.com/hook", "body": "{\"text\":\"{{m}}\"}", "params": {"m": {}}}
        _, calls = self.run_tool(tool, {"m": 'he said "hi"\nnew line'}, confirm=lambda *a: True)
        self.assertEqual(json.loads(calls[0][3]), {"text": 'he said "hi"\nnew line'})

    def test_response_path_untrusted_flag_and_truncation(self):
        tool = {"name": "wiki", "description": "d", "url": "https://api.example.com/{{t}}", "params": {"t": {}}, "response_path": "a.b.1"}
        r, _ = self.run_tool(tool, {"t": "x"}, (200, {}, json.dumps({"a": {"b": ["no", "yes"]}}).encode()))
        self.assertEqual((r["success"], r["data"], r["untrusted_content"]), (True, "yes", True))
        r, _ = self.run_tool(dict(tool, response_path=""), {"t": "x"}, (200, {}, b"z" * 10000))
        self.assertEqual(len(r["data"]), 3000)
        r, _ = self.run_tool(tool, {"t": "x"}, (500, {}, b""))
        self.assertFalse(r["success"])

    def test_missing_required_value_and_non_get_confirmation(self):
        tool = {"name": "wx", "description": "d", "url": "https://wttr.in/{{city}}", "params": {"city": {}}, "required": ["city"]}
        self.assertIn("Missing", self.run_tool(tool, {})[0]["error"])
        post = {"name": "pp", "description": "d", "method": "POST", "url": "https://api.example.com/x"}
        r, calls = self.run_tool(post, {})
        self.assertFalse(r["success"])
        self.assertEqual(calls, [])

    def test_secret_references_resolved_from_secret_store_not_stored_in_package(self):
        tool = {"name": "ss", "description": "d", "url": "https://api.example.com/x", "headers": {"Authorization": "Bearer {{secret:API_TOKEN}}"}}
        r, calls = self.run_tool(tool, {}, secrets=lambda n: {"API_TOKEN": "tok123"}.get(n))
        self.assertEqual(calls[0][2]["Authorization"], "Bearer tok123")
        r, _ = self.run_tool(tool, {}, secrets=lambda n: None)
        self.assertFalse(r["success"])


class LegacyMigrationTests(StoreCase):
    def test_every_real_part11_example_plugin_migrates_validates_and_installs(self):
        out = os.path.join(self.tmp, "migrated")
        report = migrate_directory(str(FIXTURES / "part11_plugins"), out)
        self.assertEqual(sorted(report), ["random_joke.json", "weather_city.json", "webhook_notify.json", "wikipedia_summary.json"])
        for fn, r in report.items():
            self.assertEqual(r["status"], "migrated", (fn, r))
            rec = self.store.install(r["package"], grant=["network.http"])
            self.assertTrue(rec["legacy"])
        self.assertEqual(len(self.store.list()), 4)
        self.assertTrue(any("plain text" in w for w in report["webhook_notify.json"]["warnings"]))
        self.assertEqual(report["weather_city.json"]["warnings"], [])

    def test_migrated_plugin_behaves_like_the_original_and_is_confined_to_its_host(self):
        report = migrate_directory(str(FIXTURES / "part11_plugins"), os.path.join(self.tmp, "m"))
        self.store.install(report["wikipedia_summary.json"]["package"], grant=["network.http"])
        self.store.install(report["webhook_notify.json"]["package"], grant=["network.http"])
        seen = []
        b = Backends(resolver=lambda h, p: ["93.184.216.34"], transport=lambda m, u, h, body, ip, t: seen.append((m, u)) or (200, {}, json.dumps({"extract": "Einstein was a physicist"}).encode()),
                     confirm=lambda *a: False)
        L = Launcher(self.store, b)
        r = L.call_tool("legacy.wikipedia-summary", "wikipedia_summary", {"title": "Albert_Einstein"})
        self.assertEqual((r["success"], r["data"]), (True, "Einstein was a physicist"))
        self.assertEqual(seen[0], ("GET", "https://en.wikipedia.org/api/rest_v1/page/summary/Albert_Einstein"))
        r = L.call_tool("legacy.webhook-notify", "webhook_notify", {"message": "hi"})     # confirm=True in the plugin, user says no
        self.assertFalse(r["success"])
        self.assertEqual(len(seen), 1)
        self.store.revoke("legacy.wikipedia-summary", "network.http")
        self.assertFalse(L.call_tool("legacy.wikipedia-summary", "wikipedia_summary", {"title": "x"})["success"])

    def test_unmigratable_plugins_are_reported_not_silently_changed(self):
        d = Path(self.tmp, "bad_plugins")
        d.mkdir()
        (d / "ip.json").write_text(json.dumps({"name": "lan_thing", "description": "d", "url": "https://192.168.1.5/api"}))
        (d / "http.json").write_text(json.dumps({"name": "plain", "description": "d", "url": "http://example.com"}))
        (d / "broken.json").write_text("{nope")
        (d / "notes.txt").write_text("ignored")
        rep = migrate_directory(str(d), os.path.join(self.tmp, "o"))
        self.assertEqual({k: v["status"] for k, v in rep.items()}, {"ip.json": "failed", "http.json": "failed", "broken.json": "failed"})
        self.assertIn("IP addresses", rep["ip.json"]["error"])

    def test_original_plugin_files_are_untouched(self):
        before = {p.name: p.read_bytes() for p in (FIXTURES / "part11_plugins").glob("*.json")}
        migrate_directory(str(FIXTURES / "part11_plugins"), os.path.join(self.tmp, "o2"))
        after = {p.name: p.read_bytes() for p in (FIXTURES / "part11_plugins").glob("*.json")}
        self.assertEqual(before, after)


class LauncherTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.opened, self.notes = [], []
        self.b = Backends(notify=self.notes.append, ask_ai=lambda p, o, e: "BRIEF:" + p[:20])
        self.L = Launcher(self.store, self.b, open_url=self.opened.append)

    def install_example(self, name, grant=None):
        pkg = str(EXAMPLES / (name + ".jsr"))
        perms = [p["id"] for p in self.store.plan(pkg).manifest.get("permissions", [])]
        return self.store.install(pkg, grant=perms if grant is None else grant)

    def test_utterance_parsing(self):
        for text, want in [("JARVIS, launch my weather extension", "weather"), ("open the notes app", "notes"), ("Start quick notes.", "quick notes"),
                           ("run my daily brief", "daily brief"), ("please open my Wikipedia plugin!", "wikipedia")]:
            self.assertEqual(extract_launch_target(text), want, text)
        self.assertIsNone(extract_launch_target("what's the weather like"))
        self.assertIsNone(self.L.handle_utterance("tell me a joke"))

    def test_not_found_ambiguous_and_disabled(self):
        self.assertEqual(self.L.launch("weather").status, "not-found")
        self.install_example("notes-ui")
        self.install_example("daily-brief")
        self.store.set_enabled("com.jarvis.examples.notes-ui", False)
        self.assertEqual(self.L.launch("quick notes").status, "disabled")
        self.store.set_enabled("com.jarvis.examples.notes-ui", True)
        self.install_example("hello-js", grant=[]) if HAVE_NODE else None
        r = self.L.handle_utterance("launch my jarvis examples")
        self.assertIn(r.status, ("ambiguous", "not-found"))

    def test_needs_permission_blocks_launch_and_lists_what_is_missing(self):
        self.install_example("notes-ui", grant=[])
        r = self.L.launch("quick notes")
        self.assertEqual(r.status, "needs-permission")
        self.assertEqual(sorted(r.missing_permissions), ["memory.read", "memory.write"])
        self.assertEqual(self.opened, [])
        self.store.grant("com.jarvis.examples.notes-ui", "memory.read")
        self.store.grant("com.jarvis.examples.notes-ui", "memory.write")
        self.assertEqual(self.L.launch("quick notes").status, "running")

    def test_html_ui_launch_serves_the_page_and_stop_closes_it(self):
        self.install_example("notes-ui")
        r = self.L.handle_utterance("open my notes")
        self.assertEqual(r.status, "running")
        self.assertEqual(self.opened, [r.url])
        with urllib.request.urlopen(r.url, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn(b"Quick Notes", resp.read())
        self.assertEqual(self.L.launch("quick notes").status, "running")        # idempotent
        self.assertEqual(self.L.running(), ["com.jarvis.examples.notes-ui"])
        self.assertTrue(self.L.stop("com.jarvis.examples.notes-ui"))
        with self.assertRaises(Exception):
            urllib.request.urlopen(r.url, timeout=2)

    def test_modified_installation_is_refused(self):
        self.install_example("notes-ui")
        (self.store.ext_dir("com.jarvis.examples.notes-ui") / "ui" / "app.js").write_text("alert('pwned')")
        r = self.L.launch("quick notes")
        self.assertEqual(r.status, "integrity-failed")
        self.assertEqual(self.opened, [])

    def test_workflow_extension_runs_through_the_engine_with_granted_permissions_only(self):
        self.install_example("daily-brief")
        r = self.L.launch("daily brief")
        self.assertEqual(r.status, "ran", r.message)
        self.assertTrue(r.output["brief"].startswith("BRIEF:"))
        self.assertEqual(self.notes[0]["title"], "Your daily brief")

    def test_declarative_tool_extension_has_no_window(self):
        self.install_example("wikipedia-tool")
        self.assertEqual(self.L.launch("wikipedia summary").status, "tool-only")

    @unittest.skipUnless(HAVE_NODE, "Node.js 20+ not installed")
    def test_js_extension_launch_tool_call_and_state(self):
        self.install_example("hello-js")
        r = self.L.handle_utterance("launch my hello extension")
        self.assertEqual(r.status, "running", r.message)
        out = self.L.call_tool("com.jarvis.examples.hello-js", "greet", {"name": "Tajim"})
        self.assertTrue(out["success"], out)
        self.assertEqual(out["data"], {"greeting": "Hello, Tajim!", "count": 1})
        self.assertEqual(self.L.call_tool("com.jarvis.examples.hello-js", "greet", {"name": "Tajim"})["data"]["count"], 2)
        self.assertEqual(self.notes[-1]["body"], "Greeting number 2")
        self.assertFalse(self.L.call_tool("com.jarvis.examples.hello-js", "not_a_tool", {})["success"])
        self.L.stop_all()
        self.assertEqual(self.L.running(), [])

    def test_wasm_runtime_reports_unavailable(self):
        m = manifest(id="com.test.wasm", entry={"runtime": "wasm", "file": "a.wasm"})
        store = Store(os.path.join(self.tmp, "w"), platform="linux", available_runtimes=ALL | {"wasm"})
        store.install(make_pkg(self.tmp, "w.jsr", m, {"a.wasm": b"\0asm\1\0\0\0"}))
        self.assertEqual(Launcher(store).launch("com.test.wasm").status, "unavailable")


if __name__ == "__main__":
    unittest.main()
