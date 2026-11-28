"""Memory 2.0: long-term memory with categories, importance, search, export/import, encrypted backup and privacy controls.

Privacy rules enforced here (not left to callers):
  * memory can be disabled: nothing is read or written while disabled
  * private mode: memories are never returned for cloud providers
  * sensitive content (card numbers, ID numbers, passwords, API keys) is refused unless the user explicitly allows it,
    and anything marked sensitive is never included in a cloud prompt
"""
import base64
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

KINDS = ("short", "long", "preference", "project", "instruction")
MAGIC = b"JMEM1"


class MemoryDisabled(Exception):
    pass


class SensitiveContentError(Exception):
    def __init__(self, reason: str):
        super().__init__("This looks like %s. Memory refuses to store it unless you explicitly allow it." % reason)
        self.reason = reason


def _luhn(digits: str) -> bool:
    s, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        s, alt = s + d, not alt
    return s % 10 == 0


_SENSITIVE = [
    (re.compile(r"\b(?:pass(?:word|wd)?|pwd|pin)\b\s*(?:is|=|:)\s*\S+", re.I), "a password"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{10,})"), "an API key or token"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "a private key"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "a national ID number"),
]


def looks_sensitive(text: str) -> Optional[str]:
    for rx, label in _SENSITIVE:
        if rx.search(text):
            return label
    for m in re.finditer(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)", text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return "a payment card number"
    return None


class MemoryStore:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.RLock()
        self.path = path
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, category TEXT NOT NULL,
                content TEXT NOT NULL, importance INTEGER NOT NULL DEFAULT 3, project TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'user',
                sensitive INTEGER NOT NULL DEFAULT 0, created REAL, updated REAL, hash TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        """)
        self.fts = False
        try:
            self.db.executescript("""
                CREATE VIRTUAL TABLE IF NOT EXISTS mem_fts USING fts5(content, category, content='memories', content_rowid='id');
                CREATE TRIGGER IF NOT EXISTS mem_ai AFTER INSERT ON memories BEGIN INSERT INTO mem_fts(rowid,content,category) VALUES(new.id,new.content,new.category); END;
                CREATE TRIGGER IF NOT EXISTS mem_ad AFTER DELETE ON memories BEGIN INSERT INTO mem_fts(mem_fts,rowid,content,category) VALUES('delete',old.id,old.content,old.category); END;
                CREATE TRIGGER IF NOT EXISTS mem_au AFTER UPDATE ON memories BEGIN
                    INSERT INTO mem_fts(mem_fts,rowid,content,category) VALUES('delete',old.id,old.content,old.category);
                    INSERT INTO mem_fts(rowid,content,category) VALUES(new.id,new.content,new.category); END;
            """)
            self.fts = True
        except sqlite3.OperationalError:
            self.fts = False

    # ------------------------------------------------------------ settings
    def _get(self, key: str, default: str) -> str:
        r = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def _set(self, key: str, value: str) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    @property
    def enabled(self) -> bool:
        return self._get("enabled", "1") == "1"

    @property
    def private_mode(self) -> bool:
        return self._get("private", "0") == "1"

    def set_enabled(self, on: bool) -> None:
        self._set("enabled", "1" if on else "0")

    def set_private_mode(self, on: bool) -> None:
        self._set("private", "1" if on else "0")

    def _need_enabled(self):
        if not self.enabled:
            raise MemoryDisabled("memory is turned off")

    # ------------------------------------------------------------ write
    @staticmethod
    def _hash(content: str, kind: str, project: str) -> str:
        return hashlib.sha256(("%s|%s|%s" % (kind, project, " ".join(content.lower().split()))).encode()).hexdigest()

    def add(self, content: str, kind: str = "long", category: str = "general", importance: int = 3, project: str = "",
            source: str = "user", allow_sensitive: bool = False) -> int:
        self._need_enabled()
        content = " ".join(str(content).split())[:2000]
        if not content:
            raise ValueError("memory text is empty")
        if kind not in KINDS:
            raise ValueError("kind must be one of %s" % (KINDS,))
        if not isinstance(importance, int) or not 1 <= importance <= 5:
            raise ValueError("importance must be 1-5")
        reason = looks_sensitive(content)
        if reason and not allow_sensitive:
            raise SensitiveContentError(reason)
        category = (re.sub(r"[^\w -]", "", category).strip().lower() or "general")[:40]
        h = self._hash(content, kind, project)
        now = time.time()
        with self.lock, self.db:
            r = self.db.execute("SELECT id FROM memories WHERE hash=?", (h,)).fetchone()
            if r:
                self.db.execute("UPDATE memories SET updated=?, importance=MAX(importance,?) WHERE id=?", (now, importance, r[0]))
                return r[0]
            cur = self.db.execute("INSERT INTO memories(kind,category,content,importance,project,source,sensitive,created,updated,hash) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                  (kind, category, content, importance, project[:60], source[:40], 1 if reason else 0, now, now, h))
            return cur.lastrowid

    def update(self, mid: int, **changes) -> None:
        self._need_enabled()
        cur = self.get(mid)
        if cur is None:
            raise KeyError(mid)
        merged = {**cur, **changes}
        if "content" in changes:
            reason = looks_sensitive(str(merged["content"]))
            if reason and not changes.get("allow_sensitive") and not cur["sensitive"]:
                raise SensitiveContentError(reason)
        if merged["kind"] not in KINDS or not 1 <= int(merged["importance"]) <= 5:
            raise ValueError("invalid kind or importance")
        content = " ".join(str(merged["content"]).split())[:2000]
        with self.lock, self.db:
            self.db.execute("UPDATE memories SET kind=?,category=?,content=?,importance=?,project=?,updated=?,hash=? WHERE id=?",
                            (merged["kind"], str(merged["category"])[:40], content, int(merged["importance"]), str(merged["project"])[:60], time.time(),
                             self._hash(content, merged["kind"], merged["project"]), mid))

    def delete(self, mid: int) -> bool:
        with self.lock, self.db:
            return self.db.execute("DELETE FROM memories WHERE id=?", (mid,)).rowcount > 0

    def delete_where(self, category: Optional[str] = None, kind: Optional[str] = None, project: Optional[str] = None) -> int:
        clauses, args = [], []
        for col, val in (("category", category), ("kind", kind), ("project", project)):
            if val is not None:
                clauses.append("%s=?" % col)
                args.append(val)
        if not clauses:
            raise ValueError("refusing to delete without a filter; use delete_all(confirm=True)")
        with self.lock, self.db:
            return self.db.execute("DELETE FROM memories WHERE " + " AND ".join(clauses), args).rowcount

    def delete_all(self, confirm: bool = False) -> int:
        if confirm is not True:
            raise ValueError("delete_all needs confirm=True")
        with self.lock, self.db:
            n = self.db.execute("DELETE FROM memories").rowcount
            if self.fts:
                self.db.execute("INSERT INTO mem_fts(mem_fts) VALUES('rebuild')")
            return n

    def expire_short(self, older_than_seconds: float = 86400) -> int:
        with self.lock, self.db:
            return self.db.execute("DELETE FROM memories WHERE kind='short' AND updated<?", (time.time() - older_than_seconds,)).rowcount

    # ------------------------------------------------------------ read
    COLS = ("id", "kind", "category", "content", "importance", "project", "source", "sensitive", "created", "updated")

    def _row(self, r) -> Dict[str, Any]:
        d = dict(zip(self.COLS, r))
        d["sensitive"] = bool(d["sensitive"])
        return d

    def get(self, mid: int) -> Optional[Dict[str, Any]]:
        r = self.db.execute("SELECT %s FROM memories WHERE id=?" % ",".join(self.COLS), (mid,)).fetchone()
        return self._row(r) if r else None

    def list(self, kind=None, category=None, project=None, limit: int = 200) -> List[Dict[str, Any]]:
        if not self.enabled:
            return []
        clauses, args = [], []
        for col, val in (("kind", kind), ("category", category), ("project", project)):
            if val is not None:
                clauses.append("%s=?" % col)
                args.append(val)
        sql = "SELECT %s FROM memories %s ORDER BY importance DESC, updated DESC LIMIT ?" % (",".join(self.COLS), ("WHERE " + " AND ".join(clauses)) if clauses else "")
        with self.lock:
            return [self._row(r) for r in self.db.execute(sql, args + [limit]).fetchall()]

    def categories(self) -> Dict[str, int]:
        with self.lock:
            return dict(self.db.execute("SELECT category, COUNT(*) FROM memories GROUP BY category ORDER BY 2 DESC").fetchall())

    def stats(self) -> Dict[str, Any]:
        with self.lock:
            total = self.db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            sens = self.db.execute("SELECT COUNT(*) FROM memories WHERE sensitive=1").fetchone()[0]
        return {"total": total, "sensitive": sens, "enabled": self.enabled, "private_mode": self.private_mode, "fts": self.fts}

    def search(self, query: str, limit: int = 10, kinds: Optional[Iterable[str]] = None, include_sensitive: bool = True) -> List[Dict[str, Any]]:
        if not self.enabled:
            return []
        words = [w for w in re.findall(r"\w{2,}", query.lower())][:12]
        if not words:
            return []
        extra, args = "", []
        if kinds:
            kinds = list(kinds)
            extra += " AND m.kind IN (%s)" % ",".join("?" * len(kinds))
            args += kinds
        if not include_sensitive:
            extra += " AND m.sensitive=0"
        cols = ",".join("m." + c for c in self.COLS)
        with self.lock:
            if self.fts:
                match = " OR ".join('"%s"*' % w for w in words)
                rows = self.db.execute("SELECT %s, bm25(mem_fts) AS rank FROM mem_fts JOIN memories m ON m.id=mem_fts.rowid WHERE mem_fts MATCH ? %s ORDER BY rank LIMIT 100" % (cols, extra),
                                       [match] + args).fetchall()
                scored = [(self._row(r[:-1]), -r[-1] + 0.5 * r[4]) for r in rows]      # bm25 is lower-better; importance is index 4
            else:
                like = " OR ".join("lower(m.content) LIKE ?" for _ in words)
                rows = self.db.execute("SELECT %s FROM memories m WHERE (%s) %s LIMIT 200" % (cols, like, extra), ["%" + w + "%" for w in words] + args).fetchall()
                scored = []
                for r in rows:
                    d = self._row(r)
                    hits = sum(1 for w in words if w in d["content"].lower())
                    scored.append((d, hits + 0.5 * d["importance"]))
        scored.sort(key=lambda x: -x[1])
        return [d for d, _ in scored[:limit]]

    def relevant_context(self, text: str, token_budget: int = 400, for_cloud: bool = False) -> str:
        """Text block for the system prompt. Returns '' when memory is off, or in private mode when the target is a cloud provider."""
        if not self.enabled or (for_cloud and self.private_mode):
            return ""
        hits = self.search(text, limit=8, include_sensitive=not for_cloud)
        always = [m for m in self.list(kind="instruction", limit=5) if not (for_cloud and m["sensitive"])]
        lines, used, seen = [], 0, set()
        for m in always + hits:
            if m["id"] in seen:
                continue
            seen.add(m["id"])
            cost = len(m["content"]) // 4 + 2
            if used + cost > token_budget:
                break
            lines.append("- (%s) %s" % (m["category"], m["content"]))
            used += cost
        return "\n".join(lines)

    # ------------------------------------------------------------ export / import / backup
    def export_json(self, include_sensitive: bool = False) -> str:
        items = [m for m in self.list(limit=100000) if include_sensitive or not m["sensitive"]]
        return json.dumps({"format": "jarvis-memory", "version": 1, "items": [{k: m[k] for k in ("kind", "category", "content", "importance", "project", "sensitive")} for m in items]},
                          ensure_ascii=False, indent=2)

    def import_json(self, text: str) -> Dict[str, int]:
        self._need_enabled()
        try:
            doc = json.loads(text)
            assert doc["format"] == "jarvis-memory" and doc["version"] == 1 and isinstance(doc["items"], list)
        except Exception:
            raise ValueError("not a JARVIS memory export")
        added = skipped = 0
        before = self.stats()["total"]
        for it in doc["items"][:50000]:
            try:
                self.add(it["content"], it.get("kind", "long"), it.get("category", "general"), int(it.get("importance", 3)), it.get("project", ""), "import",
                         allow_sensitive=bool(it.get("sensitive")))
            except (ValueError, KeyError, TypeError, SensitiveContentError):
                skipped += 1
        added = self.stats()["total"] - before
        return {"added": added, "skipped_or_duplicate": len(doc["items"]) - added}

    def backup(self, out_path: str, passphrase: Optional[str] = None) -> str:
        tmp = out_path + ".tmp"
        dest = sqlite3.connect(tmp)
        with self.lock:
            self.db.backup(dest)
        dest.close()
        with open(tmp, "rb") as fh:
            data = fh.read()
        os.remove(tmp)
        if passphrase:
            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            salt = os.urandom(16)
            key = base64.urlsafe_b64encode(PBKDF2HMAC(hashes.SHA256(), 32, salt, 200_000).derive(passphrase.encode()))
            data = MAGIC + salt + Fernet(key).encrypt(data)
        with open(out_path, "wb") as fh:
            fh.write(data)
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass
        return out_path

    @classmethod
    def restore(cls, backup_path: str, target_path: str, passphrase: Optional[str] = None) -> "MemoryStore":
        with open(backup_path, "rb") as fh:
            data = fh.read()
        if data.startswith(MAGIC):
            if not passphrase:
                raise ValueError("this backup is encrypted; a passphrase is required")
            from cryptography.fernet import Fernet, InvalidToken
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            salt = data[len(MAGIC):len(MAGIC) + 16]
            key = base64.urlsafe_b64encode(PBKDF2HMAC(hashes.SHA256(), 32, salt, 200_000).derive(passphrase.encode()))
            try:
                data = Fernet(key).decrypt(data[len(MAGIC) + 16:])
            except InvalidToken:
                raise ValueError("wrong passphrase or damaged backup")
        if not data.startswith(b"SQLite format 3"):
            raise ValueError("not a JARVIS memory backup")
        with open(target_path, "wb") as fh:
            fh.write(data)
        return cls(target_path)
