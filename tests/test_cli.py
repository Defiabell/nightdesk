import contextlib
import fcntl
import io
import json
import os
import shutil
import socket
import tempfile
import unittest

from nightdesk import __version__
from nightdesk.cli import main

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_claude.py")


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nightdesk-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue()

    def test_add_queues_into_the_workspace_inbox_one_line_per_task(self):
        self.run_cli("add", "--workspace", self.tmp, "调研", "一个问题")
        self.run_cli("add", "--workspace", self.tmp, "第二个\n带换行的")
        with open(os.path.join(self.tmp, ".nightdesk", "inbox.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "调研 一个问题\n第二个 带换行的\n")

    def test_add_follows_an_explicit_data_directory(self):
        data = os.path.join(self.tmp, "elsewhere")
        self.run_cli("add", "--workspace", self.tmp, "--data", data, "调研一个问题")
        self.assertTrue(os.path.exists(os.path.join(data, "inbox.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, ".nightdesk")))

    def test_serve_without_claude_installed_says_so_and_touches_nothing(self):
        code, _ = self.run_cli("serve", "--workspace", self.tmp, "--claude-bin", "no-such-claude-binary")
        self.assertIn("no-such-claude-binary", str(code))
        self.assertEqual(os.listdir(self.tmp), [])

    def test_serve_on_a_missing_workspace_says_so(self):
        code, _ = self.run_cli("serve", "--workspace", os.path.join(self.tmp, "nope"))
        self.assertIn("workspace", str(code))

    def unfinished_task(self):
        data = os.path.join(self.tmp, ".nightdesk")
        os.makedirs(data)
        with open(os.path.join(data, "events.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"seq": 1, "ts": 1, "type": "task_added", "task": "t1", "text": "调研一个问题"}) + "\n")
        return data

    def events(self, data):
        with open(os.path.join(data, "events.jsonl"), encoding="utf-8") as f:
            return [json.loads(line)["type"] for line in f]

    def test_second_copy_on_a_taken_port_exits_without_redoing_tasks(self):
        data = self.unfinished_task()
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            code, _ = self.run_cli("serve", "--workspace", self.tmp, "--claude-bin", FAKE, "--port", str(taken.getsockname()[1]))
        self.assertIn("cannot listen", str(code))
        self.assertEqual(self.events(data), ["task_added"], "the copy that failed to start must not restart (and pay for) the task")

    def test_second_copy_on_the_same_data_directory_is_refused(self):
        data = self.unfinished_task()
        with open(os.path.join(data, "lock"), "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            code, _ = self.run_cli("serve", "--workspace", self.tmp, "--claude-bin", FAKE, "--port", "0")
        self.assertIn("already using", str(code))
        self.assertEqual(self.events(data), ["task_added"])

    def test_settings_that_would_break_every_task_are_refused_up_front(self):
        for flags in (["--rounds", "0"], ["--workers", "0"], ["--pass", "101"]):
            code, out = self.run_cli("serve", "--workspace", self.tmp, "--claude-bin", FAKE, *flags)
            self.assertEqual(code, 2, flags)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_budgets_cannot_be_negative(self):
        for flags in (["--task-budget", "-1"], ["--budget", "-0.5"]):
            code, _ = self.run_cli("serve", "--workspace", self.tmp, "--claude-bin", FAKE, *flags)
            self.assertEqual(code, 2, flags)

    def test_version(self):
        code, out = self.run_cli("--version")
        self.assertEqual((code, out.strip()), (0, f"nightdesk {__version__}"))
