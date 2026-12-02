import http.client
import json
import os
import re
import threading
import urllib.parse

from nightdesk.server import make_server

from .helpers import LineCase


class Server(LineCase):
    def setUp(self):
        super().setUp()
        self.cfg.port = 0
        self.server = make_server(self.store, self.pipe, self.cfg)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, host=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        data = body.encode() if isinstance(body, str) else body
        for k, v in headers.items():
            conn.putheader(k.replace("_", "-"), v)
        if data is not None:
            conn.putheader("Content-Length", str(len(data)))
        conn.endheaders(data)
        res = conn.getresponse()
        return res, res.read().decode()

    def post(self, path, payload, **headers):
        headers.setdefault("Content_Type", "application/json")
        return self.request("POST", path, json.dumps(payload), **headers)

    # --- who may talk to it ---------------------------------------------
    def test_console_is_served_to_the_local_browser(self):
        for host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}", "localhost"):
            res, body = self.request("GET", "/", host=host)
            self.assertEqual(res.status, 200)
            self.assertIn("<html", body)

    def test_rebound_hostname_is_refused(self):
        for path in ("/", "/api/events", "/files/x.md"):
            res, _ = self.request("GET", path, host="evil.example:8791")
            self.assertEqual(res.status, 403)
        res, _ = self.request("GET", "/", host="127.0.0.1.evil.example")
        self.assertEqual(res.status, 403)

    def test_another_sites_script_cannot_read_or_queue(self):
        res, _ = self.request("GET", "/api/events", Origin="https://evil.example")
        self.assertEqual(res.status, 403)
        res, _ = self.post("/api/tasks", {"text": "调研一个问题"}, Origin="https://evil.example")
        self.assertEqual(res.status, 403)
        self.assertEqual(self.events("task_added"), [])

    def test_cross_site_form_post_cannot_queue_a_task(self):
        for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
            res, _ = self.request("POST", "/api/tasks", json.dumps({"text": "调研一个问题"}), Content_Type=ctype)
            self.assertEqual(res.status, 403)
        self.assertEqual(self.events("task_added"), [])

    # --- tasks ------------------------------------------------------------
    def test_posted_task_runs_and_shows_up_in_the_event_feed(self):
        res, body = self.post("/api/tasks", {"text": "调研一个问题"}, Origin=f"http://127.0.0.1:{self.port}")
        self.assertEqual((res.status, json.loads(body)), (200, {"ok": True, "task": "t1"}))
        done = self.wait_done("t1")
        res, body = self.request("GET", "/api/events?from=0")
        feed = json.loads(body)
        self.assertEqual((feed["pass"], feed["rounds"], feed["workers"]), (90, 3, 2))
        self.assertEqual(feed["events"][0]["type"], "task_added")
        res, body = self.request("GET", f"/api/events?from={done['seq']}")
        self.assertEqual([e for e in json.loads(body)["events"] if e["type"] == "task_done"], [])

    def test_bad_requests_are_turned_away_without_side_effects(self):
        self.assertEqual(self.post("/api/tasks", {"text": "   "})[0].status, 400)
        self.assertEqual(self.post("/api/tasks", ["不是对象"])[0].status, 400)
        self.assertEqual(self.request("POST", "/api/tasks", "{坏的", Content_Type="application/json")[0].status, 400)
        self.assertEqual(self.post("/api/other", {})[0].status, 403)
        self.assertEqual(self.request("GET", "/api/events?from=abc")[0].status, 400)
        self.assertEqual(self.request("GET", "/")[0].getheader("X-Frame-Options"), "DENY")
        self.assertEqual(self.events("task_added"), [])

    def test_archive_round_trip(self):
        self.post("/api/tasks", {"text": "把公告发到频道 [reject]"})
        self.wait_done("t1")
        self.assertEqual(json.loads(self.post("/api/archive", {"done": True})[1]), {"ok": True, "n": 1})
        self.assertEqual(json.loads(self.post("/api/archive", {"restore": True})[1]), {"ok": True, "n": 1})

    # --- files --------------------------------------------------------------
    def test_deliverable_is_served_as_plain_text_and_read_page_gets_a_csp(self):
        self.post("/api/tasks", {"text": "调研一个问题"})
        done = self.wait_done("t1")
        res, body = self.request("GET", "/files/" + urllib.parse.quote(done["file"]))
        self.assertEqual(res.status, 200)
        self.assertTrue(res.getheader("Content-Type").startswith("text/plain"), "agent-written text must never render as HTML")
        self.assertEqual(res.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.getheader("X-Frame-Options"), "DENY")
        self.assertIn("修订版答案", body)
        res, _ = self.request("GET", "/read/" + urllib.parse.quote(done["file"]))
        csp = res.getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertNotIn("unsafe-inline'; script", csp)

    def test_retry_only_takes_tasks_that_failed(self):
        self.post("/api/tasks", {"text": "调研一个问题 [flaky]"})
        self.assertEqual(self.wait_done("t1")["status"], "failed")
        res, _ = self.post("/api/retry", {"task": "t1"})
        self.assertEqual(res.status, 200)
        res, _ = self.post("/api/retry", {"task": "t1"})
        self.assertEqual(res.status, 409, "a second click while it is running must not start it twice")
        res, _ = self.post("/api/retry", {"task": "../t1"})
        self.assertEqual(res.status, 409)

    def test_every_skin_the_picker_offers_is_served_and_complete(self):
        res, js = self.request("GET", "/static/skin.js")
        self.assertTrue(res.getheader("Content-Type").startswith("text/javascript"))
        res, css = self.request("GET", "/static/skins.css")
        self.assertTrue(res.getheader("Content-Type").startswith("text/css"), "a stylesheet served as script is dropped under nosniff")
        skins = re.findall(r"\{id: '(\w+)'", js)
        self.assertGreater(len(skins), 3)
        tokens = {}
        for names, body in re.findall(r"([^{}]+)\{([^{}]*--bg:[^{}]*)\}", css):
            for skin in re.findall(r"\[data-skin=(\w+)\]", names):
                tokens[skin] = set(re.findall(r"(--[\w-]+):", body)) - {"--sans"}
        self.assertEqual(sorted(tokens), sorted(skins), "the picker and the stylesheet must list the same skins")
        for skin in skins:
            self.assertEqual(tokens[skin], tokens["neon"], f"{skin} is missing colours the pages use")
        for page in ("/", "/read/x.md"):
            _, html = self.request("GET", page)
            self.assertIn("/static/skins.css", html)
            self.assertIn("/static/skin.js", html)
            used = set(re.findall(r"var\((--[\w-]+)\)", html)) - set(re.findall(r"(--[\w-]+):", html))
            defined = tokens["neon"] | set(re.findall(r"(--[\w-]+):", css))
            self.assertEqual(used - defined, set(), f"{page} uses colours no skin defines")

    def test_files_outside_the_output_directory_are_not_served(self):
        secret = os.path.join(self.tmp, "secret.txt")
        with open(secret, "w") as f:
            f.write("top secret")
        os.makedirs(self.cfg.out, exist_ok=True)
        os.symlink(secret, os.path.join(self.cfg.out, "link.md"))
        for path in ("/files/../secret.txt", "/files/%2e%2e/secret.txt", "/files/..%2fsecret.txt",
                     "/files/" + secret, "/files/link.md", "/files/"):
            res, body = self.request("GET", path)
            self.assertEqual(res.status, 404, path)
            self.assertNotIn("top secret", body)
        res, body = self.request("GET", "/files/../data/events.jsonl")
        self.assertEqual(res.status, 404, "the event log is not a deliverable")
