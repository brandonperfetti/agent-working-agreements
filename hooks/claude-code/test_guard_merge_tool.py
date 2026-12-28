#!/usr/bin/python3
"""Tests for the merge tool guard. Run: /usr/bin/python3 -m unittest discover -s hooks/claude-code"""
import contextlib
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import guard_git  # noqa: E402
import guard_merge_tool as guard  # noqa: E402

SCRIPT = os.path.join(HERE, "guard_merge_tool.py")
HEAD = "a" * 40


def setUpModule():
    import store_check  # scratch never goes in a store (#326)
    store_check.refuse_store_scratch()


def payload(cwd=None, **tool_input):
    """Claude Code's PreToolUse input for T3's merge tool."""
    tool_input.setdefault("expectedHeadSha", HEAD)
    return {"hook_event_name": "PreToolUse", "tool_name": "mcp__t3-code__pull_request_merge",
            "tool_input": tool_input, "cwd": cwd or tempfile.gettempdir()}


def reads(base, seen=None):
    """A base read that answers `base` and records what it was asked."""
    def read(number, repository, directory):
        if seen is not None:
            seen.append((number, repository, directory))
        return base
    return read


class Decide(unittest.TestCase):
    def test_the_protected_bases_are_the_bash_guards(self):
        self.assertEqual(guard.PROTECTED_BASES, guard_git.PROTECTED_BASES)

    def test_a_merge_into_a_protected_base_is_refused(self):
        for base in ("develop", "main", "master"):
            with self.subTest(base=base):
                reason = guard.decide(payload(number=3, repository="o/r", method="squash"), reads(base))
                self.assertEqual(reason, "a PR merge into {} through T3's merge tool".format(base))

    def test_a_merge_between_other_branches_passes(self):
        for base in ("feature/x", "wave/2", "lane/a", "hotfix/1", "develop-next", "Master"):
            with self.subTest(base=base):
                self.assertIsNone(guard.decide(payload(number=3, repository="o/r"), reads(base)))

    def test_a_base_that_cannot_be_read_is_refused(self):
        self.assertEqual(guard.decide(payload(number=3, repository="o/r"), reads(None)),
                         "a PR merge whose base branch could not be read")

    def test_auto_and_stack_are_refused_without_a_read(self):
        for field in ("auto", "stack"):
            for value in (True, "true", 1):
                with self.subTest(field=field, value=value):
                    seen = []
                    self.assertIsNotNone(guard.decide(payload(number=3, repository="o/r", **{field: value}), reads("feature/x", seen)))
                    self.assertEqual(seen, [])
        self.assertIsNone(guard.decide(payload(number=3, repository="o/r", auto=False, stack=False), reads("feature/x")))

    def test_the_read_gets_the_number_the_repository_and_the_directory(self):
        seen = []
        with tempfile.TemporaryDirectory() as directory:
            guard.decide(payload(directory, number=7, repository="o/r"), reads("feature/x", seen))
            guard.decide(payload(directory), reads("feature/x", seen))
            self.assertEqual(seen, [(7, "o/r", directory), (None, None, directory)])

    def test_a_number_or_repository_it_cannot_read_is_refused_without_a_read(self):
        for field, value in (("number", 0), ("number", -1), ("number", "3"), ("number", True), ("number", 1.5),
                             ("repository", "r"), ("repository", "o/r/x"), ("repository", "--repo o/r"),
                             ("repository", "-o/r"), ("repository", 7), ("repository", "o/r --web")):
            with self.subTest(field=field, value=value):
                seen = []
                call = payload(**dict({"number": 3, "repository": "o/r"}, **{field: value}))
                self.assertIsNotNone(guard.decide(call, reads("feature/x", seen)))
                self.assertEqual(seen, [])

    def test_another_machine_must_name_its_repository(self):
        self.assertEqual(guard.decide(payload(number=3, environmentId="e1"), reads("feature/x")),
                         "a PR merge on another machine that does not name its repository")
        self.assertIsNone(guard.decide(payload(number=3, repository="o/r", environmentId="e1"), reads("feature/x")))

    def test_without_a_directory_only_a_pr_named_in_full_is_read(self):
        for cwd in (None, "relative", "/no/such/directory", 7):
            with self.subTest(cwd=cwd):
                seen = []
                call = dict(payload(number=3, repository="o/r"), cwd=cwd)
                self.assertIsNone(guard.decide(call, reads("feature/x", seen)))
                self.assertEqual(seen, [(3, "o/r", None)])
                self.assertIsNotNone(guard.decide(dict(payload(number=3), cwd=cwd), reads("feature/x", seen)))
                self.assertIsNotNone(guard.decide(dict(payload(repository="o/r"), cwd=cwd), reads("feature/x", seen)))
                self.assertEqual(len(seen), 1)

    def test_input_it_cannot_read_is_refused(self):
        for bad in (None, [], "x", {}, {"tool_input": None}, {"tool_input": "x"}, {"tool_input": []}):
            with self.subTest(bad=bad):
                self.assertEqual(guard.decide(bad, reads("feature/x")), "a merge tool call whose input could not be read")


class Live(unittest.TestCase):
    """The script and its read, against a stub `gh` first on PATH."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bin = os.path.join(self.tmp.name, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(self.tmp.name, "argv")
        self.env = dict(os.environ, PATH=self.bin + os.pathsep + "/usr/bin:/bin", STUB_LOG=self.log)

    def stub(self, body):
        path = os.path.join(self.bin, "gh")
        with open(path, "w") as handle:
            handle.write("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$STUB_LOG\"\n" + body + "\n")
        os.chmod(path, 0o755)

    def run_script(self, raw):
        return subprocess.run(["/usr/bin/python3", "-I", SCRIPT], input=raw, capture_output=True, text=True, env=self.env, timeout=30)

    def test_a_protected_base_prints_a_denial_that_names_the_base(self):
        self.stub("echo master")
        result = self.run_script(json.dumps(payload(self.tmp.name, number=3, repository="o/r", method="squash")))
        self.assertEqual(result.returncode, 0)
        decision = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual((decision["hookEventName"], decision["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("a PR merge into master through T3's merge tool", decision["permissionDecisionReason"])
        with open(self.log) as handle:
            self.assertEqual(handle.read().split("\n")[:-1], ["pr", "view", "3", "--repo", "o/r", "--json", "baseRefName", "--jq", ".baseRefName"])

    def test_a_feature_base_passes_in_silence(self):
        self.stub("echo feature/x")
        result = self.run_script(json.dumps(payload(self.tmp.name, number=3, repository="o/r")))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_the_branchs_own_pr_is_read_from_the_directory(self):
        self.stub("pwd -P >> \"$STUB_LOG\"; echo develop")
        result = self.run_script(json.dumps(payload(self.tmp.name)))
        self.assertIn("into develop", result.stdout)
        with open(self.log) as handle:
            lines = handle.read().split("\n")[:-1]
        self.assertEqual(lines[:2], ["pr", "view"])
        self.assertNotIn("--repo", lines)
        self.assertEqual(lines[-1], os.path.realpath(self.tmp.name))

    def test_a_read_that_fails_says_nothing_or_is_missing_is_refused(self):
        for body in ("echo develop; exit 1", "exit 0", "echo feature/x >&2; exit 1"):
            with self.subTest(body=body):
                self.stub(body)
                self.assertIn("could not be read", self.run_script(json.dumps(payload(self.tmp.name, number=3, repository="o/r"))).stdout)
        os.unlink(os.path.join(self.bin, "gh"))
        self.assertIn("could not be read", self.run_script(json.dumps(payload(self.tmp.name, number=3, repository="o/r"))).stdout)

    def test_a_slow_read_is_refused_at_the_timeout(self):
        self.stub("sleep 5; echo feature/x")
        self.env["PATH"] = self.bin + os.pathsep + "/usr/bin:/bin"
        with unittest.mock.patch.dict(os.environ, self.env, clear=True):
            self.assertIsNone(guard.read_base(3, "o/r", self.tmp.name, timeout=0.2))

    def test_stdin_that_is_not_json_is_refused(self):
        for raw in ("", "not json", "[]"):
            with self.subTest(raw=raw):
                self.assertIn("could not be read", self.run_script(raw).stdout)

    def test_a_crash_exits_2_with_a_reason(self):
        stderr = io.StringIO()
        with unittest.mock.patch("json.load", side_effect=RuntimeError("boom")), \
                contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            runpy.run_path(SCRIPT, run_name="__main__")
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("the merge is refused", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
