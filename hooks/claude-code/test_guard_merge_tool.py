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
OTHER = "b" * 40


def setUpModule():
    import store_check  # scratch never goes in a store (#326)
    store_check.refuse_store_scratch()


def payload(**tool_input):
    """Claude Code's PreToolUse input for T3's merge tool, the PR named in full unless a field is
    given as ... to leave it out."""
    for field, value in (("number", 3), ("repository", "o/r"), ("expectedHeadSha", HEAD)):
        tool_input.setdefault(field, value)
    tool_input = {field: value for field, value in tool_input.items() if value is not ...}
    return {"hook_event_name": "PreToolUse", "tool_name": "mcp__t3-code__pull_request_merge",
            "tool_input": tool_input, "cwd": tempfile.gettempdir()}


def reads(base, head=HEAD, seen=None):
    """A PR read that answers (base, head), or None for a base of None, and records its question."""
    def read(number, repository):
        if seen is not None:
            seen.append((number, repository))
        return None if base is None else (base, head)
    return read


class Decide(unittest.TestCase):
    def refused(self, call, read=None, seen=None):
        denial = guard.decide(call, read or reads("feature/x", seen=seen))
        self.assertIsNotNone(denial)
        reason, advice = denial
        self.assertTrue(reason and advice)
        return reason

    def test_the_protected_bases_are_the_bash_guards(self):
        self.assertEqual(guard.PROTECTED_BASES, guard_git.PROTECTED_BASES)

    def test_a_merge_into_a_protected_base_is_refused(self):
        for base in ("develop", "main", "master"):
            with self.subTest(base=base):
                self.assertEqual(self.refused(payload(method="squash"), reads(base)),
                                 "a PR merge into {} through T3's merge tool".format(base))

    def test_a_merge_between_other_branches_passes(self):
        for base in ("feature/x", "wave/2", "lane/a", "hotfix/1", "develop-next", "Master"):
            with self.subTest(base=base):
                self.assertIsNone(guard.decide(payload(), reads(base)))

    def test_the_read_is_of_the_pr_the_call_names(self):
        seen = []
        self.assertIsNone(guard.decide(payload(number=7, repository="owner/name"), reads("feature/x", seen=seen)))
        self.assertEqual(seen, [(7, "owner/name")])

    def test_a_pr_that_cannot_be_read_is_refused(self):
        self.assertEqual(self.refused(payload(), reads(None)), "a PR merge whose base branch could not be read")

    def test_a_head_other_than_the_one_read_is_refused(self):
        # T3 holds its own target to expectedHeadSha, so a read of some other PR does not clear it.
        self.assertIn("not the head of the PR this hook read", self.refused(payload(), reads("feature/x", OTHER)))
        self.assertIn("not the head of the PR this hook read", self.refused(payload(), reads("feature/x", "")))

    def test_a_call_that_leaves_the_pr_to_t3_is_refused_without_a_read(self):
        for field in ("number", "repository", "expectedHeadSha"):
            with self.subTest(field=field):
                seen = []
                self.refused(payload(**{field: ...}), seen=seen)
                self.assertEqual(seen, [])

    def test_a_field_it_cannot_read_is_refused_without_a_read(self):
        for field, value in (("number", 0), ("number", -1), ("number", "3"), ("number", True), ("number", 1.5),
                             ("number", None), ("repository", "r"), ("repository", "o/r/x"),
                             ("repository", "--repo o/r"), ("repository", "-o/r"), ("repository", 7),
                             ("repository", "o/r --web"), ("repository", "github.com/o/r"), ("repository", None),
                             ("expectedHeadSha", "a" * 39), ("expectedHeadSha", "A" * 40),
                             ("expectedHeadSha", "a" * 41), ("expectedHeadSha", "g" * 40),
                             ("expectedHeadSha", 7), ("expectedHeadSha", None)):
            with self.subTest(field=field, value=value):
                seen = []
                self.refused(payload(**{field: value}), seen=seen)
                self.assertEqual(seen, [])

    def test_auto_stack_and_another_machine_are_refused_without_a_read(self):
        for field, values in (("auto", (True, "true", 1)), ("stack", (True, "true", 1)), ("environmentId", ("e1", "", 0))):
            for value in values:
                with self.subTest(field=field, value=value):
                    seen = []
                    self.refused(payload(**{field: value}), seen=seen)
                    self.assertEqual(seen, [])
        self.assertIsNone(guard.decide(payload(auto=False, stack=False, environmentId=None), reads("feature/x")))

    def test_input_it_cannot_read_is_refused(self):
        for bad in (None, [], "x", {}, {"tool_input": None}, {"tool_input": "x"}, {"tool_input": []}):
            with self.subTest(bad=bad):
                self.assertEqual(self.refused(bad), "a merge tool call whose input could not be read")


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

    def answers(self, base, head=HEAD):
        self.stub("cat <<'EOF'\n" + json.dumps({"baseRefName": base, "headRefOid": head}) + "\nEOF")

    def run_script(self, raw=None):
        raw = json.dumps(payload(method="squash")) if raw is None else raw
        return subprocess.run(["/usr/bin/python3", "-I", SCRIPT], input=raw, capture_output=True, text=True, env=self.env, timeout=30)

    def read(self, **kwargs):
        with unittest.mock.patch.dict(os.environ, self.env, clear=True):
            return guard.read_pr(3, "o/r", **kwargs)

    def test_a_protected_base_prints_a_denial_that_names_the_base(self):
        self.answers("master")
        result = self.run_script()
        self.assertEqual(result.returncode, 0)
        decision = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual((decision["hookEventName"], decision["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("a PR merge into master through T3's merge tool", decision["permissionDecisionReason"])
        with open(self.log) as handle:
            self.assertEqual(handle.read().split("\n")[:-1], ["pr", "view", "3", "--repo", "github.com/o/r", "--json", "baseRefName,headRefOid"])

    def test_a_feature_base_with_the_named_head_passes_in_silence(self):
        self.answers("feature/x")
        result = self.run_script()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_a_feature_base_with_another_head_is_refused(self):
        self.answers("feature/x", OTHER)
        self.assertIn("not the head of the PR this hook read", self.run_script().stdout)

    def test_only_one_json_object_with_both_fields_is_an_answer(self):
        good = json.dumps({"baseRefName": "feature/x", "headRefOid": HEAD})
        self.stub("cat <<'EOF'\n" + good + "\nEOF")
        self.assertEqual(self.read(), ("feature/x", HEAD))
        for body in ("echo 'A new release of gh is available'; cat <<'EOF'\n" + good + "\nEOF",  # a status line first
                     "echo feature/x",
                     "printf 'feature/x\\ndevelop\\n'",
                     "cat <<'EOF'\n" + good + "\n" + good + "\nEOF",
                     "echo '[]'", "echo '\"feature/x\"'", "echo '{}'",
                     "echo '{\"baseRefName\": \"feature/x\"}'",
                     "echo '{\"baseRefName\": \"\", \"headRefOid\": \"" + HEAD + "\"}'",
                     "echo '{\"baseRefName\": \" develop\", \"headRefOid\": \"" + HEAD + "\"}'",
                     "echo '{\"baseRefName\": null, \"headRefOid\": \"" + HEAD + "\"}'",
                     "echo '{\"baseRefName\": \"feature/x\", \"headRefOid\": 7}'",
                     "echo '{\"baseRefName\": \"feature/x\", \"headRefOid\": \"" + HEAD + "\", \"x\": 1}'",
                     "exit 0",
                     "cat <<'EOF'\n" + good + "\nEOF\nexit 1",
                     "echo '" + good + "' >&2; exit 1"):
            with self.subTest(body=body):
                self.stub(body)
                self.assertIsNone(self.read())
                self.assertIn("could not be read", self.run_script().stdout)

    def test_a_missing_gh_is_refused(self):
        self.assertIsNone(self.read())
        self.assertIn("could not be read", self.run_script().stdout)

    def test_a_slow_read_is_refused_at_the_timeout(self):
        self.stub("sleep 5")
        self.assertIsNone(self.read(timeout=0.2))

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
