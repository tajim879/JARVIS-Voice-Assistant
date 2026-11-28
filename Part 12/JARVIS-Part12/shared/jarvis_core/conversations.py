"""Conversation history (short-term memory). Messages keep a snapshot of the persona name, so deleting or
switching a persona never alters or erases existing history."""
import json
import sqlite3
import threading
import time
import uuid
from typing import Dict, List, Optional


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class ConversationStore:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.RLock()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, title TEXT, created REAL, updated REAL,
                persona_id TEXT, persona_name TEXT, private INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, role TEXT NOT NULL,
                content TEXT NOT NULL, ts REAL, provider TEXT, model TEXT, tokens_in INTEGER, tokens_out INTEGER,
                FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE);
            CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id, id);
        """)
        self.db.execute("PRAGMA foreign_keys=ON")

    def create(self, title: str = "New conversation", persona_id: str = "", persona_name: str = "", private: bool = False) -> str:
        cid = uuid.uuid4().hex[:12]
        now = time.time()
        with self.lock, self.db:
            self.db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?)", (cid, title[:120], now, now, persona_id, persona_name, 1 if private else 0))
        return cid

    def add(self, cid: str, role: str, content: str, provider: str = "", model: str = "", tokens_in: Optional[int] = None, tokens_out: Optional[int] = None) -> None:
        if role not in ("system", "user", "assistant"):
            raise ValueError("bad role")
        with self.lock, self.db:
            self.db.execute("INSERT INTO messages(conversation_id,role,content,ts,provider,model,tokens_in,tokens_out) VALUES(?,?,?,?,?,?,?,?)",
                            (cid, role, content, time.time(), provider, model, tokens_in, tokens_out))
            self.db.execute("UPDATE conversations SET updated=? WHERE id=?", (time.time(), cid))

    def messages(self, cid: str) -> List[Dict]:
        with self.lock:
            rows = self.db.execute("SELECT role,content,ts,provider,model,tokens_in,tokens_out FROM messages WHERE conversation_id=? ORDER BY id", (cid,)).fetchall()
        return [dict(zip(("role", "content", "ts", "provider", "model", "tokens_in", "tokens_out"), r)) for r in rows]

    def list(self, limit: int = 50) -> List[Dict]:
        with self.lock:
            rows = self.db.execute("SELECT id,title,updated,persona_id,persona_name,private FROM conversations ORDER BY updated DESC LIMIT ?", (limit,)).fetchall()
        return [dict(zip(("id", "title", "updated", "persona_id", "persona_name", "private"), r)) for r in rows]

    def is_private(self, cid: str) -> bool:
        with self.lock:
            r = self.db.execute("SELECT private FROM conversations WHERE id=?", (cid,)).fetchone()
        return bool(r and r[0])

    def delete(self, cid: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM messages WHERE conversation_id=?", (cid,))
            self.db.execute("DELETE FROM conversations WHERE id=?", (cid,))

    def clear_all(self) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM messages")
            self.db.execute("DELETE FROM conversations")

    def search(self, text: str, limit: int = 20) -> List[Dict]:
        like = "%" + text.replace("%", r"\%").replace("_", r"\_") + "%"
        with self.lock:
            rows = self.db.execute("SELECT DISTINCT c.id,c.title FROM conversations c JOIN messages m ON m.conversation_id=c.id WHERE m.content LIKE ? ESCAPE '\\' LIMIT ?", (like, limit)).fetchall()
        return [{"id": r[0], "title": r[1]} for r in rows]

    def context(self, cid: str, system_prompt: str, max_tokens: int = 4000) -> List[Dict[str, str]]:
        """System prompt + as many of the most recent messages as fit in the token budget (oldest dropped first)."""
        budget = max_tokens - estimate_tokens(system_prompt)
        picked: List[Dict[str, str]] = []
        for m in reversed(self.messages(cid)):
            if m["role"] == "system":
                continue
            cost = estimate_tokens(m["content"]) + 4
            if cost > budget and picked:
                break
            budget -= cost
            picked.append({"role": m["role"], "content": m["content"]})
        return [{"role": "system", "content": system_prompt}] + list(reversed(picked))

    def export(self, cid: str) -> str:
        return json.dumps({"conversation": cid, "messages": self.messages(cid)}, ensure_ascii=False, indent=2)
