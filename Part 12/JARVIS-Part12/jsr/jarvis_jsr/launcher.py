"""Finds and launches installed extensions (Extension Manager, dashboard shortcut, voice, AI chat, automation).

Before anything starts the launcher verifies: installed -> enabled -> compatible runtime -> every REQUIRED
permission granted -> package integrity. It never starts an extension that fails a check; it says why.
"""
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from jarvis_core.workflow import Engine

from . import spec
from .declarative import HttpExecutor, parse_tools
from .host import Backends, EventBus, ExtensionContext
from .runtime_js import JsRuntime
from .runtime_ui import UiServer
from .store import Store

_LAUNCH = re.compile(r"^\s*(?:jarvis[, ]+)?(?:please\s+)?(?:launch|open|start|run)\s+(?:my\s+|the\s+)?(?P<name>.+?)(?:\s+(?:extension|app|plugin|tool))?\s*[.!?]?\s*$", re.I)


def extract_launch_target(utterance: str) -> Optional[str]:
    m = _LAUNCH.match(utterance or "")
    return m.group("name").strip().lower() if m else None


@dataclass
class LaunchResult:
    status: str            # running | tool-only | resource-only | needs-permission | not-found | ambiguous | disabled | incompatible | integrity-failed | unavailable | error | ran
    message: str
    ext_id: str = ""
    url: str = ""
    missing_permissions: List[str] = field(default_factory=list)
    candidates: List[str] = field(default_factory=list)
    output: Any = None


class Launcher:
    def __init__(self, store: Store, backends: Optional[Backends] = None, bus: Optional[EventBus] = None,
                 open_url: Optional[Callable[[str], Any]] = None):
        self.store, self.backends, self.bus, self.open_url = store, backends or Backends(), bus or EventBus(), open_url
        self._running: Dict[str, Any] = {}

    # ------------------------------------------------------------ lookup
    def _scored(self, query: str):
        q = query.lower().strip()
        scored = []
        for r in self.store.list():
            m = self.store.manifest(r["id"])
            name, words = r["name"].lower(), set(re.findall(r"\w+", r["name"].lower()))
            score = 0
            if q in (r["id"], name):
                score = 100
            elif q in [v.lower() for v in m.get("voiceCommands", [])]:
                score = 90
            elif q and q in name:
                score = 70
            elif q and set(re.findall(r"\w+", q)) <= words | set(re.findall(r"\w+", m.get("description", "").lower())):
                score = 40
            if score:
                scored.append((score, r))
        scored.sort(key=lambda x: (-x[0], x[1]["name"].lower()))
        return scored

    def find(self, query: str) -> List[dict]:
        return [r for _, r in self._scored(query)]

    def handle_utterance(self, text: str) -> Optional[LaunchResult]:
        target = extract_launch_target(text)
        return self.launch(target) if target else None

    # ------------------------------------------------------------ launch
    def launch(self, query_or_id: str) -> LaunchResult:
        rec = self.store.get(query_or_id)
        if rec is None:
            scored = self._scored(query_or_id)
            if not scored:
                return LaunchResult("not-found", "I couldn't find an extension called %r." % query_or_id)
            if len(scored) > 1 and scored[0][0] == scored[1][0] and scored[0][0] < 100:
                return LaunchResult("ambiguous", "More than one extension matches %r." % query_or_id, candidates=[r["name"] for _, r in scored[:5]])
            rec = scored[0][1]
        ext_id = rec["id"]
        if not rec["enabled"]:
            return LaunchResult("disabled", "%s is installed but disabled." % rec["name"], ext_id)
        manifest = self.store.manifest(ext_id)
        problems = self.store.compatibility(manifest)
        if problems:
            return LaunchResult("incompatible", "%s cannot run here: %s" % (rec["name"], "; ".join(problems)), ext_id)
        bad = self.store.verify(ext_id)
        if bad:
            self.store.log(ext_id, "error", "integrity check failed: %s" % bad[:3])
            return LaunchResult("integrity-failed", "%s's files were modified after installation, so I won't run it. Reinstall it from the original package." % rec["name"], ext_id)
        required = [p["id"] for p in manifest.get("permissions", []) if not p.get("optional")]
        missing = [p for p in required if p not in rec["granted"]]
        if missing:
            return LaunchResult("needs-permission", "%s needs your permission for: %s" % (rec["name"], ", ".join(missing)), ext_id, missing_permissions=missing)
        if ext_id in self._running:
            return LaunchResult("running", "%s is already running." % rec["name"], ext_id, url=getattr(self._running[ext_id], "url", ""))
        try:
            return self._start(rec, manifest)
        except Exception as exc:
            self.store.log(ext_id, "error", "launch failed: %s" % exc)
            return LaunchResult("error", "%s failed to start: %s" % (rec["name"], exc), ext_id)

    def _ctx(self, ext_id) -> ExtensionContext:
        return ExtensionContext(self.store, ext_id, self.backends, self.bus)

    def _start(self, rec: dict, manifest: dict) -> LaunchResult:
        ext_id, name = rec["id"], rec["name"]
        rt = manifest["entry"]["runtime"]
        d = self.store.ext_dir(ext_id)
        if rt == "js-sandbox":
            runtime = JsRuntime(str(d), manifest, self._ctx(ext_id))
            self._running[ext_id] = runtime
            hook = (manifest.get("hooks") or {}).get("onLaunch")
            if hook and hook in runtime.exports:
                runtime.invoke(hook, {})
            self.store.log(ext_id, "info", "launched (js-sandbox)")
            return LaunchResult("running", "%s is running." % name, ext_id)
        if rt == "html-ui":
            ui = UiServer(str(d), self._ctx(ext_id), manifest["entry"]["file"])
            url = ui.start()
            self._running[ext_id] = ui
            if self.open_url:
                self.open_url(url)
            self.store.log(ext_id, "info", "launched (html-ui)")
            return LaunchResult("running", "%s is open." % name, ext_id, url=url)
        if rt == "workflow":
            wf = json.loads((d / manifest["entry"]["file"]).read_text(encoding="utf-8"))
            ctx, g = self._ctx(ext_id), rec["granted"]
            handlers = {"ai": lambda s, v: ctx.call("ai.ask", {"prompt": s["prompt"], "options": {}}),
                        "notify": lambda s, v: ctx.call("notification.send", {"title": s.get("title", ""), "body": s.get("body", "")})}
            approved = {k for k, perm in (("ai", "ai.ask"), ("notifications", "notification.send")) if perm in g}
            run = Engine(handlers).run(wf, {"source": "extension:" + ext_id}, approved)
            self.store.log(ext_id, "info" if run.status == "success" else "error", "workflow %s: %s %s" % (run.id, run.status, run.error))
            return LaunchResult("ran" if run.status == "success" else "error", "%s finished: %s. %s" % (name, run.status, run.error), ext_id, output=run.variables)
        if rt == "declarative-http":
            return LaunchResult("tool-only", "%s provides tools for the assistant; it has no window to open." % name, ext_id)
        if rt == "resource":
            return LaunchResult("resource-only", "%s only contains documents or media." % name, ext_id)
        return LaunchResult("unavailable", "The %s runtime is not available in this release." % rt, ext_id)

    # ------------------------------------------------------------ tools (AI chat / automation)
    def call_tool(self, ext_id: str, tool: str, args: Optional[dict] = None) -> dict:
        rec = self.store.get(ext_id)
        if rec is None or not rec["enabled"]:
            return {"success": False, "error": "extension is not installed or is disabled"}
        manifest = self.store.manifest(ext_id)
        if tool not in {t["name"] for t in manifest.get("tools", [])}:
            return {"success": False, "error": "this extension has no tool named %r" % tool}
        rt = manifest["entry"]["runtime"]
        try:
            if rt == "declarative-http":
                if "network.http" not in rec["granted"]:
                    return {"success": False, "error": "network.http is not granted"}
                tools = {t.name: t for t in parse_tools(json.loads((self.store.ext_dir(ext_id) / manifest["entry"]["file"]).read_text(encoding="utf-8")))}
                kw = {k: v for k, v in (("resolver", self.backends.resolver), ("transport", self.backends.transport)) if v}
                return HttpExecutor(manifest["network"]["hosts"], confirm=self.backends.confirm, secrets=self.backends.secret, **kw).execute(tools[tool], args or {})
            if rt == "js-sandbox":
                if ext_id not in self._running:
                    res = self.launch(ext_id)
                    if res.status not in ("running",):
                        return {"success": False, "error": res.message}
                return {"success": True, "data": self._running[ext_id].invoke(tool, args or {}), "untrusted_content": True}
            return {"success": False, "error": "tools are not supported by the %s runtime" % rt}
        except Exception as exc:
            return {"success": False, "error": str(exc)[:300]}

    # ------------------------------------------------------------ state
    def running(self) -> List[str]:
        return [i for i, r in self._running.items() if not hasattr(r, "alive") or r.alive]

    def stop(self, ext_id: str) -> bool:
        r = self._running.pop(ext_id, None)
        if r is None:
            return False
        r.stop()
        self.store.log(ext_id, "info", "stopped")
        return True

    def stop_all(self) -> None:
        for i in list(self._running):
            self.stop(i)
