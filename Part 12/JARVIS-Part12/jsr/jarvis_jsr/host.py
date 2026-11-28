"""The controlled JARVIS API that extensions can call (SDK methods jarvis.*).

Every call goes through ExtensionContext.dispatch(), which (1) checks the extension is installed+enabled,
(2) checks the specific permission the user granted, (3) runs the real backend, (4) writes an audit log line.
A backend that is not wired in this build raises CapabilityUnavailable - there are no fake success replies.
"""
import base64
import json
import os
import platform
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .declarative import HttpExecutor, Tool
from .permissions import CapabilityUnavailable, Gate, PermissionDenied

KEY_RE = re.compile(r"^[\w.\-]{1,64}$")
MAX_VALUE = 64 * 1024
MAX_STORE = 1024 * 1024
MAX_READ = 1024 * 1024


@dataclass
class Backends:
    ask_ai: Optional[Callable[[str, dict, str], str]] = None
    notify: Optional[Callable[[dict], Any]] = None
    speak: Optional[Callable[[str, dict], Any]] = None
    user_memory_search: Optional[Callable[[str, int], list]] = None
    user_memory_add: Optional[Callable[[str, dict], Any]] = None
    device_info: Optional[Callable[[], dict]] = None
    start_workflow: Optional[Callable[[str, dict], dict]] = None
    select_files: Optional[Callable[[dict], List[str]]] = None
    show_ui: Optional[Callable[[str, str], Any]] = None
    confirm: Optional[Callable[[str, str, bool], bool]] = None
    secret: Optional[Callable[[str], Optional[str]]] = None
    resolver: Optional[Callable] = None            # DNS resolver override (tests)
    transport: Optional[Callable] = None           # HTTPS transport override (tests)


class EventBus:
    def __init__(self):
        self._subs: Dict[str, Dict[str, Callable]] = {}
        self._lock = threading.Lock()

    def attach(self, ext_id: str, deliver: Callable[[str, Any], None]) -> None:
        with self._lock:
            self._subs.setdefault(ext_id, {})["__deliver__"] = deliver

    def detach(self, ext_id: str) -> None:
        with self._lock:
            self._subs.pop(ext_id, None)

    def subscribe(self, ext_id: str, name: str) -> None:
        with self._lock:
            self._subs.setdefault(ext_id, {}).setdefault("names", set()).add(name)

    def emit(self, name: str, payload: Any) -> int:
        with self._lock:
            targets = [(d["__deliver__"]) for d in self._subs.values() if name in d.get("names", set()) and "__deliver__" in d]
        for fn in targets:
            try:
                fn(name, payload)
            except Exception:
                pass
        return len(targets)


def _err(exc: Exception) -> dict:
    return {"code": getattr(exc, "code", "error"), "message": str(exc)[:300]}


class ExtensionContext:
    def __init__(self, store, ext_id: str, backends: Backends, bus: Optional[EventBus] = None):
        self.store, self.ext_id, self.b = store, ext_id, backends
        self.bus = bus or EventBus()
        self.gate = Gate(store, ext_id)
        self._handles: Dict[str, str] = {}
        self._lock = threading.Lock()
        self.methods: Dict[str, tuple] = {
            "ai.ask": ("ai.ask", self._ai_ask), "ui.show": ("ui.show", self._ui_show),
            "notification.send": ("notification.send", self._notify), "voice.speak": ("voice.speak", self._speak),
            "memory.read": (None, self._mem_read), "memory.write": (None, self._mem_write),
            "device.getInfo": ("device.info", self._device), "workflow.start": ("workflow.run", self._workflow),
            "files.select": ("files.select", self._files_select), "files.read": ("files.select", self._files_read),
            "events.on": ("events.subscribe", self._ev_on), "events.emit": ("events.subscribe", self._ev_emit),
            "storage.get": (None, self._st_get), "storage.set": (None, self._st_set),
            "network.fetch": ("network.http", self._fetch),
        }

    # -------------------------------------------------------------- entry point
    def dispatch(self, method: str, params: Optional[dict]) -> dict:
        try:
            return {"ok": True, "value": self.call(method, params or {})}
        except Exception as exc:
            self.store.log(self.ext_id, "warn", "%s failed: %s" % (method, str(exc)[:200]))
            return {"ok": False, "error": _err(exc)}

    def call(self, method: str, params: dict) -> Any:
        if method not in self.methods:
            raise ValueError("unknown API method %r" % method)
        perm, handler = self.methods[method]
        rec = self.store.get(self.ext_id)
        if rec is None or not rec["enabled"]:
            raise PermissionDenied("extension is not installed or is disabled")
        if perm:
            self.gate.require(perm)
        value = handler(params)
        self.store.log(self.ext_id, "info", "%s ok" % method)
        return value

    def _need(self, fn, name):
        if fn is None:
            raise CapabilityUnavailable("%s is not available in this JARVIS build/setup" % name)
        return fn

    # -------------------------------------------------------------- handlers
    def _ai_ask(self, p):
        prompt = str(p.get("prompt", ""))[:8000]
        if not prompt.strip():
            raise ValueError("prompt is empty")
        return self._need(self.b.ask_ai, "AI")(prompt, dict(p.get("options") or {}), self.ext_id)

    def _ui_show(self, p):
        return self._need(self.b.show_ui, "UI")(self.ext_id, str(p.get("page", "index.html")))

    def _notify(self, p):
        title, body = str(p.get("title", ""))[:120], str(p.get("body", ""))[:500]
        if not title:
            raise ValueError("title is required")
        self._need(self.b.notify, "notifications")({"title": title, "body": body, "source": "ext:" + self.ext_id,
                                                      "category": "extension", "priority": "normal"})
        return True

    def _speak(self, p):
        self._need(self.b.speak, "speech")(str(p.get("text", ""))[:2000], dict(p.get("options") or {}))
        return True

    def _device(self, p):
        info = {"os": platform.system(), "release": platform.release(), "arch": platform.machine()}
        if self.b.device_info:
            info.update(self.b.device_info())
        return info

    def _workflow(self, p):
        return self._need(self.b.start_workflow, "workflows")(str(p.get("id", "")), dict(p.get("variables") or {}))

    # private JSON files in the extension's own data dir
    def _file(self, name):
        return self.store.data_dir(self.ext_id) / name

    def _kv_read(self, name) -> dict:
        try:
            return json.loads(self._file(name).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    def _kv_write(self, name, data: dict) -> None:
        text = json.dumps(data)
        if len(text) > MAX_STORE:
            raise ValueError("extension storage is full (1 MB limit)")
        tmp = self._file(name).with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self._file(name))

    def _key(self, p):
        k = str(p.get("key", ""))
        if not KEY_RE.match(k):
            raise ValueError("key must be 1-64 characters: letters, digits, . _ -")
        return k

    def _check_value(self, v):
        if len(json.dumps(v)) > MAX_VALUE:
            raise ValueError("value larger than 64 KB")

    def _mem_read(self, p):
        if (p.get("options") or {}).get("scope") == "user":
            self.gate.require("memory.user.read")
            return self._need(self.b.user_memory_search, "user memory")(str(p.get("key", ""))[:200], 10)
        self.gate.require("memory.read")
        with self._lock:
            return self._kv_read("memory.json").get(self._key(p))

    def _mem_write(self, p):
        if (p.get("options") or {}).get("scope") == "user":
            self.gate.require("memory.user.write")
            return self._need(self.b.user_memory_add, "user memory")(str(p.get("value", ""))[:2000], {"source": "ext:" + self.ext_id})
        self.gate.require("memory.write")
        self._check_value(p.get("value"))
        with self._lock:
            d = self._kv_read("memory.json")
            d[self._key(p)] = p.get("value")
            self._kv_write("memory.json", d)
        return True

    def _st_get(self, p):
        with self._lock:
            return self._kv_read("storage.json").get(self._key(p))

    def _st_set(self, p):
        self._check_value(p.get("value"))
        with self._lock:
            d = self._kv_read("storage.json")
            d[self._key(p)] = p.get("value")
            self._kv_write("storage.json", d)
        return True

    def _files_select(self, p):
        paths = self._need(self.b.select_files, "file picker")(dict(p))
        out = []
        for path in paths or []:
            if not os.path.isfile(path):
                continue
            handle = "h" + base64.urlsafe_b64encode(os.urandom(9)).decode()
            with self._lock:
                self._handles[handle] = path
            out.append({"handle": handle, "name": os.path.basename(path), "size": os.path.getsize(path)})
        return out

    def _files_read(self, p):
        with self._lock:
            path = self._handles.get(str(p.get("handle")))
        if not path:
            raise PermissionDenied("unknown file handle (the user must select the file first)")
        opts = p.get("options") or {}
        limit = min(int(opts.get("maxBytes", MAX_READ)), MAX_READ)
        with open(path, "rb") as fh:
            data = fh.read(limit)
        if opts.get("binary"):
            return {"base64": base64.b64encode(data).decode(), "truncated": os.path.getsize(path) > limit}
        return {"text": data.decode("utf-8", errors="replace"), "truncated": os.path.getsize(path) > limit}

    def _ev_on(self, p):
        name = str(p.get("name", ""))
        if not (name.startswith("jarvis.") or name.startswith("ext.")) or len(name) > 80:
            raise ValueError("events must be named jarvis.* (system) or ext.<id>.* (extensions)")
        self.bus.subscribe(self.ext_id, name)
        return True

    def _ev_emit(self, p):
        name = str(p.get("name", ""))
        prefix = "ext.%s." % self.ext_id
        if not name.startswith(prefix):
            raise PermissionDenied("an extension may only emit events named %s*" % prefix)
        self._check_value(p.get("payload"))
        return self.bus.emit(name, p.get("payload"))

    def _fetch(self, p):
        manifest = self.store.manifest(self.ext_id)
        opts = p.get("options") or {}
        method = str(opts.get("method", "GET")).upper()
        kwargs = {}
        if self.b.resolver:
            kwargs["resolver"] = self.b.resolver
        if self.b.transport:
            kwargs["transport"] = self.b.transport
        ex = HttpExecutor((manifest.get("network") or {}).get("hosts", []), confirm=self.b.confirm, secrets=self.b.secret, **kwargs)
        tool = Tool("fetch", "fetch", method, str(p.get("url", "")).replace("{{", "").replace("}}", ""), "",
                    headers={str(k): str(v) for k, v in list((opts.get("headers") or {}).items())[:8]},
                    body=str(opts.get("body", "")).replace("{{", "").replace("}}", ""), confirm=False)
        result = ex.execute(tool, {})
        if not result.get("success"):
            raise PermissionDenied(result.get("error", "request failed"))
        return {"data": result["data"]}
