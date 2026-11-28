"""Tkinter desktop window for the JARVIS PC Agent (stdlib only; no extra install, works in a frozen .exe).

The window is a thin view over `Controller` (all behaviour is tested headless in tests/test_core.py).
NOTE: this module could not be launched in the build sandbox (no tkinter there). It is compile-checked and
smoke-tested against a stub toolkit only; first real-display run must be done on the target PC.
"""
import os
import queue
import subprocess
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import VERSION
from .controller import Controller

POLL_MS = 200


def open_path(path: str) -> None:
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as exc:
        messagebox.showerror("JARVIS", "Cannot open %s\n%s" % (path, exc))


class ApprovalDialog:
    """Modal Allow / Deny prompt with a countdown. Closing the window or timing out = Deny."""

    def __init__(self, root, pending, timeout: int):
        self.pending = pending
        self.left = timeout
        self.top = tk.Toplevel(root)
        self.top.title("JARVIS asks permission")
        self.top.resizable(False, False)
        self.top.attributes("-topmost", True)
        info = pending.info
        ttk.Label(self.top, text="Your phone wants to run a risky command on this PC", font=("Segoe UI", 11, "bold")).pack(padx=16, pady=(14, 4))
        ttk.Label(self.top, text="Why it needs approval: " + str(info.get("reason", ""))).pack(padx=16, anchor="w")
        box = tk.Text(self.top, height=4, width=64, wrap="word")
        box.insert("1.0", str(info.get("detail", "")))
        box.configure(state="disabled")
        box.pack(padx=16, pady=8)
        self.timer = ttk.Label(self.top, text="")
        self.timer.pack()
        row = ttk.Frame(self.top)
        row.pack(pady=12)
        ttk.Button(row, text="Deny", command=lambda: self.finish(False)).pack(side="left", padx=8)
        ttk.Button(row, text="Allow once", command=lambda: self.finish(True)).pack(side="left", padx=8)
        self.top.protocol("WM_DELETE_WINDOW", lambda: self.finish(False))
        self.done = False
        self.tick()

    def tick(self):
        if self.done:
            return
        if self.left <= 0:
            self.finish(False)
            return
        self.timer.configure(text="Auto-deny in %d s" % self.left)
        self.left -= 1
        self.top.after(1000, self.tick)

    def finish(self, allowed: bool):
        if self.done:
            return
        self.done = True
        self.on_done(self.pending.id, allowed)
        self.top.destroy()

    on_done = staticmethod(lambda pid, allowed: None)


class App:
    def __init__(self, controller: Controller):
        self.c = controller
        self.events: "queue.Queue[dict]" = queue.Queue()
        self.c.audit.subscribe(self.events.put)
        self.dialog_open = False
        self.code_visible = False
        self.code = ""

        self.root = tk.Tk()
        self.root.title("JARVIS PC Agent %s" % VERSION)
        self.root.geometry("760x720")
        self.root.minsize(680, 640)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.build()
        self.load_settings()
        for e in self.c.audit.recent():
            self.add_row(e)
        self.root.after(300, self.start_server)
        self.root.after(POLL_MS, self.poll)

    # ------------------------------------------------------------------ layout
    def build(self):
        pad = {"padx": 12, "pady": 6}
        head = ttk.Frame(self.root)
        head.pack(fill="x", **pad)
        ttk.Label(head, text="JARVIS PC Agent", font=("Segoe UI", 16, "bold")).pack(side="left")
        self.status = ttk.Label(head, text="Stopped", font=("Segoe UI", 11, "bold"))
        self.status.pack(side="right")

        pair = ttk.LabelFrame(self.root, text="Pair your phone (Settings > Pro Capabilities > Phone Link)")
        pair.pack(fill="x", **pad)
        self.code_var = tk.StringVar(value="")
        ttk.Entry(pair, textvariable=self.code_var, state="readonly").pack(fill="x", padx=8, pady=(8, 4))
        row = ttk.Frame(pair)
        row.pack(fill="x", padx=8, pady=(0, 8))
        self.show_btn = ttk.Button(row, text="Show code", command=self.toggle_code)
        self.show_btn.pack(side="left")
        ttk.Button(row, text="Copy pairing code", command=self.copy_code).pack(side="left", padx=6)
        ttk.Label(pair, text="The code contains your secret token. Keep it private.").pack(anchor="w", padx=8, pady=(0, 6))

        ctl = ttk.Frame(self.root)
        ctl.pack(fill="x", **pad)
        self.toggle_btn = ttk.Button(ctl, text="Start", command=self.toggle_server)
        self.toggle_btn.pack(side="left")
        self.url_label = ttk.Label(ctl, text="")
        self.url_label.pack(side="left", padx=12)

        ws = ttk.LabelFrame(self.root, text="Workspace folder (the phone can only touch files here)")
        ws.pack(fill="x", **pad)
        self.root_var = tk.StringVar()
        ttk.Entry(ws, textvariable=self.root_var).pack(side="left", fill="x", expand=True, padx=8, pady=8)
        ttk.Button(ws, text="Browse…", command=self.browse).pack(side="left")
        ttk.Button(ws, text="Open", command=lambda: open_path(self.root_var.get())).pack(side="left", padx=8)

        st = ttk.LabelFrame(self.root, text="Safety settings")
        st.pack(fill="x", **pad)
        self.ask_var = tk.BooleanVar()
        self.private_var = tk.BooleanVar()
        self.unsafe_var = tk.BooleanVar()
        self.port_var = tk.StringVar()
        self.bind_var = tk.StringVar()
        ttk.Checkbutton(st, text="Ask me on this PC before risky commands (delete, kill, download-and-run…)", variable=self.ask_var).pack(anchor="w", padx=8, pady=2)
        ttk.Checkbutton(st, text="Only accept connections from my local network", variable=self.private_var).pack(anchor="w", padx=8, pady=2)
        ttk.Checkbutton(st, text="Unsafe mode: also allow commands that are normally blocked (not recommended)", variable=self.unsafe_var).pack(anchor="w", padx=8, pady=2)
        line = ttk.Frame(st)
        line.pack(fill="x", padx=8, pady=6)
        ttk.Label(line, text="Port").pack(side="left")
        ttk.Entry(line, textvariable=self.port_var, width=7).pack(side="left", padx=6)
        ttk.Label(line, text="Listen on").pack(side="left", padx=(12, 0))
        ttk.Combobox(line, textvariable=self.bind_var, values=["lan", "all"], width=6, state="readonly").pack(side="left", padx=6)
        ttk.Button(line, text="Apply settings", command=self.apply_settings).pack(side="right")

        sec = ttk.Frame(self.root)
        sec.pack(fill="x", **pad)
        ttk.Button(sec, text="Create new token…", command=self.new_token).pack(side="left")
        ttk.Button(sec, text="Reset certificate…", command=self.reset_cert).pack(side="left", padx=8)
        ttk.Button(sec, text="Open audit log", command=lambda: open_path(str(self.c.store.audit_file))).pack(side="right")

        act = ttk.LabelFrame(self.root, text="Activity")
        act.pack(fill="both", expand=True, **pad)
        self.tree = ttk.Treeview(act, columns=("time", "kind", "detail"), show="headings", height=10)
        for name, width in (("time", 130), ("kind", 90), ("detail", 480)):
            self.tree.heading(name, text=name.capitalize())
            self.tree.column(name, width=width, anchor="w")
        bar = ttk.Scrollbar(act, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        bar.pack(side="right", fill="y", pady=8, padx=(0, 8))

    # ------------------------------------------------------------------ state <-> widgets
    def load_settings(self):
        s = self.c.status()
        self.root_var.set(s["workspace"])
        self.ask_var.set(s["confirm_mode"] == "ask")
        self.private_var.set(bool(s["private_only"]))
        self.unsafe_var.set(bool(s["unsafe"]))
        self.port_var.set(str(s["port"]))
        self.bind_var.set(s["bind"])

    def refresh(self):
        s = self.c.status()
        if s["running"]:
            self.status.configure(text="● Running", foreground="#1a8f3c")
            self.toggle_btn.configure(text="Stop")
            self.url_label.configure(text="https://%s:%s" % (s["host"], s["port"]))
            self.code = self.c.server.pairing()
        else:
            self.status.configure(text="● Stopped", foreground="#b3261e")
            self.toggle_btn.configure(text="Start")
            self.url_label.configure(text="")
            self.code = ""
        self.code_var.set(self.code if self.code_visible else ("•" * 24 if self.code else ""))

    def add_row(self, e):
        iid = self.tree.insert("", "end", values=(e["time"], e["kind"], e["detail"]))
        self.tree.see(iid)
        children = self.tree.get_children()
        if len(children) > 500:
            self.tree.delete(children[0])

    # ------------------------------------------------------------------ actions
    def start_server(self):
        try:
            self.c.start()
        except Exception as exc:
            messagebox.showerror("JARVIS PC Agent", "Cannot start the agent:\n%s\n\nIs the port already in use?" % exc)
        self.refresh()

    def toggle_server(self):
        if self.c.running:
            self.c.stop()
            self.refresh()
        else:
            self.start_server()

    def toggle_code(self):
        self.code_visible = not self.code_visible
        self.show_btn.configure(text="Hide code" if self.code_visible else "Show code")
        self.refresh()

    def copy_code(self):
        if not self.code:
            messagebox.showinfo("JARVIS", "Start the agent first.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.code)
        self.c.audit.log("pairing", "pairing code copied to the clipboard")

    def browse(self):
        folder = filedialog.askdirectory(initialdir=self.root_var.get() or None, title="Choose the workspace folder")
        if folder:
            self.root_var.set(folder)

    def apply_settings(self):
        try:
            port = int(self.port_var.get())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror("JARVIS", "The port must be a number from 1 to 65535.")
            return
        if self.unsafe_var.get() and not messagebox.askyesno(
                "Unsafe mode", "Unsafe mode lets the phone run commands that are normally blocked "
                "(format, shutdown, recursive deletes…).\n\nTurn it on?", icon="warning"):
            self.unsafe_var.set(False)
        was = self.c.running
        if was:
            self.c.stop()
        self.c.update_settings(port=port, root=self.root_var.get().strip(), bind=self.bind_var.get() or "lan",
                               confirm_mode="ask" if self.ask_var.get() else "allow",
                               private_only=bool(self.private_var.get()), unsafe=bool(self.unsafe_var.get()))
        self.c.audit.log("settings", "settings changed")
        if was:
            self.start_server()
        else:
            self.refresh()

    def new_token(self):
        if messagebox.askyesno("New token", "Create a new secret token?\n\nThe phone is disconnected until you paste the new pairing code."):
            self.c.new_token()
            self.refresh()

    def reset_cert(self):
        if messagebox.askyesno("Reset certificate", "Create a new certificate?\n\nThe phone will refuse to connect until you paste the new pairing code."):
            self.c.reset_certificate()
            self.refresh()

    # ------------------------------------------------------------------ event loop
    def poll(self):
        try:
            while True:
                self.add_row(self.events.get_nowait())
        except queue.Empty:
            pass
        if not self.dialog_open:
            pending = self.c.bridge.next_pending()
            if pending is not None:
                self.show_approval(pending)
        self.root.after(POLL_MS, self.poll)

    def show_approval(self, pending):
        self.dialog_open = True
        self.root.deiconify()
        self.root.lift()
        dlg = ApprovalDialog(self.root, pending, int(self.c.bridge.timeout))

        def done(pid, allowed):
            self.c.bridge.resolve(pid, allowed)
            self.dialog_open = False

        dlg.on_done = done

    def quit(self):
        try:
            self.c.stop()
        finally:
            self.root.destroy()

    def run(self):
        self.root.mainloop()


def main(controller: Controller) -> None:
    App(controller).run()
