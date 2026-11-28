"""JARVIS Hub: the multi-screen desktop window (Tkinter, stdlib only) over jarvis_desktop.services.Services.

Screens implemented: Dashboard, AI Chat, Extensions (+launcher), Personas, Memory, Notifications, Devices, Providers
(AI settings + privacy switches), Agent (PC agent control), Logs. NOT implemented in this release: visual workflow editor,
coding workspace, file manager, vision screen, system monitor, voice screen UI (the engines exist and are tested in
shared/jarvis_core). This module could not be launched in the build sandbox (no Tkinter / display): it is compile-checked
and smoke-tested against a stub toolkit only. See docs/KNOWN_ISSUES.md."""
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional

from jarvis_jsr.permissions import review

from .controller import ApprovalBridge, Controller
from .services import Services

POLL_MS = 250


class Form:
    """Small modal form: fields = [(key, label, kind, default, choices)] where kind is text|multiline|choice|bool|password|number."""

    def __init__(self, root, title: str, fields: List[tuple]):
        self.top = tk.Toplevel(root)
        self.top.title(title)
        self.top.transient(root)
        self.vars: Dict[str, Any] = {}
        self.widgets: Dict[str, Any] = {}
        self.result: Optional[Dict[str, Any]] = None
        for r, (key, label, kind, default, choices) in enumerate(fields):
            ttk.Label(self.top, text=label).grid(row=r, column=0, sticky="nw", padx=8, pady=4)
            if kind == "multiline":
                w = tk.Text(self.top, width=52, height=5)
                w.insert("1.0", default or "")
            elif kind == "bool":
                self.vars[key] = tk.BooleanVar(value=bool(default))
                w = ttk.Checkbutton(self.top, variable=self.vars[key])
            elif kind == "choice":
                self.vars[key] = tk.StringVar(value=default or (choices[0] if choices else ""))
                w = ttk.Combobox(self.top, textvariable=self.vars[key], values=choices or [], state="readonly", width=40)
            else:
                self.vars[key] = tk.StringVar(value="" if default is None else str(default))
                w = ttk.Entry(self.top, textvariable=self.vars[key], width=54, show="•" if kind == "password" else "")
            w.grid(row=r, column=1, padx=8, pady=4, sticky="w")
            self.widgets[key] = (kind, w)
        row = ttk.Frame(self.top)
        row.grid(row=len(fields), column=0, columnspan=2, pady=10)
        ttk.Button(row, text="Cancel", command=self.top.destroy).pack(side="left", padx=6)
        ttk.Button(row, text="OK", command=self.ok).pack(side="left", padx=6)

    def ok(self):
        out = {}
        for key, (kind, w) in self.widgets.items():
            out[key] = w.get("1.0", "end").strip() if kind == "multiline" else self.vars[key].get()
        self.result = out
        self.top.destroy()


def ask_form(root, title, fields) -> Optional[Dict[str, Any]]:
    f = Form(root, title, fields)
    root.wait_window(f.top)
    return f.result


class Hub:
    def __init__(self, services: Services, controller: Optional[Controller] = None):
        self.s = services
        self.agent = controller
        self.bridge = ApprovalBridge(60.0)
        self.s.approve_pairing = lambda name, plat, fp: self.bridge.request({"kind": "pair", "name": name, "platform": plat, "fp": fp})
        self.s.confirm = lambda title, detail, risky: self.bridge.request({"kind": "confirm", "title": title, "detail": detail})
        self.s.select_files = self._pick_files_threadsafe
        self.dialog_open = False
        self._picks: "queue.Queue" = queue.Queue()
        self.root = tk.Tk()
        self.root.title("JARVIS 12")
        self.root.geometry("1000x700")
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True)
        self.views: Dict[str, Any] = {}
        for name, builder in (("Home", self.build_home), ("AI Chat", self.build_chat), ("Extensions", self.build_extensions), ("Personas", self.build_personas),
                              ("Memory", self.build_memory), ("Notifications", self.build_notifications), ("Devices", self.build_devices),
                              ("AI Providers", self.build_providers), ("PC Agent", self.build_agent), ("Logs", self.build_logs)):
            frame = ttk.Frame(self.nb)
            self.nb.add(frame, text=name)
            self.views[name] = builder(frame)
        self.refresh_all()
        self.root.after(POLL_MS, self.poll)

    # ------------------------------------------------------------------ helpers
    def table(self, parent, columns: List[str], widths: Optional[List[int]] = None, height: int = 14):
        tree = ttk.Treeview(parent, columns=columns, show="headings", height=height, selectmode="browse")
        for i, c in enumerate(columns):
            tree.heading(c, text=c.replace("_", " ").title())
            tree.column(c, width=(widths or [150] * len(columns))[i], anchor="w")
        bar = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        bar.pack(side="left", fill="y", pady=8)
        return tree

    def buttons(self, parent, items: List[tuple]):
        col = ttk.Frame(parent)
        col.pack(side="left", fill="y", padx=8, pady=8)
        for text, cmd in items:
            ttk.Button(col, text=text, command=cmd).pack(fill="x", pady=2)
        return col

    def selected(self, tree) -> Optional[str]:
        sel = tree.selection()
        return sel[0] if sel else None

    def fill(self, tree, rows: List[tuple]):
        tree.delete(*tree.get_children())
        for iid, values in rows:
            tree.insert("", "end", iid=iid, values=values)

    def info(self, text, title="JARVIS"):
        messagebox.showinfo(title, text)

    def error(self, text, title="JARVIS"):
        messagebox.showerror(title, text)

    # ------------------------------------------------------------------ Home
    def build_home(self, f):
        self.home_text = tk.Text(f, height=24, wrap="word", state="disabled")
        self.home_text.pack(fill="both", expand=True, padx=12, pady=12)
        ttk.Button(f, text="Refresh", command=self.refresh_home).pack(pady=(0, 10))
        return f

    def refresh_home(self):
        o = self.s.overview()
        lines = ["Persona: %s" % o["persona"], "",
                 "AI providers: " + (", ".join("%s (%s%s)" % (p["name"], "local" if p["local"] else "cloud", "" if p["healthy"] is None else (", up" if p["healthy"] else ", down")) for p in o["providers"]) or "none configured - add one in AI Providers"),
                 "Memory: %d items (%s%s)" % (o["memory"]["total"], "on" if o["memory"]["enabled"] else "off", ", private mode" if o["memory"]["private_mode"] else ""),
                 "Unread notifications: %d%s" % (o["unread_notifications"], " (Do Not Disturb on)" if o["dnd"] else ""),
                 "Extensions: %d installed, %d running" % (o["extensions"], o["running_extensions"]),
                 "Paired devices: %d" % o["devices"], "Workflows: %d" % o["workflows"], "",
                 "Key storage: %s" % o["secrets"]["backend"]]
        if o["secrets"]["warning"]:
            lines.append("Warning: " + o["secrets"]["warning"])
        self.home_text.configure(state="normal")
        self.home_text.delete("1.0", "end")
        self.home_text.insert("1.0", "\n".join(lines))
        self.home_text.configure(state="disabled")

    # ------------------------------------------------------------------ Chat
    def build_chat(self, f):
        top = ttk.Frame(f)
        top.pack(fill="x", padx=8, pady=6)
        self.persona_var = tk.StringVar()
        ttk.Label(top, text="Persona").pack(side="left")
        self.persona_box = ttk.Combobox(top, textvariable=self.persona_var, state="readonly", width=28)
        self.persona_box.pack(side="left", padx=6)
        self.persona_box.bind("<<ComboboxSelected>>", lambda e: self.switch_persona())
        self.private_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Private chat (local AI only)", variable=self.private_var).pack(side="left", padx=12)
        ttk.Button(top, text="New conversation", command=self.new_chat).pack(side="right")
        self.chat_log = tk.Text(f, wrap="word", state="disabled")
        self.chat_log.pack(fill="both", expand=True, padx=8)
        bottom = ttk.Frame(f)
        bottom.pack(fill="x", padx=8, pady=8)
        self.chat_entry = ttk.Entry(bottom)
        self.chat_entry.pack(side="left", fill="x", expand=True)
        self.chat_entry.bind("<Return>", lambda e: self.send_chat())
        self.send_btn = ttk.Button(bottom, text="Send", command=self.send_chat)
        self.send_btn.pack(side="left", padx=6)
        self.conversation_id: Optional[str] = None
        return f

    def append_chat(self, who: str, text: str):
        self.chat_log.configure(state="normal")
        self.chat_log.insert("end", "%s: %s\n\n" % (who, text))
        self.chat_log.see("end")
        self.chat_log.configure(state="disabled")

    def new_chat(self):
        self.conversation_id = None
        self.chat_log.configure(state="normal")
        self.chat_log.delete("1.0", "end")
        self.chat_log.configure(state="disabled")

    def switch_persona(self):
        name = self.persona_var.get()
        for p in self.s.personas.list():
            if p.name == name:
                self.s.personas.switch(p.id)
                self.append_chat("JARVIS", p.greeting)

    def send_chat(self):
        text = self.chat_entry.get().strip()
        if not text:
            return
        self.chat_entry.delete(0, "end")
        self.append_chat("You", text)
        self.send_btn.configure(state="disabled")
        cid, private = self.conversation_id, bool(self.private_var.get())

        def work():
            res = self.s.chat(text, cid, private)
            self.root.after(0, lambda: self.chat_done(res))
        threading.Thread(target=work, daemon=True).start()

    def chat_done(self, res):
        self.send_btn.configure(state="normal")
        self.conversation_id = res.get("conversation_id")
        if res["ok"]:
            self.append_chat("JARVIS (%s%s)" % (res["provider"], ", local" if res["local"] else ", cloud"), res["reply"])
        else:
            self.append_chat("JARVIS", "I could not answer: " + res["error"])

    # ------------------------------------------------------------------ Extensions
    def build_extensions(self, f):
        self.ext_tree = self.table(f, ["name", "version", "state", "trust", "permissions"], [200, 70, 90, 140, 260])
        self.buttons(f, [("Install .jsr…", self.install_ext), ("Launch", lambda: self.ext_action("launch")), ("Stop", lambda: self.ext_action("stop")),
                         ("Enable / Disable", lambda: self.ext_action("toggle")), ("Permissions…", self.ext_permissions), ("View log", self.ext_log),
                         ("Check integrity", lambda: self.ext_action("verify")), ("Export…", self.export_ext), ("Uninstall", lambda: self.ext_action("uninstall"))])
        return f

    def refresh_extensions(self):
        running = set(self.s.launcher.running())
        rows = []
        for e in self.s.extensions.list():
            state = ("running" if e["id"] in running else "enabled" if e["enabled"] else "disabled")
            rows.append((e["id"], (e["name"], e["version"], state, e.get("trust", "unsigned"), ", ".join(e["granted"]) or "none")))
        self.fill(self.ext_tree, rows)

    def install_ext(self):
        path = filedialog.askopenfilename(title="Choose a .jsr extension", filetypes=[("JARVIS extension", "*.jsr")])
        if not path:
            return
        try:
            plan = self.s.extensions.plan(path)
        except Exception as exc:
            self.error("This extension cannot be installed:\n%s" % exc)
            return
        m = plan.manifest
        fields = [("_info", "Extension", "text", "%s %s by %s (%s)" % (m["name"], m["version"], m["author"], plan.trust), None)]
        for p in plan.permissions:
            label = "[%s risk] %s\n   reason: %s%s" % (p["risk"].upper(), p["description"], p["reason"], ("\n   hosts: " + p["hosts"]) if p.get("hosts") else "")
            fields.append((p["id"], label, "bool", p["risk"] == "low", None))
        if plan.warnings:
            fields.append(("_warn", "Warnings", "text", " | ".join(plan.warnings)[:200], None))
        res = ask_form(self.root, "Install extension - review permissions", fields)
        if res is None:
            return
        grant = [k for k, v in res.items() if not k.startswith("_") and v]
        try:
            self.s.extensions.install(path, grant=grant, allow_downgrade=False)
        except Exception as exc:
            self.error(str(exc))
        self.refresh_extensions()

    def ext_action(self, action: str):
        ext_id = self.selected(self.ext_tree)
        if not ext_id:
            self.info("Select an extension first.")
            return
        try:
            if action == "launch":
                r = self.s.launcher.launch(ext_id)
                self.info(r.message + ("\n\nMissing permissions: " + ", ".join(r.missing_permissions) if r.missing_permissions else ""))
            elif action == "stop":
                self.s.launcher.stop(ext_id)
            elif action == "toggle":
                rec = self.s.extensions.get(ext_id)
                if rec["enabled"]:
                    self.s.launcher.stop(ext_id)
                self.s.extensions.set_enabled(ext_id, not rec["enabled"])
            elif action == "verify":
                problems = self.s.extensions.verify(ext_id)
                self.info("Files are intact." if not problems else "Integrity problems:\n" + "\n".join(problems))
            elif action == "uninstall":
                if messagebox.askyesno("Uninstall", "Remove this extension and its data?"):
                    self.s.launcher.stop(ext_id)
                    self.s.extensions.uninstall(ext_id)
        except Exception as exc:
            self.error(str(exc))
        self.refresh_extensions()

    def ext_permissions(self):
        ext_id = self.selected(self.ext_tree)
        if not ext_id:
            return
        m = self.s.extensions.manifest(ext_id)
        granted = set(self.s.extensions.granted(ext_id))
        fields = [(p["id"], "[%s] %s\n   reason: %s" % (p["risk"], p["description"], p["reason"]), "bool", p["id"] in granted, None) for p in review(m)]
        if not fields:
            self.info("This extension asks for no permissions.")
            return
        res = ask_form(self.root, "Permissions", fields)
        if res is None:
            return
        for pid, on in res.items():
            if on and pid not in granted:
                self.s.extensions.grant(ext_id, pid)
            elif not on and pid in granted:
                self.s.extensions.revoke(ext_id, pid)
        self.refresh_extensions()

    def ext_log(self):
        ext_id = self.selected(self.ext_tree)
        if ext_id:
            self.info("\n".join(self.s.extensions.read_log(ext_id, 25)) or "No log entries yet.", "Extension log")

    def export_ext(self):
        ext_id = self.selected(self.ext_tree)
        if not ext_id:
            return
        out = filedialog.asksaveasfilename(defaultextension=".jsr", filetypes=[("JARVIS extension", "*.jsr")])
        if out:
            self.s.extensions.export(ext_id, out)

    # ------------------------------------------------------------------ Personas
    PERSONA_FIELDS = lambda self, p: [("name", "Name", "text", p.name if p else "", None), ("description", "Description", "text", p.description if p else "", None),
                                      ("instructions", "Personality instructions", "multiline", p.instructions if p else "", None),
                                      ("style", "Response style", "choice", p.style if p else "balanced", ["concise", "balanced", "detailed"]),
                                      ("formality", "Formality (0-100)", "number", p.formality if p else 50, None), ("humor", "Humor (0-100)", "number", p.humor if p else 20, None),
                                      ("language", "Language (auto or code)", "text", p.language if p else "auto", None), ("accent", "Accent preference", "text", p.accent if p else "", None),
                                      ("greeting", "Greeting", "text", p.greeting if p else "Hello. How can I help?", None),
                                      ("speed", "Speech speed (0.5-2)", "number", p.voice["speed"] if p else 1.0, None), ("pitch", "Speech pitch (0.5-2)", "number", p.voice["pitch"] if p else 1.0, None),
                                      ("volume", "Volume (0-1)", "number", p.voice["volume"] if p else 1.0, None),
                                      ("custom_instructions", "Custom behaviour instructions", "multiline", p.custom_instructions if p else "", None)]

    def build_personas(self, f):
        self.persona_tree = self.table(f, ["name", "kind", "state"], [260, 100, 160])
        self.buttons(f, [("New…", lambda: self.persona_edit(None)), ("Edit…", lambda: self.persona_edit(self.selected(self.persona_tree))), ("Duplicate", self.persona_dup),
                         ("Delete", self.persona_del), ("Set as default", self.persona_default), ("Switch to", self.persona_switch),
                         ("Import…", self.persona_import), ("Export…", self.persona_export)])
        return f

    def refresh_personas(self):
        rows = []
        for p in self.s.personas.list():
            st = ", ".join(x for x in ("default" if p.id == self.s.personas.default_id else "", "active" if p.id == self.s.personas.active_id else "") if x)
            rows.append((p.id, (p.name, "built-in" if p.builtin else "custom", st)))
        self.fill(self.persona_tree, rows)
        self.persona_box.configure(values=[p.name for p in self.s.personas.list()])
        self.persona_var.set(self.s.personas.active().name)

    def persona_edit(self, pid):
        p = self.s.personas.get(pid) if pid else None
        if p and p.builtin and p.id != "custom":
            self.info("Built-in personas can't be edited. Use Duplicate to make your own version.")
            return
        res = ask_form(self.root, "Persona", self.PERSONA_FIELDS(p))
        if res is None:
            return
        try:
            data = dict(name=res["name"], description=res["description"], instructions=res["instructions"], style=res["style"], formality=int(res["formality"]),
                        humor=int(res["humor"]), language=res["language"], accent=res["accent"], greeting=res["greeting"], custom_instructions=res["custom_instructions"],
                        voice={"provider": "system", "voice": "", "speed": float(res["speed"]), "pitch": float(res["pitch"]), "volume": float(res["volume"])})
            self.s.personas.update(p.id, **data) if p else self.s.personas.create(**data)
        except (ValueError, KeyError) as exc:
            self.error(str(exc))
        self.refresh_personas()

    def persona_dup(self):
        pid = self.selected(self.persona_tree)
        if pid:
            self.s.personas.duplicate(pid)
            self.refresh_personas()

    def persona_del(self):
        pid = self.selected(self.persona_tree)
        if pid and messagebox.askyesno("Delete persona", "Delete this persona? Your conversation history is not affected."):
            try:
                self.s.personas.delete(pid)
            except ValueError as exc:
                self.error(str(exc))
            self.refresh_personas()

    def persona_default(self):
        pid = self.selected(self.persona_tree)
        if pid:
            self.s.personas.set_default(pid)
            self.refresh_personas()

    def persona_switch(self):
        pid = self.selected(self.persona_tree)
        if pid:
            self.s.personas.switch(pid)
            self.refresh_personas()

    def persona_import(self):
        path = filedialog.askopenfilename(filetypes=[("JARVIS persona", "*.jpersona *.json")])
        if path:
            try:
                self.s.personas.import_persona(path)
            except ValueError as exc:
                self.error(str(exc))
            self.refresh_personas()

    def persona_export(self):
        pid = self.selected(self.persona_tree)
        out = pid and filedialog.asksaveasfilename(defaultextension=".jpersona")
        if out:
            self.s.personas.export_persona(pid, out)

    # ------------------------------------------------------------------ Memory
    def build_memory(self, f):
        top = ttk.Frame(f)
        top.pack(fill="x", padx=8, pady=6)
        self.mem_query = tk.StringVar()
        ttk.Entry(top, textvariable=self.mem_query, width=40).pack(side="left")
        ttk.Button(top, text="Search", command=self.refresh_memory).pack(side="left", padx=6)
        self.mem_on = tk.BooleanVar(value=True)
        self.mem_private = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Memory on", variable=self.mem_on, command=lambda: self.s.memory.set_enabled(bool(self.mem_on.get()))).pack(side="left", padx=12)
        ttk.Checkbutton(top, text="Private mode (never sent to cloud AI)", variable=self.mem_private, command=lambda: self.s.memory.set_private_mode(bool(self.mem_private.get()))).pack(side="left")
        body = ttk.Frame(f)
        body.pack(fill="both", expand=True)
        self.mem_tree = self.table(body, ["kind", "category", "importance", "content"], [90, 110, 80, 520])
        self.buttons(body, [("Add…", self.memory_add), ("Edit…", self.memory_edit), ("Delete", self.memory_delete), ("Export…", self.memory_export), ("Import…", self.memory_import),
                            ("Backup…", self.memory_backup), ("Delete ALL…", self.memory_wipe)])
        return f

    def refresh_memory(self):
        q = self.mem_query.get().strip()
        items = self.s.memory.search(q, 100) if q else self.s.memory.list(limit=200)
        self.fill(self.mem_tree, [(str(m["id"]), (m["kind"], m["category"], m["importance"], "[sensitive] " + m["content"] if m["sensitive"] else m["content"])) for m in items])
        self.mem_on.set(self.s.memory.enabled)
        self.mem_private.set(self.s.memory.private_mode)

    def memory_form(self, m=None):
        return ask_form(self.root, "Memory", [("content", "Text", "multiline", m["content"] if m else "", None), ("kind", "Type", "choice", m["kind"] if m else "long", ["short", "long", "preference", "project", "instruction"]),
                                              ("category", "Category", "text", m["category"] if m else "general", None), ("importance", "Importance (1-5)", "number", m["importance"] if m else 3, None)])

    def memory_add(self):
        from jarvis_core.memory import SensitiveContentError
        res = self.memory_form()
        if not res:
            return
        try:
            try:
                self.s.memory.add(res["content"], res["kind"], res["category"], int(res["importance"]))
            except SensitiveContentError as exc:
                if messagebox.askyesno("Sensitive content", str(exc) + "\n\nStore it anyway? It will never be sent to a cloud AI."):
                    self.s.memory.add(res["content"], res["kind"], res["category"], int(res["importance"]), allow_sensitive=True)
        except Exception as exc:
            self.error(str(exc))
        self.refresh_memory()

    def memory_edit(self):
        mid = self.selected(self.mem_tree)
        if not mid:
            return
        res = self.memory_form(self.s.memory.get(int(mid)))
        if res:
            try:
                self.s.memory.update(int(mid), content=res["content"], kind=res["kind"], category=res["category"], importance=int(res["importance"]))
            except Exception as exc:
                self.error(str(exc))
            self.refresh_memory()

    def memory_delete(self):
        mid = self.selected(self.mem_tree)
        if mid:
            self.s.memory.delete(int(mid))
            self.refresh_memory()

    def memory_export(self):
        out = filedialog.asksaveasfilename(defaultextension=".json")
        if out:
            with open(out, "w", encoding="utf-8") as fh:
                fh.write(self.s.memory.export_json())

    def memory_import(self):
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if path:
            try:
                with open(path, encoding="utf-8") as fh:
                    self.info(str(self.s.memory.import_json(fh.read())))
            except Exception as exc:
                self.error(str(exc))
            self.refresh_memory()

    def memory_backup(self):
        out = filedialog.asksaveasfilename(defaultextension=".jmem")
        if out:
            res = ask_form(self.root, "Backup", [("pw", "Passphrase (leave empty for an unencrypted backup)", "password", "", None)])
            if res is not None:
                self.s.memory.backup(out, res["pw"] or None)

    def memory_wipe(self):
        if messagebox.askyesno("Delete all memories", "This permanently deletes every memory. Continue?", icon="warning"):
            self.s.memory.delete_all(confirm=True)
            self.refresh_memory()

    # ------------------------------------------------------------------ Notifications
    def build_notifications(self, f):
        self.note_tree = self.table(f, ["time", "priority", "title", "body", "delivery"], [130, 70, 220, 300, 160])
        self.dnd_var = tk.BooleanVar(value=False)
        col = self.buttons(f, [("Mark read", self.note_read), ("Mark all read", lambda: (self.s.notifications.mark_all_read(), self.refresh_notifications())),
                               ("Delete", self.note_delete), ("Clear all", lambda: (self.s.notifications.clear_all(), self.refresh_notifications()))])
        ttk.Checkbutton(col, text="Do Not Disturb", variable=self.dnd_var, command=lambda: self.s.notifications.set_dnd(forever=bool(self.dnd_var.get()))).pack(pady=8)
        return f

    def refresh_notifications(self):
        import time
        self.fill(self.note_tree, [(str(n["id"]), (time.strftime("%m-%d %H:%M", time.localtime(n["created"])), n["priority"], ("" if n["read"] else "* ") + n["title"], n["body"], n["delivery"]))
                                   for n in self.s.notifications.list(limit=200)])
        self.dnd_var.set(self.s.notifications.dnd_active())

    def note_read(self):
        nid = self.selected(self.note_tree)
        if nid:
            self.s.notifications.mark_read(int(nid))
            self.refresh_notifications()

    def note_delete(self):
        nid = self.selected(self.note_tree)
        if nid:
            self.s.notifications.delete(int(nid))
            self.refresh_notifications()

    # ------------------------------------------------------------------ Devices
    def build_devices(self, f):
        self.pair_label = ttk.Label(f, text="No pairing in progress.", font=("Segoe UI", 12, "bold"))
        self.pair_label.pack(anchor="w", padx=12, pady=8)
        body = ttk.Frame(f)
        body.pack(fill="both", expand=True)
        self.dev_tree = self.table(body, ["name", "platform", "fingerprint", "permissions", "last_seen"], [160, 80, 150, 250, 140])
        self.buttons(body, [("Start pairing", self.start_pairing), ("Remove device", self.remove_device), ("Edit permissions…", self.device_scopes)])
        return f

    def refresh_devices(self):
        import time
        self.fill(self.dev_tree, [(d["id"], (d["name"], d["platform"], d["fingerprint"], ", ".join(d["scopes"]), time.strftime("%m-%d %H:%M", time.localtime(d["last_seen"])) if d["last_seen"] else "never"))
                                  for d in self.s.devices.list()])

    def start_pairing(self):
        info = self.s.pairing.start()
        host = self.agent.server.host if self.agent and self.agent.running else "(start the PC Agent tab first)"
        self.pair_label.configure(text="Pairing code: %s   (valid 2 minutes; the phone also needs %s:%s)" % (info["code"], host, self.agent.server.port if self.agent and self.agent.running else "?"))

    def remove_device(self):
        did = self.selected(self.dev_tree)
        if did and messagebox.askyesno("Remove device", "This device will no longer be able to connect."):
            self.s.devices.remove(did)
            self.refresh_devices()

    def device_scopes(self):
        from jarvis_core.devices import SCOPES
        did = self.selected(self.dev_tree)
        if not did:
            return
        have = set(self.s.devices.get(did)["scopes"])
        res = ask_form(self.root, "Device permissions", [(k, "%s - %s" % (k, v) + ("   (can run commands!)" if k == "run_command" else ""), "bool", k in have, None) for k, v in SCOPES.items()])
        if res is not None:
            self.s.devices.set_scopes(did, [k for k, on in res.items() if on])
            self.refresh_devices()

    # ------------------------------------------------------------------ Providers
    def build_providers(self, f):
        top = ttk.Frame(f)
        top.pack(fill="x", padx=8, pady=6)
        self.local_only_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Local-only mode (nothing leaves this computer)", variable=self.local_only_var,
                        command=lambda: self.s.configure_router(local_only=bool(self.local_only_var.get()))).pack(side="left")
        self.fallback_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Automatic fallback", variable=self.fallback_var, command=lambda: self.s.configure_router(fallback=bool(self.fallback_var.get()))).pack(side="left", padx=12)
        body = ttk.Frame(f)
        body.pack(fill="both", expand=True)
        self.prov_tree = self.table(body, ["name", "kind", "where", "default", "health"], [180, 130, 100, 80, 220])
        self.buttons(body, [("Add provider…", self.add_provider), ("Test connection", self.test_provider), ("Set as default", self.default_provider), ("Remove", self.remove_provider)])
        self.prov_note = ttk.Label(f, text="")
        self.prov_note.pack(anchor="w", padx=12, pady=6)
        return f

    def refresh_providers(self):
        rows = []
        for st in self.s.router.status():
            kind = self.s.router.providers[st["id"]].cfg.kind
            health = "not tested" if st["healthy"] is None else ("connected" if st["healthy"] else "down: " + st["detail"])
            if st["key_rejected"]:
                health = "API key rejected"
            rows.append((st["id"], (st["name"], kind, "local" if st["local"] else "cloud", "yes" if st["default"] else "", health)))
        self.fill(self.prov_tree, rows)
        cfg = self.s._router_settings()
        self.local_only_var.set(cfg.local_only)
        self.fallback_var.set(cfg.fallback)
        rep = self.s.secret_storage_report()
        self.prov_note.configure(text="API keys are stored in: %s.%s" % (rep["backend"], (" " + rep["warning"]) if rep["warning"] else ""))

    def add_provider(self):
        from jarvis_core.ai.providers import KINDS
        res = ask_form(self.root, "Add AI provider", [("name", "Name", "text", "", None), ("kind", "Type", "choice", "openai", list(KINDS)),
                                                      ("endpoint", "Endpoint (leave empty for the default)", "text", "", None), ("model", "Model name", "text", "", None),
                                                      ("key", "API key (not needed for local models)", "password", "", None)])
        if not res:
            return
        pid = "".join(c if c.isalnum() else "-" for c in res["name"].lower()).strip("-") or "provider"
        try:
            self.s.add_provider(dict(id=pid, name=res["name"], kind=res["kind"], endpoint=res["endpoint"], models=[res["model"]] if res["model"] else [], default_model=res["model"]), res["key"] or None)
        except Exception as exc:
            self.error(str(exc))
        self.refresh_providers()

    def test_provider(self):
        pid = self.selected(self.prov_tree)
        if pid:
            ok, msg = self.s.test_provider(pid)
            self.info(("Connected." if ok else "Failed: ") + ("" if ok else msg))
            self.refresh_providers()

    def default_provider(self):
        pid = self.selected(self.prov_tree)
        if pid:
            self.s.configure_router(default_provider=pid)
            self.refresh_providers()

    def remove_provider(self):
        pid = self.selected(self.prov_tree)
        if pid and messagebox.askyesno("Remove provider", "Remove this provider and its stored API key?"):
            self.s.remove_provider(pid)
            self.refresh_providers()

    # ------------------------------------------------------------------ PC Agent + Logs
    def build_agent(self, f):
        self.agent_label = ttk.Label(f, text="", font=("Segoe UI", 12, "bold"))
        self.agent_label.pack(anchor="w", padx=12, pady=10)
        row = ttk.Frame(f)
        row.pack(anchor="w", padx=12)
        ttk.Button(row, text="Start / Stop", command=self.toggle_agent).pack(side="left")
        ttk.Label(f, text="Part 11 phones connect with the pairing code shown by the classic PC Agent window (python main.py --classic).\nNew devices pair with their own key on the Devices tab.").pack(anchor="w", padx=12, pady=10)
        return f

    def toggle_agent(self):
        if not self.agent:
            self.info("The agent controller is not available.")
            return
        try:
            self.agent.stop() if self.agent.running else self.agent.start()
        except Exception as exc:
            self.error("Cannot start the agent: %s" % exc)
        self.refresh_agent()

    def refresh_agent(self):
        if not self.agent:
            self.agent_label.configure(text="PC Agent: unavailable")
            return
        st = self.agent.status()
        self.agent_label.configure(text="PC Agent: %s" % ("running at https://%s:%s" % (st["host"], st["port"]) if st["running"] else "stopped"))

    def build_logs(self, f):
        self.log_text = tk.Text(f, state="disabled", wrap="none")
        self.log_text.pack(fill="both", expand=True, padx=8, pady=8)
        ttk.Button(f, text="Refresh", command=self.refresh_logs).pack(pady=(0, 8))
        return f

    def refresh_logs(self):
        lines = []
        for e in self.s.extensions.list():
            lines += ["[%s] %s" % (e["name"], l) for l in self.s.extensions.read_log(e["id"], 10)]
        if self.agent:
            lines += ["[agent] %s %s %s" % (e["time"], e["kind"], e["detail"]) for e in self.agent.audit.recent()[-50:]]
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", "\n".join(lines) or "Nothing logged yet.")
        self.log_text.configure(state="disabled")

    # ------------------------------------------------------------------ cross-cutting
    def _pick_files_threadsafe(self, options: dict) -> List[str]:
        """Called from an extension worker thread: ask the UI thread to show the picker and wait for the answer."""
        done = threading.Event()
        out: List[str] = []

        def ask():
            out.extend(filedialog.askopenfilenames(title="Choose file(s) for the extension"))
            done.set()
        self.root.after(0, ask)
        done.wait(120)
        return out

    def refresh_all(self):
        for fn in (self.refresh_home, self.refresh_extensions, self.refresh_personas, self.refresh_memory, self.refresh_notifications, self.refresh_devices,
                   self.refresh_providers, self.refresh_agent, self.refresh_logs):
            fn()

    def poll(self):
        if not self.dialog_open:
            pending = self.bridge.next_pending()
            if pending is not None:
                self.dialog_open = True
                info = pending.info
                self.root.deiconify()
                self.root.lift()
                if info["kind"] == "pair":
                    ok = messagebox.askyesno("Pair new device", "Allow \"%s\" (%s) to connect?\nKey fingerprint: %s\n\nOnly approve if you just started pairing on this computer." % (info["name"], info["platform"], info["fp"]))
                else:
                    ok = messagebox.askyesno(info["title"], info["detail"] + "\n\nAllow?")
                self.bridge.resolve(pending.id, bool(ok))
                self.dialog_open = False
                self.refresh_devices()
        self.refresh_notifications() if self.nb.index("current") == 5 else None
        self.root.after(POLL_MS, self.poll)

    def quit(self):
        try:
            self.s.shutdown()
            if self.agent:
                self.agent.stop()
        finally:
            self.root.destroy()

    def run(self):
        self.root.mainloop()
