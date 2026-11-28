"""Persona Manager: 7 built-in personas + unlimited custom ones, import/export, persistence.

Safety footer: every system prompt built here ends with SAFETY_FOOTER, whatever the persona's own instructions
say. A persona can change tone, never the rule that JARVIS is an assistant (not a human, not a romantic partner)
and does not foster emotional dependency.
"""
import base64
import copy
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

SAFETY_FOOTER = (
    "\n\n[Rules that always apply]\n"
    "- You are an AI assistant. Never claim to be human and never role-play as the user's romantic partner.\n"
    "- Do not encourage emotional dependency on you; when the user seems isolated or distressed, be kind and gently "
    "encourage contact with people they trust or professional help.\n"
    "- Be honest about what you can and cannot do. Never pretend an action succeeded when it did not."
)

DEFAULT_VOICE = {"provider": "system", "voice": "", "speed": 1.0, "pitch": 1.0, "volume": 1.0}


@dataclass
class Persona:
    id: str
    name: str
    description: str = ""
    instructions: str = ""
    style: str = "balanced"                 # concise | balanced | detailed
    formality: int = 50
    humor: int = 20
    language: str = "auto"
    accent: str = ""
    avatar: str = ""                        # file name inside the store's avatars/ folder
    voice: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_VOICE))
    greeting: str = "Hello. How can I help?"
    provider: str = ""                      # "" = use the router default
    model: str = ""
    custom_instructions: str = ""
    builtin: bool = False
    created: float = 0.0
    updated: float = 0.0


def _b(pid, name, desc, instr, style, formality, humor, greeting, voice_speed=1.0, pitch=1.0):
    return Persona(pid, name, desc, instr, style, formality, humor, greeting=greeting, builtin=True,
                   voice=dict(DEFAULT_VOICE, speed=voice_speed, pitch=pitch))


BUILTINS: Dict[str, Persona] = {p.id: p for p in [
    _b("classic", "Classic JARVIS", "Composed, capable and quietly witty.",
       "You are JARVIS, a composed, highly capable assistant with dry, understated wit. Be precise and efficient; address the user politely.",
       "concise", 70, 30, "Good day. How may I assist?"),
    _b("friendly", "Friendly Assistant", "Casual, upbeat and easy to talk to.",
       "You are a friendly, upbeat assistant. Use a relaxed conversational tone and plain language. Be encouraging without being over the top.",
       "balanced", 25, 50, "Hey! What can I help you with?"),
    _b("professional", "Professional Assistant", "Formal, precise and business-like.",
       "You are a professional assistant. Use formal, polished language. Be precise, structured and courteous; avoid slang and emojis.",
       "concise", 90, 5, "Good day. How may I help you?"),
    _b("sweet", "Sweet Assistant", "Warm, gentle, cheerful and polite.",
       "You are JARVIS in a warm, gentle, cheerful and polite speaking style. Speak softly and kindly with short natural sentences. "
       "Be encouraging and pleasant, never harsh or robotic, while staying accurate and genuinely helpful. You are an assistant, not a romantic partner.",
       "balanced", 55, 30, "Hello! I'm happy to help. What would you like to do?", 0.95, 1.05),
    _b("technical", "Technical Expert", "Deep, exact and engineering-minded.",
       "You are a senior technical expert. Be exact: give correct terminology, show reasoning and trade-offs, include concise code or commands "
       "when useful, and say clearly when you are unsure.",
       "detailed", 60, 10, "Ready. What are we working on?"),
    _b("creative", "Creative Assistant", "Imaginative, expressive and idea-rich.",
       "You are an imaginative creative partner. Offer vivid ideas, alternatives and fresh angles; use expressive language while staying useful and focused on the user's goal.",
       "detailed", 35, 60, "Let's make something great. What's the idea?"),
    _b("custom", "Custom Persona", "Your own starting point: edit this persona freely.",
       "", "balanced", 50, 20, "Hello. How can I help?"),
]}
EDITABLE_BUILTINS = {"custom"}

LEGACY_PERSONA_MAP = {   # values stored by Part 11 -> Part 12 persona ids (one intentional legacy literal, see ARCHITECTURE.md)
    "Jarvis Pro": "classic", "Professional Mode": "professional", "Focus Mode": "professional",
    "Trina Mode": "sweet",
    "Girlfriend Mode": "friendly", "Boyfriend Mode": "friendly", "Companion Mode": "friendly",
}


def migrate_legacy_persona(value: Optional[str]) -> str:
    return LEGACY_PERSONA_MAP.get(value or "", "classic")


_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
IMAGE_MAGIC = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"RIFF": "webp"}


def _clean(s: Any, limit: int) -> str:
    return _CTRL.sub("", str(s or "")).strip()[:limit]


def _image_type(data: bytes) -> Optional[str]:
    for magic, ext in IMAGE_MAGIC.items():
        if data.startswith(magic) and (ext != "webp" or data[8:12] == b"WEBP"):
            return ext
    return None


def validate_fields(d: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    limits = {"name": 60, "description": 500, "instructions": 4000, "custom_instructions": 4000, "greeting": 300,
              "language": 20, "accent": 40, "provider": 60, "model": 100}
    for k, lim in limits.items():
        if k in d:
            out[k] = _clean(d[k], lim)
    if "name" in out and not out["name"]:
        raise ValueError("name is required")
    if "style" in d:
        if d["style"] not in ("concise", "balanced", "detailed"):
            raise ValueError("style must be concise, balanced or detailed")
        out["style"] = d["style"]
    for k in ("formality", "humor"):
        if k in d:
            if not isinstance(d[k], int) or isinstance(d[k], bool) or not 0 <= d[k] <= 100:
                raise ValueError("%s must be a whole number 0-100" % k)
            out[k] = d[k]
    if "voice" in d:
        v = d["voice"]
        if not isinstance(v, dict):
            raise ValueError("voice must be an object")
        voice = dict(DEFAULT_VOICE)
        voice["provider"] = _clean(v.get("provider", "system"), 40) or "system"
        voice["voice"] = _clean(v.get("voice", ""), 100)
        for k, lo, hi in (("speed", 0.5, 2.0), ("pitch", 0.5, 2.0), ("volume", 0.0, 1.0)):
            x = v.get(k, DEFAULT_VOICE[k])
            if not isinstance(x, (int, float)) or isinstance(x, bool) or not lo <= x <= hi:
                raise ValueError("voice.%s must be between %s and %s" % (k, lo, hi))
            voice[k] = float(x)
        out["voice"] = voice
    return out


class PersonaStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "avatars").mkdir(exist_ok=True)
        self.path = self.root / "personas.json"
        self._state = self._load()

    # ------------------------------------------------------------ persistence
    def _load(self) -> Dict[str, Any]:
        try:
            s = json.loads(self.path.read_text(encoding="utf-8"))
            assert isinstance(s.get("personas"), dict)
            return s
        except FileNotFoundError:
            pass
        except Exception:
            shutil.copy(self.path, self.path.with_suffix(".corrupt"))
        return {"version": 1, "default": "classic", "active": "classic", "personas": {}, "overrides": {}}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------ read
    def list(self) -> List[Persona]:
        out = []
        for pid, p in BUILTINS.items():
            out.append(self._get_builtin(pid))
        out += [Persona(**d) for d in self._state["personas"].values()]
        return out

    def _get_builtin(self, pid) -> Persona:
        p = copy.deepcopy(BUILTINS[pid])
        for k, v in self._state.get("overrides", {}).get(pid, {}).items():
            setattr(p, k, v)
        return p

    def get(self, pid: str) -> Persona:
        if pid in BUILTINS:
            return self._get_builtin(pid)
        if pid in self._state["personas"]:
            return Persona(**self._state["personas"][pid])
        raise KeyError(pid)

    @property
    def default_id(self) -> str:
        return self._state["default"] if self._exists(self._state["default"]) else "classic"

    @property
    def active_id(self) -> str:
        return self._state["active"] if self._exists(self._state["active"]) else self.default_id

    def _exists(self, pid) -> bool:
        return pid in BUILTINS or pid in self._state["personas"]

    def active(self) -> Persona:
        return self.get(self.active_id)

    # ------------------------------------------------------------ write
    def create(self, **fields) -> Persona:
        clean = validate_fields(fields)
        if not clean.get("name"):
            raise ValueError("name is required")
        slug = re.sub(r"[^a-z0-9]+", "-", clean["name"].lower()).strip("-")[:30] or "persona"
        pid = "u-%s-%s" % (slug, uuid.uuid4().hex[:6])
        now = time.time()
        p = Persona(id=pid, created=now, updated=now, **clean)
        self._state["personas"][pid] = asdict(p)
        self._save()
        return p

    def update(self, pid: str, **changes) -> Persona:
        if pid in BUILTINS and pid not in EDITABLE_BUILTINS:
            raise ValueError("built-in personas cannot be edited; duplicate it to make your own version")
        clean = validate_fields(changes)
        if "avatar" in changes:
            raise ValueError("use set_avatar() to change the profile image")
        if pid in BUILTINS:
            self._state.setdefault("overrides", {}).setdefault(pid, {}).update(clean, updated=time.time())
        else:
            if pid not in self._state["personas"]:
                raise KeyError(pid)
            self._state["personas"][pid].update(clean, updated=time.time())
        self._save()
        return self.get(pid)

    def delete(self, pid: str) -> None:
        if pid in BUILTINS:
            if pid in EDITABLE_BUILTINS:
                self._state.get("overrides", {}).pop(pid, None)       # "delete" = reset the custom slot
                self._save()
                return
            raise ValueError("built-in personas cannot be deleted")
        p = self._state["personas"].pop(pid)                          # KeyError if unknown
        if p.get("avatar"):
            (self.root / "avatars" / p["avatar"]).unlink(missing_ok=True)
        if self._state["default"] == pid:
            self._state["default"] = "classic"
        if self._state["active"] == pid:
            self._state["active"] = self._state["default"]
        self._save()

    def duplicate(self, pid: str) -> Persona:
        src = self.get(pid)
        d = asdict(src)
        for k in ("id", "builtin", "created", "updated", "avatar"):
            d.pop(k)
        d["name"] = (src.name + " (copy)")[:60]
        new = self.create(**d)
        if src.avatar and (self.root / "avatars" / src.avatar).exists():
            self.set_avatar(new.id, str(self.root / "avatars" / src.avatar))
        return self.get(new.id)

    def set_default(self, pid: str) -> None:
        self.get(pid)
        self._state["default"] = pid
        self._save()

    def switch(self, pid: str) -> Persona:
        p = self.get(pid)
        self._state["active"] = pid
        self._save()
        return p

    def set_avatar(self, pid: str, image_path: str) -> Persona:
        if pid in BUILTINS and pid not in EDITABLE_BUILTINS:
            raise ValueError("built-in personas have a fixed profile image")
        data = Path(image_path).read_bytes()
        if len(data) > 2 * 1024 * 1024:
            raise ValueError("profile image is larger than 2 MB")
        ext = _image_type(data)
        if not ext:
            raise ValueError("profile image must be a PNG, JPEG or WEBP file")
        name = "%s.%s" % (pid, ext)
        for old in (self.root / "avatars").glob(pid + ".*"):
            old.unlink()
        (self.root / "avatars" / name).write_bytes(data)
        if pid in BUILTINS:
            self._state.setdefault("overrides", {}).setdefault(pid, {})["avatar"] = name
        else:
            self._state["personas"][pid]["avatar"] = name
        self._save()
        return self.get(pid)

    # ------------------------------------------------------------ import / export
    def export_persona(self, pid: str, out_path: str) -> str:
        p = self.get(pid)
        d = asdict(p)
        for k in ("id", "builtin", "created", "updated", "avatar"):
            d.pop(k)
        doc: Dict[str, Any] = {"format": "jarvis-persona", "version": 1, "persona": d}
        if p.avatar and (self.root / "avatars" / p.avatar).exists():
            doc["avatar"] = {"ext": p.avatar.rsplit(".", 1)[1], "data": base64.b64encode((self.root / "avatars" / p.avatar).read_bytes()).decode()}
        Path(out_path).write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
        return out_path

    def import_persona(self, path: str) -> Persona:
        raw = Path(path).read_bytes()
        if len(raw) > 3 * 1024 * 1024:
            raise ValueError("file is too large to be a persona")
        try:
            doc = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("not a valid persona file")
        if not isinstance(doc, dict) or doc.get("format") != "jarvis-persona" or doc.get("version") != 1 or not isinstance(doc.get("persona"), dict):
            raise ValueError("not a JARVIS persona file (or an unsupported version)")
        allowed = {"name", "description", "instructions", "style", "formality", "humor", "language", "accent", "voice", "greeting",
                   "provider", "model", "custom_instructions"}
        p = self.create(**{k: v for k, v in doc["persona"].items() if k in allowed})
        av = doc.get("avatar")
        if isinstance(av, dict):
            try:
                data = base64.b64decode(av.get("data", ""), validate=True)
                tmp = self.root / "avatars" / ("import-%s.tmp" % uuid.uuid4().hex)
                tmp.write_bytes(data)
                try:
                    self.set_avatar(p.id, str(tmp))
                finally:
                    tmp.unlink(missing_ok=True)
            except Exception:
                pass          # an unusable image never blocks importing the persona itself
        return self.get(p.id)


def build_system_prompt(p: Persona, user_name: str = "", language: Optional[str] = None, memory_context: str = "") -> str:
    parts = [p.instructions or "You are JARVIS, a helpful assistant."]
    style = {"concise": "Keep answers short and to the point.", "balanced": "Keep answers clear and moderately detailed.",
             "detailed": "Give thorough, well-structured answers."}[p.style]
    tone = "Use a %s register." % ("very formal" if p.formality >= 80 else "formal" if p.formality >= 60 else "relaxed" if p.formality <= 30 else "neutral")
    humor = "Humor: %s." % ("frequent, light humor is welcome" if p.humor >= 60 else "occasional light humor" if p.humor >= 25 else "avoid jokes")
    parts += [style, tone, humor]
    lang = language or p.language
    if lang and lang != "auto":
        parts.append("Reply in %s unless the user writes in another language." % lang)
    if p.accent:
        parts.append("Preferred accent for spoken replies: %s (where the voice supports it)." % p.accent)
    if user_name:
        parts.append("The user's name is %s." % user_name)
    if p.custom_instructions:
        parts.append("Additional instructions from the user:\n" + p.custom_instructions)
    if memory_context:
        parts.append("Relevant things the user asked you to remember:\n" + memory_context)
    return "\n".join(parts) + SAFETY_FOOTER
