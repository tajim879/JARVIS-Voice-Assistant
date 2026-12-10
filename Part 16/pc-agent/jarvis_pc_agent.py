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

VERSION = "6.0.0"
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
    "phone": {"statuses": [], "selected": "", "assistant": False},   # "Now I am ..." state pushed by the phone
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



# ----------------------------------------------------------------------------- PC tools (screenshot, clipboard, input, power)

def run_ps(script: str, timeout: int = 25, env_extra=None) -> str:
    """Runs a PowerShell snippet (Windows). Returns stdout."""
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                         timeout=timeout, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if out.returncode != 0 and out.stderr.strip():
        raise RuntimeError(out.stderr.strip()[:300])
    return out.stdout


def take_screenshot(max_width: int = 1280) -> bytes:
    import tempfile
    path = os.path.join(tempfile.gettempdir(), "jarvis_shot.jpg")
    if os.name == "nt":
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
            "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
            "$g=[System.Drawing.Graphics]::FromImage($bmp);$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
            "$w=[Math]::Min(%d,$b.Width);$h=[int]($b.Height*$w/$b.Width);"
            "$t=New-Object System.Drawing.Bitmap $w,$h;$g2=[System.Drawing.Graphics]::FromImage($t);"
            "$g2.InterpolationMode='HighQualityBicubic';$g2.DrawImage($bmp,0,0,$w,$h);"
            "$t.Save('%s',[System.Drawing.Imaging.ImageFormat]::Jpeg)" % (max_width, path.replace("'", "''"))
        )
        run_ps(ps, 30)
    elif sys.platform == "darwin":
        subprocess.run(["screencapture", "-x", "-t", "jpg", path], check=True, timeout=20)
    else:
        for cmd in (["scrot", "-o", path], ["import", "-window", "root", path], ["gnome-screenshot", "-f", path]):
            try:
                subprocess.run(cmd, check=True, timeout=20)
                break
            except Exception:
                continue
        else:
            raise RuntimeError("no screenshot tool found (install scrot)")
    with open(path, "rb") as fh:
        return fh.read()


def clipboard_get() -> str:
    if os.name == "nt":
        return run_ps("Get-Clipboard -Raw").rstrip("\r\n")
    cmd = ["pbpaste"] if sys.platform == "darwin" else ["xclip", "-selection", "clipboard", "-o"]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout


def clipboard_set(text: str) -> None:
    if os.name == "nt":
        run_ps("Set-Clipboard -Value $env:JV_TEXT", 15, {"JV_TEXT": text})
    elif sys.platform == "darwin":
        subprocess.run(["pbcopy"], input=text, text=True, timeout=10)
    else:
        subprocess.run(["xclip", "-selection", "clipboard"], input=text, text=True, timeout=10)


KEYS = {"enter": "{ENTER}", "esc": "{ESC}", "tab": "{TAB}", "backspace": "{BS}", "delete": "{DEL}", "up": "{UP}", "down": "{DOWN}",
        "left": "{LEFT}", "right": "{RIGHT}", "home": "{HOME}", "end": "{END}", "pgup": "{PGUP}", "pgdn": "{PGDN}", "space": " ",
        "f5": "{F5}", "copy": "^c", "paste": "^v", "cut": "^x", "undo": "^z", "selectall": "^a", "alttab": "%{TAB}", "close": "%{F4}"}


def send_keys(spec: str) -> None:
    if os.name != "nt":
        raise RuntimeError("keyboard control is implemented for Windows only")
    run_ps("(New-Object -ComObject WScript.Shell).SendKeys($env:JV_KEYS)", 15, {"JV_KEYS": spec})


def mouse_action(dx: int, dy: int, click: str, scroll: int) -> None:
    if os.name != "nt":
        raise RuntimeError("mouse control is implemented for Windows only")
    import ctypes

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    if dx or dy:
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetCursorPos(int(pt.x + max(-2000, min(2000, dx))), int(pt.y + max(-2000, min(2000, dy))))
    flags = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
    if click in flags:
        user32.mouse_event(flags[click][0], 0, 0, 0, 0)
        user32.mouse_event(flags[click][1], 0, 0, 0, 0)
    elif click == "double":
        for _ in range(2):
            user32.mouse_event(0x0002, 0, 0, 0, 0)
            user32.mouse_event(0x0004, 0, 0, 0, 0)
    if scroll:
        user32.mouse_event(0x0800, 0, 0, int(scroll) * 120, 0)


def power_action(action: str) -> str:
    if os.name == "nt":
        cmds = {
            "lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
            "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
            "shutdown": ["shutdown", "/s", "/t", "30"],
            "restart": ["shutdown", "/r", "/t", "30"],
            "cancel": ["shutdown", "/a"],
        }
        if action in cmds:
            subprocess.Popen(cmds[action])
            return action + (" in 30 seconds (cancel with 'cancel')" if action in ("shutdown", "restart") else " done")
        vol = {"volup": 175, "voldown": 174, "mute": 173}
        if action in vol:
            run_ps("(New-Object -ComObject WScript.Shell).SendKeys([char]%d)" % vol[action], 10)
            return action + " done"
    elif sys.platform == "darwin" and action == "lock":
        subprocess.Popen(["pmset", "displaysleepnow"])
        return "lock done"
    raise ValueError("unsupported action: " + action)



# ----------------------------------------------------------------------------- monitor + windows

def system_monitor() -> dict:
    """CPU %, RAM, disk, battery, uptime (no extra libraries)."""
    info = {"name": socket.gethostname(), "system": platform.platform(), "time": time.strftime("%H:%M:%S")}
    try:
        import shutil
        d = shutil.disk_usage(str(Path.home()))
        info["disk_total_gb"], info["disk_free_gb"] = round(d.total / 1e9, 1), round(d.free / 1e9, 1)
    except Exception:
        pass
    if os.name == "nt":
        try:
            out = run_ps("$o=Get-CimInstance Win32_OperatingSystem;$c=(Get-CimInstance Win32_Processor|Measure-Object LoadPercentage -Average).Average;"
                         "$b=Get-CimInstance Win32_Battery;"
                         "@{cpu=$c;ram_total=[math]::Round($o.TotalVisibleMemorySize/1MB,1);ram_free=[math]::Round($o.FreePhysicalMemory/1MB,1);"
                         "boot=$o.LastBootUpTime.ToString('s');battery=$(if($b){$b.EstimatedChargeRemaining}else{-1})}|ConvertTo-Json -Compress", 20)
            data = json.loads(out)
            info["cpu_percent"] = data.get("cpu")
            info["ram_total_gb"], info["ram_free_gb"] = data.get("ram_total"), data.get("ram_free")
            info["battery_percent"] = data.get("battery")
            info["boot"] = data.get("boot")
        except Exception as exc:
            info["monitor_error"] = str(exc)[:120]
    else:
        try:
            with open("/proc/meminfo") as fh:
                mem = {l.split(":")[0]: int(l.split()[1]) for l in fh if ":" in l}
            info["ram_total_gb"], info["ram_free_gb"] = round(mem["MemTotal"] / 1e6, 1), round(mem["MemAvailable"] / 1e6, 1)
            info["load_avg"] = os.getloadavg()[0]
        except Exception:
            pass
    return info


def list_windows() -> list:
    if os.name != "nt":
        raise RuntimeError("window list is implemented for Windows only")
    out = run_ps("Get-Process | Where-Object {$_.MainWindowTitle} | Select-Object Id,ProcessName,MainWindowTitle | ConvertTo-Json -Compress", 20)
    data = json.loads(out) if out.strip() else []
    if isinstance(data, dict):
        data = [data]
    return [{"pid": d["Id"], "process": d["ProcessName"], "title": d["MainWindowTitle"]} for d in data][:60]


def window_action(pid: int, action: str) -> str:
    if os.name != "nt":
        raise RuntimeError("window control is implemented for Windows only")
    pid = int(pid)
    if action == "close":
        run_ps("$p=Get-Process -Id %d -ErrorAction Stop;[void]$p.CloseMainWindow()" % pid, 15)
    elif action == "focus":
        run_ps("(New-Object -ComObject WScript.Shell).AppActivate(%d)" % pid, 15)
    elif action == "minimize":
        run_ps("Add-Type -Name W -Namespace N -MemberDefinition '[DllImport(\"user32.dll\")]public static extern bool ShowWindow(IntPtr h,int c);';"
               "$p=Get-Process -Id %d;[N.W]::ShowWindow($p.MainWindowHandle,6)|Out-Null" % pid, 15)
    else:
        raise ValueError("unknown action")
    return action + " done"


DASHBOARD_HTML = r'''<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>JARVIS Dashboard</title><style>
*{box-sizing:border-box}body{margin:0;background:#0f1115;color:#e8eaf0;font-family:system-ui,Segoe UI,sans-serif}header{padding:18px 22px;font-size:20px;font-weight:700;background:#171a21;border-bottom:1px solid #262b36}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px;padding:16px;max-width:1100px;margin:auto}.card{background:#171a21;border:1px solid #262b36;border-radius:18px;padding:16px}
h3{margin:0 0 10px;font-size:15px;color:#9aa3b5}input,button{font:inherit;border-radius:12px;border:0;padding:10px 14px}input{background:#222733;color:#e8eaf0;width:100%}button{background:#4da3ff;color:#fff;cursor:pointer;margin:4px 4px 0 0}
button.on{background:#2f9e6b}.m{display:flex;justify-content:space-between;gap:8px;padding:6px 0;border-bottom:1px solid #222733;font-size:14px}.dim{color:#8a90a0;font-size:13px}#login{max-width:340px;margin:80px auto}
</style></head><body><header>JARVIS Dashboard</header>
<div id="login" class="card"><h3>Enter the 6-digit code shown in the PC window</h3><input id="code" inputmode="numeric" maxlength="6" placeholder="123456"><button id="go">Open</button><div id="err" class="dim"></div></div>
<main id="app" style="display:none">
<div class="card"><h3>PC status</h3><div id="mon"></div></div>
<div class="card"><h3>Now I am (phone)</h3><div id="st"></div></div>
<div class="card"><h3>Message the phone</h3><input id="txt" placeholder="Type here"><button data-send="0">Send notification</button><button data-send="1">Ask Jarvis</button><div id="rep" class="dim"></div></div>
<div class="card"><h3>Windows on this PC</h3><div id="win"></div></div></main>
<script>
var T='';
function J(p,b){return fetch(p,{method:'POST',headers:{'Content-Type':'application/json','X-Jarvis-Token':T},body:JSON.stringify(b||{})}).then(function(r){return r.json()})}
function esc(s){return String(s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
document.getElementById('go').onclick=function(){fetch('/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:document.getElementById('code').value})}).then(function(r){return r.json()}).then(function(d){
  if(!d.ok){document.getElementById('err').textContent=d.error||'wrong code';return}
  T=d.token;document.getElementById('login').style.display='none';document.getElementById('app').style.display='grid';tick();setInterval(tick,4000)})};
function tick(){
  J('/monitor').then(function(d){var m=d.monitor||{};document.getElementById('mon').innerHTML=Object.keys(m).map(function(k){return '<div class="m"><span>'+esc(k.replace(/_/g,' '))+'</span><b>'+esc(m[k])+'</b></div>'}).join('')});
  J('/web/status').then(function(d){var s=d.phone||{statuses:[]};document.getElementById('st').innerHTML=s.statuses.length?s.statuses.map(function(n){return '<button data-st="'+esc(n)+'" class="'+(n===s.selected?'on':'')+'">'+esc(n)+'</button>'}).join(''):'<span class="dim">The phone has not connected yet.</span>'});
  J('/web/replies').then(function(d){document.getElementById('rep').innerHTML=(d.replies||[]).map(function(x){return '<div class="m">'+esc(x.text)+'</div>'}).join('')});
  J('/windows/list').then(function(d){document.getElementById('win').innerHTML=(d.windows||[]).slice(0,12).map(function(x){return '<div class="m"><span>'+esc(x.title.slice(0,38))+'</span><span><button data-w="focus" data-pid="'+x.pid+'">Focus</button><button data-w="close" data-pid="'+x.pid+'">Close</button></span></div>'}).join('')||'<span class="dim">'+esc(d.error||'none')+'</span>'});
}
document.addEventListener('click',function(e){var t=e.target;
  if(t.dataset.st){J('/web/toggle',{name:t.dataset.st}).then(function(){setTimeout(tick,700)})}
  if(t.dataset.send!==undefined){J('/web/send',{text:document.getElementById('txt').value,ask:t.dataset.send==='1'});document.getElementById('txt').value=''}
  if(t.dataset.w){J('/windows/action',{pid:+t.dataset.pid,action:t.dataset.w}).then(function(){setTimeout(tick,700)})}
});
</script></body></html>
'''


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
        if self.path in ("/", "/dashboard"):
            page = DASHBOARD_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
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
                "/plugins/get": self.r_plugin_get, "/notify": self.r_notify, "/monitor": self.r_monitor, "/windows/list": self.r_win_list, "/windows/action": self.r_win_action,
                "/web/send": self.r_web_send, "/web/status": self.r_web_status, "/web/toggle": self.r_web_toggle, "/web/replies": self.r_replies, "/screenshot": self.r_screenshot, "/files/put_b64": self.r_put_b64, "/files/get_b64": self.r_get_b64, "/clipboard/get": self.r_clip_get,
                "/clipboard/set": self.r_clip_set, "/input/text": self.r_type, "/input/key": self.r_key, "/input/mouse": self.r_mouse, "/power": self.r_power, "/state": self.r_state,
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

    def r_put_b64(self, body):
        """Binary upload in chunks (<= 700 KB each): {"path","b64","append"}"""
        import base64
        path = safe_path(str(body.get("path", "")))
        raw = base64.b64decode(str(body.get("b64", "")))
        if len(raw) > 750_000:
            raise ValueError("chunk too large")
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "ab" if body.get("append") else "wb") as fh:
            fh.write(raw)
        if not body.get("append"):
            log("UPLOAD " + str(path))
        return {"ok": True, "path": str(path), "bytes": path.stat().st_size}

    def r_get_b64(self, body):
        """Binary download in chunks: {"path","offset","length"} -> {"b64","size","eof"}"""
        import base64
        path = safe_path(str(body.get("path", "")))
        if not path.is_file():
            raise ValueError("file not found")
        off = max(0, int(body.get("offset", 0)))
        length = max(1, min(int(body.get("length", 500_000)), 500_000))
        size = path.stat().st_size
        with open(path, "rb") as fh:
            fh.seek(off)
            raw = fh.read(length)
        return {"ok": True, "b64": base64.b64encode(raw).decode(), "size": size, "eof": off + len(raw) >= size}

    def r_screenshot(self, body):
        import base64
        data = take_screenshot(int(body.get("max_width", 1280)))
        return {"ok": True, "jpeg_base64": base64.b64encode(data).decode(), "bytes": len(data)}

    def r_clip_get(self, body):
        return {"ok": True, "text": clipboard_get()[:20000]}

    def r_clip_set(self, body):
        clipboard_set(str(body.get("text", ""))[:20000])
        return {"ok": True}

    def r_type(self, body):
        """Types text on the PC by pasting it (keeps every language and symbol)."""
        clipboard_set(str(body.get("text", ""))[:5000])
        send_keys("^v")
        return {"ok": True}

    def r_key(self, body):
        key = str(body.get("key", "")).lower()
        if key not in KEYS:
            raise ValueError("unknown key; use one of: " + ", ".join(sorted(KEYS)))
        send_keys(KEYS[key])
        return {"ok": True}

    def r_mouse(self, body):
        mouse_action(int(body.get("dx", 0)), int(body.get("dy", 0)), str(body.get("click", "")), int(body.get("scroll", 0)))
        return {"ok": True}

    def r_power(self, body):
        action = str(body.get("action", ""))
        log("POWER " + action)
        return {"ok": True, "message": power_action(action)}

    def r_monitor(self, body):
        return {"ok": True, "monitor": system_monitor()}

    def r_win_list(self, body):
        try:
            return {"ok": True, "windows": list_windows()}
        except Exception as exc:
            return {"ok": True, "windows": [], "error": str(exc)[:120]}

    def r_win_action(self, body):
        log("WINDOW %s %s" % (body.get("action"), body.get("pid")))
        return {"ok": True, "message": window_action(int(body.get("pid", 0)), str(body.get("action", "")))}

    def r_web_send(self, body):
        send_to_phone(str(body.get("text", ""))[:2000], "ask" if body.get("ask") else "notify")
        return {"ok": True}

    def r_web_status(self, body):
        return {"ok": True, "phone": STATE["phone"]}

    def r_web_toggle(self, body):
        send_to_phone(str(body.get("name", ""))[:24], "status")
        return {"ok": True}

    def r_replies(self, body):
        return {"ok": True, "replies": REPLIES[-10:]}

    def r_notify(self, body):
        """Phone -> PC push notification (chat replies, handled calls)."""
        item = {"title": str(body.get("title", "JARVIS"))[:80], "text": str(body.get("text", ""))[:1000]}
        emit("notify", item)
        return {"ok": True}

    def r_state(self, body):
        st = body.get("state", {})
        if isinstance(st, dict):
            STATE["phone"] = {"statuses": [str(x)[:24] for x in st.get("statuses", [])][:12],
                              "selected": str(st.get("selected", ""))[:24], "assistant": bool(st.get("assistant", False))}
            emit("state", STATE["phone"])
        return {"ok": True}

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
    """Part 13 window: same look and tabs as the phone app (Home, Chat, Status, Plugins, Settings) + push pop-ups."""
    try:
        import tkinter as tk
    except Exception:
        return False
    BG, CARD, CARD2, FG, DIM, ACC = "#0f1115", "#171a21", "#222733", "#e8eaf0", "#8a90a0", "#4da3ff"
    root = tk.Tk()
    root.title("JARVIS")
    root.geometry("440x720")
    root.minsize(380, 560)
    root.configure(bg=BG)

    def rounded(canvas, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return canvas.create_polygon(pts, smooth=True, **kw)

    class Pill(tk.Canvas):
        """Rounded clickable chip / button."""
        def __init__(self, parent, text, command, on=False, width=120, height=36, bg=None):
            super().__init__(parent, width=width, height=height, bg=bg or BG, highlightthickness=0, cursor="hand2")
            self.command, self.text, self.w, self.h = command, text, width, height
            self.set(on)
            self.bind("<Button-1>", lambda e: self.command())

        def set(self, on):
            self.delete("all")
            rounded(self, 2, 2, self.w - 2, self.h - 2, 14, fill=ACC if on else CARD2, outline="")
            self.create_text(self.w / 2, self.h / 2, text=self.text, fill="#ffffff" if on else FG, font=("Segoe UI", 10, "bold" if on else "normal"))

    # ---------------------------------------------------------------- pages
    pages = {}
    host = tk.Frame(root, bg=BG)
    host.pack(fill="both", expand=True)
    for name in ("Home", "Chat", "Status", "Plugins", "Settings"):
        pages[name] = tk.Frame(host, bg=BG)

    def title(parent, text, sub=""):
        tk.Label(parent, text=text, bg=BG, fg=FG, font=("Segoe UI", 18, "bold")).pack(anchor="w", padx=18, pady=(18, 0))
        if sub:
            tk.Label(parent, text=sub, bg=BG, fg=DIM, font=("Segoe UI", 9), wraplength=400, justify="left").pack(anchor="w", padx=18, pady=(0, 8))

    # ---- Home
    h = pages["Home"]
    title(h, "JARVIS PC Control", "Type this code in the app: Settings > PC Control")
    card = tk.Canvas(h, height=150, bg=BG, highlightthickness=0)
    card.pack(fill="x", padx=18, pady=6)
    code_text = " ".join(STATE["code"][i:i + 3] for i in (0, 3))
    status = tk.StringVar(value="Waiting for the phone ...")

    def draw_card(e=None):
        card.delete("all")
        w = card.winfo_width()
        rounded(card, 2, 2, w - 2, 146, 22, fill=CARD, outline="")
        card.create_text(w / 2, 62, text=code_text, fill=ACC, font=("Consolas", 40, "bold"))
        card.create_text(w / 2, 118, text=status.get(), fill=FG, font=("Segoe UI", 11))

    card.bind("<Configure>", draw_card)
    tk.Label(h, text="IP %s : %d" % (lan_ip(), STATE["port"]), bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(pady=(4, 0))
    tk.Label(h, text="Workspace: %s" % STATE["root"], bg=BG, fg=DIM, font=("Segoe UI", 8), wraplength=400).pack()
    tk.Label(h, text="Same Wi-Fi as the phone. If the app cannot find this PC, turn off 'AP isolation' in the router.",
             bg=BG, fg=DIM, font=("Segoe UI", 9), wraplength=400, justify="left").pack(padx=18, pady=14, anchor="w")

    # ---- Chat
    c = pages["Chat"]
    title(c, "Chat with your phone", "Send = notification on the phone. Ask Jarvis = the phone's AI answers here.")
    box = tk.Text(c, bg=CARD, fg=FG, relief="flat", font=("Segoe UI", 10), wrap="word", padx=10, pady=10, state="disabled", height=18)
    box.pack(fill="both", expand=True, padx=18, pady=6)
    box.tag_configure("me", foreground=ACC, font=("Segoe UI", 10, "bold"))
    box.tag_configure("ai", foreground="#7ee2a8", font=("Segoe UI", 10, "bold"))
    box.tag_configure("sys", foreground=DIM)

    def add(who, text, tag):
        def _do():
            box.configure(state="normal")
            box.insert("end", time.strftime("%H:%M  ") + who + "\n", tag)
            box.insert("end", text + "\n\n")
            box.see("end")
            box.configure(state="disabled")
        root.after(0, _do)

    row = tk.Frame(c, bg=BG)
    row.pack(fill="x", padx=18, pady=(0, 12))
    entry = tk.Entry(row, bg=CARD2, fg=FG, insertbackground=FG, relief="flat", font=("Segoe UI", 11))
    entry.pack(side="left", fill="x", expand=True, ipady=8)

    def send(kind):
        text = entry.get().strip()
        if text:
            send_to_phone(text, kind)
            add("You" if kind == "notify" else "You (ask Jarvis)", text, "me")
            entry.delete(0, "end")

    entry.bind("<Return>", lambda e: send("ask"))
    Pill(row, "Send", lambda: send("notify"), on=False, width=70, height=34).pack(side="left", padx=(6, 0))
    Pill(row, "Ask", lambda: send("ask"), on=True, width=70, height=34).pack(side="left", padx=(6, 0))

    # ---- Status ("Now I am ...")
    s = pages["Status"]
    title(s, "Now I am ...", "Pick one: Jarvis answers other callers and tells them. Click it again to unselect. Same as the phone widget.")
    chips = tk.Frame(s, bg=BG)
    chips.pack(fill="x", padx=14, pady=6)
    sinfo = tk.StringVar(value="")
    tk.Label(s, textvariable=sinfo, bg=BG, fg=DIM, font=("Segoe UI", 9), wraplength=400, justify="left").pack(anchor="w", padx=18)

    def draw_status():
        for w in chips.winfo_children():
            w.destroy()
        ph = STATE["phone"]
        if not ph["statuses"]:
            sinfo.set("The phone has not sent its options yet. Connect the phone first.")
            return
        sel = ph["selected"]
        sinfo.set(("Selected: " + sel) if sel else "Nothing selected: calls ring the phone.")
        for i, name in enumerate(ph["statuses"]):
            p = Pill(chips, name, (lambda n=name: send_to_phone(n, "status")), on=(name == sel), width=190, height=40)
            p.grid(row=i // 2, column=i % 2, padx=4, pady=4)

    # ---- Plugins
    pl = pages["Plugins"]
    title(pl, "Plugins", "Drop .jva files into the plugins folder: they load automatically (games, coding modes, tools).")
    plist = tk.Frame(pl, bg=BG)
    plist.pack(fill="both", expand=True, padx=18)

    def draw_plugins():
        for w in plist.winfo_children():
            w.destroy()
        items = load_plugins()
        if not items:
            tk.Label(plist, text="No plugins yet.", bg=BG, fg=DIM).pack(anchor="w")
        for it in items:
            f = tk.Frame(plist, bg=CARD)
            f.pack(fill="x", pady=4)
            tk.Label(f, text="%s  (%s)" % (it["name"], it["category"]), bg=CARD, fg=FG, font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=12, pady=(8, 0))
            tk.Label(f, text=it["description"], bg=CARD, fg=DIM, font=("Segoe UI", 9), wraplength=360, justify="left").pack(anchor="w", padx=12)
            if it["has_html"] or it["has_python"]:
                def go(pid=it["id"]):
                    try:
                        add("Plugin", run_plugin(pid), "sys")
                    except Exception as exc:
                        add("Plugin", "failed: %s" % exc, "sys")
                Pill(f, "Play / Run", go, on=True, width=110, height=32, bg=CARD).pack(anchor="w", padx=12, pady=8)
    Pill(pl, "Refresh", draw_plugins, on=False, width=100, height=32).pack(anchor="w", padx=18, pady=8)
    Pill(pl, "Open plugins folder", lambda: webbrowser.open(plugin_dir().as_uri()), on=False, width=170, height=32).pack(anchor="w", padx=18)

    # ---- Settings
    st = pages["Settings"]
    title(st, "Settings")
    auto = tk.BooleanVar(value=autostart_enabled())
    popups = tk.BooleanVar(value=True)

    def toggle_auto():
        try:
            set_autostart(auto.get())
        except Exception as exc:
            log("auto start failed: %s" % exc)
            auto.set(autostart_enabled())

    for text, var, cmd in (("Start automatically with this PC (background)", auto, toggle_auto), ("Show push notifications from the phone", popups, None)):
        tk.Checkbutton(st, text=text, variable=var, command=cmd, bg=BG, fg=FG, selectcolor=CARD2, activebackground=BG, activeforeground=FG,
                       font=("Segoe UI", 10)).pack(anchor="w", padx=18, pady=6)
    tk.Label(st, text="JARVIS PC Agent %s" % VERSION, bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(anchor="w", padx=18, pady=(20, 0))

    # ---------------------------------------------------------------- bottom tab bar (like the phone)
    bar = tk.Frame(root, bg=CARD)
    bar.pack(fill="x", side="bottom")
    tabs = {}
    current = {"name": ""}

    def show(name):
        for n, pg in pages.items():
            pg.pack_forget()
        pages[name].pack(fill="both", expand=True)
        current["name"] = name
        for n, b in tabs.items():
            b.configure(fg=ACC if n == name else DIM)
        if name == "Status":
            draw_status()
        if name == "Plugins":
            draw_plugins()

    for n in pages:
        b = tk.Label(bar, text=n, bg=CARD, fg=DIM, font=("Segoe UI", 10, "bold"), pady=12, cursor="hand2")
        b.pack(side="left", expand=True, fill="x")
        b.bind("<Button-1>", lambda e, nm=n: show(nm))
        tabs[n] = b

    # ---------------------------------------------------------------- push pop-up (bottom-right toast)
    def toast(title_text, body):
        if not popups.get():
            return
        t = tk.Toplevel(root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg=CARD2)
        w, hgt = 340, 110
        t.geometry("%dx%d+%d+%d" % (w, hgt, root.winfo_screenwidth() - w - 20, root.winfo_screenheight() - hgt - 70))
        tk.Label(t, text=title_text, bg=CARD2, fg=ACC, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=12, pady=(10, 0))
        tk.Label(t, text=body[:220], bg=CARD2, fg=FG, font=("Segoe UI", 9), wraplength=315, justify="left").pack(anchor="w", padx=12, pady=4)
        try:
            import winsound
            winsound.MessageBeep()
        except Exception:
            pass
        t.bind("<Button-1>", lambda e: (root.deiconify(), t.destroy()))
        t.after(7000, t.destroy)

    def listener(event, data):
        def _do():
            if event == "paired":
                add("System", "Phone paired: %s" % data, "sys")
            elif event == "reply":
                add("Jarvis (phone)", data["text"], "ai")
                toast("Jarvis answered", data["text"])
            elif event == "notify":
                add(data["title"], data["text"], "ai")
                toast(data["title"], data["text"])
            elif event == "state" and current["name"] == "Status":
                draw_status()
        root.after(0, _do)

    LISTENERS.append(listener)

    def tick():
        age = time.time() - STATE["last_phone_at"]
        status.set("Phone connected (%s)" % STATE["last_phone"] if STATE["last_phone_at"] and age < 45 else "Waiting for the phone ...")
        if current["name"] == "Home":
            draw_card()
        root.after(2500, tick)

    add("System", "Ready. %d plugin(s) loaded." % len(load_plugins()), "sys")
    show("Home")
    tick()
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
