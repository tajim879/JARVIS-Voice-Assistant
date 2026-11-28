"""Notification center: history, read state, categories, priorities, quiet hours, Do Not Disturb, action buttons,
validated deep links, per-source rate limiting. Delivery goes through pluggable backends (desktop toast, test recorder);
remote push (FCM) lives in fcm.py and is optional - local notifications never need it."""
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional

TYPES = {   # type -> (category, default priority)
    "ai_task_completed": ("ai", "normal"), "ai_task_failed": ("ai", "high"),
    "extension_update": ("extension", "low"), "extension_permission_request": ("extension", "high"),
    "automation_completed": ("automation", "low"), "scheduled_reminder": ("reminder", "high"),
    "device_connected": ("device", "low"), "device_disconnected": ("device", "normal"),
    "security_alert": ("security", "urgent"), "background_task": ("system", "low"), "system_warning": ("system", "high"),
    "extension_message": ("extension", "normal"),
}
CATEGORIES = sorted({c for c, _ in TYPES.values()})
PRIORITIES = ("low", "normal", "high", "urgent")
SCREENS = {"home", "chat", "voice", "vision", "memory", "studio", "automation", "devices", "extensions", "notifications", "settings", "security", "logs", "files"}
DEEP_LINK = re.compile(r"^jarvis://(?P<screen>[a-z]+)(?:/[\w.\-]{1,64})?(?:\?[\w=&.\-]{0,100})?$")
MAX_PER_MINUTE = 20


def valid_deep_link(link: str) -> bool:
    m = DEEP_LINK.match(link or "")
    return bool(m and m.group("screen") in SCREENS)


DEFAULT_SETTINGS = {
    "quiet_hours": {"enabled": False, "start": "22:00", "end": "07:00", "allow_urgent": True},
    "dnd_until": 0,                      # 0 = off, -1 = until turned off, else epoch seconds
    "dnd_allow_urgent": False,
    "sound": True, "vibrate": True,
    "categories": {c: {"enabled": True, "sound": True, "vibrate": True} for c in CATEGORIES},
}


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


class NotificationCenter:
    def __init__(self, path: str = ":memory:", backends: Optional[List[Any]] = None, clock: Callable[[], float] = time.time):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.RLock()
        self.backends = backends or []
        self.clock = clock
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT, category TEXT, priority TEXT, title TEXT, body TEXT,
                source TEXT, deep_link TEXT, actions TEXT, created REAL, read INTEGER DEFAULT 0, delivery TEXT);
            CREATE INDEX IF NOT EXISTS idx_n_created ON notifications(created DESC);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        """)
        self._recent: Dict[str, List[float]] = {}

    # ------------------------------------------------------------ settings
    def settings(self) -> Dict[str, Any]:
        r = self.db.execute("SELECT value FROM settings WHERE key='all'").fetchone()
        s = json.loads(r[0]) if r else {}
        merged = json.loads(json.dumps(DEFAULT_SETTINGS))
        for k, v in s.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                for kk, vv in v.items():
                    merged[k][kk] = {**merged[k].get(kk, {}), **vv} if isinstance(vv, dict) else vv
            else:
                merged[k] = v
        return merged

    def configure(self, **changes) -> Dict[str, Any]:
        s = self.settings()
        for k, v in changes.items():
            if k not in DEFAULT_SETTINGS:
                raise ValueError("unknown setting %r" % k)
            if k == "quiet_hours":
                q = {**s["quiet_hours"], **v}
                _minutes(q["start"]), _minutes(q["end"])
                s[k] = q
            elif k == "categories":
                for c, cv in v.items():
                    if c not in CATEGORIES:
                        raise ValueError("unknown category %r" % c)
                    s["categories"][c].update(cv)
            else:
                s[k] = v
        with self.lock, self.db:
            self.db.execute("INSERT INTO settings VALUES('all',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(s),))
        return s

    def set_dnd(self, minutes: Optional[float] = None, forever: bool = False) -> None:
        self.configure(dnd_until=-1 if forever else (0 if not minutes else self.clock() + minutes * 60))

    def dnd_active(self) -> bool:
        until = self.settings()["dnd_until"]
        return until == -1 or (until > 0 and self.clock() < until)

    def in_quiet_hours(self) -> bool:
        q = self.settings()["quiet_hours"]
        if not q["enabled"]:
            return False
        lt = time.localtime(self.clock())
        now, a, b = lt.tm_hour * 60 + lt.tm_min, _minutes(q["start"]), _minutes(q["end"])
        return (a <= now < b) if a <= b else (now >= a or now < b)

    # ------------------------------------------------------------ post
    def post(self, type: str, title: str, body: str = "", priority: Optional[str] = None, source: str = "system",
             deep_link: str = "", actions: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
        if type not in TYPES:
            raise ValueError("unknown notification type %r" % type)
        category, default_priority = TYPES[type]
        priority = priority or default_priority
        if priority not in PRIORITIES:
            raise ValueError("bad priority")
        title, body = str(title).strip()[:120], str(body).strip()[:1000]
        if not title:
            raise ValueError("title is required")
        deep_link = deep_link if valid_deep_link(deep_link) else ""
        acts = []
        for a in (actions or [])[:3]:
            link = a.get("deep_link", "")
            acts.append({"id": re.sub(r"[^\w-]", "", str(a.get("id", ""))[:30]) or "action", "label": str(a.get("label", ""))[:30],
                         "deep_link": link if valid_deep_link(link) else ""})
        now = self.clock()
        s = self.settings()
        cat = s["categories"][category]
        delivery, sound, vibrate = "shown", s["sound"] and cat["sound"], s["vibrate"] and cat["vibrate"]
        with self.lock:
            window = [t for t in self._recent.get(source, []) if now - t < 60]
            window.append(now)
            self._recent[source] = window
        if len(window) > MAX_PER_MINUTE:
            delivery = "suppressed: rate limited"
        elif not cat["enabled"]:
            delivery = "suppressed: category disabled"
        elif self.dnd_active() and not (priority == "urgent" and s["dnd_allow_urgent"]):
            delivery = "silenced: do not disturb"
        elif self.in_quiet_hours() and not (priority == "urgent" and s["quiet_hours"]["allow_urgent"]):
            delivery = "silenced: quiet hours"
        with self.lock, self.db:
            cur = self.db.execute("INSERT INTO notifications(type,category,priority,title,body,source,deep_link,actions,created,read,delivery) VALUES(?,?,?,?,?,?,?,?,?,0,?)",
                                  (type, category, priority, title, body, source[:60], deep_link, json.dumps(acts), now, delivery))
            nid = cur.lastrowid
        note = self.get(nid)
        if delivery == "shown":
            results = []
            for b in self.backends:
                try:
                    results.append(bool(b.deliver(note, sound, vibrate)))
                except Exception:
                    results.append(False)
            if self.backends and not any(results):
                with self.lock, self.db:
                    self.db.execute("UPDATE notifications SET delivery='stored: no backend could display it' WHERE id=?", (nid,))
                note = self.get(nid)
        return note

    # ------------------------------------------------------------ read / manage
    COLS = ("id", "type", "category", "priority", "title", "body", "source", "deep_link", "actions", "created", "read", "delivery")

    def _row(self, r) -> Dict[str, Any]:
        d = dict(zip(self.COLS, r))
        d["actions"], d["read"] = json.loads(d["actions"]), bool(d["read"])
        return d

    def get(self, nid: int) -> Optional[Dict[str, Any]]:
        r = self.db.execute("SELECT %s FROM notifications WHERE id=?" % ",".join(self.COLS), (nid,)).fetchone()
        return self._row(r) if r else None

    def list(self, unread_only: bool = False, category: Optional[str] = None, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        where, args = [], []
        if unread_only:
            where.append("read=0")
        if category:
            where.append("category=?")
            args.append(category)
        sql = "SELECT %s FROM notifications %s ORDER BY created DESC, id DESC LIMIT ? OFFSET ?" % (",".join(self.COLS), ("WHERE " + " AND ".join(where)) if where else "")
        with self.lock:
            return [self._row(r) for r in self.db.execute(sql, args + [limit, offset]).fetchall()]

    def unread_count(self) -> Dict[str, int]:
        with self.lock:
            rows = self.db.execute("SELECT category, COUNT(*) FROM notifications WHERE read=0 GROUP BY category").fetchall()
        out = dict(rows)
        out["total"] = sum(out.values())
        return out

    def mark_read(self, nid: int) -> bool:
        with self.lock, self.db:
            return self.db.execute("UPDATE notifications SET read=1 WHERE id=?", (nid,)).rowcount > 0

    def mark_all_read(self, category: Optional[str] = None) -> int:
        with self.lock, self.db:
            if category:
                return self.db.execute("UPDATE notifications SET read=1 WHERE read=0 AND category=?", (category,)).rowcount
            return self.db.execute("UPDATE notifications SET read=1 WHERE read=0").rowcount

    def delete(self, nid: int) -> bool:
        with self.lock, self.db:
            return self.db.execute("DELETE FROM notifications WHERE id=?", (nid,)).rowcount > 0

    def clear_all(self) -> int:
        with self.lock, self.db:
            return self.db.execute("DELETE FROM notifications").rowcount


class RecordingBackend:
    """Test/diagnostic backend: remembers what would have been shown."""
    def __init__(self, ok: bool = True):
        self.shown, self.ok = [], ok

    def deliver(self, note, sound, vibrate):
        self.shown.append((note["title"], sound, vibrate))
        return self.ok


def desktop_command(note: Dict[str, Any], platform: str = sys.platform) -> Optional[List[str]]:
    """Command line for the native desktop toast on this OS, or None when no tool is available."""
    title, body = note["title"], note["body"]
    if platform.startswith("linux") and shutil.which("notify-send"):
        urgency = {"low": "low", "normal": "normal", "high": "critical", "urgent": "critical"}[note["priority"]]
        return ["notify-send", "-u", urgency, "-a", "JARVIS", "--", title, body]
    if platform == "darwin" and shutil.which("osascript"):
        esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
        return ["osascript", "-e", 'display notification "%s" with title "JARVIS" subtitle "%s"' % (esc(body), esc(title))]
    if platform.startswith("win") and shutil.which("powershell"):
        esc = lambda s: s.replace("'", "''")
        ps = ("[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime];"
              "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1);"
              "$n=$t.GetElementsByTagName('text');$n.Item(0).AppendChild($t.CreateTextNode('%s'))|Out-Null;$n.Item(1).AppendChild($t.CreateTextNode('%s'))|Out-Null;"
              "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('JARVIS').Show([Windows.UI.Notifications.ToastNotification]::new($t))") % (esc(title), esc(body))
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]
    return None


class DesktopBackend:
    """Native desktop notifications via notify-send / osascript / PowerShell. Returns False when the OS tool is missing."""
    def deliver(self, note, sound, vibrate) -> bool:
        cmd = desktop_command(note)
        if not cmd:
            return False
        try:
            return subprocess.run(cmd, capture_output=True, timeout=10).returncode == 0
        except Exception:
            return False
