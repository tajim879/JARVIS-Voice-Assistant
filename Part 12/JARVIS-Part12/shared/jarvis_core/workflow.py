"""Workflow engine: JSON workflows with triggers, conditions, variables, delays, notifications and AI /
extension / device steps. Steps that touch the outside world go through handlers the application supplies, and
a workflow only runs when the user has approved the permission set it needs (permission review)."""
import copy
import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

STEP_TYPES = {"set", "if", "delay", "notify", "ai", "extension", "device", "file_write", "log", "stop"}
MAX_STEPS, MAX_DEPTH, MAX_EXECUTED, MAX_DELAY = 100, 5, 1000, 3600
TEMPLATE = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")


# ----------------------------------------------------------------------------- conditions (no eval)
_TOKEN = re.compile(r"\s*(?:(?P<num>-?\d+(?:\.\d+)?)|(?P<str>'[^']*'|\"[^\"]*\")|(?P<op>==|!=|<=|>=|<|>)|(?P<word>[A-Za-z_][\w.]*)|(?P<paren>[()]))")


def _tokenize(text: str) -> List[tuple]:
    out, pos = [], 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == "":
                break
            raise ValueError("cannot parse condition near %r" % text[pos:pos + 12])
        pos = m.end()
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
    return out


class _Cond:
    def __init__(self, text, variables):
        self.t, self.i, self.v = _tokenize(text), 0, variables

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def parse(self):
        val = self.or_()
        if self.i != len(self.t):
            raise ValueError("unexpected %r in condition" % (self.peek()[1],))
        return bool(val)

    def or_(self):
        v = self.and_()
        while self.peek() == ("word", "or"):
            self.take()
            r = self.and_()
            v = bool(v) or bool(r)
        return v

    def and_(self):
        v = self.not_()
        while self.peek() == ("word", "and"):
            self.take()
            r = self.not_()
            v = bool(v) and bool(r)
        return v

    def not_(self):
        if self.peek() == ("word", "not"):
            self.take()
            return not self.not_()
        return self.cmp()

    def operand(self):
        kind, val = self.take()
        if kind == "paren" and val == "(":
            v = self.or_()
            if self.take() != ("paren", ")"):
                raise ValueError("missing )")
            return v
        if kind == "num":
            return float(val) if "." in val else int(val)
        if kind == "str":
            return val[1:-1]
        if kind == "word":
            if val in ("true", "false"):
                return val == "true"
            return lookup(self.v, val)
        raise ValueError("incomplete condition")

    def cmp(self):
        left = self.operand()
        kind, val = self.peek()
        if kind == "op" or (kind == "word" and val in ("contains", "startswith")):
            self.take()
            right = self.operand()
            try:
                if val == "==": return left == right
                if val == "!=": return left != right
                if val == "contains": return str(right) in str(left)
                if val == "startswith": return str(left).startswith(str(right))
                l2, r2 = (float(left), float(right))
                return {"<": l2 < r2, "<=": l2 <= r2, ">": l2 > r2, ">=": l2 >= r2}[val]
            except (TypeError, ValueError):
                return False
        return left


def lookup(variables: dict, dotted: str):
    cur: Any = variables
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return ""
    return cur


def render(value: Any, variables: dict) -> Any:
    if isinstance(value, str):
        return TEMPLATE.sub(lambda m: str(lookup(variables, m.group(1))), value)
    if isinstance(value, dict):
        return {k: render(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, variables) for v in value]
    return value


# ----------------------------------------------------------------------------- validation
def validate_workflow(wf: Any) -> List[str]:
    problems: List[str] = []
    if not isinstance(wf, dict):
        return ["workflow must be a JSON object"]
    if not re.fullmatch(r"[\w.-]{1,64}", str(wf.get("id", ""))):
        problems.append("id must be 1-64 characters: letters, digits, . _ -")
    if not str(wf.get("name", "")).strip():
        problems.append("name is required")
    trig = wf.get("trigger", {"type": "manual"})
    if not isinstance(trig, dict) or trig.get("type") not in ("manual", "schedule", "event"):
        problems.append("trigger.type must be manual, schedule or event")
    elif trig["type"] == "schedule":
        every, at = trig.get("everySeconds"), trig.get("at")
        if not ((isinstance(every, int) and every >= 60) or (isinstance(at, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at))):
            problems.append("schedule needs everySeconds (>= 60) or at 'HH:MM'")
    elif trig["type"] == "event" and not str(trig.get("event", "")).startswith(("jarvis.", "ext.")):
        problems.append("event trigger needs an event name starting with jarvis. or ext.")
    steps = wf.get("steps")
    if not isinstance(steps, list) or not steps:
        problems.append("steps must be a non-empty list")
        return problems
    count = [0]
    ids: Set[str] = set()

    def walk(lst, depth, path):
        if depth > MAX_DEPTH:
            problems.append("%s: nesting deeper than %d" % (path, MAX_DEPTH))
            return
        for i, s in enumerate(lst):
            where = "%s[%d]" % (path, i)
            count[0] += 1
            if not isinstance(s, dict) or s.get("type") not in STEP_TYPES:
                problems.append("%s: unknown step type %r" % (where, s.get("type") if isinstance(s, dict) else s))
                continue
            sid = s.get("id")
            if sid is not None:
                if sid in ids:
                    problems.append("%s: duplicate step id %s" % (where, sid))
                ids.add(sid)
            t = s["type"]
            if t == "delay" and not (isinstance(s.get("seconds"), (int, float)) and 0 <= s["seconds"] <= MAX_DELAY):
                problems.append("%s: delay seconds must be 0-%d" % (where, MAX_DELAY))
            if t == "set" and not re.fullmatch(r"\w{1,32}", str(s.get("name", ""))):
                problems.append("%s: set needs a variable name" % where)
            if t == "if":
                try:
                    if not str(s.get("condition", "")).strip():
                        raise ValueError("empty condition")
                    _Cond(str(s["condition"]), {}).parse()        # dry run on empty variables: catches syntax errors only
                except ValueError as exc:
                    problems.append("%s: %s" % (where, exc))
                walk(s.get("then", []), depth + 1, where + ".then")
                walk(s.get("else", []), depth + 1, where + ".else")
            if t == "ai" and not str(s.get("prompt", "")).strip():
                problems.append("%s: ai step needs a prompt" % where)
            if t == "extension" and not (s.get("extension") and s.get("tool")):
                problems.append("%s: extension step needs extension and tool" % where)
            if t == "device" and not (s.get("device") and s.get("action")):
                problems.append("%s: device step needs device and action" % where)
            if t == "file_write" and not str(s.get("path", "")).strip():
                problems.append("%s: file_write needs a path" % where)

    walk(steps, 1, "steps")
    if count[0] > MAX_STEPS:
        problems.append("more than %d steps" % MAX_STEPS)
    return problems


def required_permissions(wf: dict) -> Set[str]:
    perms: Set[str] = set()

    def walk(lst):
        for s in lst:
            t = s.get("type")
            if t == "ai": perms.add("ai")
            elif t == "notify": perms.add("notifications")
            elif t == "extension": perms.add("extension:" + str(s.get("extension")))
            elif t == "device": perms.add("device:" + str(s.get("device")))
            elif t == "file_write": perms.add("file-write")
            elif t == "if":
                walk(s.get("then", [])); walk(s.get("else", []))
    walk(wf.get("steps", []))
    return perms


# ----------------------------------------------------------------------------- engine
@dataclass
class StepLog:
    step: str
    type: str
    status: str
    detail: str = ""
    seconds: float = 0.0


@dataclass
class Run:
    id: str
    workflow_id: str
    status: str = "running"            # running | success | failed | cancelled | refused
    started: float = field(default_factory=time.time)
    finished: float = 0.0
    log: List[StepLog] = field(default_factory=list)
    variables: Dict[str, Any] = field(default_factory=dict)
    error: str = ""


class _Stop(Exception):
    pass


class Engine:
    def __init__(self, handlers: Optional[Dict[str, Callable[[dict, dict], Any]]] = None, sleep: Callable[[float], None] = None):
        self.handlers = handlers or {}
        self._sleep = sleep or time.sleep
        self._cancel: Dict[str, threading.Event] = {}

    def cancel(self, run_id: str) -> None:
        if run_id in self._cancel:
            self._cancel[run_id].set()

    def run(self, wf: dict, trigger: Optional[dict] = None, approved: Optional[Set[str]] = None) -> Run:
        run = Run(uuid.uuid4().hex[:12], str(wf.get("id")))
        problems = validate_workflow(wf)
        if problems:
            run.status, run.error = "refused", "invalid workflow: " + "; ".join(problems[:3])
            run.finished = time.time()
            return run
        missing = required_permissions(wf) - set(approved or ())
        if missing:
            run.status, run.error = "refused", "permission review needed: " + ", ".join(sorted(missing))
            run.finished = time.time()
            return run
        cancel = self._cancel[run.id] = threading.Event()
        run.variables = copy.deepcopy(wf.get("variables", {}))
        run.variables["trigger"] = trigger or {}
        executed = [0]

        def exec_list(steps):
            for s in steps:
                if cancel.is_set():
                    raise _Stop("cancelled")
                executed[0] += 1
                if executed[0] > MAX_EXECUTED:
                    raise RuntimeError("step limit exceeded")
                t0, sid, t = time.time(), s.get("id") or s["type"], s["type"]
                try:
                    detail = self.step(s, run.variables, exec_list, cancel)
                    run.log.append(StepLog(sid, t, "ok", str(detail or "")[:200], round(time.time() - t0, 3)))
                except _Stop:
                    raise
                except Exception as exc:
                    run.log.append(StepLog(sid, t, "failed", str(exc)[:300], round(time.time() - t0, 3)))
                    if not s.get("continueOnError"):
                        raise

        try:
            exec_list(wf["steps"])
            run.status = "success"
        except _Stop as exc:
            run.status = "cancelled" if str(exc) == "cancelled" else "success"
        except Exception as exc:
            run.status, run.error = "failed", str(exc)[:300]
        finally:
            run.finished = time.time()
            self._cancel.pop(run.id, None)
        return run

    def step(self, s: dict, v: dict, recurse, cancel) -> Any:
        t = s["type"]
        if t == "set":
            v[s["name"]] = render(s.get("value", ""), v)
            return "%s set" % s["name"]
        if t == "log":
            return render(str(s.get("message", "")), v)
        if t == "stop":
            raise _Stop("stop")
        if t == "delay":
            self._sleep(float(s["seconds"]))
            return "waited %ss" % s["seconds"]
        if t == "if":
            branch = s.get("then", []) if _Cond(str(s["condition"]), v).parse() else s.get("else", [])
            recurse(branch)
            return "then" if branch is s.get("then") else "else"
        handler = self.handlers.get(t)
        if handler is None:
            raise RuntimeError("'%s' steps are not available in this setup" % t)
        result = handler(render({k: x for k, x in s.items() if k not in ("then", "else")}, v), v)
        if s.get("save_as"):
            v[str(s["save_as"])] = result
        return result if isinstance(result, str) else json.dumps(result, default=str)[:120] if result is not None else "ok"


# ----------------------------------------------------------------------------- persistence + scheduling
class WorkflowStore:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.RLock()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY, body TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, updated REAL);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, workflow_id TEXT, started REAL, finished REAL, status TEXT, error TEXT, log TEXT);
        """)

    def save(self, wf: dict) -> None:
        problems = validate_workflow(wf)
        if problems:
            raise ValueError("; ".join(problems))
        with self.lock, self.db:
            self.db.execute("INSERT INTO workflows(id,body,enabled,updated) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body, updated=excluded.updated",
                            (wf["id"], json.dumps(wf), 1 if wf.get("enabled", True) else 0, time.time()))

    def get(self, wf_id: str) -> Optional[dict]:
        with self.lock:
            r = self.db.execute("SELECT body, enabled FROM workflows WHERE id=?", (wf_id,)).fetchone()
        if not r:
            return None
        wf = json.loads(r[0])
        wf["enabled"] = bool(r[1])
        return wf

    def list(self) -> List[dict]:
        with self.lock:
            rows = self.db.execute("SELECT body, enabled FROM workflows ORDER BY id").fetchall()
        return [dict(json.loads(b), enabled=bool(e)) for b, e in rows]

    def delete(self, wf_id: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM workflows WHERE id=?", (wf_id,))
            self.db.execute("DELETE FROM runs WHERE workflow_id=?", (wf_id,))

    def set_enabled(self, wf_id: str, enabled: bool) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE workflows SET enabled=? WHERE id=?", (1 if enabled else 0, wf_id))

    def duplicate(self, wf_id: str, new_id: Optional[str] = None) -> dict:
        wf = self.get(wf_id)
        if wf is None:
            raise KeyError(wf_id)
        wf["id"] = new_id or (wf_id + "-copy-" + uuid.uuid4().hex[:4])
        wf["name"] = wf["name"] + " (copy)"
        wf["enabled"] = False
        self.save(wf)
        return wf

    def record(self, run: Run) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?,?,?)", (run.id, run.workflow_id, run.started, run.finished, run.status, run.error,
                            json.dumps([l.__dict__ for l in run.log])))
            self.db.execute("DELETE FROM runs WHERE id IN (SELECT id FROM runs WHERE workflow_id=? ORDER BY started DESC LIMIT -1 OFFSET 100)", (run.workflow_id,))

    def history(self, wf_id: str, limit: int = 20) -> List[dict]:
        with self.lock:
            rows = self.db.execute("SELECT id,started,finished,status,error,log FROM runs WHERE workflow_id=? ORDER BY started DESC LIMIT ?", (wf_id, limit)).fetchall()
        return [{"id": r[0], "started": r[1], "finished": r[2], "status": r[3], "error": r[4], "log": json.loads(r[5])} for r in rows]


def due_workflows(workflows: List[dict], now: float, last_run: Dict[str, float]) -> List[dict]:
    """Pure scheduling decision: which enabled schedule-triggered workflows should run at `now`."""
    out = []
    lt = time.localtime(now)
    for wf in workflows:
        trig = wf.get("trigger") or {}
        if not wf.get("enabled", True) or trig.get("type") != "schedule":
            continue
        last = last_run.get(wf["id"], 0)
        if trig.get("everySeconds"):
            if now - last >= trig["everySeconds"]:
                out.append(wf)
        elif trig.get("at") == "%02d:%02d" % (lt.tm_hour, lt.tm_min) and now - last > 90:
            out.append(wf)
    return out
