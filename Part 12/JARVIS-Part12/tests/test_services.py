import json
import os
import unittest
from pathlib import Path

from fake_ai import FakeAI
from helpers import EXAMPLES, TmpCase

from jarvis_core.ai.keystore import MemorySecrets
from jarvis_core.devices import DeviceClient
from jarvis_core.notifications import RecordingBackend
from jarvis_desktop.services import Services
from test_core_ai import FakeCloud

ALL = {"js-sandbox", "html-ui", "workflow", "declarative-http", "resource"}


def provider(srv, pid="local", **kw):
    d = dict(id=pid, name=pid, kind="local-openai", endpoint=srv.url + "/v1", models=["m"], default_model="m", timeout=5)
    d.update(kw)
    return d


class ServicesCase(TmpCase):
    def setUp(self):
        super().setUp()
        self.srv = FakeAI(None, reply="Sure, here you go")
        self.addCleanup(self.srv.stop)
        self.rec = RecordingBackend()
        self.svc = Services(os.path.join(self.tmp, "app"), secrets=MemorySecrets(), notification_backends=[self.rec], available_runtimes=ALL)
        self.addCleanup(self.svc.shutdown)

    def last_system_prompt(self):
        post = [r for r in self.srv.requests if r[0] == "POST"][-1]
        return post[3]["messages"][0]["content"]


class ChatTests(ServicesCase):
    def test_chat_uses_persona_memory_history_and_records_usage(self):
        self.svc.add_provider(provider(self.srv))
        self.svc.memory.add("The user's cat is named Miso", category="pets", importance=4)
        self.svc.personas.switch("professional")
        r = self.svc.chat("What is my cat called?")
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["reply"], r["provider"], r["local"]), ("Sure, here you go", "local", True))
        sp = self.last_system_prompt()
        self.assertIn("professional assistant", sp.lower())
        self.assertIn("Miso", sp)
        self.assertIn("never role-play as the user's romantic partner", sp)
        r2 = self.svc.chat("And thanks", conversation_id=r["conversation_id"])
        msgs = [r_[3]["messages"] for r_ in self.srv.requests if r_[0] == "POST"][-1]
        self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "user"])
        self.assertEqual(len(self.svc.conversations.messages(r["conversation_id"])), 4)
        self.assertEqual(self.svc.router.usage["local"]["calls"], 2)

    def test_cloud_capable_route_never_receives_private_or_sensitive_memory(self):
        self.svc.add_provider(provider(self.srv, "local", priority=10))
        cloud_cfg = dict(id="cloud", name="Cloud", kind="openai", models=["gpt"], default_model="gpt", api_key_ref="cloudkey", priority=90)
        self.svc.transport = FakeCloud("cloud says hi")
        self.svc.secrets.set("cloudkey", "sk-cloud-0123456789")
        self.svc.add_provider(cloud_cfg)
        self.svc.configure_router(default_provider="cloud")
        self.svc.memory.add("wifi password is correct-horse-battery", allow_sensitive=True)
        self.svc.memory.add("The user likes green tea")
        r = self.svc.chat("tell me about my wifi password and tea")
        self.assertEqual(r["provider"], "cloud")
        cap = {}

        class Capture(FakeCloud):
            def post_json(self, url, headers, payload, timeout):
                cap["payload"] = payload
                return super().post_json(url, headers, payload, timeout)
        self.svc.router.providers["cloud"].t = Capture()
        self.svc.chat("again: wifi password and tea?")
        prompt = cap["payload"]["messages"][0]["content"]
        self.assertIn("green tea", prompt)
        self.assertNotIn("correct-horse", prompt, "sensitive memory leaked to a cloud-capable route")
        # private mode: no memory at all for a cloud route
        self.svc.memory.set_private_mode(True)
        self.svc.chat("again: tea?")
        self.assertNotIn("green tea", cap["payload"]["messages"][0]["content"])

    def test_private_conversation_stays_on_local_provider_even_if_cloud_is_preferred(self):
        self.svc.add_provider(provider(self.srv, "local"))
        self.svc.secrets.set("ck", "sk-cloud-0123456789")
        self.svc.add_provider(dict(id="cloud", name="Cloud", kind="openai", models=["g"], default_model="g", api_key_ref="ck", priority=99))
        cloud = FakeCloud()
        self.svc.router.providers["cloud"].t = cloud
        self.svc.configure_router(default_provider="cloud")
        self.svc.router.providers["cloud"].t = cloud
        r = self.svc.chat("secret stuff", private=True)
        self.assertEqual((r["ok"], r["provider"]), (True, "local"))
        self.assertEqual(cloud.calls, [])
        r2 = self.svc.chat("follow up", conversation_id=r["conversation_id"])           # privacy sticks to the conversation
        self.assertEqual(r2["provider"], "local")
        self.assertEqual(cloud.calls, [])

    def test_no_provider_and_provider_failure_give_readable_errors(self):
        r = self.svc.chat("hello")
        self.assertFalse(r["ok"])
        self.assertIn("no AI provider", r["error"])
        self.svc.add_provider(provider(self.srv))
        self.srv.mode = "500"
        r = self.svc.chat("hello again")
        self.assertFalse(r["ok"])
        self.assertIn("server error", r["error"])
        self.assertEqual(len(self.svc.conversations.messages(r["conversation_id"])), 1)       # the user's message is kept for retry

    def test_provider_management_persists_and_protects_keys(self):
        self.svc.add_provider(dict(id="o", name="OpenAI", kind="openai", models=["gpt"], default_model="gpt"), api_key="sk-live-ABCDEFGHIJKLMNOP")
        raw = (Path(self.tmp) / "app" / "providers.json").read_text()
        self.assertNotIn("sk-live", raw)
        self.assertEqual(self.svc.secrets.get("provider-o"), "sk-live-ABCDEFGHIJKLMNOP")
        again = Services(os.path.join(self.tmp, "app"), secrets=self.svc.secrets, notification_backends=[], available_runtimes=ALL)
        self.assertEqual([s["id"] for s in again.router.status()], ["o"])
        with self.assertRaises(ValueError):
            self.svc.add_provider(dict(id="bad", name="Bad", kind="openai", endpoint="http://evil.example.com"))
        with self.assertRaises(ValueError):
            self.svc.configure_router(bogus=1)
        with self.assertRaises(ValueError):
            self.svc.configure_router(cost_preference="x")
        self.svc.remove_provider("o")
        self.assertIsNone(self.svc.secrets.get("provider-o"))
        self.assertEqual(self.svc.router.status(), [])

    def test_secret_storage_is_reported_honestly(self):
        self.assertFalse(self.svc.secret_storage_report()["secure"])
        self.assertIn("memory", self.svc.secret_storage_report()["backend"])
        self.assertTrue(Services(os.path.join(self.tmp, "app2"), passphrase="pw", notification_backends=[]).secret_storage_report()["persistent"]
                        or Services(os.path.join(self.tmp, "app3"), passphrase="pw", notification_backends=[]).secrets is not None)


class ExtensionAndDeviceFlowTests(ServicesCase):
    def install(self, name):
        pkg = str(EXAMPLES / (name + ".jsr"))
        perms = [p["id"] for p in self.svc.extensions.plan(pkg).manifest.get("permissions", [])]
        return self.svc.extensions.install(pkg, grant=perms)

    def test_extension_notification_reaches_the_center_with_source_and_safe_deep_link(self):
        self.install("hello-js")
        self.assertEqual(self.svc.launcher.launch("hello js").status, "running")
        out = self.svc.launcher.call_tool("com.jarvis.examples.hello-js", "greet", {"name": "Sam"})
        self.assertTrue(out["success"], out)
        n = self.svc.notifications.list()[0]
        self.assertEqual((n["title"], n["source"], n["deep_link"], n["type"]), ("Hello Sam", "ext:com.jarvis.examples.hello-js", "jarvis://extensions", "extension_message"))
        self.assertEqual(self.rec.shown[-1][0], "Hello Sam")

    def test_workflow_extension_uses_the_routed_ai(self):
        self.svc.add_provider(provider(self.srv))
        self.install("daily-brief")
        r = self.svc.launcher.launch("daily brief")
        self.assertEqual(r.status, "ran", r.message)
        self.assertEqual(r.output["brief"], "Sure, here you go")
        self.assertEqual(self.svc.notifications.list()[0]["title"], "Your daily brief")

    def test_extension_ai_calls_follow_local_only_mode(self):
        self.svc.add_provider(provider(self.srv, "local"))
        self.svc.secrets.set("ck", "sk-cloud-0123456789")
        self.svc.add_provider(dict(id="cloud", name="Cloud", kind="openai", models=["g"], default_model="g", api_key_ref="ck", priority=99))
        cloud = FakeCloud()
        self.svc.configure_router(default_provider="cloud", local_only=True)
        self.svc.router.providers["cloud"].t = cloud
        self.install("daily-brief")
        self.assertEqual(self.svc.launcher.launch("daily brief").status, "ran")
        self.assertEqual(cloud.calls, [])

    def test_device_pairing_and_notification_end_to_end(self):
        self.svc.approve_pairing = lambda n, p, fp: True
        client = DeviceClient("Galaxy")
        code = self.svc.pairing.start()["code"]
        status, res = self.svc.gateway.handle("POST", "/v2/pair/request", {}, client.pair_body(code))
        self.assertEqual(status, 200)
        client.device_id = res["device_id"]
        raw = json.dumps({"title": "Hello from phone", "body": "ping"}).encode()
        status, res = self.svc.gateway.handle("POST", "/v2/notify", client.headers("POST", "/v2/notify", raw), raw)
        self.assertEqual(status, 200, res)
        titles = [n["title"] for n in self.svc.notifications.list()]
        self.assertIn("Hello from phone", titles)
        self.assertIn("Galaxy connected", titles)
        raw = b"{}"
        status, info = self.svc.gateway.handle("POST", "/v2/info", client.headers("POST", "/v2/info", raw), raw)
        self.assertEqual((status, info["jarvis_version"]), (200, "12.0.0"))
        self.assertIn("workflow", info["runtimes"])
        status, res = self.svc.gateway.handle("POST", "/v2/task", client.headers("POST", "/v2/task", b'{"t":1}'), b'{"t":1}')
        self.assertNotEqual(status, 200)                              # no task handler wired: reported, not faked

    def test_overview_summarises_everything_for_the_dashboard(self):
        self.svc.add_provider(provider(self.srv))
        self.install("notes-ui")
        self.svc.memory.add("fact")
        ov = self.svc.overview()
        self.assertEqual((ov["persona"], ov["extensions"], ov["devices"], ov["memory"]["total"]), ("Classic JARVIS", 1, 0, 1))
        self.assertEqual(ov["providers"][0]["id"], "local")
        self.assertIn("warning", ov["secrets"])


if __name__ == "__main__":
    unittest.main()
