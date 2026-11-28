"""GUI smoke test.

* With a real Tkinter + display: builds the window, starts the agent, checks widgets reflect the state, closes.
* Without Tkinter (e.g. a build sandbox): runs the same code paths against a MagicMock toolkit. That only proves
  the module has no NameError/AttributeError/logic slip in its own code - NOT that the layout looks right or the
  Tk API is used correctly. First real-display run must be done manually on the target PC.
"""
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis_desktop.config import Store            # noqa: E402
from jarvis_desktop.controller import Controller   # noqa: E402

try:
    import tkinter  # noqa: F401
    HAVE_TK = True
except ImportError:
    HAVE_TK = False


def make_controller(d):
    store = Store(Path(d) / "h")
    store.update(port=0, bind="127.0.0.1", root=str(Path(d) / "ws"))
    return Controller(store)


@unittest.skipIf(HAVE_TK, "real Tkinter present: see RealTkTests")
class StubToolkitSmoke(unittest.TestCase):
    def setUp(self):
        self.mods = {n: mock.MagicMock() for n in ("tkinter", "tkinter.ttk", "tkinter.messagebox", "tkinter.filedialog")}
        for var in ("StringVar", "BooleanVar"):        # each variable must be its own object, like in real Tk
            getattr(self.mods["tkinter"], var).side_effect = lambda *a, **k: mock.MagicMock()
        self.mods["tkinter"].ttk = self.mods["tkinter.ttk"]
        self.mods["tkinter"].messagebox = self.mods["tkinter.messagebox"]
        self.mods["tkinter"].filedialog = self.mods["tkinter.filedialog"]
        self.patch = mock.patch.dict(sys.modules, self.mods)
        self.patch.start()
        sys.modules.pop("jarvis_desktop.gui", None)
        self.gui = importlib.import_module("jarvis_desktop.gui")

    def tearDown(self):
        sys.modules.pop("jarvis_desktop.gui", None)
        self.patch.stop()

    def test_builds_starts_refreshes_and_quits(self):
        with tempfile.TemporaryDirectory() as d:
            c = make_controller(d)
            app = self.gui.App(c)
            app.start_server()
            self.assertTrue(c.running)
            self.assertEqual(app.code.count("|"), 2)
            app.toggle_code()
            self.assertTrue(app.code_visible)
            app.copy_code()
            app.root.clipboard_append.assert_called_with(app.code)
            app.toggle_server()
            self.assertFalse(c.running)
            app.quit()

    def test_apply_settings_validates_port_and_saves(self):
        with tempfile.TemporaryDirectory() as d:
            c = make_controller(d)
            app = self.gui.App(c)
            app.port_var.get.return_value = "99999"
            app.apply_settings()
            self.mods["tkinter.messagebox"].showerror.assert_called()
            app.port_var.get.return_value = "0"
            app.apply_settings()                      # 0 is rejected too
            app.port_var.get.return_value = "9001"
            app.root_var.get.return_value = str(Path(d) / "other")
            app.bind_var.get.return_value = "lan"
            app.ask_var.get.return_value = False
            app.private_var.get.return_value = True
            app.unsafe_var.get.return_value = False
            app.apply_settings()
            s = c.store.load()
            self.assertEqual((s["port"], s["confirm_mode"], s["private_only"]), (9001, "allow", True))

    def test_unsafe_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as d:
            c = make_controller(d)
            app = self.gui.App(c)
            app.port_var.get.return_value = "9002"
            app.root_var.get.return_value = str(Path(d) / "w")
            app.bind_var.get.return_value = "lan"
            app.unsafe_var.get.return_value = True
            self.mods["tkinter.messagebox"].askyesno.return_value = False
            app.apply_settings()
            app.unsafe_var.set.assert_called_with(False)

    def test_poll_shows_approval_dialog_and_resolves(self):
        import threading
        with tempfile.TemporaryDirectory() as d:
            c = make_controller(d)
            app = self.gui.App(c)
            out = []
            t = threading.Thread(target=lambda: out.append(c.bridge.request({"detail": "rm x", "reason": "deletes files"})))
            t.start()
            import time
            for _ in range(50):
                if not c.bridge.queue.empty():
                    break
                time.sleep(0.05)
            app.poll()
            self.assertTrue(app.dialog_open)
            pending_id = 1
            c.bridge.resolve(pending_id, True)
            t.join(3)
            self.assertEqual(out, [True])


@unittest.skipUnless(HAVE_TK, "needs Tkinter and a display")
class RealTkTests(unittest.TestCase):
    def test_window_builds_and_reflects_server_state(self):
        import tkinter
        from jarvis_desktop import gui
        with tempfile.TemporaryDirectory() as d:
            c = make_controller(d)
            try:
                app = gui.App(c)
            except tkinter.TclError as exc:
                self.skipTest("no display: %s" % exc)
            app.root.update()
            app.start_server()
            app.root.update()
            self.assertIn("Running", app.status.cget("text"))
            app.quit()


if __name__ == "__main__":
    unittest.main(verbosity=2)
