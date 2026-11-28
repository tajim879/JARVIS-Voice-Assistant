"""JavaScript sandbox runtime: one isolated Node.js process per running extension (see runner.js for the layers)."""
import functools
import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import Future, TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any, Dict, List, Optional

RUNNER = Path(__file__).with_name("runner.js")
MAX_LINE = 1_000_000


@functools.lru_cache(maxsize=1)
def node_info() -> Dict[str, Any]:
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        return {"available": False, "reason": "Node.js was not found. Install Node.js 20+ to run JavaScript extensions."}
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
        major = int(out.lstrip("v").split(".")[0])
    except Exception:
        return {"available": False, "reason": "Node.js could not be started."}
    if major < 20:
        return {"available": False, "reason": "Node.js %s is too old; version 20+ is required for the permission model." % out}
    return {"available": True, "path": node, "version": out, "flag": "--permission" if major >= 22 else "--experimental-permission"}


@functools.lru_cache(maxsize=1)
def netns_available() -> bool:
    if not sys.platform.startswith("linux") or not shutil.which("unshare"):
        return False
    try:
        return subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=10).returncode == 0
    except Exception:
        return False



def sandbox_command(ext_dir: str, entry_file: str, heap_mb: int = 64, sync_timeout_ms: int = 5000,
                    node: Optional[str] = None, use_netns: Optional[bool] = None, script: Path = RUNNER) -> List[str]:
    """The exact command line used to start an extension process (exposed so tests can verify each layer)."""
    info = node_info()
    cmd = [node or info["path"], info["flag"], "--allow-fs-read=" + str(ext_dir), "--allow-fs-read=" + str(RUNNER.parent),
           "--max-old-space-size=%d" % heap_mb, str(script), str(ext_dir), entry_file, str(sync_timeout_ms)]
    if netns_available() if use_netns is None else use_netns:
        cmd = ["unshare", "-rn"] + cmd
    return cmd


def isolation_report() -> Dict[str, str]:
    """Honest description of what the sandbox enforces on THIS machine (shown in the Security Center)."""
    net = "blocked by the operating system (network namespace)" if netns_available() else \
        "blocked in-process only (best effort; not an operating-system boundary on this platform)"
    return {"filesystem": "read-only access to the extension folder only (Node permission model)",
            "processes": "cannot start child processes, workers or native addons (Node permission model)",
            "network": net, "memory": "heap limited to 64 MB", "time": "per-call timeout and 5 s limit on synchronous code",
            "api": "only permission-checked jarvis.* calls"}


class RuntimeCrashed(Exception):
    pass


class JsRuntime:
    def __init__(self, ext_dir: str, manifest: dict, context, node: Optional[str] = None, call_timeout: float = 10.0,
                 heap_mb: int = 64, sync_timeout_ms: int = 5000, use_netns: Optional[bool] = None):
        info = node_info()
        if not info["available"]:
            raise RuntimeError(info["reason"])
        self.ext_dir, self.manifest, self.ctx = str(ext_dir), manifest, context
        self.call_timeout = call_timeout
        self.exports: List[str] = []
        self._pending: Dict[int, Future] = {}
        self._ids = 0
        self._lock = threading.Lock()
        self._wlock = threading.Lock()
        self._ready = Future()
        cmd = sandbox_command(self.ext_dir, manifest["entry"]["file"], heap_mb, sync_timeout_ms, node, use_netns)
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", bufsize=1)
        self._threads = [threading.Thread(target=self._read_loop, daemon=True), threading.Thread(target=self._drain_stderr, daemon=True)]
        for th in self._threads:
            th.start()
        try:
            self._ready.result(timeout=10)
        except Exception:
            self.stop()
            raise RuntimeCrashed("the extension did not start (see its log)")
        context.bus.attach(context.ext_id, self.deliver_event)

    # ------------------------------------------------------------ io
    def _send(self, obj: dict) -> None:
        with self._wlock:
            try:
                self.proc.stdin.write(json.dumps(obj) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, ValueError, OSError):
                pass

    def _drain_stderr(self):
        for line in self.proc.stderr:
            self.ctx.store.log(self.ctx.ext_id, "warn", "stderr: " + line.strip()[:300])

    def _read_loop(self):
        for line in self.proc.stdout:
            if len(line) > MAX_LINE:
                continue
            try:
                m = json.loads(line)
            except ValueError:
                continue
            t = m.get("t")
            if t == "ready":
                self.exports = m.get("exports", [])
                if not self._ready.done():
                    self._ready.set_result(True)
            elif t == "fatal":
                self.ctx.store.log(self.ctx.ext_id, "error", m.get("error", "fatal"))
                if not self._ready.done():
                    self._ready.set_exception(RuntimeCrashed(m.get("error", "fatal")))
            elif t == "log":
                self.ctx.store.log(self.ctx.ext_id, m.get("level", "info"), "js: " + str(m.get("msg", "")))
            elif t == "call":
                threading.Thread(target=self._serve_call, args=(m,), daemon=True).start()
            elif t == "result":
                with self._lock:
                    fut = self._pending.pop(m.get("id"), None)
                if fut and not fut.done():
                    if m.get("ok"):
                        fut.set_result(m.get("value"))
                    else:
                        fut.set_exception(RuntimeError((m.get("error") or {}).get("message", "error")))
        with self._lock:
            pending, self._pending = list(self._pending.values()), {}
        for fut in pending:
            if not fut.done():
                fut.set_exception(RuntimeCrashed("the extension process ended"))
        if not self._ready.done():
            self._ready.set_exception(RuntimeCrashed("the extension process ended before it was ready"))
        self.ctx.store.log(self.ctx.ext_id, "info", "extension process exited (code %s)" % self.proc.poll())

    def _serve_call(self, m: dict):
        res = self.ctx.dispatch(str(m.get("method")), m.get("params") if isinstance(m.get("params"), dict) else {})
        self._send({"t": "reply", "id": m.get("id"), "ok": res["ok"], "value": res.get("value"), "error": res.get("error")})

    # ------------------------------------------------------------ api
    @property
    def alive(self) -> bool:
        return self.proc.poll() is None

    def invoke(self, fn: str, args: Any = None, timeout: Optional[float] = None) -> Any:
        if not self.alive:
            raise RuntimeCrashed("the extension is not running")
        with self._lock:
            self._ids += 1
            cid = self._ids
            fut: Future = Future()
            self._pending[cid] = fut
        self._send({"t": "invoke", "id": cid, "fn": fn, "args": args})
        try:
            return fut.result(timeout=timeout or self.call_timeout)
        except FutureTimeout:
            self.ctx.store.log(self.ctx.ext_id, "error", "%s timed out; the extension was stopped" % fn)
            self.stop()
            raise TimeoutError("the extension did not answer in time and was stopped")

    def deliver_event(self, name: str, payload: Any) -> None:
        self._send({"t": "event", "name": name, "payload": payload})

    def stop(self) -> None:
        self.ctx.bus.detach(self.ctx.ext_id)
        self._send({"t": "stop"})
        try:
            self.proc.wait(timeout=1.5)
        except Exception:
            self.proc.kill()
            try:
                self.proc.wait(timeout=3)
            except Exception:
                pass
        for th in self._threads:                       # readers end at EOF once the process is gone
            th.join(timeout=2)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except Exception:
                pass
