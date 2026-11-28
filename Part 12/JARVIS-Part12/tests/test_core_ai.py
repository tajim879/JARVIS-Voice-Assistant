import hashlib
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fake_ai import FakeAI
from helpers import TmpCase

from jarvis_core.ai.keystore import ChainedSecrets, EncryptedFileSecrets, EnvSecrets, MemorySecrets, redact
from jarvis_core.ai.local import assess_model, discover_runtimes, download_model, hardware_info, import_model, scan_model_files
from jarvis_core.ai.providers import ChatRequest, ProviderConfig, host_is_local, make_provider, validate_config
from jarvis_core.ai.router import AllProvidersFailed, Router, RouterSettings
from jarvis_core.ai.transport import ProviderError

KEY = "sk-test-key-123456"
MSGS = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}, {"role": "user", "content": "Again"}]


def cfg(server, kind="openai-compatible", **kw):
    d = dict(id=kw.pop("id", kind.replace("-", "_")), name=kw.pop("name", kind), kind=kind, endpoint=server.url + ("/v1" if kind in ("openai", "openai-compatible", "local-openai") else ""),
             models=["m1"], default_model="m1", api_key_ref="k", timeout=kw.pop("timeout", 5))
    d.update(kw)
    return ProviderConfig(**d)


def keys(value=KEY):
    k = MemorySecrets()
    k.set("k", value)
    return k


class FakeCloud:
    """Stands in for a real cloud endpoint (public host name) without network; records every call."""
    def __init__(self, text="cloud answer", fail=None):
        self.calls, self.text, self.fail = [], text, fail

    def post_json(self, url, headers, payload, timeout):
        self.calls.append(("post", url))
        if self.fail:
            raise self.fail
        return {"model": "gpt-cloud", "choices": [{"message": {"content": self.text}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}

    def stream_lines(self, url, headers, payload, timeout):
        self.calls.append(("stream", url))
        if self.fail:
            raise self.fail
        yield 'data: {"choices":[{"delta":{"content":"cloud"}}]}'
        yield "data: [DONE]"

    def get_json(self, url, headers, timeout):
        self.calls.append(("get", url))
        return {"data": [{"id": "gpt-cloud"}]}


def cloud_provider(pid="cloud", **kw):
    c = ProviderConfig(id=pid, name=kw.pop("name", "OpenAI"), kind="openai", models=["gpt-cloud"], default_model="gpt-cloud", api_key_ref="k", **kw)
    t = kw.get("transport") or FakeCloud()
    return make_provider(c, keys(), t), t


class KeystoreTests(TmpCase):
    def test_encrypted_file_roundtrip_wrong_passphrase_and_no_plaintext(self):
        p = os.path.join(self.tmp, "secrets.enc")
        s = EncryptedFileSecrets(p, "correct horse", iterations=1000)
        s.set("openai", "sk-very-secret-value")
        self.assertNotIn(b"sk-very-secret-value", Path(p).read_bytes())
        self.assertNotIn(b"openai", Path(p).read_bytes())
        self.assertEqual(EncryptedFileSecrets(p, "correct horse", iterations=1000).get("openai"), "sk-very-secret-value")
        with self.assertRaises(ValueError):
            EncryptedFileSecrets(p, "wrong", iterations=1000).get("openai")
        s.delete("openai")
        self.assertEqual(s.names(), [])
        if os.name != "nt":
            s.set("a", "b")
            self.assertEqual(os.stat(p).st_mode & 0o077, 0)
        with self.assertRaises(ValueError):
            EncryptedFileSecrets(p, "")
        with self.assertRaises(ValueError):
            s.set("../bad name", "x")

    def test_env_and_chain(self):
        env = EnvSecrets({"JARVIS_KEY_OPENAI": "from-env", "OTHER": "x"})
        self.assertEqual(env.get("openai"), "from-env")
        self.assertEqual(env.names(), ["openai"])
        with self.assertRaises(PermissionError):
            env.set("a", "b")
        mem = MemorySecrets()
        chain = ChainedSecrets([env, mem])
        chain.set("custom", "v")
        self.assertEqual((chain.get("openai"), chain.get("custom"), chain.get("none")), ("from-env", "v", None))
        self.assertEqual(chain.names(), ["custom", "openai"])
        self.assertTrue(env.describe()["secure"])
        self.assertFalse(mem.describe()["secure"])

    def test_redact_keys_from_text(self):
        t = redact("Authorization: Bearer abcdef0123456789abcdef failed for sk-live-SECRET-1234", ["sk-live-SECRET-1234"])
        self.assertNotIn("sk-live", t)
        self.assertNotIn("abcdef0123456789", t)


class ConfigTests(unittest.TestCase):
    def test_validation_and_computed_locality(self):
        ok = ProviderConfig("a", "A", "openai")
        self.assertEqual(validate_config(ok), [])
        self.assertTrue(validate_config(ProviderConfig("a", "A", "openai", endpoint="http://api.example.com/v1")))
        self.assertTrue(validate_config(ProviderConfig("a", "A", "openai", endpoint="https://user:pw@api.example.com/v1")))
        self.assertTrue(validate_config(ProviderConfig("a b", "A", "openai")))
        self.assertTrue(validate_config(ProviderConfig("a", "A", "nonsense")))
        self.assertTrue(validate_config(ProviderConfig("a", "A", "openai-compatible")))
        self.assertEqual(validate_config(ProviderConfig("a", "A", "local-openai")), [])
        for ep, local in [("http://127.0.0.1:11434/v1", True), ("http://localhost:1234", True), ("http://192.168.1.10:8080", True),
                          ("https://api.openai.com/v1", False), ("https://8.8.8.8/v1", False), ("http://my-server.example.com", False)]:
            self.assertEqual(host_is_local(ep), local, ep)
        with self.assertRaises(ValueError):
            make_provider(ProviderConfig("a", "A", "openai", endpoint="http://evil.example.com"), MemorySecrets())


class ProviderWireTests(unittest.TestCase):
    def setUp(self):
        self.srv = FakeAI(KEY)
        self.addCleanup(self.srv.stop)

    def last(self):
        return self.srv.requests[-1]

    def test_openai_compatible_request_and_response(self):
        p = make_provider(cfg(self.srv), keys())
        r = p.chat(ChatRequest(MSGS, temperature=0.2, max_tokens=50))
        self.assertEqual((r.text, r.model, r.usage, r.provider_id), ("Hello from the fake model", "m1", {"input_tokens": 11, "output_tokens": 7}, "openai_compatible"))
        _, path, headers, body = self.last()
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["authorization"], "Bearer " + KEY)
        self.assertEqual((body["model"], body["temperature"], body["max_tokens"], body["messages"]), ("m1", 0.2, 50, MSGS))
        self.assertEqual(p.list_models(), ["gpt-a", "gpt-b"])
        self.assertEqual(p.health(), (True, "connected"))

    def test_streaming_chunks_and_usage(self):
        p = make_provider(cfg(self.srv), keys())
        self.assertEqual("".join(p.stream(ChatRequest(MSGS))), "Hello from the fake model ")
        self.assertEqual(p.last_usage["input_tokens"], 11)
        self.assertTrue(self.last()[3]["stream"])

    def test_anthropic_wire_format(self):
        p = make_provider(cfg(self.srv, "anthropic"), keys())
        r = p.chat(ChatRequest(MSGS, max_tokens=77))
        self.assertEqual((r.text, r.usage), ("Hello from the fake model", {"input_tokens": 9, "output_tokens": 5}))
        _, path, headers, body = self.last()
        self.assertEqual(path, "/v1/messages")
        self.assertEqual((headers["x-api-key"], headers["anthropic-version"]), (KEY, "2023-06-01"))
        self.assertEqual((body["system"], body["max_tokens"]), ("Be brief.", 77))
        self.assertEqual([m["role"] for m in body["messages"]], ["user", "assistant", "user"])
        self.assertNotIn("authorization", headers)
        self.assertEqual("".join(p.stream(ChatRequest(MSGS))), "Hello from the fake model ")
        self.assertEqual(p.last_usage, {"input_tokens": 9, "output_tokens": 5})
        self.assertEqual(p.health()[0], True)

    def test_gemini_key_goes_in_header_never_in_url(self):
        p = make_provider(cfg(self.srv, "gemini", default_model="gemini-x", models=["gemini-x"]), keys())
        r = p.chat(ChatRequest(MSGS))
        self.assertEqual((r.text, r.usage), ("Hello from the fake model", {"input_tokens": 8, "output_tokens": 4}))
        _, path, headers, body = self.last()
        self.assertEqual(path, "/v1beta/models/gemini-x:generateContent")
        self.assertNotIn(KEY, path)
        self.assertNotIn("key=", path)
        self.assertEqual(headers["x-goog-api-key"], KEY)
        self.assertEqual(body["systemInstruction"]["parts"][0]["text"], "Be brief.")
        self.assertEqual([c["role"] for c in body["contents"]], ["user", "model", "user"])
        self.assertEqual("".join(p.stream(ChatRequest(MSGS))), "Hello from the fake model ")
        self.assertNotIn(KEY, self.last()[1])
        self.assertEqual(p.last_usage["output_tokens"], 4)

    def test_error_kinds_are_classified(self):
        for mode, kind in (("401", "auth"), ("429", "rate_limit"), ("500", "server"), ("400", "bad_request"), ("badjson", "invalid_response"), ("empty", "invalid_response")):
            self.srv.mode = mode
            with self.assertRaises(ProviderError) as cm:
                make_provider(cfg(self.srv), keys()).chat(ChatRequest(MSGS))
            self.assertEqual(cm.exception.kind, kind, mode)
        self.srv.mode = "ok"
        with self.assertRaises(ProviderError) as cm:
            make_provider(cfg(self.srv), keys("wrong-key")).chat(ChatRequest(MSGS))
        self.assertEqual(cm.exception.kind, "auth")

    def test_timeout_and_unreachable(self):
        self.srv.mode = "slow"
        with self.assertRaises(ProviderError) as cm:
            make_provider(cfg(self.srv, timeout=0.5), keys()).chat(ChatRequest(MSGS))
        self.assertEqual(cm.exception.kind, "timeout")
        dead = FakeAI()
        url = dead.url
        dead.stop()
        c = ProviderConfig("d", "D", "local-openai", endpoint=url + "/v1", default_model="m", timeout=2)
        with self.assertRaises(ProviderError) as cm:
            make_provider(c, MemorySecrets()).chat(ChatRequest(MSGS))
        self.assertEqual(cm.exception.kind, "unreachable")
        self.assertEqual(make_provider(c, MemorySecrets()).health()[0], False)

    def test_missing_key_for_cloud_provider_and_missing_model(self):
        p, _ = cloud_provider()
        p.keys = MemorySecrets()
        with self.assertRaises(ProviderError) as cm:
            p.chat(ChatRequest(MSGS))
        self.assertEqual(cm.exception.kind, "auth")
        q = make_provider(ProviderConfig("n", "N", "local-openai", endpoint=self.srv.url + "/v1"), MemorySecrets())
        with self.assertRaises(ProviderError) as cm:
            q.chat(ChatRequest(MSGS))
        self.assertEqual(cm.exception.kind, "bad_request")


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.srvs = {}

    def local(self, pid="local", mode="ok", reply=None, **kw):
        s = FakeAI(None, mode, reply or ("reply from " + pid))
        self.addCleanup(s.stop)
        self.srvs[pid] = s
        return make_provider(cfg(s, "local-openai", id=pid, name=pid, cost_tier=kw.pop("cost_tier", 0), **kw), MemorySecrets())

    def router(self, provs, **settings):
        return Router({p.id: p for p in provs}, RouterSettings(**settings))

    def test_preference_task_and_cost_ordering(self):
        a, b, c = self.local("a", priority=10, cost_tier=0), self.local("b", priority=90, cost_tier=3), self.local("c", priority=50, cost_tier=1)
        order = lambda r, **req: [p.id for p in r.candidates(ChatRequest(MSGS, **req))[0]]
        self.assertEqual(order(self.router([a, b, c], default_provider="c", cost_preference="quality")), ["c", "b", "a"])
        self.assertEqual(order(self.router([a, b, c], cost_preference="quality")), ["b", "c", "a"])
        self.assertEqual(order(self.router([a, b, c], cost_preference="low")), ["a", "c", "b"])
        self.assertEqual(order(self.router([a, b, c], default_provider="a", task_preferences={"code": "b"}), task="code")[0], "b")
        self.assertEqual(order(self.router([a, b, c], default_provider="a", task_preferences={"code": "b"}), task="chat")[0], "a")

    def test_capability_and_disabled_filtering(self):
        vis = self.local("vis", capabilities={"streaming": True, "vision": True, "tools": False})
        txt = self.local("txt")
        off = self.local("off", enabled=False)
        pool, skipped = self.router([vis, txt, off]).candidates(ChatRequest(MSGS, needs={"vision"}))
        self.assertEqual([p.id for p in pool], ["vis"])
        self.assertEqual(dict(skipped)["off"], "disabled")
        self.assertIn("lacks capability", dict(skipped)["txt"])

    def test_private_requests_never_reach_a_cloud_provider(self):
        cloud, ct = cloud_provider("cloud")
        local = self.local("local")
        r = self.router([cloud, local], default_provider="cloud")
        for _ in range(3):
            res = r.chat(ChatRequest(MSGS, private=True))
            self.assertEqual(res.provider_id, "local")
        self.assertEqual(ct.calls, [], "a private request reached the cloud provider")
        self.assertEqual(list(r.stream(ChatRequest(MSGS, private=True)))[0].strip().split()[0], "reply")
        self.assertEqual(ct.calls, [])
        only_cloud = self.router([cloud_provider("c2")[0]])
        with self.assertRaises(AllProvidersFailed) as cm:
            only_cloud.chat(ChatRequest(MSGS, private=True))
        self.assertIn("private data", str(cm.exception))
        self.assertIn("local AI provider", str(cm.exception))

    def test_local_only_mode_and_offline_mode(self):
        cloud, ct = cloud_provider("cloud")
        local = self.local("local")
        r = Router({"cloud": cloud, "local": local}, RouterSettings(default_provider="cloud", local_only=True))
        self.assertEqual(r.chat(ChatRequest(MSGS)).provider_id, "local")
        self.assertEqual(ct.calls, [])
        online = {"v": False}
        r2 = Router({"cloud": cloud, "local": local}, RouterSettings(default_provider="cloud"), is_online=lambda: online["v"])
        self.assertEqual(r2.chat(ChatRequest(MSGS)).provider_id, "local")
        self.assertEqual(ct.calls, [])
        online["v"] = True
        self.assertEqual(r2.chat(ChatRequest(MSGS)).provider_id, "cloud")
        r3 = Router({"cloud": cloud}, RouterSettings(), is_online=lambda: False)
        with self.assertRaises(AllProvidersFailed) as cm:
            r3.chat(ChatRequest(MSGS))
        self.assertIn("offline", str(cm.exception).lower())

    def test_fallback_on_failure_and_clear_messages(self):
        bad = self.local("bad", mode="500", priority=90)
        good = self.local("good", priority=10)
        r = self.router([bad, good], default_provider="bad")
        res = r.chat(ChatRequest(MSGS))
        self.assertEqual(res.provider_id, "good")
        self.assertEqual(r.usage["bad"]["errors"], 1)
        self.assertEqual(r.usage["good"]["calls"], 1)
        no_fb = self.router([bad, good], default_provider="bad", fallback=False)
        with self.assertRaises(AllProvidersFailed) as cm:
            no_fb.chat(ChatRequest(MSGS))
        self.assertIn("server error", str(cm.exception))
        both = self.router([self.local("x", mode="429"), self.local("y", mode="401")])
        with self.assertRaises(AllProvidersFailed) as cm:
            both.chat(ChatRequest(MSGS))
        text = str(cm.exception)
        self.assertIn("rate-limiting", text)
        self.assertIn("API key", text)
        self.assertEqual(len(cm.exception.reasons), 2)

    def test_rejected_key_is_skipped_until_health_check_succeeds(self):
        srv = FakeAI("right-key")
        self.addCleanup(srv.stop)
        p = make_provider(cfg(srv, "openai-compatible", id="p"), keys("wrong-key"))
        good = self.local("good", priority=1)
        r = self.router([p, good], default_provider="p")
        self.assertEqual(r.chat(ChatRequest(MSGS)).provider_id, "good")
        self.assertTrue(r.status()[0]["key_rejected"])
        calls = len(srv.requests)
        self.assertEqual(r.chat(ChatRequest(MSGS)).provider_id, "good")
        self.assertEqual(len(srv.requests), calls, "a rejected key must not be retried every request")
        p.keys.set("k", "right-key")
        self.assertEqual(r.check_health("p"), (True, "connected"))
        self.assertEqual(r.chat(ChatRequest(MSGS)).provider_id, "p")

    def test_health_cache_skips_down_provider_then_recovers(self):
        now = {"t": 1000.0}
        down = self.local("down", priority=90)
        good = self.local("good", priority=1)
        self.srvs["down"].stop()
        r = Router({"down": down, "good": good}, RouterSettings(default_provider="down", health_ttl=60), clock=lambda: now["t"])
        self.assertEqual(r.chat(ChatRequest(MSGS)).provider_id, "good")
        pool, skipped = r.candidates(ChatRequest(MSGS))
        self.assertEqual(dict(skipped)["down"], "recent health check failed")
        now["t"] += 61
        self.assertEqual([p.id for p in r.candidates(ChatRequest(MSGS))[0]][0], "down")

    def test_stream_fallback_only_before_output(self):
        bad = self.local("bad", mode="500", priority=90)
        good = self.local("good", priority=1)
        r = self.router([bad, good], default_provider="bad")
        self.assertEqual("".join(r.stream(ChatRequest(MSGS))).strip(), "reply from good")
        cut = self.local("cut", mode="stream_abort", reply="one two three four five", priority=90)
        other = self.local("other", priority=1)
        r2 = self.router([cut, other], default_provider="cut")
        out = []
        with self.assertRaises(AllProvidersFailed) as cm:
            for chunk in r2.stream(ChatRequest(MSGS)):
                out.append(chunk)
        self.assertEqual("".join(out).split(), ["one", "two"])           # what arrived before the drop was delivered
        self.assertIn("interrupted", str(cm.exception))
        self.assertEqual(len(self.srvs["other"].requests), 0, "a half-delivered answer must not be silently re-asked elsewhere")

    def test_usage_accounting_and_status(self):
        r = self.router([self.local("a")])
        r.chat(ChatRequest(MSGS))
        list(r.stream(ChatRequest(MSGS)))
        self.assertEqual(r.usage["a"], {"calls": 2, "errors": 0, "input_tokens": 22, "output_tokens": 7 + 3})      # chat reports 7; the 3-word streamed reply reports 3
        st = r.status()[0]
        self.assertEqual((st["id"], st["local"], st["usage"]["calls"]), ("a", True, 2))

    def test_no_providers_configured(self):
        with self.assertRaises(AllProvidersFailed):
            Router({}, RouterSettings()).chat(ChatRequest(MSGS))


class LocalAiTests(TmpCase):
    GGUF = b"GGUF" + b"\x03\0\0\0" + b"\0" * 1000

    def test_assess_model_verdicts_are_honest(self):
        hw = {"ram_total": 8 * 1024 ** 3, "ram_available": 6 * 1024 ** 3, "disk_free": 100 * 1024 ** 3}
        self.assertEqual(assess_model(3 * 1024 ** 3, hw)["verdict"], "ok")
        w = assess_model(int(5.2 * 1024 ** 3), hw)
        self.assertEqual(w["verdict"], "warning")
        bad = assess_model(9 * 1024 ** 3, hw)
        self.assertEqual(bad["verdict"], "insufficient")
        self.assertIn("RAM", bad["reasons"][0])
        self.assertEqual(assess_model(10 ** 9, dict(hw, disk_free=10 ** 6))["verdict"], "insufficient")
        unk = assess_model(10 ** 9, {"ram_total": None})
        self.assertEqual(unk["verdict"], "unknown")
        self.assertTrue(any("acceleration" in r for r in assess_model(1, hw)["reasons"]))

    def test_hardware_info_reports_unknown_as_none(self):
        hw = hardware_info(self.tmp)
        self.assertEqual(hw["gpu"], "not probed")
        self.assertTrue(hw["disk_free"] is None or hw["disk_free"] > 0)
        self.assertTrue(hw["ram_total"] is None or hw["ram_total"] > 0)

    def test_discover_ollama_and_ignore_remote_endpoints(self):
        srv = FakeAI(None)
        self.addCleanup(srv.stop)
        found = discover_runtimes([srv.url, "https://api.openai.com", "http://203.0.113.9:11434"], timeout=2)
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["runtime"], found[0]["models"], found[0]["endpoint"]), ("ollama", ["llama3:8b", "qwen2:7b"], srv.url + "/v1"))
        self.assertEqual(discover_runtimes(["http://127.0.0.1:1"], timeout=1), [])

    def test_scan_and_import_with_validation(self):
        src = Path(self.tmp, "src")
        src.mkdir()
        good = src / "tiny.gguf"
        good.write_bytes(self.GGUF)
        (src / "notes.txt").write_text("x")
        (src / "fake.gguf").write_bytes(b"MZ not a model")
        scanned = scan_model_files(str(src))
        self.assertEqual(sorted(m["name"] for m in scanned), ["fake.gguf", "tiny.gguf"])
        dest = os.path.join(self.tmp, "models")
        res = import_model(str(good), dest, hashlib.sha256(self.GGUF).hexdigest())
        self.assertEqual(Path(res["path"]).read_bytes(), self.GGUF)
        self.assertIn(res["assessment"]["verdict"], ("ok", "warning", "unknown"))
        with self.assertRaises(ValueError):
            import_model(str(src / "fake.gguf"), dest)
        with self.assertRaises(ValueError):
            import_model(str(src / "notes.txt"), dest)
        with self.assertRaises(ValueError) as cm:
            import_model(str(good), dest + "2", "0" * 64)
        self.assertIn("checksum", str(cm.exception))
        self.assertEqual([p.name for p in Path(dest + "2").iterdir()], [])            # no partial file left behind

    def serve(self, payload: bytes, honor_range=True, truncate_at=None):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                rng = self.headers.get("Range")
                start = int(rng.split("=")[1].split("-")[0]) if rng and honor_range else 0
                body = payload[start:]
                self.send_response(206 if start else 200)
                if start:
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(payload) - 1, len(payload)))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:truncate_at] if truncate_at is not None else body)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        return "http://127.0.0.1:%d/models/m.gguf" % httpd.server_address[1]

    def test_download_resume_checksum_and_safety(self):
        payload = self.GGUF + os.urandom(5000)
        url = self.serve(payload)
        d = os.path.join(self.tmp, "dl")
        os.makedirs(d)
        Path(d, "m.gguf.part").write_bytes(payload[:2000])               # an interrupted earlier download
        seen = []
        res = download_model(url, d, hashlib.sha256(payload).hexdigest(), progress=lambda a, b: seen.append((a, b)), allow_local_http=True)
        self.assertEqual(Path(res["path"]).read_bytes(), payload)
        self.assertFalse(Path(d, "m.gguf.part").exists())
        self.assertEqual(seen[-1], (len(payload), len(payload)))
        with self.assertRaises(ValueError):
            download_model("http://example.com/x.gguf", d)               # plain http to a remote host
        with self.assertRaises(ValueError):
            download_model("https://example.com/x.exe", d)
        d2 = os.path.join(self.tmp, "dl2")
        with self.assertRaises(ValueError) as cm:
            download_model(url, d2, "0" * 64, allow_local_http=True)
        self.assertIn("checksum", str(cm.exception))
        self.assertEqual([p.name for p in Path(d2).iterdir()], [])
        with self.assertRaises(ValueError):
            download_model(url, os.path.join(self.tmp, "dl3"), max_bytes=100, allow_local_http=True)
        bad_url = self.serve(b"MZ" + b"\0" * 100)
        with self.assertRaises(ValueError) as cm:
            download_model(bad_url, os.path.join(self.tmp, "dl4"), allow_local_http=True)
        self.assertIn("not a valid GGUF", str(cm.exception))

    def test_interrupted_download_is_reported_and_resumable(self):
        payload = self.GGUF + os.urandom(3000)
        d = os.path.join(self.tmp, "dl5")
        url = self.serve(payload, truncate_at=1500)
        with self.assertRaises(ProviderError) as cm:
            download_model(url, d, allow_local_http=True)
        self.assertIn("resume", str(cm.exception))
        self.assertTrue(Path(d, "m.gguf.part").exists())
        url2 = self.serve(payload)
        self.assertEqual(Path(download_model(url2, d, allow_local_http=True)["path"]).read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
