"""Voice Lab: honest audio analysis, voice profiles with consent, and an opt-in voice-adaptation gate.

What it measures (signal analysis, no AI model): duration, level, clipping, noise floor, SNR, speech activity, pauses,
an energy-based syllable-rate estimate, rhythm regularity and pitch (autocorrelation). What it does NOT do: language
detection and pronunciation assessment need a speech model, none is bundled, so those fields report "not_available".
Analysis never creates a cloned voice; adaptation needs a provider that supports it AND the owner's consent record."""
import json
import os
import re
import shutil
import subprocess
import time
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

SUPPORTED = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
MAX_BYTES = 200 * 1024 * 1024
MAX_SECONDS = 30 * 60
CONSENT_STATEMENT = "I own this voice or have explicit permission to use it"


class AudioUnsupported(Exception):
    pass


class ConsentRequired(Exception):
    pass


class AdaptationUnavailable(Exception):
    pass


def ffmpeg_path() -> Optional[str]:
    return shutil.which("ffmpeg")


def load_audio(path: str):
    """Returns (mono float32 samples in [-1,1], sample_rate, info). WAV (PCM) is read natively; other formats need ffmpeg."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED:
        raise AudioUnsupported("unsupported audio format %r (supported: %s)" % (ext, ", ".join(sorted(SUPPORTED))))
    if not p.is_file():
        raise AudioUnsupported("file not found")
    if p.stat().st_size > MAX_BYTES:
        raise AudioUnsupported("file is larger than %d MB" % (MAX_BYTES // 1048576))
    if ext == ".wav":
        try:
            with wave.open(str(p), "rb") as w:
                ch, width, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
                if n / max(sr, 1) > MAX_SECONDS:
                    raise AudioUnsupported("recording is longer than %d minutes" % (MAX_SECONDS // 60))
                raw = w.readframes(n)
        except wave.Error as exc:
            raise AudioUnsupported("cannot read this WAV file (%s). Only PCM WAV is supported without ffmpeg." % exc)
        if width == 1:
            x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
        elif width == 2:
            x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
        elif width == 3:
            b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
            x = ((b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)) << 8 >> 8).astype(np.float32) / 8388608
        elif width == 4:
            x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
        else:
            raise AudioUnsupported("unsupported sample width")
        x = x.reshape(-1, ch).mean(axis=1) if ch > 1 else x
        return x, sr, {"channels": ch, "format": "wav", "bit_depth": width * 8, "original_sample_rate": sr}
    ff = ffmpeg_path()
    if not ff:
        raise AudioUnsupported("%s files need ffmpeg to be decoded, and ffmpeg was not found. Install ffmpeg or convert the file to WAV." % ext.upper())
    proc = subprocess.run([ff, "-v", "error", "-i", str(p), "-t", str(MAX_SECONDS), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True, timeout=300)
    if proc.returncode != 0 or not proc.stdout:
        raise AudioUnsupported("ffmpeg could not decode this file: %s" % proc.stderr.decode(errors="replace")[:150])
    return np.frombuffer(proc.stdout, "<i2").astype(np.float32) / 32768, 16000, {"channels": None, "format": ext[1:], "bit_depth": None, "original_sample_rate": None}


def _db(x: float) -> float:
    return float(20 * np.log10(max(x, 1e-9)))


def _frames(x: np.ndarray, n: int, hop: int) -> np.ndarray:
    if len(x) < n:
        return np.zeros((0, n), np.float32)
    idx = np.arange(0, len(x) - n + 1, hop)[:, None] + np.arange(n)[None, :]
    return x[idx]


def _pitch(frame: np.ndarray, sr: int, fmin=60, fmax=400) -> Optional[float]:
    f = frame - frame.mean()
    if np.max(np.abs(f)) < 1e-4:
        return None
    n = 1 << (2 * len(f) - 1).bit_length()
    spec = np.fft.rfft(f * np.hanning(len(f)), n)
    ac = np.fft.irfft(spec * np.conj(spec))[: len(f)]
    if ac[0] <= 0:
        return None
    ac = ac / ac[0]
    lo, hi = int(sr / fmax), min(int(sr / fmin), len(ac) - 1)
    if hi <= lo + 2:
        return None
    seg = ac[lo:hi]
    k = int(np.argmax(seg))
    if seg[k] < 0.35 or k == 0 or k == len(seg) - 1:
        return None
    a, b, c = seg[k - 1], seg[k], seg[k + 1]                       # parabolic interpolation
    shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0
    return float(sr / (lo + k + shift))


@dataclass
class VoiceReport:
    duration_s: float
    sample_rate: int
    info: Dict[str, Any]
    level: Dict[str, float]
    noise: Dict[str, float]
    speech: Dict[str, Any]
    pauses: Dict[str, Any]
    rhythm: Dict[str, Any]
    pitch: Dict[str, Any]
    quality: Dict[str, Any]
    language: Dict[str, str] = field(default_factory=lambda: {"status": "not_available", "note": "Offline language identification needs a speech model; none is bundled."})
    pronunciation: Dict[str, str] = field(default_factory=lambda: {"status": "not_available", "note": "Pronunciation assessment needs a speech recognition model; none is bundled."})

    def to_dict(self) -> Dict[str, Any]:
        return self.__dict__.copy()

    def to_markdown(self) -> str:
        q, s, p, pi = self.quality, self.speech, self.pauses, self.pitch
        lines = ["# Voice analysis report", "", "**Overall quality: %s** (%s)" % (q["grade"], "; ".join(q["notes"]) or "no problems found"), "",
                 "| Measure | Value |", "|---|---|",
                 "| Duration | %.1f s |" % self.duration_s, "| Sample rate | %d Hz |" % self.sample_rate,
                 "| Peak / RMS level | %.1f / %.1f dBFS |" % (self.level["peak_dbfs"], self.level["rms_dbfs"]),
                 "| Clipped samples | %.2f %% |" % self.level["clipping_pct"],
                 "| Noise floor | %.1f dBFS |" % self.noise["floor_dbfs"], "| Signal-to-noise (estimate) | %s |" % ("%.1f dB" % self.noise["snr_db"] if self.noise["snr_db"] is not None else "n/a"),
                 "| Speech activity | %.0f %% of the recording |" % (100 * s["active_ratio"]),
                 "| Syllable rate (energy-based estimate) | %s |" % ("%.1f /s" % s["syllables_per_second"] if s["syllables_per_second"] else "n/a"),
                 "| Pauses (>= 200 ms) | %d, longest %.2f s, mean %.2f s |" % (p["count"], p["longest_s"], p["mean_s"]),
                 "| Rhythm | %s |" % self.rhythm["label"],
                 "| Pitch (median, 10-90%%) | %s |" % ("%.0f Hz (%.0f-%.0f)" % (pi["median_hz"], pi["p10_hz"], pi["p90_hz"]) if pi["median_hz"] else "not enough voiced speech"),
                 "| Language | not available offline |", "| Pronunciation | not available offline |", "",
                 "_Syllable rate and rhythm are estimated from the loudness envelope, not from recognised words. Pitch is measured, not a judgement of the speaker._"]
        if q["advice"]:
            lines += ["", "**Suggestions**"] + ["- " + a for a in q["advice"]]
        return "\n".join(lines)


def analyze(x: np.ndarray, sr: int, info: Optional[Dict[str, Any]] = None) -> VoiceReport:
    info = info or {}
    n = len(x)
    if n < sr * 0.5:
        raise AudioUnsupported("the recording is shorter than 0.5 seconds")
    dur = n / sr
    peak = float(np.max(np.abs(x)))
    rms = float(np.sqrt(np.mean(x ** 2)))
    clip = float(100 * np.mean(np.abs(x) >= 0.999))
    win, hop = int(0.025 * sr), int(0.010 * sr)
    fr = _frames(x, win, hop)
    env = np.sqrt((fr ** 2).mean(axis=1))
    env_db = 20 * np.log10(np.maximum(env, 1e-9))
    floor_db = float(np.percentile(env_db, 10))
    thr = max(floor_db + 9.0, -58.0)
    active = env_db > thr
    # fill short gaps (<100 ms) and drop blips (<80 ms)
    act = active.copy()
    i = 0
    while i < len(act):
        if not act[i]:
            j = i
            while j < len(act) and not act[j]:
                j += 1
            if 0 < i and j < len(act) and (j - i) < 10:
                act[i:j] = True
            i = j
        else:
            i += 1
    segs, i = [], 0
    while i < len(act):
        if act[i]:
            j = i
            while j < len(act) and act[j]:
                j += 1
            if (j - i) >= 8:
                segs.append((i, j))
            i = j
        else:
            i += 1
    active_frames = int(sum(j - i for i, j in segs))
    ratio = active_frames / max(len(act), 1)
    speech_db = float(env_db[np.concatenate([np.arange(i, j) for i, j in segs])].mean()) if segs else floor_db
    snr = round(speech_db - floor_db, 1) if segs else None
    gaps = [(segs[k + 1][0] - segs[k][1]) * hop / sr for k in range(len(segs) - 1)]
    pauses = [g for g in gaps if g >= 0.2]
    # syllable-rate estimate: peaks of the smoothed envelope inside speech
    sm = np.convolve(env_db, np.ones(5) / 5, mode="same")
    peaks = [k for k in range(2, len(sm) - 2) if act[k] and sm[k] > sm[k - 1] and sm[k] >= sm[k + 1] and sm[k] > thr + 3 and sm[k] - min(sm[max(0, k - 12):k + 1]) > 2.5]
    kept = []
    for k in peaks:
        if not kept or (k - kept[-1]) * hop / sr >= 0.12:
            kept.append(k)
    active_s = active_frames * hop / sr
    sps = round(len(kept) / active_s, 2) if active_s > 1.0 and len(kept) >= 3 else None
    def seg_of(k):
        for si, (a, b) in enumerate(segs):
            if a <= k < b:
                return si
        return -1
    # rhythm = regularity of syllable intervals INSIDE speech segments (gaps between phrases are pauses, not rhythm)
    ivs = [(kept[i + 1] - kept[i]) * hop / sr for i in range(len(kept) - 1) if seg_of(kept[i]) == seg_of(kept[i + 1]) >= 0]
    iv = np.array(ivs) if len(ivs) >= 4 else np.array([])
    cv = float(np.std(iv) / np.mean(iv)) if len(iv) else None
    rhythm = {"cv": round(cv, 2) if cv is not None else None,
              "label": "not enough speech to judge" if cv is None else "steady" if cv < 0.45 else "moderately varied" if cv < 0.8 else "highly varied"}
    # pitch on speech frames
    pw, ph = int(0.040 * sr), int(0.020 * sr)
    pf = _frames(x, pw, ph)
    pe = 20 * np.log10(np.maximum(np.sqrt((pf ** 2).mean(axis=1)), 1e-9))
    f0 = [v for v in (_pitch(pf[k], sr) for k in range(len(pf)) if pe[k] > thr) if v]
    if len(f0) >= 5:
        a = np.array(f0)
        pitch = {"median_hz": round(float(np.median(a)), 1), "p10_hz": round(float(np.percentile(a, 10)), 1), "p90_hz": round(float(np.percentile(a, 90)), 1),
                 "voiced_frames": len(f0), "method": "autocorrelation"}
    else:
        pitch = {"median_hz": None, "p10_hz": None, "p90_hz": None, "voiced_frames": len(f0), "method": "autocorrelation"}
    # quality
    notes, advice = [], []
    score = 3
    very_noisy = floor_db > -40.0
    if snr is None:
        score = 0
        if very_noisy:
            notes = ["background noise is very high (%.0f dBFS) and no speech stands out from it" % floor_db]
            advice.append("Record in a much quieter place or move the microphone closer to your mouth.")
        else:
            notes = ["no speech detected"]
            advice.append("Speak closer to the microphone or raise the recording level.")
    else:
        if very_noisy:
            notes.append("background noise is very high (%.0f dBFS)" % floor_db)
        score = 3 if snr >= 30 else 2 if snr >= 20 else 1 if snr >= 12 else 0
        if very_noisy:
            score = min(score, 1)
        if snr < 20:
            if not very_noisy:
                notes.append("background noise is noticeable")
            advice.append("Record in a quieter room or closer to the microphone.")
    if clip > 0.5:
        score = max(0, score - 1)
        notes.append("the signal is clipping")
        advice.append("Lower the input level; loud parts are being cut off.")
    if sr < 16000:
        score = max(0, score - 1)
        notes.append("low sample rate (%d Hz)" % sr)
        advice.append("Record at 16 kHz or higher.")
    if dur < 3:
        notes.append("very short sample; measurements are unreliable")
        advice.append("Use at least 10 seconds of continuous speech.")
    if peak < 0.05:
        notes.append("recording level is very low")
    grade = ["poor", "fair", "good", "excellent"][score]
    return VoiceReport(round(dur, 2), sr, info,
                       {"peak_dbfs": round(_db(peak), 1), "rms_dbfs": round(_db(rms), 1), "clipping_pct": round(clip, 3), "dc_offset": round(float(np.mean(x)), 5)},
                       {"floor_dbfs": round(floor_db, 1), "snr_db": snr},
                       {"active_ratio": round(ratio, 3), "segments": len(segs), "syllables_per_second": sps},
                       {"count": len(pauses), "mean_s": round(float(np.mean(pauses)), 2) if pauses else 0.0, "longest_s": round(max(pauses), 2) if pauses else 0.0},
                       rhythm, pitch, {"grade": grade, "notes": notes, "advice": advice})


def analyze_file(path: str) -> VoiceReport:
    x, sr, info = load_audio(path)
    return analyze(x, sr, info)


# ---------------------------------------------------------------------------- profiles
def _wipe(path: Path) -> None:
    try:
        size = path.stat().st_size
        with open(path, "r+b") as fh:
            fh.write(b"\0" * size)
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        pass
    path.unlink(missing_ok=True)


class AdaptationProvider:
    name = "none"
    supports_cloning = False
    limitations = "No voice-adaptation provider is configured."

    def clone(self, sample_path: str, consent: Dict[str, Any]) -> Dict[str, Any]:
        raise AdaptationUnavailable(self.limitations)


class VoiceProfileStore:
    def __init__(self, root):
        self.root = Path(root)
        (self.root / "samples").mkdir(parents=True, exist_ok=True)
        self.path = self.root / "profiles.json"

    def _load(self) -> Dict[str, dict]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _save(self, d):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def _name(name: str) -> str:
        name = re.sub(r"[\x00-\x1f]", "", name or "").strip()
        if not 1 <= len(name) <= 60:
            raise ValueError("profile name must be 1-60 characters")
        return name

    def create(self, name: str, audio_path: str, keep_sample: bool = False, owner_confirmed: bool = False) -> Dict[str, Any]:
        """Analyses the audio and saves the report. The audio itself is stored only if keep_sample AND owner_confirmed."""
        name = self._name(name)
        if keep_sample and not owner_confirmed:
            raise ConsentRequired("Keeping a voice recording requires confirming that it is your own voice or that you have permission to use it.")
        report = analyze_file(audio_path)
        pid = uuid.uuid4().hex[:10]
        entry = {"id": pid, "name": name, "created": time.time(), "report": report.to_dict(), "sample": None, "consent": None, "adaptation": None}
        if keep_sample:
            dest = self.root / "samples" / (pid + Path(audio_path).suffix.lower())
            shutil.copyfile(audio_path, dest)
            os.chmod(dest, 0o600)
            entry["sample"] = dest.name
            entry["consent"] = {"owner_confirmed": True, "statement": CONSENT_STATEMENT, "timestamp": time.time()}
        d = self._load()
        d[pid] = entry
        self._save(d)
        return entry

    def list(self) -> List[Dict[str, Any]]:
        return sorted(self._load().values(), key=lambda e: e["created"], reverse=True)

    def get(self, pid: str) -> Dict[str, Any]:
        return self._load()[pid]

    def rename(self, pid: str, name: str) -> None:
        d = self._load()
        d[pid]["name"] = self._name(name)
        self._save(d)

    def preview_path(self, pid: str) -> Optional[str]:
        s = self.get(pid)["sample"]
        return str(self.root / "samples" / s) if s else None

    def delete_sample(self, pid: str) -> None:
        d = self._load()
        s = d[pid]["sample"]
        if s:
            _wipe(self.root / "samples" / s)
        d[pid].update(sample=None, consent=None)
        self._save(d)

    def delete(self, pid: str) -> None:
        d = self._load()
        e = d.pop(pid)
        if e["sample"]:
            _wipe(self.root / "samples" / e["sample"])
        self._save(d)

    def delete_all(self) -> int:
        n = 0
        for pid in list(self._load()):
            self.delete(pid)
            n += 1
        return n

    def request_adaptation(self, pid: str, provider: Optional[AdaptationProvider], consent: Dict[str, Any]) -> Dict[str, Any]:
        entry = self.get(pid)
        if not (consent.get("owner_confirmed") is True and consent.get("statement") == CONSENT_STATEMENT and consent.get("purpose")):
            raise ConsentRequired("Voice adaptation needs your explicit consent: confirm you own this voice or have permission, using the exact statement, and state the purpose.")
        if provider is None or not provider.supports_cloning:
            raise AdaptationUnavailable((provider.limitations if provider else AdaptationProvider.limitations) +
                                        " Basic audio analysis does not create a cloned voice; use a built-in or system voice instead.")
        if not entry["sample"]:
            raise ConsentRequired("The profile has no stored sample. Re-create it with 'keep sample' after confirming ownership.")
        result = provider.clone(str(self.root / "samples" / entry["sample"]), consent)
        d = self._load()
        d[pid]["adaptation"] = {"provider": provider.name, "timestamp": time.time(), "purpose": consent["purpose"], "result_id": str(result.get("id", ""))}
        self._save(d)
        return d[pid]["adaptation"]
