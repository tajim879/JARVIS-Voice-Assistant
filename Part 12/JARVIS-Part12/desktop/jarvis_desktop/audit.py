"""Persistent, size-limited audit log (JSON lines) plus an in-memory ring and listeners for the GUI."""
import json
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional

MAX_BYTES = 1_000_000


class AuditLog:
    def __init__(self, path: Optional[Path] = None, ring: int = 500):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._ring: Deque[Dict] = deque(maxlen=ring)
        self._listeners: List[Callable[[Dict], None]] = []

    def subscribe(self, fn: Callable[[Dict], None]) -> None:
        self._listeners.append(fn)

    def recent(self) -> List[Dict]:
        with self._lock:
            return list(self._ring)

    def log(self, kind: str, detail: str = "", **fields) -> Dict:
        entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "detail": str(detail)[:500]}
        for k, v in fields.items():
            entry[k] = str(v)[:200]
        with self._lock:
            self._ring.append(entry)
            if self.path is not None:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    if self.path.exists() and self.path.stat().st_size > MAX_BYTES:
                        self.path.replace(self.path.with_suffix(".log.1"))
                    new_file = not self.path.exists()
                    with open(self.path, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    if new_file:
                        try:
                            os.chmod(self.path, 0o600)   # commands may contain sensitive text
                        except Exception:
                            pass
                except Exception:
                    pass   # logging must never crash the agent
        for fn in list(self._listeners):
            try:
                fn(entry)
            except Exception:
                pass
        return entry
