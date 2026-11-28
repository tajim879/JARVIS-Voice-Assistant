"""Application services: wires jarvis_core + jarvis_jsr into one object the GUI (or a CLI) drives.
Everything here is GUI-free and covered by automated tests; the Tk views in hub.py only call these methods."""
import json
import os
import platform
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from jarvis_core.ai.keystore import ChainedSecrets, EncryptedFileSecrets, EnvSecrets, MemorySecrets, SecretStore, keyring_available
from jarvis_core.ai.keystore import KeyringSecrets
from jarvis_core.ai.providers import ChatRequest, ProviderConfig, make_provider, validate_config
from jarvis_core.ai.router import AllProvidersFailed, Router, RouterSettings, explain
from jarvis_core.conversations import ConversationStore
from jarvis_core.devices import DeviceGateway, DeviceRegistry, PairingManager
from jarvis_core.memory import MemoryStore
from jarvis_core.notifications import DesktopBackend, NotificationCenter
from jarvis_core.personas import PersonaStore, build_system_prompt
from jarvis_core.speech import CommandLineEngine, VoiceSession, plan_speech
from jarvis_core.voicelab import VoiceProfileStore
from jarvis_core.workflow import Engine, WorkflowStore
from jarvis_jsr.host import Backends, EventBus
from jarvis_jsr.launcher import Launcher
from jarvis_jsr.store import Store as ExtensionStore


def current_platform() -> str:
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


class Services:
    def __init__(self, app_dir=None, passphrase: Optional[str] = None, secrets: Optional[SecretStore] = None,
                 notification_backends: Optional[list] = None, transport=None, available_runtimes=None,
                 confirm: Optional[Callable[[str, str, bool], bool]] = None, approve_pairing: Optional[Callable[[str, str, str], bool]] = None):
        self.base = Path(app_dir or os.environ.get("JARVIS_HOME") or (Path.home() / ".jarvis_part12"))
        self.base.mkdir(parents=True, exist_ok=True)
        self.transport = transport
        self.confirm = confirm
        self.approve_pairing = approve_pairing or (lambda name, plat, fp: False)
        self.select_files: Optional[Callable[[dict], List[str]]] = None       # the GUI sets this; None = capability unavailable
        self.personas = PersonaStore(self.base / "personas")
        self.memory = MemoryStore(str(self.base / "memory.db"))
        self.conversations = ConversationStore(str(self.base / "conversations.db"))
        self.notifications = NotificationCenter(str(self.base / "notifications.db"), backends=notification_backends if notification_backends is not None else [DesktopBackend()])
        self.workflows = WorkflowStore(str(self.base / "workflows.db"))
        self.voice_profiles = VoiceProfileStore(self.base / "voice")
        self.speech = VoiceSession(CommandLineEngine())
        self.secrets = secrets or self._choose_secrets(passphrase)
        self.bus = EventBus()
        self.extensions = ExtensionStore(self.base / "extensions", platform=current_platform(), available_runtimes=available_runtimes)
        self.launcher = Launcher(self.extensions, Backends(
            ask_ai=self._ext_ask, notify=self._ext_notify, speak=self._ext_speak, user_memory_search=self._ext_mem_search,
            user_memory_add=self._ext_mem_add, device_info=self._device_info, confirm=lambda t, d, r: bool(self.confirm and self.confirm(t, d, r)),
            secret=self.secrets.get, select_files=lambda o: self.select_files(o) if self.select_files else (_ for _ in ()).throw(RuntimeError("no file picker")),
            start_workflow=self._ext_workflow), self.bus, open_url=webbrowser.open)
        self.devices = DeviceRegistry(self.base / "devices.json")
        self.pairing = PairingManager(self.devices, lambda n, p, fp: self.approve_pairing(n, p, fp))
        self.gateway = DeviceGateway(self.devices, self.pairing, notify=self._device_notify, task=self._device_task, info=self._host_info,
                                     on_event=lambda kind, d: self.notifications.post(kind, d.get("name", "Device") + (" connected" if kind == "device_connected" else " disconnected"),
                                                                                       source="devices", deep_link="jarvis://devices"))
        self._provider_file = self.base / "providers.json"
        self._settings_file = self.base / "router.json"
        self.router = self._build_router()
        self.task_handler: Optional[Callable[[dict, dict], Any]] = None

    # ------------------------------------------------------------ secrets
    def _choose_secrets(self, passphrase: Optional[str]) -> SecretStore:
        stores: List[SecretStore] = [EnvSecrets()]
        if keyring_available():
            stores.append(KeyringSecrets())
        elif passphrase:
            stores.append(EncryptedFileSecrets(self.base / "secrets.enc", passphrase))
        else:
            stores.append(MemorySecrets())             # keys last for this session only; the Security screen says so
        return ChainedSecrets(stores)

    def secret_storage_report(self) -> Dict[str, Any]:
        persistent = any(s.name != "memory (not persisted)" for s in self.secrets.stores) if isinstance(self.secrets, ChainedSecrets) else self.secrets.name != "memory (not persisted)"
        return {"backend": self.secrets.name, "secure": self.secrets.secure, "persistent": persistent,
                "warning": "" if persistent else "No keyring or passphrase is configured: API keys are kept in memory only and must be re-entered next time."}

    # ------------------------------------------------------------ providers + router
    def _load_providers(self) -> List[dict]:
        try:
            return json.loads(self._provider_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return []

    def _save_providers(self, items: List[dict]) -> None:
        tmp = self._provider_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2), encoding="utf-8")
        os.replace(tmp, self._provider_file)

    def _router_settings(self) -> RouterSettings:
        try:
            return RouterSettings(**json.loads(self._settings_file.read_text(encoding="utf-8")))
        except (FileNotFoundError, ValueError, TypeError):
            return RouterSettings()

    def _build_router(self) -> Router:
        provs = {}
        for d in self._load_providers():
            try:
                cfg = ProviderConfig(**d)
                provs[cfg.id] = make_provider(cfg, self.secrets, self.transport)
            except (TypeError, ValueError):
                continue
        return Router(provs, self._router_settings())

    def add_provider(self, cfg: Dict[str, Any], api_key: Optional[str] = None) -> None:
        pc = ProviderConfig(**cfg)
        problems = validate_config(pc)
        if problems:
            raise ValueError("; ".join(problems))
        if api_key:
            pc.api_key_ref = pc.api_key_ref or ("provider-" + pc.id)
            self.secrets.set(pc.api_key_ref, api_key)
        items = [d for d in self._load_providers() if d["id"] != pc.id] + [pc.__dict__]
        self._save_providers(items)
        self.router = self._build_router()

    def remove_provider(self, pid: str, delete_key: bool = True) -> None:
        items = self._load_providers()
        gone = [d for d in items if d["id"] == pid]
        self._save_providers([d for d in items if d["id"] != pid])
        if delete_key and gone and gone[0].get("api_key_ref"):
            self.secrets.delete(gone[0]["api_key_ref"])
        self.router = self._build_router()

    def configure_router(self, **changes) -> None:
        s = dict(self._router_settings().__dict__)
        unknown = set(changes) - set(s)
        if unknown:
            raise ValueError("unknown router setting(s): %s" % ", ".join(sorted(unknown)))
        if changes.get("cost_preference", s["cost_preference"]) not in ("quality", "balanced", "low"):
            raise ValueError("cost_preference must be quality, balanced or low")
        s.update(changes)
        self._settings_file.write_text(json.dumps(s), encoding="utf-8")
        self.router = self._build_router()

    def test_provider(self, pid: str) -> Tuple[bool, str]:
        return self.router.check_health(pid)

    # ------------------------------------------------------------ chat
    def chat(self, text: str, conversation_id: Optional[str] = None, private: bool = False) -> Dict[str, Any]:
        """One conversational turn: persona prompt + memory (privacy-filtered) + routed AI call + history."""
        p = self.personas.active()
        cid = conversation_id or self.conversations.create(text[:40] or "Chat", p.id, p.name, private)
        private = private or self.conversations.is_private(cid)
        probe = ChatRequest([{"role": "user", "content": text}], task="chat", private=private)
        try:
            pool, _ = self.router.candidates(probe)
        except AllProvidersFailed:
            pool = []
        all_local = bool(pool) and all(pr.is_local for pr in pool)
        mem = self.memory.relevant_context(text, for_cloud=not all_local)       # one cloud-capable candidate => cloud-safe context for ALL
        system = build_system_prompt(p, memory_context=mem)
        self.conversations.add(cid, "user", text)
        req = ChatRequest(self.conversations.context(cid, system), task="chat", private=private, model=p.model or None)
        if p.provider and p.provider in self.router.providers:
            self.router.settings.task_preferences = dict(self.router.settings.task_preferences, chat=p.provider)
        try:
            res = self.router.chat(req)
        except AllProvidersFailed as exc:
            return {"ok": False, "error": str(exc), "conversation_id": cid}
        self.conversations.add(cid, "assistant", res.text, res.provider_id, res.model, res.usage.get("input_tokens"), res.usage.get("output_tokens"))
        return {"ok": True, "reply": res.text, "conversation_id": cid, "provider": res.provider_id, "model": res.model, "usage": res.usage,
                "local": self.router.providers[res.provider_id].is_local}

    # ------------------------------------------------------------ extension backends
    def _ext_ask(self, prompt: str, options: dict, ext_id: str) -> str:
        return self.router.chat(ChatRequest([{"role": "user", "content": prompt}], task="extension", max_tokens=int(min(options.get("maxTokens", 512), 2048)))).text

    def _ext_notify(self, n: dict) -> Any:
        return self.notifications.post("extension_message", n["title"], n.get("body", ""), source=n.get("source", "extension"), deep_link="jarvis://extensions")

    def _ext_speak(self, text: str, options: dict) -> None:
        threading.Thread(target=lambda: self.speech.engine.speak(plan_speech(text)), daemon=True).start()

    def _ext_mem_search(self, query: str, limit: int) -> list:
        return [m["content"] for m in self.memory.search(query, limit, include_sensitive=False)]

    def _ext_mem_add(self, text: str, meta: dict) -> int:
        return self.memory.add(text, category="extension", source=meta.get("source", "extension"))

    def _ext_workflow(self, wf_id: str, variables: dict) -> dict:
        wf = self.workflows.get(wf_id)
        if wf is None or not wf.get("enabled", True):
            raise ValueError("workflow not found or disabled")
        raise PermissionError("starting workflows from extensions requires approving the workflow's permission review in the Automation screen")

    def _device_info(self) -> dict:
        return {"platform": current_platform(), "python": platform.python_version()}

    def _host_info(self) -> dict:
        return {"jarvis_version": "12.0.0", "platform": current_platform(), "runtimes": sorted(self.extensions.available_runtimes),
                "extensions": [{"id": e["id"], "version": e["version"], "enabled": e["enabled"]} for e in self.extensions.list()]}

    def _device_notify(self, device: dict, body: dict) -> dict:
        n = self.notifications.post("background_task", str(body.get("title", ""))[:120] or "Message from " + device["name"],
                                    str(body.get("body", ""))[:500], source="device:" + device["id"], deep_link="jarvis://devices")
        return {"id": n["id"], "delivery": n["delivery"]}

    def _device_task(self, device: dict, body: dict) -> dict:
        if self.task_handler is None:
            raise ValueError("task sharing needs a task handler")
        return self.task_handler(device, body)

    # ------------------------------------------------------------ overview
    def overview(self) -> Dict[str, Any]:
        persona = self.personas.active()
        unread = self.notifications.unread_count()
        return {"persona": persona.name, "providers": self.router.status(), "unread_notifications": unread.get("total", 0),
                "extensions": len(self.extensions.list()), "running_extensions": len(self.launcher.running()),
                "devices": len(self.devices.list()), "memory": self.memory.stats(), "workflows": len(self.workflows.list()),
                "secrets": self.secret_storage_report(), "dnd": self.notifications.dnd_active()}

    def shutdown(self) -> None:
        self.launcher.stop_all()
