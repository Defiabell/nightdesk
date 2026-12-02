import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from nightdesk import pathguard


class PathGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="nightdesk-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = os.path.join(self.tmp, "ws")
        os.makedirs(os.path.join(self.ws, "src"))
        self.outside = os.path.join(self.tmp, "private.txt")
        with open(self.outside, "w") as f:
            f.write("not for agents")

    def blocked(self, tool, cwd=None, **args):
        return pathguard.verdict(self.ws, {"tool_name": tool, "tool_input": args, "cwd": cwd or self.ws}) is not None

    def test_files_in_the_workspace_can_be_read(self):
        self.assertFalse(self.blocked("Read", file_path="notes.md"))
        self.assertFalse(self.blocked("Read", file_path=os.path.join(self.ws, "src", "a.py")))
        self.assertFalse(self.blocked("Read", file_path="src/../notes.md"))
        self.assertFalse(self.blocked("Grep", pattern="TODO"))
        self.assertFalse(self.blocked("Grep", pattern="TODO", path="src", glob="*.py"))
        self.assertFalse(self.blocked("Glob", pattern="**/*.md"))
        self.assertFalse(self.blocked("Glob", pattern="src/{a,b}*.py"))
        self.assertFalse(self.blocked("Glob", pattern="*.md", path=self.ws))
        self.assertFalse(self.blocked("Read", file_path="a.py", cwd=os.path.join(self.ws, "src")))

    def test_paths_outside_the_workspace_are_refused(self):
        for path in (self.outside, "../private.txt", "src/../../private.txt", "/etc/hosts", "~/private/notes.txt", "~"):
            self.assertTrue(self.blocked("Read", file_path=path), path)
            self.assertTrue(self.blocked("Grep", pattern="x", path=path), path)
            self.assertTrue(self.blocked("Glob", pattern="*", path=path), path)

    def test_sibling_directory_sharing_the_workspace_prefix_is_outside(self):
        os.makedirs(self.ws + "-private")
        self.assertTrue(self.blocked("Read", file_path=self.ws + "-private/notes.txt"))

    def test_symlink_out_of_the_workspace_is_followed_and_refused(self):
        os.symlink(self.outside, os.path.join(self.ws, "innocent.md"))
        os.symlink(self.tmp, os.path.join(self.ws, "up"))
        self.assertTrue(self.blocked("Read", file_path="innocent.md"))
        self.assertTrue(self.blocked("Read", file_path="up/private.txt"))
        self.assertTrue(self.blocked("Glob", pattern="up/*.txt"))

    def test_glob_cannot_name_an_outside_directory_in_its_pattern(self):
        for pattern in ("/etc/*", self.tmp + "/*.txt", "../*.txt", "~/private/*", "{/etc,src}/*", "{src,/etc}/*", "{src,~}/*",
                        "{..,src}/*.txt", "src/{..,x}/../*", "**/../../*"):
            self.assertTrue(self.blocked("Glob", pattern=pattern), pattern)

    def test_agent_started_outside_the_workspace_reads_nothing(self):
        self.assertTrue(self.blocked("Read", cwd=self.tmp, file_path="private.txt"))
        self.assertTrue(self.blocked("Grep", cwd=self.tmp, pattern="x"))

    def test_input_it_cannot_understand_is_refused(self):
        for event in ({"tool_name": "Read", "tool_input": "notes.md", "cwd": self.ws},
                      {"tool_name": "Read", "tool_input": {"file_path": ["notes.md"]}, "cwd": self.ws},
                      {"tool_name": "Glob", "tool_input": {}, "cwd": self.ws}):
            self.assertIsNotNone(pathguard.verdict(self.ws, event), event)

    def run_hook(self, stdin, *argv):
        return subprocess.run([sys.executable, pathguard.__file__, *argv], input=stdin, text=True, capture_output=True)

    def test_as_a_hook_it_exits_2_to_block_and_0_to_allow(self):
        event = {"tool_name": "Read", "tool_input": {"file_path": self.outside}, "cwd": self.ws}
        res = self.run_hook(json.dumps(event), self.ws)
        self.assertEqual(res.returncode, 2)
        self.assertIn("blocked", res.stderr)
        event["tool_input"]["file_path"] = "notes.md"
        self.assertEqual(self.run_hook(json.dumps(event), self.ws).returncode, 0)

    def test_as_a_hook_it_fails_closed(self):
        self.assertEqual(self.run_hook("not json", self.ws).returncode, 2)
        self.assertEqual(self.run_hook("{}", self.ws).returncode, 2)
        self.assertEqual(self.run_hook(json.dumps({"tool_name": "Read", "tool_input": {"file_path": "notes.md"}})).returncode, 2,
                         "no workspace argument, no reads")
