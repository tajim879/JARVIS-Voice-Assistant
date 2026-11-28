"""GUI-independent controller: owns the server, settings and the approval bridge.
The Tkinter GUI is a thin view over this class, so all behaviour here is testable without a display."""
import itertools
import queue
import threading
from typing import Dict, Optional

from .audit import AuditLog
from .config import Store, lan_ip
from .server import AgentServer


class ApprovalBridge:
    """Thread-safe hand-off: server worker thread asks, UI thread answers (or the request times out = deny)."""

    class Pending:
        def __init__(self, pid: int, info: Dict):
            self.id = pid
            self.info = info
            self.event = threading.Event()
            self.allowed = False

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self.queue: "queue.Queue[ApprovalBridge.Pending]" = queue.Queue()
        self._ids = itertools.count(1)
        self._open: Dict[int, "ApprovalBridge.Pending"] = {}
        self._lock = threading.Lock()

    def request(self, info: Dict) -> bool:
        p = ApprovalBridge.Pending(next(self._ids), info)
        with self._lock:
            self._open[p.id] = p
        self.queue.put(p)
        answered = p.event.wait(self.timeout)
        with self._lock:
            self._open.pop(p.id, None)
        return bool(p.allowed) if answered else False

    def next_pending(self) -> Optional["ApprovalBridge.Pending"]:
        try:
            return self.queue.get_nowait()
        except queue.Empty:
            return None

    def resolve(self, pid: int, allowed: bool) -> None:
        with self._lock:
            p = self._open.get(pid)
        if p is not None:
            p.allowed = allowed
            p.event.set()


class Controller:
    def __init__(self, store: Optional[Store] = None, use_approvals: bool = True, gateway=None):
        self.store = store or Store()
        self.audit = AuditLog(self.store.audit_file)
        settings = self.store.load()
        self.bridge = ApprovalBridge(float(settings.get("approval_timeout", 30)))
        self.server = AgentServer(self.store, self.audit, self.bridge.request if use_approvals else None, gateway=gateway)

    def start(self) -> str:
        return self.server.start()

    def stop(self) -> None:
        self.server.stop()

    @property
    def running(self) -> bool:
        return self.server.running

    def status(self) -> Dict:
        s = self.store.load()
        return {"running": self.running, "host": self.server.host or lan_ip(), "port": self.server.port or s["port"],
                "workspace": s["root"], "unsafe": s["unsafe"], "confirm_mode": s["confirm_mode"],
                "private_only": s["private_only"], "bind": s["bind"]}

    def update_settings(self, **changes) -> None:
        """Settings are read when the server starts; the GUI restarts the server after a change."""
        self.store.update(**changes)

    def new_token(self) -> str:
        was = self.running
        if was:
            self.stop()
        token = self.store.new_token()
        self.audit.log("token", "new token created; the phone must be paired again")
        if was:
            self.start()
        return token

    def reset_certificate(self) -> None:
        was = self.running
        if was:
            self.stop()
        self.store.reset_certificate()
        self.audit.log("certificate", "certificate reset; the phone must be paired again")
        if was:
            self.start()
