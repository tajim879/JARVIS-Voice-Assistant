"""Provider adapters. One class per wire protocol; new providers are added by subclassing Provider."""
import ipaddress
import json
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from .keystore import SecretStore
from .transport import ProviderError, UrllibTransport

DEFAULT_ENDPOINTS = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com",
                     "gemini": "https://generativelanguage.googleapis.com", "openai-compatible": "", "local-openai": "http://127.0.0.1:11434/v1"}
KINDS = tuple(DEFAULT_ENDPOINTS)


@dataclass
class ProviderConfig:
    id: str
    name: str
    kind: str
    endpoint: str = ""
    models: List[str] = field(default_factory=list)
    default_model: str = ""
    api_key_ref: str = ""                       # name in the SecretStore, never the key itself
    timeout: float = 30.0
    enabled: bool = True
    capabilities: Dict[str, bool] = field(default_factory=lambda: {"streaming": True, "vision": False, "tools": False})
    cost_tier: int = 2                          # 0 free/local, 1 low, 2 medium, 3 high
    priority: int = 50                          # higher = preferred when quality ordering is used
    tags: List[str] = field(default_factory=list)

    def resolved_endpoint(self) -> str:
        return (self.endpoint or DEFAULT_ENDPOINTS.get(self.kind, "")).rstrip("/")


def host_is_local(endpoint: str) -> bool:
    """Locality is computed from the endpoint, never taken from a user-editable flag, so a remote server can't be mislabelled 'local'."""
    host = urllib.parse.urlsplit(endpoint).hostname or ""
    if host in ("localhost",) or host.endswith(".localhost"):
        return True
    try:
        a = ipaddress.ip_address(host)
        return a.is_loopback or a.is_private or a.is_link_local
    except ValueError:
        return False


def validate_config(cfg: ProviderConfig) -> List[str]:
    problems = []
    if cfg.kind not in KINDS:
        problems.append("kind must be one of %s" % (KINDS,))
    ep = cfg.resolved_endpoint()
    u = urllib.parse.urlsplit(ep)
    if not ep or u.scheme not in ("http", "https") or not u.hostname:
        problems.append("endpoint must be a full http(s) URL")
    elif u.scheme == "http" and not host_is_local(ep):
        problems.append("plain http is only allowed for local/private endpoints; use https for %s" % u.hostname)
    if u.username or u.password:
        problems.append("credentials must not be placed in the endpoint URL; use the API key setting")
    if not cfg.id or not all(c.isalnum() or c in "-_" for c in cfg.id):
        problems.append("id may contain letters, digits, - and _")
    if cfg.timeout <= 0 or cfg.timeout > 600:
        problems.append("timeout must be between 1 and 600 seconds")
    return problems


@dataclass
class ChatRequest:
    messages: List[Dict[str, str]]
    model: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 1024
    task: str = "chat"
    needs: Set[str] = field(default_factory=set)       # {"vision", "tools"}
    private: bool = False                               # contains private data: must not reach a cloud provider
    stream: bool = False


@dataclass
class ChatResult:
    text: str
    provider_id: str
    model: str
    usage: Dict[str, Optional[int]] = field(default_factory=lambda: {"input_tokens": None, "output_tokens": None})
    finish: str = ""


class Provider:
    def __init__(self, cfg: ProviderConfig, keys: SecretStore, transport=None):
        self.cfg, self.keys, self.t = cfg, keys, transport or UrllibTransport()
        self.last_usage: Dict[str, Optional[int]] = {"input_tokens": None, "output_tokens": None}

    @property
    def id(self) -> str:
        return self.cfg.id

    @property
    def is_local(self) -> bool:
        return host_is_local(self.cfg.resolved_endpoint())

    def _key(self, required: bool = True) -> str:
        key = self.keys.get(self.cfg.api_key_ref) if self.cfg.api_key_ref else None
        if required and not key and not self.is_local:
            raise ProviderError("auth", "no API key is configured for %s" % self.cfg.name)
        return key or ""

    def model_for(self, req: ChatRequest) -> str:
        model = req.model or self.cfg.default_model or (self.cfg.models[0] if self.cfg.models else "")
        if not model:
            raise ProviderError("bad_request", "no model is selected for %s" % self.cfg.name)
        return model

    def chat(self, req: ChatRequest) -> ChatResult: raise NotImplementedError
    def stream(self, req: ChatRequest) -> Iterator[str]: raise NotImplementedError
    def health(self) -> Tuple[bool, str]: raise NotImplementedError
    def list_models(self) -> List[str]: return list(self.cfg.models)

    def _health_via(self, fn) -> Tuple[bool, str]:
        try:
            fn()
            return True, "connected"
        except ProviderError as e:
            return False, {"auth": "the API key was rejected", "rate_limit": "rate limited", "timeout": "timed out",
                           "unreachable": "unreachable", "server": "the service reports an error"}.get(e.kind, str(e))


def _sse(lines: Iterator[str]) -> Iterator[str]:
    for line in lines:
        if line.startswith("data:"):
            yield line[5:].strip()


class OpenAIProvider(Provider):
    """OpenAI and every OpenAI-compatible server (Ollama, LM Studio, llama.cpp server, vLLM, OpenRouter...)."""

    def _headers(self) -> Dict[str, str]:
        key = self._key(required=self.cfg.kind == "openai")
        return {"Authorization": "Bearer " + key} if key else {}

    def _payload(self, req, stream):
        p = {"model": self.model_for(req), "messages": req.messages, "temperature": req.temperature, "max_tokens": req.max_tokens}
        if stream:
            p["stream"] = True
            p["stream_options"] = {"include_usage": True}
        return p

    def chat(self, req):
        d = self.t.post_json(self.cfg.resolved_endpoint() + "/chat/completions", self._headers(), self._payload(req, False), self.cfg.timeout)
        try:
            ch = d["choices"][0]
            text = ch["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise ProviderError("invalid_response", "unexpected reply from %s" % self.cfg.name)
        u = d.get("usage") or {}
        return ChatResult(text, self.id, d.get("model", self.model_for(req)), {"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens")}, ch.get("finish_reason") or "")

    def stream(self, req):
        self.last_usage = {"input_tokens": None, "output_tokens": None}
        for data in _sse(self.t.stream_lines(self.cfg.resolved_endpoint() + "/chat/completions", self._headers(), self._payload(req, True), self.cfg.timeout)):
            if data == "[DONE]":
                return
            try:
                d = json.loads(data)
            except ValueError:
                continue
            if d.get("usage"):
                self.last_usage = {"input_tokens": d["usage"].get("prompt_tokens"), "output_tokens": d["usage"].get("completion_tokens")}
            for ch in d.get("choices") or []:
                piece = (ch.get("delta") or {}).get("content")
                if piece:
                    yield piece

    def list_models(self):
        d = self.t.get_json(self.cfg.resolved_endpoint() + "/models", self._headers(), self.cfg.timeout)
        return sorted(m["id"] for m in d.get("data", []) if isinstance(m, dict) and "id" in m)

    def health(self):
        return self._health_via(lambda: self.list_models())


class AnthropicProvider(Provider):
    VERSION = "2023-06-01"

    def _headers(self):
        return {"x-api-key": self._key(), "anthropic-version": self.VERSION}

    def _payload(self, req, stream):
        system = "\n\n".join(m["content"] for m in req.messages if m["role"] == "system")
        msgs = [{"role": "assistant" if m["role"] == "assistant" else "user", "content": m["content"]} for m in req.messages if m["role"] != "system"]
        p = {"model": self.model_for(req), "max_tokens": req.max_tokens, "temperature": min(req.temperature, 1.0), "messages": msgs}
        if system:
            p["system"] = system
        if stream:
            p["stream"] = True
        return p

    def chat(self, req):
        d = self.t.post_json(self.cfg.resolved_endpoint() + "/v1/messages", self._headers(), self._payload(req, False), self.cfg.timeout)
        try:
            text = "".join(b.get("text", "") for b in d["content"] if b.get("type") == "text")
        except (KeyError, TypeError):
            raise ProviderError("invalid_response", "unexpected reply from %s" % self.cfg.name)
        u = d.get("usage") or {}
        return ChatResult(text, self.id, d.get("model", self.model_for(req)), {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")}, d.get("stop_reason") or "")

    def stream(self, req):
        usage = {"input_tokens": None, "output_tokens": None}
        self.last_usage = usage
        for data in _sse(self.t.stream_lines(self.cfg.resolved_endpoint() + "/v1/messages", self._headers(), self._payload(req, True), self.cfg.timeout)):
            try:
                d = json.loads(data)
            except ValueError:
                continue
            if d.get("type") == "content_block_delta" and (d.get("delta") or {}).get("type") == "text_delta":
                yield d["delta"]["text"]
            elif d.get("type") == "message_start":
                usage["input_tokens"] = ((d.get("message") or {}).get("usage") or {}).get("input_tokens")
            elif d.get("type") == "message_delta":
                usage["output_tokens"] = (d.get("usage") or {}).get("output_tokens")
            elif d.get("type") == "error":
                raise ProviderError("server", str((d.get("error") or {}).get("message", "stream error")))

    def health(self):
        return self._health_via(lambda: self.t.get_json(self.cfg.resolved_endpoint() + "/v1/models", self._headers(), self.cfg.timeout))


class GeminiProvider(Provider):
    def _headers(self):
        return {"x-goog-api-key": self._key()}            # header, never the URL (audit A-06)

    def _payload(self, req):
        system = "\n\n".join(m["content"] for m in req.messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in req.messages if m["role"] != "system"]
        p = {"contents": contents, "generationConfig": {"temperature": req.temperature, "maxOutputTokens": req.max_tokens}}
        if system:
            p["systemInstruction"] = {"parts": [{"text": system}]}
        return p

    @staticmethod
    def _text(d) -> str:
        try:
            return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError):
            raise ProviderError("invalid_response", "the model returned no text (it may have been blocked)")

    @staticmethod
    def _usage(d):
        u = d.get("usageMetadata") or {}
        return {"input_tokens": u.get("promptTokenCount"), "output_tokens": u.get("candidatesTokenCount")}

    def chat(self, req):
        model = self.model_for(req)
        d = self.t.post_json("%s/v1beta/models/%s:generateContent" % (self.cfg.resolved_endpoint(), urllib.parse.quote(model, safe="")), self._headers(), self._payload(req), self.cfg.timeout)
        return ChatResult(self._text(d), self.id, model, self._usage(d), (d["candidates"][0].get("finishReason") or ""))

    def stream(self, req):
        model = self.model_for(req)
        url = "%s/v1beta/models/%s:streamGenerateContent?alt=sse" % (self.cfg.resolved_endpoint(), urllib.parse.quote(model, safe=""))
        self.last_usage = {"input_tokens": None, "output_tokens": None}
        for data in _sse(self.t.stream_lines(url, self._headers(), self._payload(req), self.cfg.timeout)):
            try:
                d = json.loads(data)
            except ValueError:
                continue
            if d.get("usageMetadata"):
                self.last_usage = self._usage(d)
            try:
                yield self._text(d)
            except ProviderError:
                continue

    def health(self):
        return self._health_via(lambda: self.t.get_json(self.cfg.resolved_endpoint() + "/v1beta/models", self._headers(), self.cfg.timeout))


def make_provider(cfg: ProviderConfig, keys: SecretStore, transport=None) -> Provider:
    problems = validate_config(cfg)
    if problems:
        raise ValueError("; ".join(problems))
    cls = {"openai": OpenAIProvider, "openai-compatible": OpenAIProvider, "local-openai": OpenAIProvider,
           "anthropic": AnthropicProvider, "gemini": GeminiProvider}[cfg.kind]
    return cls(cfg, keys, transport)
