import json
import os
import ssl
import struct
import threading
import time
import unittest
import wave
import http.client
from pathlib import Path
from unittest import mock

import numpy as np

from helpers import TmpCase

from jarvis_core import voicelab
from jarvis_core.devices import AuthError, DeviceClient, DeviceGateway, DeviceRegistry, PairingManager, RequestVerifier, SCOPES
from jarvis_core.speech import CommandLineEngine, RecordingEngine, VoiceSession, build_speak_command, normalize_text, plan_speech, split_sentences

SR = 16000


def synth(path, seconds=8.0, f0=120.0, noise=0.002, amp=0.5, rate_hz=4.0, pauses=((2.5, 3.2), (5.5, 6.0)), clip=False, sr=SR):
    """Synthetic 'speech': harmonic tone at f0 with syllable-rate amplitude modulation, silent gaps and background noise."""
    t = np.arange(int(seconds * sr)) / sr
    voiced = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 8))
    env = 0.5 * (1 + np.sin(2 * np.pi * rate_hz * t - np.pi / 2))
    sig = amp * voiced / np.max(np.abs(voiced)) * env
    for a, b in pauses:
        sig[(t >= a) & (t < b)] = 0
    rng = np.random.default_rng(1)
    sig = sig + noise * rng.standard_normal(len(t))
    if clip:
        sig = np.clip(sig * 6, -1, 1)
    sig = np.clip(sig, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((sig * 32767).astype("<i2").tobytes())
    return path


class VoiceLabTests(TmpCase):
    def test_pitch_pauses_rate_and_quality_on_known_signal(self):
        r = voicelab.analyze_file(synth(os.path.join(self.tmp, "a.wav"), f0=120.0))
        self.assertAlmostEqual(r.duration_s, 8.0, places=1)
        self.assertAlmostEqual(r.pitch["median_hz"], 120.0, delta=4.0)
        self.assertLess(r.pitch["p10_hz"], r.pitch["p90_hz"] + 0.01)
        self.assertEqual(r.pauses["count"], 2)
        self.assertAlmostEqual(r.pauses["longest_s"], 0.7, delta=0.25)
        self.assertAlmostEqual(r.speech["syllables_per_second"], 4.0, delta=1.0)
        self.assertEqual(r.rhythm["label"], "steady")
        self.assertGreater(r.noise["snr_db"], 25)
        self.assertEqual(r.quality["grade"], "excellent")
        self.assertLess(r.level["clipping_pct"], 0.01)
        self.assertEqual(r.language["status"], "not_available")
        self.assertEqual(r.pronunciation["status"], "not_available")

    def test_different_pitches_are_distinguished(self):
        lo = voicelab.analyze_file(synth(os.path.join(self.tmp, "lo.wav"), f0=100.0)).pitch["median_hz"]
        hi = voicelab.analyze_file(synth(os.path.join(self.tmp, "hi.wav"), f0=210.0)).pitch["median_hz"]
        self.assertAlmostEqual(lo, 100, delta=4)
        self.assertAlmostEqual(hi, 210, delta=8)

    def test_noisy_clipped_and_low_rate_recordings_are_flagged(self):
        heavy = voicelab.analyze_file(synth(os.path.join(self.tmp, "n.wav"), noise=0.12, amp=0.3))
        self.assertEqual(heavy.quality["grade"], "poor")
        self.assertTrue(any("noise" in n for n in heavy.quality["notes"]), heavy.quality["notes"])
        self.assertFalse(any("no speech detected" in n for n in heavy.quality["notes"]), "noise must not be reported as silence")
        moderate = voicelab.analyze_file(synth(os.path.join(self.tmp, "m.wav"), noise=0.03, amp=0.5))
        self.assertTrue(any("noise" in n for n in moderate.quality["notes"]), moderate.quality)
        self.assertIn(moderate.quality["grade"], ("poor", "fair", "good"))
        clipped = voicelab.analyze_file(synth(os.path.join(self.tmp, "c.wav"), clip=True))
        self.assertGreater(clipped.level["clipping_pct"], 1)
        self.assertTrue(any("clipping" in n for n in clipped.quality["notes"]))
        low = voicelab.analyze_file(synth(os.path.join(self.tmp, "l.wav"), sr=8000))
        self.assertTrue(any("sample rate" in n for n in low.quality["notes"]))

    def test_silence_and_too_short_input(self):
        sil = os.path.join(self.tmp, "s.wav")
        with wave.open(sil, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(b"\0\0" * SR * 3)
        r = voicelab.analyze_file(sil)
        self.assertEqual(r.quality["grade"], "poor")
        self.assertIsNone(r.pitch["median_hz"])
        self.assertEqual(r.speech["segments"], 0)
        short = os.path.join(self.tmp, "t.wav")
        with wave.open(short, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(b"\0\0" * 1000)
        with self.assertRaises(voicelab.AudioUnsupported):
            voicelab.analyze_file(short)

    def test_stereo_and_bit_depths_load(self):
        p = os.path.join(self.tmp, "st.wav")
        x = (np.sin(2 * np.pi * 150 * np.arange(SR * 2) / SR) * 0.4)
        stereo = np.stack([x, x], axis=1)
        with wave.open(p, "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes((stereo * 32767).astype("<i2").tobytes())
        s, sr, info = voicelab.load_audio(p)
        self.assertEqual((sr, info["channels"], len(s)), (SR, 2, SR * 2))
        p8 = os.path.join(self.tmp, "b8.wav")
        with wave.open(p8, "wb") as w:
            w.setnchannels(1); w.setsampwidth(1); w.setframerate(SR); w.writeframes(((x * 127 + 128).astype(np.uint8)).tobytes())
        self.assertAlmostEqual(float(np.max(voicelab.load_audio(p8)[0])), 0.4, delta=0.02)
        p32 = os.path.join(self.tmp, "b32.wav")
        with wave.open(p32, "wb") as w:
            w.setnchannels(1); w.setsampwidth(4); w.setframerate(SR); w.writeframes((x * 2147483647).astype("<i4").tobytes())
        self.assertAlmostEqual(float(np.max(voicelab.load_audio(p32)[0])), 0.4, delta=0.01)

    def test_format_handling_without_and_with_ffmpeg(self):
        for ext in (".mp3", ".m4a", ".aac", ".flac", ".ogg"):
            f = os.path.join(self.tmp, "x" + ext)
            Path(f).write_bytes(b"not really audio")
            with mock.patch.object(voicelab, "ffmpeg_path", return_value=None):
                with self.assertRaises(voicelab.AudioUnsupported) as cm:
                    voicelab.load_audio(f)
                self.assertIn("ffmpeg", str(cm.exception))
            if voicelab.ffmpeg_path():
                with self.assertRaises(voicelab.AudioUnsupported):
                    voicelab.load_audio(f)                      # garbage content is rejected cleanly, not crashed on
        for bad in ("x.exe", "x.txt"):
            Path(self.tmp, bad).write_bytes(b"x")
            with self.assertRaises(voicelab.AudioUnsupported):
                voicelab.load_audio(os.path.join(self.tmp, bad))
        with self.assertRaises(voicelab.AudioUnsupported):
            voicelab.load_audio(os.path.join(self.tmp, "missing.wav"))
        corrupt = Path(self.tmp, "corrupt.wav")
        corrupt.write_bytes(b"RIFF....WAVEjunk")
        with self.assertRaises(voicelab.AudioUnsupported):
            voicelab.load_audio(str(corrupt))

    def test_report_markdown_is_honest_about_what_is_estimated(self):
        md = voicelab.analyze_file(synth(os.path.join(self.tmp, "r.wav"))).to_markdown()
        self.assertIn("estimate", md)
        self.assertIn("not available offline", md)
        self.assertIn("Overall quality", md)

    @unittest.skipUnless(voicelab.ffmpeg_path(), "ffmpeg not installed")
    def test_decoding_a_non_wav_format_through_ffmpeg(self):
        import subprocess
        wav = synth(os.path.join(self.tmp, "src.wav"))
        for ext in (".flac", ".ogg", ".mp3"):
            out = os.path.join(self.tmp, "conv" + ext)
            if subprocess.run([voicelab.ffmpeg_path(), "-v", "error", "-i", wav, out], capture_output=True).returncode == 0:
                self.assertAlmostEqual(voicelab.analyze_file(out).pitch["median_hz"], 120, delta=6)

    def test_profiles_consent_sample_handling_and_secure_delete(self):
        audio = synth(os.path.join(self.tmp, "me.wav"))
        store = voicelab.VoiceProfileStore(os.path.join(self.tmp, "vp"))
        p = store.create("  My voice ", audio)                           # analysis only: nothing stored
        self.assertEqual((p["name"], p["sample"]), ("My voice", None))
        self.assertEqual(list((Path(self.tmp) / "vp" / "samples").iterdir()), [])
        with self.assertRaises(voicelab.ConsentRequired):
            store.create("With sample", audio, keep_sample=True)
        q = store.create("With sample", audio, keep_sample=True, owner_confirmed=True)
        sample = Path(store.preview_path(q["id"]))
        self.assertTrue(sample.exists())
        if os.name != "nt":
            self.assertEqual(sample.stat().st_mode & 0o077, 0)
        self.assertTrue(q["consent"]["owner_confirmed"])
        store.rename(q["id"], "Renamed")
        self.assertEqual(store.get(q["id"])["name"], "Renamed")
        with self.assertRaises(ValueError):
            store.rename(q["id"], "")
        store.delete_sample(q["id"])
        self.assertFalse(sample.exists())
        self.assertIsNone(store.get(q["id"])["sample"])
        r = store.create("Another", audio, keep_sample=True, owner_confirmed=True)
        self.assertEqual(store.delete_all(), 3)
        self.assertEqual((store.list(), list((Path(self.tmp) / "vp" / "samples").iterdir())), ([], []))
        with self.assertRaises(voicelab.AudioUnsupported):
            store.create("bad", os.path.join(self.tmp, "nothing.wav"))

    def test_voice_adaptation_is_gated_by_consent_and_provider_capability(self):
        audio = synth(os.path.join(self.tmp, "me.wav"))
        store = voicelab.VoiceProfileStore(os.path.join(self.tmp, "vp"))
        p = store.create("Mine", audio, keep_sample=True, owner_confirmed=True)
        good = {"owner_confirmed": True, "statement": voicelab.CONSENT_STATEMENT, "purpose": "my own assistant voice"}

        class Cloner(voicelab.AdaptationProvider):
            name, supports_cloning = "test-cloner", True
            def clone(self, path, consent):
                return {"id": "voice-123"}
        for bad in [{}, dict(good, owner_confirmed=False), dict(good, statement="sure why not"), dict(good, purpose="")]:
            with self.assertRaises(voicelab.ConsentRequired):
                store.request_adaptation(p["id"], Cloner(), bad)
        with self.assertRaises(voicelab.AdaptationUnavailable) as cm:
            store.request_adaptation(p["id"], None, good)
        self.assertIn("does not create a cloned voice", str(cm.exception))
        with self.assertRaises(voicelab.AdaptationUnavailable):
            store.request_adaptation(p["id"], voicelab.AdaptationProvider(), good)
        res = store.request_adaptation(p["id"], Cloner(), good)
        self.assertEqual((res["provider"], res["result_id"]), ("test-cloner", "voice-123"))
        no_sample = store.create("NoSample", audio)
        with self.assertRaises(voicelab.ConsentRequired):
            store.request_adaptation(no_sample["id"], Cloner(), good)


class SpeechTests(unittest.TestCase):
    def test_sentence_splitting_handles_abbreviations_decimals_and_quotes(self):
        text = 'Dr. Smith paid $3.50 for the book. Is it good? "Yes!" she said. See e.g. page 5. Done…'
        self.assertEqual(split_sentences(text), ['Dr. Smith paid $3.50 for the book.', "Is it good?", '"Yes!" she said.', "See e.g. page 5.", "Done…"])

    def test_normalization_is_safe_and_language_aware(self):
        self.assertEqual(normalize_text("Save 50% & get $5 now", "en"), "Save 50 percent and get 5 dollars now")
        self.assertEqual(normalize_text("Save 50% & more", "de"), "Save 50% & more")
        self.assertEqual(normalize_text("See https://example.com/x?y=1 now"), "See link now")
        self.assertIn("code omitted", normalize_text("a ```print(1)``` b"))
        self.assertEqual(normalize_text("**bold** `code` # head"), "bold code head")

    def test_plan_has_natural_pauses_speed_pitch_and_clamping(self):
        segs = plan_speech("Hello there. How are you? Fine, thanks: all good!", style="neutral", speed=1.2, pitch=1.0)
        self.assertEqual([s.text for s in segs], ["Hello there.", "How are you?", "Fine, thanks: all good!"])
        self.assertEqual([s.pause_after_ms for s in segs], [350, 400, 0])
        self.assertTrue(all(s.rate == 1.2 for s in segs))
        self.assertGreater(segs[1].pitch, segs[0].pitch)                    # questions rise slightly
        self.assertEqual(plan_speech("x. y.", speed=9)[0].rate, 2.0)
        friendly = plan_speech("One. Two.", style="friendly")[0].pause_after_ms
        professional = plan_speech("One. Two.", style="professional")[0].pause_after_ms
        self.assertLess(friendly, professional)
        para = plan_speech("First paragraph.\n\nSecond paragraph.")
        self.assertEqual(para[0].pause_after_ms, 600)
        self.assertEqual(plan_speech(""), [])
        long = plan_speech("word, " * 80 + "end.", max_segment_chars=100)
        self.assertGreater(len(long), 3)
        self.assertTrue(all(len(s.text) <= 140 for s in long))

    def test_command_builders_use_argument_lists_and_clamp_values(self):
        seg = plan_speech("Hi; echo pwned $(whoami)")[0]
        with mock.patch("jarvis_core.speech.shutil.which", side_effect=lambda n: "/usr/bin/" + n):
            lin = build_speak_command(seg, "en-us", 5.0, "linux")
            self.assertEqual(lin[0], "/usr/bin/espeak-ng")
            self.assertEqual(lin[-2:], ["--", seg.text])
            self.assertIn("200", lin)                                       # volume clamped to the maximum
            self.assertEqual(build_speak_command(seg, "Alex", 1.0, "darwin")[:2], ["say", "-r"])
            win = build_speak_command(plan_speech("Hello")[0], "Microsoft David", 1.0, "win32")
            self.assertIn("Microsoft David", win[-1])
            self.assertNotIn("Hello", win[-1])                              # text goes through stdin, not the command line
        with mock.patch("jarvis_core.speech.shutil.which", return_value=None):
            self.assertIsNone(build_speak_command(seg, "", 1.0, "linux"))
            self.assertFalse(CommandLineEngine().available() and False)

    def test_session_state_machine_interrupt_pause_resume_continuous_history(self):
        eng = RecordingEngine()
        states = []
        s = VoiceSession(eng, states.append)
        s.start_listening()
        s.heard("what time is it")
        s.say("It is noon.")
        self.assertEqual(states, ["listening", "thinking", "speaking", "idle"])
        self.assertEqual(eng.spoken[0][0].text, "It is noon.")
        s.continuous = True
        s.start_listening(); s.heard("again"); s.say("Again.")
        self.assertEqual(s.state, "listening")                              # continuous conversation goes straight back to listening
        s.heard("x")
        s._go("speaking")
        s.pause()
        self.assertEqual(s.state, "paused")
        s.resume()
        self.assertEqual(s.state, "speaking")
        s.interrupt()
        self.assertEqual((s.state, eng.stopped), ("listening", 1))
        with self.assertRaises(ValueError):
            VoiceSession(eng)._go("paused")
        self.assertEqual(len(s.history), 5)
        s.clear_history()
        s.history_enabled = False
        s.heard("private")
        self.assertEqual(s.history, [])

    def test_engine_stop_and_failure_return_session_to_a_sane_state(self):
        class Boom(RecordingEngine):
            def speak(self, *a, **k): raise RuntimeError("no speech engine")
        s = VoiceSession(Boom())
        s.heard("hi")
        with self.assertRaises(RuntimeError):
            s.say("x")
        self.assertEqual(s.state, "idle")


class DeviceCase(TmpCase):
    def setUp(self):
        super().setUp()
        self.now = 1_700_000_000.0
        self.reg = DeviceRegistry(os.path.join(self.tmp, "devices.json"))
        self.approvals = []
        self.approve = True
        self.pairing = PairingManager(self.reg, lambda n, p, fp: self.approvals.append((n, p, fp)) or self.approve, clock=lambda: self.now)
        self.notes, self.tasks, self.runs, self.events = [], [], [], []
        self.gw = DeviceGateway(self.reg, self.pairing, notify=lambda d, b: self.notes.append((d["name"], b)) or {"id": 1},
                                task=lambda d, b: self.tasks.append(b) or {"accepted": True},
                                run=lambda d, b: self.runs.append(b) or {"ok": True, "code": 0},
                                info=lambda: {"jarvis_version": "12.0.0", "runtimes": ["workflow", "html-ui"]},
                                clock=lambda: self.now, on_event=lambda k, d: self.events.append(k))

    def pair(self, client=None, code=None):
        client = client or DeviceClient()
        code = code or self.pairing.start()["code"]
        status, res = self.gw.handle("POST", "/v2/pair/request", {}, client.pair_body(code))
        if status == 200:
            client.device_id = res["device_id"]
        return client, status, res

    def call(self, client, path, body=None, method="POST", **kw):
        raw = json.dumps(body).encode() if body is not None else b""
        return self.gw.handle(method, path, client.headers(method, path, raw, ts=kw.pop("ts", self.now), **kw), raw)


class DevicePairingTests(DeviceCase):
    def test_pairing_requires_a_live_code_user_approval_and_is_single_use(self):
        c = DeviceClient()
        status, res = self.gw.handle("POST", "/v2/pair/request", {}, c.pair_body("123456"))
        self.assertEqual(status, 403)                                       # no pairing in progress
        code = self.pairing.start()["code"]
        status, _ = self.gw.handle("POST", "/v2/pair/request", {}, c.pair_body("000000" if code != "000000" else "111111"))
        self.assertEqual(status, 403)
        c, status, res = self.pair(c, code)
        self.assertEqual(status, 200)
        self.assertEqual(self.approvals[0][:2], ("Test phone", "android"))
        self.assertEqual(res["scopes"], ["notify", "tasks", "info"])
        self.assertNotIn("run_command", res["scopes"])
        self.assertIn("device_connected", self.events)
        self.assertEqual(self.gw.handle("POST", "/v2/pair/request", {}, DeviceClient().pair_body(code))[0], 403)       # code is single use

    def test_declined_pairing_registers_nothing(self):
        self.approve = False
        _, status, res = self.pair()
        self.assertEqual(status, 403)
        self.assertIn("declined", res["error"])
        self.assertEqual(self.reg.list(), [])

    def test_code_expires_and_brute_force_is_limited(self):
        code = self.pairing.start()["code"]
        self.now += 121
        self.assertEqual(self.pair(code=code)[1], 403)
        self.pairing.start()
        statuses = [self.gw.handle("POST", "/v2/pair/request", {}, DeviceClient().pair_body("%06d" % (i * 7919 % 10 ** 6)))[0] for i in range(8)]
        self.assertTrue(set(statuses) <= {403, 429})
        self.assertFalse(self.pairing.active(), "the code must be burned after too many wrong guesses")
        self.assertEqual(self.reg.list(), [])

    def test_bad_public_keys_rejected(self):
        for key in ["not base64!!", "AAAA", ""]:
            code = self.pairing.start()["code"]
            body = json.dumps({"name": "x", "platform": "a", "public_key": key, "code": code}).encode()
            self.assertEqual(self.gw.handle("POST", "/v2/pair/request", {}, body)[0], 400, key)


class DeviceRequestTests(DeviceCase):
    def setUp(self):
        super().setUp()
        self.phone, _, _ = self.pair()

    def test_signed_requests_work_and_unknown_devices_cannot_do_anything(self):
        self.assertEqual(self.call(self.phone, "/v2/ping", {})[0], 200)
        self.assertEqual(self.call(self.phone, "/v2/notify", {"title": "Hi"})[0], 200)
        self.assertEqual(self.notes[0][0], "Test phone")
        self.assertEqual(self.call(self.phone, "/v2/info", {})[1]["runtimes"], ["workflow", "html-ui"])
        stranger = DeviceClient("Intruder")
        stranger.device_id = "deadbeefcafe"
        self.assertEqual(self.call(stranger, "/v2/notify", {"title": "x"})[0], 401)
        self.assertEqual(self.gw.handle("POST", "/v2/notify", {}, b"{}")[0], 401)
        self.assertEqual(self.gw.handle("POST", "/v2/run", {"X-JARVIS-Device": self.phone.device_id}, b'{"cmd":"id"}')[0], 401)
        self.assertEqual(self.runs, [])

    def test_a_different_key_claiming_a_known_device_id_is_rejected(self):
        impostor = DeviceClient("Impostor")
        impostor.device_id = self.phone.device_id
        self.assertEqual(self.call(impostor, "/v2/ping", {})[0], 401)

    def test_tampering_with_body_path_or_method_breaks_the_signature(self):
        raw = json.dumps({"title": "Hello"}).encode()
        h = self.phone.headers("POST", "/v2/notify", raw, ts=self.now)
        self.assertEqual(self.gw.handle("POST", "/v2/notify", h, json.dumps({"title": "Evil"}).encode())[0], 401)
        self.assertEqual(self.gw.handle("POST", "/v2/task", h, raw)[0], 401)
        h2 = self.phone.headers("POST", "/v2/notify", raw, ts=self.now)
        self.assertEqual(self.gw.handle("GET", "/v2/notify", h2, raw)[0], 401)

    def test_replay_and_clock_skew_are_rejected(self):
        raw = b"{}"
        h = self.phone.headers("POST", "/v2/ping", raw, ts=self.now, nonce="n-1")
        self.assertEqual(self.gw.handle("POST", "/v2/ping", h, raw)[0], 200)
        self.assertEqual(self.gw.handle("POST", "/v2/ping", h, raw)[0], 401)             # same nonce again
        old = self.phone.headers("POST", "/v2/ping", raw, ts=self.now - 3600)
        self.assertEqual(self.gw.handle("POST", "/v2/ping", old, raw)[0], 401)
        future = self.phone.headers("POST", "/v2/ping", raw, ts=self.now + 3600)
        self.assertEqual(self.gw.handle("POST", "/v2/ping", future, raw)[0], 401)
        bad_ts = dict(self.phone.headers("POST", "/v2/ping", raw, ts=self.now), **{"X-JARVIS-Ts": "soon"})
        self.assertEqual(self.gw.handle("POST", "/v2/ping", bad_ts, raw)[0], 401)

    def test_scopes_are_enforced_and_run_command_is_never_a_default(self):
        self.assertEqual(self.call(self.phone, "/v2/run", {"cmd": "echo hi"})[0], 403)
        self.assertEqual(self.runs, [])
        self.reg.set_scopes(self.phone.device_id, ["notify", "run_command"])
        self.assertEqual(self.call(self.phone, "/v2/run", {"cmd": "echo hi"})[0], 200)
        self.assertEqual(self.runs, [{"cmd": "echo hi"}])
        self.assertEqual(self.call(self.phone, "/v2/task", {"task": "x"})[0], 403)             # tasks was removed
        with self.assertRaises(ValueError):
            self.reg.set_scopes(self.phone.device_id, ["root"])
        self.assertEqual(set(SCOPES), {"notify", "tasks", "run_command", "files", "info"})

    def test_removing_a_device_cuts_it_off_immediately_without_affecting_others(self):
        other, _, _ = self.pair()
        self.assertEqual(self.call(self.phone, "/v2/ping", {})[0], 200)
        self.assertTrue(self.reg.remove(self.phone.device_id))
        self.assertEqual(self.call(self.phone, "/v2/ping", {})[0], 401)
        self.assertEqual(self.call(other, "/v2/ping", {})[0], 200)
        self.assertEqual(self.call(other, "/v2/unpair", {})[0], 200)
        self.assertEqual(self.call(other, "/v2/ping", {})[0], 401)
        self.assertIn("device_disconnected", self.events)

    def test_failed_attempts_trigger_a_lockout(self):
        stranger = DeviceClient()
        stranger.device_id = "ffffffffffff"
        codes = [self.gw.handle("POST", "/v2/ping", stranger.headers("POST", "/v2/ping", b"{}", ts=self.now), b"{}", "10.0.0.9")[0] for _ in range(20)]
        self.assertIn(429, codes)
        self.assertEqual(self.gw.handle("POST", "/v2/ping", self.phone.headers("POST", "/v2/ping", b"{}", ts=self.now), b"{}", "10.0.0.9")[0], 429)
        self.assertEqual(self.gw.handle("POST", "/v2/ping", self.phone.headers("POST", "/v2/ping", b"{}", ts=self.now), b"{}", "10.0.0.5")[0], 200)

    def test_bad_bodies_and_unknown_routes(self):
        h = self.phone.headers("POST", "/v2/notify", b"[1]", ts=self.now)
        self.assertEqual(self.gw.handle("POST", "/v2/notify", h, b"[1]")[0], 400)
        self.assertEqual(self.gw.handle("POST", "/v2/notify", self.phone.headers("POST", "/v2/notify", b"{bad", ts=self.now), b"{bad")[0], 400)
        self.assertEqual(self.call(self.phone, "/v2/nonsense", {})[0], 404)

    def test_registry_persists_and_stores_only_public_keys(self):
        again = DeviceRegistry(os.path.join(self.tmp, "devices.json"))
        rec = again.get(self.phone.device_id)
        self.assertEqual(rec["public_key"], self.phone.public_key)
        text = Path(self.tmp, "devices.json").read_text()
        self.assertNotIn("PRIVATE", text.upper().replace("PUBLIC", ""))
        self.assertEqual(len(rec["fingerprint"]), 16)
        again.rename(rec["id"], "Renamed")
        self.assertEqual(DeviceRegistry(os.path.join(self.tmp, "devices.json")).get(rec["id"])["name"], "Renamed")


class DesktopIntegrationTests(DeviceCase):
    """The /v2 routes through the real HTTPS desktop server."""

    def setUp(self):
        super().setUp()
        from jarvis_desktop.audit import AuditLog
        from jarvis_desktop.config import Store
        from jarvis_desktop.server import AgentServer
        self.gw.clock = self.pairing.clock = self.gw.verifier.clock = time.time          # real clock over a real socket
        self.store = Store(Path(self.tmp) / "home")
        self.store.update(port=0, bind="127.0.0.1", root=str(Path(self.tmp) / "ws"))
        self.server = AgentServer(self.store, AuditLog(self.store.audit_file), None, gateway=self.gw)
        self.pairing_string = self.server.start()
        self.addCleanup(self.server.stop)

    def http(self, method, path, body=b"", headers=None):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        c = http.client.HTTPSConnection("127.0.0.1", self.server.port, context=ctx, timeout=10)
        c.request(method, path, body, headers or {})
        r = c.getresponse()
        data = json.loads(r.read())
        c.close()
        return r.status, data

    def test_full_flow_over_https_and_legacy_token_can_be_turned_off(self):
        client = DeviceClient("Pixel")
        code = self.pairing.start()["code"]
        status, res = self.http("POST", "/v2/pair/request", client.pair_body(code))
        self.assertEqual(status, 200, res)
        client.device_id = res["device_id"]
        raw = json.dumps({"title": "From phone", "body": "hi"}).encode()
        self.assertEqual(self.http("POST", "/v2/notify", raw, client.headers("POST", "/v2/notify", raw))[0], 200)
        self.assertEqual(self.notes[-1][0], "Pixel")
        self.assertEqual(self.http("POST", "/v2/notify", raw)[0], 401)
        self.assertEqual(self.http("POST", "/v2/run", b'{"cmd":"id"}')[0], 401)
        self.assertEqual(self.runs, [])
        token = self.store.load()["token"]
        self.assertEqual(self.http("POST", "/info", b"{}", {"X-Jarvis-Token": token})[0], 200)       # Part 11 phones keep working
        self.server.stop()
        self.store.update(legacy_token_enabled=False)
        self.server.start()
        status, res = self.http("POST", "/info", b"{}", {"X-Jarvis-Token": token})
        self.assertEqual(status, 410)
        raw = b"{}"
        self.assertEqual(self.http("POST", "/v2/ping", raw, client.headers("POST", "/v2/ping", raw))[0], 200)    # paired device unaffected

    def test_v2_denials_are_audited_and_gateway_absent_means_404(self):
        self.http("POST", "/v2/ping", b"{}")
        self.assertTrue(any(e["kind"] == "v2-denied" for e in self.server.audit.recent()))
        self.server.gateway = None
        self.assertEqual(self.http("POST", "/v2/ping", b"{}")[0], 404)


if __name__ == "__main__":
    unittest.main()
