import json
import os
import shutil
import tempfile
import time
import unittest

from nightdesk.cli import Config
from nightdesk.pipeline import Pipeline
from nightdesk.store import Store

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_claude.py")


class LineCase(unittest.TestCase):
    """A pipeline wired to the fake claude, in throwaway directories."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="nightdesk-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.log = os.path.join(self.tmp, "calls.jsonl")
        os.environ["FAKE_CLAUDE_LOG"] = self.log
        self.addCleanup(os.environ.pop, "FAKE_CLAUDE_LOG", None)
        self.cfg = Config(workspace=os.path.join(self.tmp, "ws"), out=os.path.join(self.tmp, "out"),
                          data=os.path.join(self.tmp, "data"), workers=2, claude_bin=FAKE)
        os.makedirs(self.cfg.workspace)
        self.pipes = []
        self.store, self.pipe = self.start()

    def start(self):
        store = Store(self.cfg.data)
        pipe = Pipeline(store, self.cfg)
        pipe.resume()
        self.pipes.append(pipe)
        self.addCleanup(store.close)
        self.addCleanup(pipe.stop)
        return store, pipe

    def events(self, type_=None, store=None):
        return [e for e in (store or self.store).since(0) if type_ in (None, e["type"])]

    def wait_done(self, task, store=None, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for e in self.events("task_done", store):
                if e["task"] == task:
                    return e
            time.sleep(0.05)
        self.fail(f"{task} did not finish within {timeout}s")

    def run_task(self, text):
        task = self.pipe.add(text)
        return task, self.wait_done(task)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f]
