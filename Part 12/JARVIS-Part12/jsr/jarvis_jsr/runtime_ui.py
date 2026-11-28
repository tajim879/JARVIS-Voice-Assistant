"""HTML/CSS/JS extension UI runtime: serves the extension's own files on 127.0.0.1 with a strict CSP and exposes
the permission-checked jarvis.* API through one POST endpoint. The desktop app opens the URL in the default
browser (or an embedded web view where one exists)."""
import json
import mimetypes
import re
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self'; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")
BLOCKED = re.compile(r"(^|/)\.|(^|/)manifest\.json$|(^|/)(integrity|signature)\.json$|\.py$")

SDK_JS = r"""(function(){
  function rpc(method, params){
    return fetch('/__jarvis/call', {method:'POST', credentials:'same-origin',
      headers:{'Content-Type':'application/json','X-JSR':'1'}, body: JSON.stringify({method:method, params:params||{}})})
      .then(function(r){return r.json();}).then(function(j){
        if(!j.ok){ var e=new Error(j.error&&j.error.message||'error'); e.code=j.error&&j.error.code; throw e; }
        return j.value; });
  }
  var handlers={};
  window.jarvis = Object.freeze({
    ai:{ask:function(p,o){return rpc('ai.ask',{prompt:p,options:o||{}});}},
    ui:{show:function(p){return rpc('ui.show',{page:p});}},
    notification:{send:function(n){return rpc('notification.send',n);}},
    voice:{speak:function(t,o){return rpc('voice.speak',{text:t,options:o||{}});}},
    memory:{read:function(k,o){return rpc('memory.read',{key:k,options:o||{}});},write:function(k,v,o){return rpc('memory.write',{key:k,value:v,options:o||{}});}},
    device:{getInfo:function(){return rpc('device.getInfo');}},
    workflow:{start:function(i,v){return rpc('workflow.start',{id:i,variables:v||{}});}},
    files:{select:function(o){return rpc('files.select',o||{});},read:function(h,o){return rpc('files.read',{handle:h,options:o||{}});}},
    events:{on:function(n,f){(handlers[n]=handlers[n]||[]).push(f);return rpc('events.on',{name:n});},emit:function(n,p){return rpc('events.emit',{name:n,payload:p});}},
    storage:{get:function(k){return rpc('storage.get',{key:k});},set:function(k,v){return rpc('storage.set',{key:k,value:v});}},
    network:{fetch:function(u,o){return rpc('network.fetch',{url:u,options:o||{}});}}
  });
})();
"""


class UiServer:
    def __init__(self, ext_dir: str, context, entry: str):
        self.ext_dir = Path(ext_dir).resolve()
        self.ctx, self.entry = context, entry
        self.token = secrets.token_urlsafe(24)
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.port = 0

    @property
    def url(self) -> str:
        return "http://127.0.0.1:%d/%s?t=%s" % (self.port, urllib.parse.quote(self.entry), self.token)

    def start(self) -> str:
        server = self

        class H(BaseHTTPRequestHandler):
            timeout = 15
            server_version = "JSR-UI"

            def log_message(self, *a):
                pass

            def _deny(self, code=403, msg="forbidden"):
                data = json.dumps({"ok": False, "error": {"code": "forbidden", "message": msg}}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _host_ok(self):
                return self.headers.get("Host", "") == "127.0.0.1:%d" % server.port      # DNS-rebinding defence

            def _authed(self, query):
                cookie = self.headers.get("Cookie", "")
                m = re.search(r"(?:^|;\s*)jsr=([\w-]+)", cookie)
                supplied = (m.group(1) if m else None) or (query.get("t", [None])[0])
                return supplied is not None and secrets.compare_digest(supplied, server.token)

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = urllib.parse.parse_qs(u.query)
                if not self._host_ok() or not self._authed(q):
                    return self._deny()
                path = urllib.parse.unquote(u.path)
                if path == "/__jarvis/sdk.js":
                    return self._send(200, SDK_JS.encode(), "application/javascript")
                rel = path.lstrip("/") or server.entry
                if "\x00" in rel or BLOCKED.search(rel):
                    return self._deny(404, "not found")
                target = (server.ext_dir / rel).resolve()
                if server.ext_dir not in target.parents or not target.is_file():
                    return self._deny(404, "not found")
                data = target.read_bytes()
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                if target.suffix.lower() in (".html", ".htm"):
                    text = data.decode("utf-8", errors="replace")
                    if "/__jarvis/sdk.js" not in text:
                        text = text.replace("</head>", '<script src="/__jarvis/sdk.js"></script></head>', 1) if "</head>" in text else '<script src="/__jarvis/sdk.js"></script>' + text
                    data, ctype = text.encode("utf-8"), "text/html; charset=utf-8"
                self._send(200, data, ctype, cookie=("jsr=%s; Path=/; HttpOnly; SameSite=Strict" % server.token) if q.get("t") else None)

            def do_POST(self):
                u = urllib.parse.urlsplit(self.path)
                if u.path != "/__jarvis/call":
                    return self._deny(404, "not found")
                origin = self.headers.get("Origin")
                if (not self._host_ok() or not self._authed({}) or self.headers.get("X-JSR") != "1"
                        or (origin is not None and origin != "http://127.0.0.1:%d" % server.port)):
                    return self._deny()
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 200_000:
                        return self._deny(413, "bad size")
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    res = server.ctx.dispatch(str(body.get("method")), body.get("params") if isinstance(body.get("params"), dict) else {})
                except Exception as exc:
                    res = {"ok": False, "error": {"code": "bad_request", "message": str(exc)[:200]}}
                self._send(200, json.dumps(res).encode(), "application/json")

            def _send(self, code, data, ctype, cookie=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Security-Policy", CSP)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cache-Control", "no-store")
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.url

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
