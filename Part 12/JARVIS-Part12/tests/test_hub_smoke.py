"""Smoke test for jarvis_desktop.hub against a MagicMock toolkit (the build sandbox has no Tkinter).
It proves the Hub's own Python code runs end to end against the real Services layer (no NameError/AttributeError/logic slips,
correct service calls). It does NOT prove layout, appearance or correct use of the Tk API: run the Hub once on a real display."""
import importlib
import os
import sys
import unittest
from unittest import mock

from fake_ai import FakeAI
from helpers import EXAMPLES, TmpCase

from jarvis_core.ai.keystore import MemorySecrets
from jarvis_core.notifications import RecordingBackend
from jarvis_desktop.services import Services

try:
    import tkinter  # noqa: F401
    HAVE_TK = True
except ImportError:
    HAVE_TK = False

ALL = {"js-sandbox", "html-ui", "workflow", "declarative-http", "resource"}


@unittest.skipIf(HAVE_TK, "real Tkinter present; run the Hub manually")
class HubSmoke(TmpCase):
    def setUp(self):
        super().setUp()
        mods = {n: mock.MagicMock() for n in ("tkinter", "tkinter.ttk", "tkinter.messagebox", "tkinter.filedialog")}
        def make_var(default):
            def factory(*a, value=None, **k):
                var = mock.MagicMock()
                var.get.return_value = default if value is None else value      # real Tk variables hold real str/bool values
                return var
            return factory
        mods["tkinter"].Text.side_effect = lambda *a, **k: mock.MagicMock()           # every widget is its own object
        mods["tkinter.ttk"].Treeview.side_effect = lambda *a, **k: mock.MagicMock()
        mods["tkinter"].StringVar.side_effect = make_var("")
        mods["tkinter"].BooleanVar.side_effect = make_var(False)
        mods["tkinter"].ttk, mods["tkinter"].messagebox, mods["tkinter"].filedialog = mods["tkinter.ttk"], mods["tkinter.messagebox"], mods["tkinter.filedialog"]
        self.mods = mods
        p = mock.patch.dict(sys.modules, mods)
        p.start()
        self.addCleanup(p.stop)
        sys.modules.pop("jarvis_desktop.hub", None)
        self.hub_mod = importlib.import_module("jarvis_desktop.hub")
        self.addCleanup(lambda: sys.modules.pop("jarvis_desktop.hub", None))
        self.srv = FakeAI(None, reply="Hi from the model")
        self.addCleanup(self.srv.stop)
        self.svc = Services(os.path.join(self.tmp, "app"), secrets=MemorySecrets(), notification_backends=[RecordingBackend()], available_runtimes=ALL)
        self.addCleanup(self.svc.shutdown)
        self.hub = self.hub_mod.Hub(self.svc, None)
        self.hub.selected = lambda tree: self.sel

    def form(self, result):
        return mock.patch.object(self.hub_mod, "ask_form", return_value=result)

    def test_builds_all_screens_and_refreshes_from_real_services(self):
        self.assertEqual(len(self.hub.views), 10)
        self.hub.refresh_all()
        shown = self.hub.home_text.insert.call_args[0][1]
        self.assertIn("Persona: Classic JARVIS", shown)
        self.assertIn("none configured", shown)

    def test_provider_add_test_default_remove(self):
        with self.form({"name": "My Local", "kind": "local-openai", "endpoint": self.srv.url + "/v1", "model": "m", "key": ""}):
            self.hub.add_provider()
        self.assertEqual([s["id"] for s in self.svc.router.status()], ["my-local"])
        self.sel = "my-local"
        self.hub.test_provider()
        self.assertEqual(self.svc.router.status()[0]["healthy"], True)
        self.hub.default_provider()
        self.assertEqual(self.svc.router.settings.default_provider, "my-local")
        with self.form({"name": "Bad", "kind": "openai", "endpoint": "http://evil.example.com", "model": "", "key": ""}):
            self.hub.add_provider()
        self.mods["tkinter.messagebox"].showerror.assert_called()
        self.mods["tkinter.messagebox"].askyesno.return_value = True
        self.hub.remove_provider()
        self.assertEqual(self.svc.router.status(), [])

    def test_chat_round_trip_through_the_hub(self):
        self.svc.add_provider(dict(id="l", name="l", kind="local-openai", endpoint=self.srv.url + "/v1", models=["m"], default_model="m"))
        res = self.svc.chat("hello")
        self.hub.chat_done(res)
        self.assertIn("Hi from the model", str(self.hub.chat_log.insert.call_args))
        self.hub.chat_done({"ok": False, "error": "no AI provider", "conversation_id": "x"})
        self.assertIn("I could not answer", str(self.hub.chat_log.insert.call_args))
        self.hub.chat_entry.get.return_value = "  "
        self.hub.send_chat()                                              # empty input is ignored
        self.hub.new_chat()
        self.assertIsNone(self.hub.conversation_id)

    def test_extension_install_with_permission_review_launch_toggle_uninstall(self):
        self.mods["tkinter.filedialog"].askopenfilename.return_value = str(EXAMPLES / "notes-ui.jsr")
        captured = {}

        def fake_form(root, title, fields):
            captured["fields"] = fields
            return {f[0]: True for f in fields if not f[0].startswith("_")}
        with mock.patch.object(self.hub_mod, "ask_form", side_effect=fake_form):
            self.hub.install_ext()
        labels = " ".join(f[1] for f in captured["fields"])
        self.assertIn("reason:", labels)
        self.assertIn("LOW risk", labels)
        rec = self.svc.extensions.get("com.jarvis.examples.notes-ui")
        self.assertEqual(sorted(rec["granted"]), ["memory.read", "memory.write"])
        self.sel = "com.jarvis.examples.notes-ui"
        with mock.patch("jarvis_desktop.services.webbrowser.open"):
            self.hub.ext_action("launch")
        self.assertEqual(self.svc.launcher.running(), [self.sel])
        self.hub.ext_action("toggle")
        self.assertFalse(self.svc.extensions.get(self.sel)["enabled"])
        self.assertEqual(self.svc.launcher.running(), [])
        self.hub.ext_action("verify")
        self.mods["tkinter.messagebox"].askyesno.return_value = True
        self.hub.ext_action("uninstall")
        self.assertEqual(self.svc.extensions.list(), [])

    def test_permission_editor_grants_and_revokes_live(self):
        self.svc.extensions.install(str(EXAMPLES / "notes-ui.jsr"), grant=["memory.read", "memory.write"])
        self.sel = "com.jarvis.examples.notes-ui"
        with self.form({"memory.read": True, "memory.write": False}):
            self.hub.ext_permissions()
        self.assertEqual(self.svc.extensions.granted(self.sel), ["memory.read"])

    def test_bad_package_is_reported_not_crashed(self):
        bad = os.path.join(self.tmp, "bad.jsr")
        with open(bad, "wb") as fh:
            fh.write(b"junk")
        self.mods["tkinter.filedialog"].askopenfilename.return_value = bad
        self.hub.install_ext()
        self.assertIn("cannot be installed", str(self.mods["tkinter.messagebox"].showerror.call_args))

    def test_persona_create_edit_duplicate_switch_delete(self):
        data = {"name": "Coach", "description": "d", "instructions": "Motivate", "style": "concise", "formality": "20", "humor": "70", "language": "auto", "accent": "",
                "greeting": "Go!", "speed": "1.1", "pitch": "1.0", "volume": "0.9", "custom_instructions": ""}
        with self.form(data):
            self.hub.persona_edit(None)
        coach = [p for p in self.svc.personas.list() if p.name == "Coach"][0]
        self.assertEqual((coach.humor, coach.voice["speed"]), (70, 1.1))
        self.sel = coach.id
        self.hub.persona_dup()
        self.hub.persona_switch()
        self.assertEqual(self.svc.personas.active_id, coach.id)
        self.sel = "sweet"
        self.hub.persona_edit("sweet")                                     # built-ins are protected
        self.assertIn("can't be edited", str(self.mods["tkinter.messagebox"].showinfo.call_args))
        with self.form(dict(data, formality="500")):
            self.hub.persona_edit(coach.id)
        self.mods["tkinter.messagebox"].showerror.assert_called()
        self.sel = coach.id
        self.mods["tkinter.messagebox"].askyesno.return_value = True
        self.hub.persona_del()
        self.assertEqual(self.svc.personas.active_id, "classic")

    def test_memory_add_sensitive_confirmation_and_wipe(self):
        with self.form({"content": "I like pears", "kind": "preference", "category": "food", "importance": "4"}):
            self.hub.memory_add()
        self.assertEqual(len(self.svc.memory.list()), 1)
        self.mods["tkinter.messagebox"].askyesno.return_value = False
        with self.form({"content": "my password is hunter2hunter2", "kind": "long", "category": "x", "importance": "3"}):
            self.hub.memory_add()
        self.assertEqual(len(self.svc.memory.list()), 1)                  # refused unless the user explicitly agrees
        self.mods["tkinter.messagebox"].askyesno.return_value = True
        with self.form({"content": "my password is hunter2hunter2", "kind": "long", "category": "x", "importance": "3"}):
            self.hub.memory_add()
        self.assertEqual([m["sensitive"] for m in self.svc.memory.list()].count(True), 1)
        self.hub.memory_wipe()
        self.assertEqual(self.svc.memory.list(), [])

    def test_notifications_dnd_and_pairing_approval_dialog(self):
        n = self.svc.notifications.post("ai_task_completed", "Done")
        self.sel = str(n["id"])
        self.hub.note_read()
        self.assertTrue(self.svc.notifications.get(n["id"])["read"])
        self.hub.dnd_var.get.return_value = True
        self.hub.dnd_var = self.hub.dnd_var
        self.svc.notifications.set_dnd(forever=True)
        self.assertTrue(self.svc.notifications.dnd_active())
        import threading
        out = []
        t = threading.Thread(target=lambda: out.append(self.svc.approve_pairing("Pixel", "android", "abc123")))
        t.start()
        import time
        for _ in range(50):
            if not self.hub.bridge.queue.empty():
                break
            time.sleep(0.05)
        self.mods["tkinter.messagebox"].askyesno.return_value = True
        self.hub.poll()
        t.join(3)
        self.assertEqual(out, [True])
        self.assertIn("Pixel", str(self.mods["tkinter.messagebox"].askyesno.call_args))

    def test_device_screen_start_pairing_remove_and_scopes(self):
        self.hub.start_pairing()
        self.assertTrue(self.svc.pairing.active())
        rec = self.svc.devices.add("Phone", "android", "A" * 43 + "=")
        self.sel = rec["id"]
        self.hub.refresh_devices()
        with self.form({"notify": True, "tasks": False, "run_command": True, "files": False, "info": True}):
            self.hub.device_scopes()
        self.assertEqual(sorted(self.svc.devices.get(rec["id"])["scopes"]), ["info", "notify", "run_command"])
        self.mods["tkinter.messagebox"].askyesno.return_value = True
        self.hub.remove_device()
        self.assertEqual(self.svc.devices.list(), [])

    def test_logs_and_agent_screens_without_controller(self):
        self.hub.refresh_logs()
        self.hub.refresh_agent()
        self.hub.toggle_agent()
        self.mods["tkinter.messagebox"].showinfo.assert_called()

    def test_quit_stops_everything(self):
        self.hub.quit()
        self.hub.root.destroy.assert_called()


if __name__ == "__main__":
    unittest.main()
