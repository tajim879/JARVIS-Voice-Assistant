"""Natural-speech planning and the voice session state machine.

plan_speech() turns text into sentence-aware segments with natural pauses, expressive-but-controlled rate/pitch hints and
language-aware text normalisation (English rules; other languages are only split on sentence punctuation).
Engines are adapters: CommandLineEngine drives the OS speech tool (espeak-ng / say / PowerShell SAPI); the interface lets
cloud TTS providers be added later. Speech recognition is an interface only in this release (no engine is bundled)."""
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

ABBREV = {"dr", "mr", "mrs", "ms", "prof", "sr", "jr", "st", "vs", "etc", "e.g", "i.e", "no", "inc", "ltd", "approx", "fig"}
PAUSE_MS = {".": 350, "?": 400, "!": 350, ":": 220, ";": 220, ",": 120, "…": 500, "\n\n": 600}
STYLES = {"friendly": {"pause": 0.9, "rate": 1.0, "pitch": 1.03}, "professional": {"pause": 1.1, "rate": 0.97, "pitch": 1.0}, "neutral": {"pause": 1.0, "rate": 1.0, "pitch": 1.0}}


@dataclass
class Segment:
    text: str
    pause_after_ms: int
    rate: float = 1.0
    pitch: float = 1.0


def normalize_text(text: str, lang: str = "en") -> str:
    t = re.sub(r"```.*?```", " (code omitted) ", text, flags=re.S)
    t = re.sub(r"https?://\S+", " link ", t)
    t = re.sub(r"[*_`#>]+", "", t)
    if lang.startswith("en"):
        t = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", t)
        t = re.sub(r"\$\s?(\d+(?:\.\d+)?)", r"\1 dollars", t)
        t = t.replace("&", " and ")
        t = re.sub(r"\b(\d+)\s*km/h\b", r"\1 kilometres per hour", t)
    return re.sub(r"[ \t]+", " ", t).strip()


def split_sentences(text: str) -> List[str]:
    out, buf, i = [], "", 0
    while i < len(text):
        ch = text[i]
        buf += ch
        if ch in ".!?…":
            nxt = text[i + 1] if i + 1 < len(text) else " "
            word = re.findall(r"([\w.]+)\.$", buf)
            is_abbrev = ch == "." and word and word[-1].lower().rstrip(".") in ABBREV
            is_decimal = ch == "." and i + 1 < len(text) and text[i + 1].isdigit() and i > 0 and text[i - 1].isdigit()
            if not is_abbrev and not is_decimal and (nxt.isspace() or nxt in "\"')”"):
                while i + 1 < len(text) and text[i + 1] in "\"')”.!?":
                    i += 1
                    buf += text[i]
                rest = text[i + 1:].lstrip()
                if rest and rest[0].islower():          # '"Yes!" she said.' / 'e.g. page' continue the sentence
                    i += 1
                    continue
                out.append(buf.strip())
                buf = ""
        elif ch == "\n" and i + 1 < len(text) and text[i + 1] == "\n":
            out.append(buf.strip())
            buf = ""
        i += 1
    if buf.strip():
        out.append(buf.strip())
    return [s for s in out if s]


def plan_speech(text: str, style: str = "neutral", speed: float = 1.0, pitch: float = 1.0, lang: str = "en", max_segment_chars: int = 220) -> List[Segment]:
    st = STYLES.get(style, STYLES["neutral"])
    segs: List[Segment] = []
    for para in re.split(r"\n\s*\n", normalize_text(text, lang)):
        sentences = split_sentences(para)
        for si, sent in enumerate(sentences):
            parts = re.split(r"(?<=[,;:])\s+", sent) if len(sent) > max_segment_chars else [sent]
            for pi, part in enumerate(parts):
                last_part = pi == len(parts) - 1
                end = part.rstrip()[-1:] if part.strip() else "."
                base = PAUSE_MS.get(end, 250 if last_part else 120)
                if last_part and si == len(sentences) - 1:
                    base = max(base, PAUSE_MS["\n\n"])
                q = part.rstrip().endswith("?")
                segs.append(Segment(part, int(base * st["pause"]), round(max(0.5, min(2.0, speed * st["rate"])), 3),
                                    round(max(0.5, min(2.0, pitch * st["pitch"] * (1.04 if q else 1.0))), 3)))
    if segs:
        segs[-1].pause_after_ms = 0
    return segs


# ------------------------------------------------------------------------ engines
class SpeechEngine:
    name = "abstract"

    def available(self) -> bool: return False
    def voices(self) -> List[str]: return []
    def speak(self, segments: List[Segment], voice: str = "", volume: float = 1.0) -> None: raise NotImplementedError
    def stop(self) -> None: pass
    def pause(self) -> None: pass
    def resume(self) -> None: pass


def build_speak_command(seg: Segment, voice: str = "", volume: float = 1.0, platform: str = sys.platform) -> Optional[List[str]]:
    rate = seg.rate
    if platform.startswith("linux"):
        exe = shutil.which("espeak-ng") or shutil.which("espeak")
        if not exe:
            return None
        cmd = [exe, "-s", str(int(175 * rate)), "-p", str(int(max(0, min(99, 50 * seg.pitch)))), "-a", str(int(max(0, min(200, 100 * volume))))]
        if voice:
            cmd += ["-v", voice]
        return cmd + ["--", seg.text]
    if platform == "darwin" and shutil.which("say"):
        cmd = ["say", "-r", str(int(180 * rate))]
        if voice:
            cmd += ["-v", voice]
        return cmd + ["--", seg.text]
    if platform.startswith("win") and shutil.which("powershell"):
        r = max(-10, min(10, int(round((rate - 1.0) * 10))))
        ps = ("Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;$s.Rate=%d;$s.Volume=%d;" % (r, int(100 * max(0, min(1, volume))))
              + ("$s.SelectVoice('%s');" % voice.replace("'", "''") if voice else "") + "$s.Speak($input)")
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]
    return None


class CommandLineEngine(SpeechEngine):
    name = "system"

    def __init__(self, sleep: Callable[[float], None] = None):
        self._proc: Optional[subprocess.Popen] = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._sleep = sleep or (lambda s: self._stop.wait(s))

    def available(self) -> bool:
        return build_speak_command(Segment("x", 0)) is not None

    def speak(self, segments, voice="", volume=1.0):
        self._stop.clear()
        for seg in segments:
            while self._paused.is_set() and not self._stop.is_set():
                self._stop.wait(0.05)
            if self._stop.is_set():
                return
            cmd = build_speak_command(seg, voice, volume)
            if not cmd:
                raise RuntimeError("no speech engine found (install espeak-ng on Linux; macOS and Windows have one built in)")
            stdin = subprocess.PIPE if cmd[0].lower().startswith("powershell") else None
            self._proc = subprocess.Popen(cmd, stdin=stdin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if stdin:
                try:
                    self._proc.stdin.write(seg.text.encode("utf-8"))
                    self._proc.stdin.close()
                except OSError:
                    pass
            self._proc.wait()
            if seg.pause_after_ms:
                self._sleep(seg.pause_after_ms / 1000.0)

    def stop(self):
        self._stop.set()
        self._paused.clear()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def pause(self): self._paused.set()
    def resume(self): self._paused.clear()


class RecordingEngine(SpeechEngine):
    """Records what would be spoken (tests, 'preview as text')."""
    name = "recording"

    def __init__(self): self.spoken: List[List[Segment]] = []; self.stopped = 0
    def available(self): return True
    def speak(self, segments, voice="", volume=1.0): self.spoken.append(list(segments))
    def stop(self): self.stopped += 1


# ------------------------------------------------------------------------ session
STATES = ("idle", "listening", "thinking", "speaking", "paused")
_ALLOWED = {"idle": {"listening", "thinking", "speaking"}, "listening": {"thinking", "idle"}, "thinking": {"speaking", "idle", "listening"},
            "speaking": {"paused", "listening", "idle", "thinking"}, "paused": {"speaking", "idle", "listening"}}


class VoiceSession:
    """State machine behind the voice UI: listening/thinking/speaking indicators, interrupt, pause/resume, continuous mode."""

    def __init__(self, engine: SpeechEngine, on_state: Optional[Callable[[str], None]] = None):
        self.engine, self.on_state = engine, on_state
        self.state, self.continuous, self.history_enabled = "idle", False, True
        self.history: List[Dict[str, str]] = []

    def _go(self, new: str) -> None:
        if new != self.state and new not in _ALLOWED[self.state]:
            raise ValueError("cannot go from %s to %s" % (self.state, new))
        self.state = new
        if self.on_state:
            self.on_state(new)

    def start_listening(self): self._go("listening")

    def heard(self, text: str) -> None:
        if self.history_enabled:
            self.history.append({"role": "user", "text": text})
        self._go("thinking")

    def say(self, text: str, style="neutral", speed=1.0, pitch=1.0, voice="", volume=1.0, lang="en") -> None:
        if self.history_enabled:
            self.history.append({"role": "assistant", "text": text})
        self._go("speaking")
        try:
            self.engine.speak(plan_speech(text, style, speed, pitch, lang), voice, volume)
        finally:
            if self.state == "speaking":
                self._go("listening" if self.continuous else "idle")

    def interrupt(self) -> None:
        if self.state in ("speaking", "paused"):
            self.engine.stop()
            self._go("listening")

    def pause(self):
        if self.state == "speaking":
            self.engine.pause()
            self._go("paused")

    def resume(self):
        if self.state == "paused":
            self.engine.resume()
            self._go("speaking")

    def clear_history(self): self.history.clear()
