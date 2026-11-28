"""HTTPS agent server. Wire-compatible with the Part 11 agent / Android PhoneLink:

  GET  /ping                                 (no auth)
  POST /info /run /open /files/list /files/read /files/write      (header X-Jarvis-Token)

Differences from Part 11 (all fixes from the audit):
  * TLS handshake runs in the worker thread with a socket timeout  -> a stalled client can no longer freeze the agent (A-21)
  * command policy (policy.py) instead of one regex                  -> A-01
  * optional approval on this PC for risky commands                  -> A-01 / A-11
  * rejects non-private client addresses, optional bind to LAN IP    -> A-07
  * kills the whole process tree on timeout                          -> A-19
  * per-IP lockout after repeated bad tokens, persistent audit log
"""
import hmac
import ipaddress
import json
import os
import platform
import re
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import webbrowser
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Dict, Optional

from . import VERSION
from .audit import AuditLog
from .config import Store, lan_ip
from .policy import ALLOW, CONFIRM, DENY, classify

MAX_BODY = 1_000_000
MAX_READ = 200_000
REQUEST_TIMEOUT = 15
SHELL_NAMES = {"cmd", "powershell", "pwsh", "wscript", "cscript", "mshta", "regedit", "bash", "sh", "terminal"}

Approver = Callable[[Dict], bool]


def is_private_address(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
        if getattr(a, "ipv4_mapped", None):
            a = a.ipv4_mapped
        return a.is_private or a.is_loopback or a.is_link_local
    except ValueError:
        return False


def kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


class AgentServer:
    def __init__(self, store: Store, audit: AuditLog, approver: Optional[Approver] = None, gateway=None):
        self.store = store
        self.audit = audit
        self.approver = approver
        self.gateway = gateway          # jarvis_core.devices.DeviceGateway for the authenticated /v2 device routes
        self.settings: Dict = {}
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.host = ""
        self.port = 0
        self._fails: Dict[str, deque] = defaultdict(lambda: deque(maxlen=20))

    # ------------------------------------------------------------ lifecycle
    @property
    def running(self) -> bool:
        return self.httpd is not None

    def bind_host(self) -> str:
        bind = str(self.settings.get("bind", "lan"))
        if bind == "all":
            return "0.0.0.0"
        if bind == "lan":
            ip = lan_ip()
            return ip if ip and not ip.startswith("127.") else "0.0.0.0"
        return bind

    def start(self) -> str:
        if self.running:
            return self.pairing()
        self.settings = self.store.load()
        root = Path(self.settings["root"]).expanduser()
        root.mkdir(parents=True, exist_ok=True)
        self.store.ensure_certificate()
        self.host = self.bind_host()
        self.port = int(self.settings["port"])
        agent = self

        class Handler(_Handler):
            owner = agent

        httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        httpd.daemon_threads = True
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(self.store.cert_file), str(self.store.key_file))
        # handshake happens lazily in the worker thread (not in the accept loop)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)
        httpd.handle_error = lambda request, client_address: None   # TLS noise from scanners is not an error
        self.httpd = httpd
        self.port = httpd.server_address[1]
        self.thread = threading.Thread(target=httpd.serve_forever, name="jarvis-agent", daemon=True)
        self.thread.start()
        self.audit.log("start", "listening on %s:%d, workspace %s" % (self.host, self.port, root))
        return self.pairing()

    def stop(self) -> None:
        httpd, self.httpd = self.httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
            self.audit.log("stop", "agent stopped")

    def pairing(self) -> str:
        host = self.host if self.host not in ("0.0.0.0", "") else lan_ip()
        return self.store.pairing_code(host, self.port)

    # ------------------------------------------------------------ helpers used by the handler
    def safe_path(self, relative: str) -> Path:
        root = Path(self.settings["root"]).expanduser().resolve()
        rel = (relative or ".").replace("\\", "/").lstrip("/")
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            raise ValueError("path is outside the workspace")
        return target

    def locked_out(self, ip: str) -> bool:
        now = time.time()
        q = self._fails[ip]
        return len([t for t in q if now - t < 60]) >= 10

    def note_failure(self, ip: str) -> None:
        self._fails[ip].append(time.time())

    def ask(self, action: str, detail: str, reason: str, level: str) -> bool:
        if self.approver is None:
            return False
        try:
            return bool(self.approver({"action": action, "detail": detail, "reason": reason, "level": level}))
        except Exception:
            return False


class _Handler(BaseHTTPRequestHandler):
    owner: AgentServer = None   # set per server
    timeout = REQUEST_TIMEOUT
    server_version = "JarvisDesktop/" + VERSION

    def log_message(self, fmt, *args):
        pass

    def handle(self):
        ip = self.client_address[0]
        if self.owner.settings.get("private_only", True) and not is_private_address(ip):
            self.owner.audit.log("rejected", "non-private client address", ip=ip)
            return
        try:
            super().handle()
        except (ssl.SSLError, socket.timeout, ConnectionError, OSError):
            pass

    def _send(self, code: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorised(self) -> bool:
        ip = self.client_address[0]
        if self.owner.locked_out(ip):
            self._send(429, {"ok": False, "error": "too many wrong tokens; wait a minute"})
            return False
        supplied = self.headers.get("X-Jarvis-Token", "")
        if hmac.compare_digest(supplied.encode(), str(self.owner.settings["token"]).encode()):
            return True
        self.owner.note_failure(ip)
        self.owner.audit.log("auth-failed", "wrong token", ip=ip)
        time.sleep(0.6)
        self._send(401, {"ok": False, "error": "bad token"})
        return False

    def _v2(self, method: str):
        """Authenticated device routes (jarvis_core.devices). Pairing is the only unauthenticated one and needs a live pairing code."""
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length < 0 or length > MAX_BODY:
            self._send(413, {"ok": False, "error": "request too large"})
            return
        body = self.rfile.read(length) if length else b""
        if self.owner.gateway is None:
            self._send(404, {"ok": False, "error": "device pairing is not enabled"})
            return
        status, payload = self.owner.gateway.handle(method, self.path, dict(self.headers.items()), body, self.client_address[0])
        if status in (401, 403, 429):
            self.owner.audit.log("v2-denied", "%s %s -> %d %s" % (method, self.path, status, payload.get("error", "")), ip=self.client_address[0])
        self._send(status, payload)

    def do_GET(self):
        if self.path.startswith("/v2/"):
            return self._v2("GET")
        if self.path == "/ping":
            self._send(200, {"ok": True, "agent": "JARVIS PC Agent", "version": VERSION})
        else:
            self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if self.path.startswith("/v2/"):
            return self._v2("POST")
        if not self.owner.settings.get("legacy_token_enabled", True):
            self._send(410, {"ok": False, "error": "the shared-token protocol is disabled; pair this device instead"})
            return
        if not self._authorised():
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length < 0 or length > MAX_BODY:
                self._send(413, {"ok": False, "error": "request too large"})
                return
            raw = self.rfile.read(length).decode("utf-8") if length else ""
            body = json.loads(raw) if raw.strip() else {}
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            routes = {"/info": self.r_info, "/run": self.r_run, "/open": self.r_open,
                      "/files/list": self.r_list, "/files/read": self.r_read, "/files/write": self.r_write}
            route = routes.get(self.path)
            if route is None:
                self._send(404, {"ok": False, "error": "not found"})
                return
            self._send(200, route(body))
        except Exception as exc:
            self._send(400, {"ok": False, "error": str(exc)[:300]})

    # ------------------------------------------------------------ routes
    def r_info(self, body):
        s = self.owner.settings
        return {"ok": True, "name": socket.gethostname(), "system": platform.platform(),
                "python": platform.python_version(), "workspace": str(Path(s["root"]).expanduser()),
                "agent_version": VERSION, "unsafe_mode": bool(s.get("unsafe"))}

    def r_run(self, body):
        o = self.owner
        cmd = str(body.get("cmd", "")).strip()
        if not cmd:
            raise ValueError("empty command")
        level, reason = classify(cmd)
        unsafe = bool(o.settings.get("unsafe"))
        if level == DENY and not unsafe:
            o.audit.log("blocked", cmd, reason=reason, ip=self.client_address[0])
            raise ValueError("blocked by the agent: %s (start with unsafe mode to allow)" % reason)
        if level == CONFIRM and not unsafe and o.settings.get("confirm_mode", "ask") == "ask":
            if not o.ask("Run a command", cmd, reason, level):
                o.audit.log("denied", cmd, reason=reason, ip=self.client_address[0])
                raise ValueError("not approved on the PC: %s" % reason)
            o.audit.log("approved", cmd, reason=reason)
        cwd = o.safe_path(str(body.get("cwd", "") or "."))
        timeout = max(1, min(int(body.get("timeout", 40)), 120))
        o.audit.log("run", cmd, cwd=cwd, verdict=level)
        kwargs = dict(shell=True, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      text=True, encoding="utf-8", errors="replace")
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
        try:
            out, err = proc.communicate(timeout=timeout)
            return {"ok": True, "code": proc.returncode, "stdout": out[-8000:], "stderr": err[-4000:]}
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            return {"ok": True, "code": 124, "stdout": "", "stderr": "timed out after %d seconds" % timeout}

    def r_open(self, body):
        o = self.owner
        target = str(body.get("target", "")).strip()
        o.audit.log("open", target)
        if target.lower().startswith(("https://", "http://")):
            webbrowser.open(target)
            return {"ok": True, "message": "opened in the browser"}
        if re.fullmatch(r"[A-Za-z0-9 ._-]{1,40}", target) and "/" not in target and "\\" not in target:
            if os.name == "nt":
                if target.lower().removesuffix(".exe") in SHELL_NAMES and not o.settings.get("unsafe"):
                    raise ValueError("opening a shell is blocked")
                subprocess.Popen(["cmd", "/c", "start", "", target])
                return {"ok": True, "message": "started " + target}
        path = o.safe_path(target)
        if not path.exists():
            raise ValueError("nothing named that in the workspace")
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return {"ok": True, "message": "opened " + path.name}

    def r_list(self, body):
        folder = self.owner.safe_path(str(body.get("path", ".")))
        if not folder.is_dir():
            raise ValueError("not a folder")
        items = []
        for entry in sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))[:300]:
            items.append({"name": entry.name, "type": "file" if entry.is_file() else "dir",
                          "size": entry.stat().st_size if entry.is_file() else 0})
        return {"ok": True, "path": str(folder), "items": items}

    def r_read(self, body):
        path = self.owner.safe_path(str(body.get("path", "")))
        if not path.is_file():
            raise ValueError("file not found")
        text = path.read_text(encoding="utf-8", errors="replace")
        self.owner.audit.log("read", path)
        return {"ok": True, "path": str(path), "content": text[:MAX_READ], "truncated": len(text) > MAX_READ}

    def r_write(self, body):
        path = self.owner.safe_path(str(body.get("path", "")))
        content = str(body.get("content", ""))
        if len(content.encode("utf-8")) > MAX_BODY:
            raise ValueError("content too large")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        self.owner.audit.log("write", path, bytes=len(content.encode("utf-8")))
        return {"ok": True, "path": str(path), "bytes": len(content.encode("utf-8"))}
