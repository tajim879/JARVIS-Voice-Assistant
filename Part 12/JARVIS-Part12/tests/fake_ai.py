"""Local fake AI servers speaking the real OpenAI / Anthropic / Gemini / Ollama wire formats, with injectable failures."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeAI:
    def __init__(self, key="sk-test-key-123456", mode="ok", reply="Hello from the fake model"):
        self.key, self.mode, self.reply = key, mode, reply
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _auth_ok(self):
                supplied = (self.headers.get("Authorization", "").replace("Bearer ", "") or self.headers.get("x-api-key") or self.headers.get("x-goog-api-key") or "")
                return outer.key is None or supplied == outer.key

            def _send(self, code, obj, ctype="application/json"):
                data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _failure(self):
                if not self._auth_ok() or outer.mode == "401":
                    self._send(401, {"error": {"message": "bad key"}}); return True
                if outer.mode == "429":
                    self._send(429, {"error": {"message": "slow down"}}); return True
                if outer.mode == "500":
                    self._send(500, {"error": {"message": "boom"}}); return True
                if outer.mode == "400":
                    self._send(400, {"error": {"message": "unknown model"}}); return True
                if outer.mode == "slow":
                    time.sleep(2)
                if outer.mode == "badjson":
                    self._send(200, b"<html>not json</html>", "text/html"); return True
                return False

            def _body(self):
                n = int(self.headers.get("Content-Length", "0"))
                return json.loads(self.rfile.read(n).decode()) if n else {}

            def do_GET(self):
                outer.requests.append(("GET", self.path, {k.lower(): v for k, v in self.headers.items()}, None))
                if self._failure():
                    return
                if self.path.endswith("/api/tags"):
                    return self._send(200, {"models": [{"name": "llama3:8b"}, {"name": "qwen2:7b"}]})
                if self.path.startswith("/v1/models") and "anthropic-version" in self.headers:
                    return self._send(200, {"data": [{"id": "claude-x"}]})
                if self.path.startswith("/v1/models"):
                    return self._send(200, {"data": [{"id": "gpt-b"}, {"id": "gpt-a"}]})
                if self.path.startswith("/v1beta/models"):
                    return self._send(200, {"models": [{"name": "models/gemini-x"}]})
                self._send(404, {})

            def do_POST(self):
                body = self._body()
                outer.requests.append(("POST", self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                if self._failure():
                    return
                text = outer.reply
                if outer.mode == "empty":
                    return self._send(200, {"choices": [], "content": [], "candidates": []})
                if self.path.endswith("/chat/completions"):
                    if body.get("stream"):
                        events = [{"choices": [{"delta": {"content": w + " "}}]} for w in text.split()]
                        if outer.mode == "stream_abort":          # promise more data than is sent, then drop the connection
                            part = "".join("data: %s\n\n" % json.dumps(e) for e in events[:2]).encode()
                            self.send_response(200)
                            self.send_header("Content-Type", "text/event-stream")
                            self.send_header("Content-Length", str(len(part) + 5000))
                            self.end_headers()
                            self.wfile.write(part)
                            self.wfile.flush()
                            self.close_connection = True
                            return
                        events.append({"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": len(text.split())}})
                        sse = "".join("data: %s\n\n" % json.dumps(e) for e in events) + "data: [DONE]\n\n"
                        return self._send(200, sse.encode(), "text/event-stream")
                    return self._send(200, {"model": body.get("model"), "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                                            "usage": {"prompt_tokens": 11, "completion_tokens": 7}})
                if self.path.endswith("/v1/messages"):
                    if body.get("stream"):
                        ev = [{"type": "message_start", "message": {"usage": {"input_tokens": 9}}}] + \
                             [{"type": "content_block_delta", "delta": {"type": "text_delta", "text": w + " "}} for w in text.split()] + \
                             [{"type": "message_delta", "usage": {"output_tokens": 5}}]
                        return self._send(200, "".join("event: x\ndata: %s\n\n" % json.dumps(e) for e in ev).encode(), "text/event-stream")
                    return self._send(200, {"model": body.get("model"), "content": [{"type": "text", "text": text}], "stop_reason": "end_turn", "usage": {"input_tokens": 9, "output_tokens": 5}})
                if ":generateContent" in self.path:
                    return self._send(200, {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 4}})
                if ":streamGenerateContent" in self.path:
                    ev = [{"candidates": [{"content": {"parts": [{"text": w + " "}]}}]} for w in text.split()]
                    ev[-1]["usageMetadata"] = {"promptTokenCount": 8, "candidatesTokenCount": 4}
                    return self._send(200, "".join("data: %s\r\n\r\n" % json.dumps(e) for e in ev).encode(), "text/event-stream")
                self._send(404, {})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.port

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
