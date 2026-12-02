"""The console's HTTP side. Bound to loopback, and it still checks who is asking:
any web page the user has open can send requests to 127.0.0.1."""
import json
import os
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
STATIC = {"/static/read.js": "read.js", "/static/skin.js": "skin.js", "/static/skins.css": "skins.css",
          "/static/marked.min.js": os.path.join("vendor", "marked.min.js")}
LOOPBACK = ("127.0.0.1", "localhost")
# The reading view shows text written by agents that read the open web: no inline or foreign scripts, ever.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")
MAX_BODY = 20000


def asset(name):
    with open(os.path.join(WEB_DIR, name), "rb") as f:
        return f.read()


def make_handler(store, pipe, cfg):
    out_root = os.path.realpath(cfg.out)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json; charset=utf-8", csp=False):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")  # no other site gets to frame the console
            if csp:
                self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(data)

        def local(self):
            """True only for requests addressed to this machine's own page. A foreign Host
            means DNS rebinding; a foreign Origin means another site's script is calling."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            origin = self.headers.get("Origin")
            return host in LOOPBACK and (not origin or urllib.parse.urlparse(origin).hostname in LOOPBACK)

        def do_GET(self):
            if not self.local():
                return self.send(403, "{}")
            url = urllib.parse.urlparse(self.path)
            if url.path in ("/", "/index.html"):
                return self.send(200, asset("index.html"), "text/html; charset=utf-8")
            if url.path.startswith("/read/"):
                return self.send(200, asset("read.html"), "text/html; charset=utf-8", csp=True)
            if url.path in STATIC:
                kind = "text/css" if url.path.endswith(".css") else "text/javascript"
                return self.send(200, asset(STATIC[url.path]), kind + "; charset=utf-8")
            if url.path == "/favicon.ico":
                return self.send(204, b"")
            if url.path == "/api/events":
                try:
                    n = int(urllib.parse.parse_qs(url.query).get("from", ["0"])[0] or 0)
                except ValueError:
                    return self.send(400, "{}")
                return self.send(200, json.dumps({"events": store.since(n), "now": time.time(), "pass": cfg.passing,
                                                  "rounds": cfg.rounds, "workers": cfg.workers}, ensure_ascii=False))
            if url.path.startswith("/files/"):  # deliverables only, as plain text, never outside the output directory
                path = os.path.realpath(os.path.join(out_root, urllib.parse.unquote(url.path[len("/files/"):])))
                if path.startswith(out_root + os.sep) and os.path.isfile(path):
                    with open(path, "rb") as f:
                        return self.send(200, f.read(), "text/plain; charset=utf-8")
            self.send(404, "{}")

        def do_POST(self):
            # Requiring a JSON content type makes cross-site form posts fail before they reach here.
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
            if not self.local() or self.path not in ("/api/tasks", "/api/archive", "/api/retry") or ctype != "application/json":
                return self.send(403, "{}")
            try:
                body = json.loads(self.rfile.read(max(0, min(int(self.headers.get("Content-Length") or 0), MAX_BODY))))
            except ValueError:
                return self.send(400, "{}")
            if not isinstance(body, dict):
                return self.send(400, "{}")
            if self.path == "/api/archive":
                return self.send(200, json.dumps({"ok": True, "n": pipe.archive(restore=bool(body.get("restore")))}))
            if self.path == "/api/retry":
                ok = pipe.retry(str(body.get("task") or ""))
                return self.send(200 if ok else 409, json.dumps({"ok": ok}))
            task = pipe.add(str(body.get("text") or ""))
            self.send(200 if task else 400, json.dumps({"ok": bool(task), "task": task}))

    return Handler


def make_server(store, pipe, cfg):
    return ThreadingHTTPServer(("127.0.0.1", cfg.port), make_handler(store, pipe, cfg))
