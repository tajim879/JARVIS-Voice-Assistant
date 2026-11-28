"""AI Router: chooses a provider per request using preference, task, capability, health, privacy, offline state and cost,
and falls back to the next candidate when allowed. Privacy rules are enforced here, not by callers."""
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional, Tuple

from .providers import ChatRequest, ChatResult, Provider
from .transport import ProviderError


class AllProvidersFailed(Exception):
    def __init__(self, reasons: List[Tuple[str, str]]):
        super().__init__("No AI provider could answer: " + "; ".join("%s: %s" % r for r in reasons))
        self.reasons = reasons


@dataclass
class RouterSettings:
    default_provider: str = ""
    fallback: bool = True
    local_only: bool = False                 # Local-only mode: nothing ever leaves the device
    cost_preference: str = "balanced"        # quality | balanced | low
    task_preferences: Dict[str, str] = field(default_factory=dict)      # e.g. {"code": "claude"}
    health_ttl: float = 60.0


EXPLAIN = {
    "auth": "The API key for %s was rejected or is missing. Check it in Settings > AI Providers.",
    "rate_limit": "%s is rate-limiting requests right now. Try again shortly or enable a fallback provider.",
    "timeout": "%s took too long to answer.",
    "unreachable": "%s could not be reached. Check your internet connection or the endpoint.",
    "server": "%s reported a server error.",
    "bad_request": "%s rejected the request (for example an unknown model).",
    "invalid_response": "%s returned a reply JARVIS could not read.",
}


def explain(provider_name: str, err: ProviderError) -> str:
    return EXPLAIN.get(err.kind, "%s failed.") % provider_name


class Router:
    def __init__(self, providers: Dict[str, Provider], settings: Optional[RouterSettings] = None,
                 is_online: Callable[[], bool] = lambda: True, clock: Callable[[], float] = time.time):
        self.providers, self.settings, self.is_online, self.clock = providers, settings or RouterSettings(), is_online, clock
        self._health: Dict[str, Tuple[float, bool, str]] = {}
        self._bad_keys: set = set()
        self.usage: Dict[str, Dict[str, int]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ selection
    def candidates(self, req: ChatRequest) -> Tuple[List[Provider], List[Tuple[str, str]]]:
        skipped: List[Tuple[str, str]] = []
        local_required = self.settings.local_only or req.private or not self.is_online()
        why_local = ("local-only mode" if self.settings.local_only else "the request contains private data" if req.private else "you are offline")
        pool: List[Provider] = []
        for p in self.providers.values():
            if not p.cfg.enabled:
                skipped.append((p.id, "disabled"))
            elif local_required and not p.is_local:
                skipped.append((p.id, "not local (%s)" % why_local))
            elif p.id in self._bad_keys:
                skipped.append((p.id, "API key rejected earlier this session"))
            elif any(not p.cfg.capabilities.get(n, False) for n in req.needs):
                skipped.append((p.id, "lacks capability: %s" % ",".join(sorted(req.needs))))
            elif self._down(p.id):
                skipped.append((p.id, "recent health check failed"))
            else:
                pool.append(p)
        if not pool and local_required:
            raise AllProvidersFailed([("router", "%s, and no local AI provider is available. Add or start a local model (Settings > Models)." % why_local.capitalize())] + skipped)

        pref = self.settings.task_preferences.get(req.task) or self.settings.default_provider
        mode = self.settings.cost_preference

        def key(p: Provider):
            first = 0 if p.id == pref else 1
            if mode == "low":
                return (first, p.cfg.cost_tier, -p.cfg.priority)
            if mode == "quality":
                return (first, -p.cfg.priority, p.cfg.cost_tier)
            return (first, -p.cfg.priority + 10 * p.cfg.cost_tier, 0)
        pool.sort(key=key)
        return pool, skipped

    def _down(self, pid: str) -> bool:
        h = self._health.get(pid)
        return bool(h and not h[1] and self.clock() - h[0] < self.settings.health_ttl)

    def check_health(self, pid: str, force: bool = True) -> Tuple[bool, str]:
        h = self._health.get(pid)
        if h and not force and self.clock() - h[0] < self.settings.health_ttl:
            return h[1], h[2]
        ok, msg = self.providers[pid].health()
        self._health[pid] = (self.clock(), ok, msg)
        if ok:
            self._bad_keys.discard(pid)
        return ok, msg

    # ------------------------------------------------------------ execution
    def _note(self, pid: str, key: str, n: int = 1) -> None:
        with self._lock:
            u = self.usage.setdefault(pid, {"calls": 0, "errors": 0, "input_tokens": 0, "output_tokens": 0})
            u[key] += n

    def _order(self, req) -> Tuple[List[Provider], List[Tuple[str, str]]]:
        pool, skipped = self.candidates(req)
        if not pool:
            raise AllProvidersFailed(skipped or [("router", "no AI provider is configured")])
        return (pool if self.settings.fallback else pool[:1]), skipped

    def _fail(self, p: Provider, e: ProviderError, reasons):
        self._note(p.id, "errors")
        if e.kind == "auth":
            self._bad_keys.add(p.id)
        if e.kind in ("unreachable", "timeout", "server"):
            self._health[p.id] = (self.clock(), False, str(e))
        reasons.append((p.cfg.name, explain(p.cfg.name, e)))

    def chat(self, req: ChatRequest) -> ChatResult:
        order, skipped = self._order(req)
        reasons: List[Tuple[str, str]] = []
        for p in order:
            try:
                res = p.chat(req)
                self._note(p.id, "calls")
                self._note(p.id, "input_tokens", res.usage.get("input_tokens") or 0)
                self._note(p.id, "output_tokens", res.usage.get("output_tokens") or 0)
                return res
            except ProviderError as e:
                self._fail(p, e, reasons)
        raise AllProvidersFailed(reasons)

    def stream(self, req: ChatRequest) -> Iterator[str]:
        """Yields text chunks. Falls back to the next provider only if the current one fails BEFORE producing output."""
        order, skipped = self._order(req)
        reasons: List[Tuple[str, str]] = []
        for p in order:
            started = False
            try:
                if p.cfg.capabilities.get("streaming", True):
                    for chunk in p.stream(req):
                        started = True
                        yield chunk
                    usage = p.last_usage
                else:
                    res = p.chat(req)
                    started = True
                    yield res.text
                    usage = res.usage
                self._note(p.id, "calls")
                self._note(p.id, "input_tokens", usage.get("input_tokens") or 0)
                self._note(p.id, "output_tokens", usage.get("output_tokens") or 0)
                return
            except ProviderError as e:
                self._fail(p, e, reasons)
                if started:
                    raise AllProvidersFailed(reasons + [("router", "the answer was interrupted part-way; it was not retried elsewhere")])
        raise AllProvidersFailed(reasons)

    def status(self) -> List[Dict]:
        out = []
        for p in self.providers.values():
            h = self._health.get(p.id)
            out.append({"id": p.id, "name": p.cfg.name, "enabled": p.cfg.enabled, "local": p.is_local, "default": p.id == self.settings.default_provider,
                        "healthy": None if h is None else h[1], "detail": "" if h is None else h[2], "key_rejected": p.id in self._bad_keys,
                        "usage": self.usage.get(p.id, {})})
        return out
