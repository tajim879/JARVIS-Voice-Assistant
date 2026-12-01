#!/usr/bin/env python3
"""
JARVIS PC Agent  -  lets the JARVIS Android app control this PC over your local Wi-Fi (Phone Link).

 * Runs a small HTTPS server (self-signed certificate) on your local network.
 * The phone must know the secret TOKEN and the certificate FINGERPRINT (printed as a pairing code).
 * Files are only readable/writable inside the WORKSPACE folder; commands run inside it.
 * The phone asks you to Allow every command before it is sent (Security setting in the app).

Part 12 (v2.0.0) adds:
 * a window (GUI) that shows a 6-digit pairing code. Type that code in the app (Settings > PC Control).
 * automatic start with the PC and a --minimized background mode;
 * two-way control: the PC can send messages / questions to the phone, the phone controls the PC;
 * .jva plugin files (games, high level coding, tools) loaded automatically from the plugins folder.

Usage:
    python jarvis_pc_agent.py                  (or double-click JARVIS-PC-Agent.exe)
    python jarvis_pc_agent.py --port 8765 --root C:\\Users\\me\\JarvisWorkspace
Options:
    --unsafe      also allow commands that are normally blocked (format, rm -rf /, shutdown ...). Not recommended.
    --new-token   create a new secret token (the phone must be paired again)
Requires: Python 3.9+ and, only to create the certificate the first time, the "cryptography" package
          (pip install cryptography). The .exe build already contains it.
"""
import argparse
import random
import threading
import itertools
import hashlib
import hmac
import json
import os
import platform
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "2.0.0"
APP_DIR = Path.home() / ".jarvis_pc_agent"
CERT_FILE = APP_DIR / "cert.pem"
KEY_FILE = APP_DIR / "key.pem"
CONFIG_FILE = APP_DIR / "config.json"
PAIRING_FILE = APP_DIR / "pairing.txt"
DISCOVERY_PORT = 8766
PLUGIN_EXT = ".jva"

MAX_BODY = 1_000_000
MAX_READ = 200_000

# Always blocked unless --unsafe (the phone also asks you first).
BLOCKED = re.compile(
    r"(?i)(\bformat\s+[a-z]:|\brm\s+-rf\s+(/|~|\*)|\bdel\s+/[sq]\s+.*[a-z]:\\|\brd\s+/s\s+/q\s+[a-z]:\\|\bmkfs\b|"
    r"\bdd\s+if=|:\(\)\s*\{|\bshutdown\b|\breboot\b|\bdiskpart\b|\breg\s+delete\s+hk|"
    r"remove-item\s+.*-recurse.*[a-z]:\\|\bcipher\s*/w)"
)

STATE = {
    "token": "", "code": "", "root": Path.home() / "JarvisWorkspace", "unsafe": False, "port": 8765,
    "fp": "", "last_phone": "", "last_phone_at": 0.0, "fails": 0, "locked_until": 0.0,
}
OUTBOX = []                      # messages for the phone: {"id","kind","text"}
OUTBOX_COND = threading.Condition()
REPLIES = []                     # answers that came back from the phone
LISTENERS = []                   # GUI callbacks
_ids = itertools.count(1)


def log(message: str) -> None:
    print(time.strftime("%H:%M:%S ") + message, flush=True)


# ----------------------------------------------------------------------------- setup

def load_config(force_new: bool) -> dict:
    """Secret token (never shown) + the 6-digit code that the phone user types."""
    APP_DIR.mkdir(parents=True, exist_ok=True)
    cfg = {}
    if CONFIG_FILE.exists() and not force_new:
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    changed = False
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(18)
        changed = True
    if not re.fullmatch(r"\d{6}", str(cfg.get("code", ""))):
        cfg["code"] = "%06d" % random.SystemRandom().randrange(0, 1_000_000)
        changed = True
    if changed or force_new:
        CONFIG_FILE.write_text(json.dumps(cfg), encoding="utf-8")
    return cfg


def ensure_certificate() -> None:
    if CERT_FILE.exists() and KEY_FILE.exists():
        return
    APP_DIR.mkdir(parents=True, exist_ok=True)
    try:
        import datetime
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS-PC-Agent")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .sign(key, hashes.SHA256())
        )
        KEY_FILE.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        )
        CERT_FILE.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        return
    except ImportError:
        pass
    # Fallback: the openssl command line tool.
    try:
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(KEY_FILE),
             "-out", str(CERT_FILE), "-days", "3650", "-subj", "/CN=JARVIS-PC-Agent"],
            check=True, capture_output=True,
        )
    except Exception:
        print("Cannot create the certificate. Run:  pip install cryptography   and start the agent again.")
        raise SystemExit(1)


def fingerprint() -> str:
    der = ssl.PEM_cert_to_DER_cert(CERT_FILE.read_text(encoding="ascii"))
    return hashlib.sha256(der).hexdigest()


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no packet is sent
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return socket.gethostbyname(socket.gethostname())


# ----------------------------------------------------------------------------- helpers

def safe_path(relative: str) -> Path:
    root = STATE["root"].resolve()
    rel = (relative or ".").replace("\\", "/").lstrip("/")
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise ValueError("path is outside the workspace")
    return target


def open_on_pc(target: str) -> str:
    target = (target or "").strip()
    if target.lower().startswith(("https://", "http://")):
        webbrowser.open(target)
        return "opened in the browser"
    if re.fullmatch(r"[A-Za-z0-9 ._-]{1,40}", target) and "/" not in target and "\\" not in target:
        if os.name == "nt":
            subprocess.Popen(["cmd", "/c", "start", "", target])
            return "started " + target
    path = safe_path(target)
    if not path.exists():
        raise ValueError("nothing named that in the workspace")
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])
    return "opened " + path.name



# ----------------------------------------------------------------------------- two-way queue

def emit(event: str, data=None) -> None:
    for fn in list(LISTENERS):
        try:
            fn(event, data)
        except Exception:
            pass


def send_to_phone(text: str, kind: str = "notify") -> int:
    """PC -> phone. kind 'notify' shows a notification, 'ask' asks Jarvis on the phone and the answer comes back."""
    item = {"id": next(_ids), "kind": kind, "text": text[:4000]}
    with OUTBOX_COND:
        OUTBOX.append(item)
        del OUTBOX[:-50]
        OUTBOX_COND.notify_all()
    emit("sent", item)
    return item["id"]


def proof(code: str, fp: str, nonce: str) -> str:
    return hmac.new(code.encode(), (fp + nonce).encode(), hashlib.sha256).hexdigest()


# ----------------------------------------------------------------------------- discovery (UDP)

def discovery_loop() -> None:
    """Answers 'JARVIS_DISCOVER|nonce' broadcasts from the phone. The reply carries NO secret: only the
    certificate fingerprint plus an HMAC that proves this PC knows the 6-digit code."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", DISCOVERY_PORT))
    except OSError as exc:
        log("discovery port busy: %s" % exc)
        return
    while True:
        try:
            data, addr = sock.recvfrom(512)
            parts = data.decode("utf-8", "ignore").strip().split("|")
            if len(parts) != 2 or parts[0] != "JARVIS_DISCOVER" or not (4 <= len(parts[1]) <= 64):
                continue
            reply = {
                "agent": "JARVIS PC Agent", "name": socket.gethostname(), "port": STATE["port"],
                "fp": STATE["fp"], "proof": proof(STATE["code"], STATE["fp"], parts[1]),
            }
            sock.sendto(json.dumps(reply).encode(), addr)
        except Exception:
            time.sleep(0.2)


# ----------------------------------------------------------------------------- .jva plugins

def plugin_dir() -> Path:
    folder = STATE["root"] / "plugins"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def load_plugins() -> list:
    """A .jva file is JSON: {"jva":1,"id","name","category","description","instructions",
    "tools":[...],"html":"...","python":"..."}. Every file in <workspace>/plugins is plugged in automatically."""
    found = []
    for path in sorted(plugin_dir().glob("*" + PLUGIN_EXT)):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(doc, dict) or int(doc.get("jva", 0)) < 1:
                raise ValueError("missing \"jva\": 1")
            pid = re.sub(r"[^a-z0-9_-]", "", str(doc.get("id") or path.stem).lower())[:40] or path.stem
            found.append({
                "id": pid, "name": str(doc.get("name", pid))[:60], "category": str(doc.get("category", "tools"))[:20],
                "description": str(doc.get("description", ""))[:300],
                "instructions": str(doc.get("instructions", ""))[:4000],
                "has_html": bool(doc.get("html")), "has_python": bool(doc.get("python")),
                "tools": doc.get("tools", []) if isinstance(doc.get("tools", []), list) else [],
                "file": path.name,
            })
        except Exception as exc:
            log("plugin %s ignored: %s" % (path.name, exc))
    return found


def run_plugin(pid: str) -> str:
    for path in plugin_dir().glob("*" + PLUGIN_EXT):
        doc = json.loads(path.read_text(encoding="utf-8"))
        cur = re.sub(r"[^a-z0-9_-]", "", str(doc.get("id") or path.stem).lower())[:40] or path.stem
        if cur != pid:
            continue
        run_dir = STATE["root"] / "plugin_run" / pid
        run_dir.mkdir(parents=True, exist_ok=True)
        if doc.get("html"):
            page = run_dir / "index.html"
            page.write_text(str(doc["html"]), encoding="utf-8")
            webbrowser.open(page.as_uri())
            return "opened %s in the browser" % doc.get("name", pid)
        if doc.get("python"):
            script = run_dir / "main.py"
            script.write_text(str(doc["python"]), encoding="utf-8")
            subprocess.Popen([sys.executable if not getattr(sys, "frozen", False) else "python", str(script)], cwd=str(run_dir))
            return "started %s" % doc.get("name", pid)
        raise ValueError("this plugin has nothing to run (it only adds instructions/tools)")
    raise ValueError("plugin not found")


# ----------------------------------------------------------------------------- auto start

def exe_command() -> list:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve())]


def autostart_enabled() -> bool:
    try:
        if os.name == "nt":
            import winreg  # type: ignore
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                winreg.QueryValueEx(key, "JARVIS PC Agent")
                return True
        if sys.platform == "darwin":
            return (Path.home() / "Library/LaunchAgents/com.jarvis.pcagent.plist").exists()
        return (Path.home() / ".config/autostart/jarvis-pc-agent.desktop").exists()
    except Exception:
        return False


def set_autostart(enable: bool) -> None:
    cmd = exe_command() + ["--minimized"]
    quoted = " ".join('"%s"' % c for c in cmd)
    if os.name == "nt":
        import winreg  # type: ignore
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            if enable:
                winreg.SetValueEx(key, "JARVIS PC Agent", 0, winreg.REG_SZ, quoted)
            else:
                try:
                    winreg.DeleteValue(key, "JARVIS PC Agent")
                except FileNotFoundError:
                    pass
    elif sys.platform == "darwin":
        plist = Path.home() / "Library/LaunchAgents/com.jarvis.pcagent.plist"
        if enable:
            args = "".join("<string>%s</string>" % c for c in cmd)
            plist.parent.mkdir(parents=True, exist_ok=True)
            plist.write_text('<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>Label</key>'
                             '<string>com.jarvis.pcagent</string><key>ProgramArguments</key><array>%s</array>'
                             '<key>RunAtLoad</key><true/></dict></plist>' % args, encoding="utf-8")
        elif plist.exists():
            plist.unlink()
    else:
        desk = Path.home() / ".config/autostart/jarvis-pc-agent.desktop"
        if enable:
            desk.parent.mkdir(parents=True, exist_ok=True)
            desk.write_text("[Desktop Entry]\nType=Application\nName=JARVIS PC Agent\nExec=%s\n" % quoted, encoding="utf-8")
        elif desk.exists():
            desk.unlink()


# ----------------------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    server_version = "JarvisPCAgent/" + VERSION

    def log_message(self, fmt, *args):  # quiet default logging
        pass

    def _send(self, code: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorised(self) -> bool:
        supplied = self.headers.get("X-Jarvis-Token", "")
        if hmac.compare_digest(supplied.encode(), STATE["token"].encode()):
            return True
        time.sleep(0.6)  # slow down guessing
        log("rejected a request with a wrong token from " + self.client_address[0])
        self._send(401, {"ok": False, "error": "bad token"})
        return False

    def do_GET(self):
        if self.path == "/ping":
            self._send(200, {"ok": True, "agent": "JARVIS PC Agent", "version": VERSION, "name": socket.gethostname()})
        else:
            self._send(404, {"ok": False, "error": "not found"})

    def r_pair(self, body):
        """Phone sends the 6-digit code over the pinned HTTPS channel and receives the secret token."""
        now = time.time()
        if now < STATE["locked_until"]:
            raise ValueError("too many wrong codes, try again in a few minutes")
        if hmac.compare_digest(str(body.get("code", "")).encode(), STATE["code"].encode()):
            STATE["fails"] = 0
            log("a phone paired successfully")
            emit("paired", self.client_address[0])
            return {"ok": True, "token": STATE["token"], "name": socket.gethostname()}
        STATE["fails"] += 1
        if STATE["fails"] >= 5:
            STATE["fails"], STATE["locked_until"] = 0, now + 300
            log("pairing locked for 5 minutes (5 wrong codes)")
        time.sleep(0.8)
        raise ValueError("wrong code")

    def do_POST(self):
        if self.path == "/pair":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(min(length, 2000)).decode("utf-8") or "{}") if length else {}
                self._send(200, self.r_pair(body))
            except Exception as exc:
                self._send(400, {"ok": False, "error": str(exc)[:200]})
            return
        if not self._authorised():
            return
        STATE["last_phone"], STATE["last_phone_at"] = self.client_address[0], time.time()
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > MAX_BODY:
                self._send(413, {"ok": False, "error": "request too large"})
                return
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length else {}
            routes = {
                "/info": self.r_info, "/run": self.r_run, "/open": self.r_open,
                "/files/list": self.r_list, "/files/read": self.r_read, "/files/write": self.r_write,
                "/poll": self.r_poll, "/reply": self.r_reply,
                "/plugins/list": self.r_plugins, "/plugins/run": self.r_plugin_run, "/plugins/add": self.r_plugin_add,
                "/plugins/get": self.r_plugin_get,
            }
            route = routes.get(self.path)
            if route is None:
                self._send(404, {"ok": False, "error": "not found"})
                return
            self._send(200, route(body))
        except Exception as exc:  # report, never crash the server
            self._send(400, {"ok": False, "error": str(exc)[:300]})

    # -- routes
    def r_poll(self, body):
        """Phone long-polls here; PC messages arrive without the phone being asked."""
        seen = int(body.get("after", 0))
        wait = max(0, min(int(body.get("wait", 20)), 30))
        end = time.time() + wait
        with OUTBOX_COND:
            while True:
                fresh = [m for m in OUTBOX if m["id"] > seen]
                if fresh or time.time() >= end:
                    return {"ok": True, "messages": fresh}
                OUTBOX_COND.wait(timeout=max(0.1, end - time.time()))

    def r_reply(self, body):
        item = {"to": int(body.get("to", 0)), "text": str(body.get("text", ""))[:8000]}
        REPLIES.append(item)
        del REPLIES[:-50]
        emit("reply", item)
        return {"ok": True}

    def r_plugins(self, body):
        return {"ok": True, "plugins": load_plugins()}

    def r_plugin_run(self, body):
        log("PLUGIN " + str(body.get("id", "")))
        return {"ok": True, "message": run_plugin(str(body.get("id", "")))}

    def r_plugin_get(self, body):
        """PC -> phone sync: returns the raw .jva text of one plugin."""
        want = re.sub(r"[^a-z0-9_-]", "", str(body.get("id", "")).lower())
        for path in plugin_dir().glob("*" + PLUGIN_EXT):
            doc = json.loads(path.read_text(encoding="utf-8"))
            cur = re.sub(r"[^a-z0-9_-]", "", str(doc.get("id") or path.stem).lower())[:40] or path.stem
            if cur == want:
                return {"ok": True, "id": cur, "content": path.read_text(encoding="utf-8")[:MAX_BODY]}
        raise ValueError("plugin not found")

    def r_plugin_add(self, body):
        """Phone -> PC: store a .jva file in the plugins folder (it plugs in automatically)."""
        name = re.sub(r"[^A-Za-z0-9_-]", "", str(body.get("name", "plugin")))[:40] or "plugin"
        content = str(body.get("content", ""))
        json.loads(content)  # must be valid JSON
        (plugin_dir() / (name + PLUGIN_EXT)).write_text(content, encoding="utf-8")
        return {"ok": True, "plugins": len(load_plugins())}

    def r_info(self, body):
        return {
            "ok": True, "name": socket.gethostname(), "system": platform.platform(),
            "python": platform.python_version(), "workspace": str(STATE["root"]),
            "agent_version": VERSION, "unsafe_mode": STATE["unsafe"], "plugins": len(load_plugins()),
        }

    def r_run(self, body):
        cmd = str(body.get("cmd", "")).strip()
        if not cmd:
            raise ValueError("empty command")
        if BLOCKED.search(cmd) and not STATE["unsafe"]:
            log("BLOCKED dangerous command: " + cmd)
            raise ValueError("blocked by the agent (start it with --unsafe to allow this kind of command)")
        cwd = safe_path(str(body.get("cwd", "") or "."))
        timeout = max(1, min(int(body.get("timeout", 40)), 120))
        log("RUN  " + cmd + "   (in " + str(cwd) + ")")
        try:
            done = subprocess.run(
                cmd, shell=True, cwd=str(cwd), capture_output=True, text=True,
                timeout=timeout, encoding="utf-8", errors="replace",
            )
            return {"ok": True, "code": done.returncode, "stdout": done.stdout[-8000:], "stderr": done.stderr[-4000:]}
        except subprocess.TimeoutExpired:
            return {"ok": True, "code": 124, "stdout": "", "stderr": "timed out after %d seconds" % timeout}

    def r_open(self, body):
        log("OPEN " + str(body.get("target", "")))
        return {"ok": True, "message": open_on_pc(str(body.get("target", "")))}

    def r_list(self, body):
        folder = safe_path(str(body.get("path", ".")))
        if not folder.is_dir():
            raise ValueError("not a folder")
        items = []
        for entry in sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))[:300]:
            items.append({"name": entry.name, "type": "file" if entry.is_file() else "dir",
                          "size": entry.stat().st_size if entry.is_file() else 0})
        return {"ok": True, "path": str(folder), "items": items}

    def r_read(self, body):
        path = safe_path(str(body.get("path", "")))
        if not path.is_file():
            raise ValueError("file not found")
        text = path.read_text(encoding="utf-8", errors="replace")
        return {"ok": True, "path": str(path), "content": text[:MAX_READ], "truncated": len(text) > MAX_READ}

    def r_write(self, body):
        path = safe_path(str(body.get("path", "")))
        content = str(body.get("content", ""))
        if len(content.encode("utf-8")) > MAX_BODY:
            raise ValueError("content too large")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        log("WRITE " + str(path))
        return {"ok": True, "path": str(path), "bytes": len(content.encode("utf-8"))}


def start_server(port: int):
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(CERT_FILE), str(KEY_FILE))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=discovery_loop, daemon=True).start()
    return server


def run_gui(minimized: bool) -> bool:
    """Small window: big 6-digit code, connection state, auto-start switch, send-to-phone box, log."""
    try:
        import tkinter as tk
        from tkinter import ttk
    except Exception:
        return False
    root = tk.Tk()
    root.title("JARVIS PC Agent")
    root.geometry("520x560")
    root.configure(bg="#0f1115")
    fg, dim, accent = "#e8eaf0", "#8a90a0", "#4da3ff"

    tk.Label(root, text="JARVIS PC Control", bg="#0f1115", fg=fg, font=("Segoe UI", 16, "bold")).pack(pady=(14, 0))
    tk.Label(root, text="Type this code in the app: Settings > PC Control", bg="#0f1115", fg=dim,
             font=("Segoe UI", 10)).pack()
    code_var = tk.StringVar(value=" ".join(STATE["code"][i:i + 3] for i in (0, 3)))
    tk.Label(root, textvariable=code_var, bg="#0f1115", fg=accent, font=("Consolas", 40, "bold")).pack(pady=6)
    status = tk.StringVar(value="Waiting for the phone ...")
    tk.Label(root, textvariable=status, bg="#0f1115", fg=fg, font=("Segoe UI", 11)).pack()
    tk.Label(root, text="IP %s : %d   |   workspace %s" % (lan_ip(), STATE["port"], STATE["root"]), bg="#0f1115",
             fg=dim, font=("Segoe UI", 8), wraplength=480).pack(pady=(2, 8))

    auto = tk.BooleanVar(value=autostart_enabled())

    def toggle_auto():
        try:
            set_autostart(auto.get())
        except Exception as exc:
            log("auto start failed: %s" % exc)
            auto.set(autostart_enabled())

    tk.Checkbutton(root, text="Start automatically with this PC (runs in the background)", variable=auto,
                   command=toggle_auto, bg="#0f1115", fg=fg, selectcolor="#1b1f27", activebackground="#0f1115",
                   activeforeground=fg).pack(anchor="w", padx=18)

    row = tk.Frame(root, bg="#0f1115")
    row.pack(fill="x", padx=18, pady=8)
    entry = tk.Entry(row, bg="#1b1f27", fg=fg, insertbackground=fg, relief="flat", font=("Segoe UI", 11))
    entry.pack(side="left", fill="x", expand=True, ipady=6)

    logbox = tk.Text(root, height=14, bg="#14171d", fg=fg, relief="flat", font=("Consolas", 9), wrap="word")
    logbox.pack(fill="both", expand=True, padx=18, pady=(0, 6))
    logbox.configure(state="disabled")

    def add(line: str):
        def _do():
            logbox.configure(state="normal")
            logbox.insert("end", time.strftime("%H:%M ") + line + "\n")
            logbox.see("end")
            logbox.configure(state="disabled")
        root.after(0, _do)

    def send(kind: str):
        text = entry.get().strip()
        if text:
            send_to_phone(text, kind)
            add(("To phone: " if kind == "notify" else "Ask Jarvis: ") + text)
            entry.delete(0, "end")

    tk.Button(row, text="Send", command=lambda: send("notify"), bg=accent, fg="white", relief="flat",
              padx=10).pack(side="left", padx=(6, 0))
    tk.Button(row, text="Ask Jarvis", command=lambda: send("ask"), bg="#2a2f3a", fg=fg, relief="flat",
              padx=10).pack(side="left", padx=(6, 0))

    def listener(event, data):
        if event == "paired":
            add("Phone paired: %s" % data)
        elif event == "reply":
            add("Jarvis: " + data["text"])

    LISTENERS.append(listener)

    def tick():
        age = time.time() - STATE["last_phone_at"]
        if STATE["last_phone_at"] and age < 45:
            status.set("Phone connected (%s)" % STATE["last_phone"])
        else:
            status.set("Waiting for the phone ...")
        root.after(2000, tick)

    tick()
    n = len(load_plugins())
    add("Ready. %d plugin(s) loaded from %s" % (n, plugin_dir()))
    if minimized:
        root.iconify()
    root.mainloop()
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="JARVIS PC Agent (PC Control)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--root", default=str(Path.home() / "JarvisWorkspace"))
    parser.add_argument("--unsafe", action="store_true")
    parser.add_argument("--new-token", action="store_true", help="new secret token and new 6-digit code")
    parser.add_argument("--no-gui", action="store_true", help="console only (no window)")
    parser.add_argument("--minimized", action="store_true", help="start hidden in the taskbar (used by auto start)")
    parser.add_argument("--autostart", choices=["on", "off"], help="turn start-with-PC on or off and exit")
    args = parser.parse_args()

    if args.autostart:
        set_autostart(args.autostart == "on")
        print("Auto start is now " + args.autostart)
        return

    STATE["root"] = Path(args.root).expanduser()
    STATE["root"].mkdir(parents=True, exist_ok=True)
    STATE["unsafe"] = args.unsafe
    STATE["port"] = args.port
    cfg = load_config(args.new_token)
    STATE["token"], STATE["code"] = cfg["token"], str(cfg["code"])
    ensure_certificate()
    STATE["fp"] = fingerprint()
    plugin_dir()
    PAIRING_FILE.write_text("code %s  (ip %s:%d)" % (STATE["code"], lan_ip(), args.port), encoding="utf-8")

    start_server(args.port)

    print("=" * 66)
    print(" JARVIS PC Agent %s" % VERSION)
    print(" Workspace folder : %s" % STATE["root"])
    print(" Listening on     : https://%s:%d  (same Wi-Fi only)" % (lan_ip(), args.port))
    print()
    print(" 6-DIGIT CODE:  %s" % STATE["code"])
    print(" Type it in the app: Settings > PC Control. The phone finds this PC by itself.")
    if args.unsafe:
        print(" WARNING: --unsafe is ON (dangerous commands are not blocked by the agent).")
    print("=" * 66, flush=True)

    LISTENERS.append(lambda event, data: log("%s %s" % (event, data if event != "sent" else data["text"])))
    if not args.no_gui and run_gui(args.minimized):
        return
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:  # keep a double-clicked window open so the message can be read
        print("The agent stopped: %s" % error)
        try:
            input("Press Enter to close...")
        except Exception:
            pass
