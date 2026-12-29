#!/usr/bin/python3
"""Tests for the Codex hook on T3's merge tool. Run: /usr/bin/python3 -m unittest discover -s hooks/codex"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLAUDE = os.path.join(os.path.dirname(HERE), "claude-code")
sys.path.insert(0, HERE)
sys.path.insert(1, CLAUDE)
import guard_merge  # noqa: E402
import guard_merge_tool  # noqa: E402
import install  # noqa: E402
import re  # noqa: E402

HEAD = "a" * 40
TOOL = "mcp__t3_code__pull_request_merge"
# Names Codex can give T3's merge tool: the plain one, an environment-hashed namespace (0.180.0),
# a namespace or a tool name with a collision hash, and another server's tool of the same name.
MERGE_NAMES = (TOOL, "mcp__0123456789ab__t3_code__pull_request_merge",
               "mcp__t3_code_0123456789ab__pull_request_merge", "mcp__t3_code__pull_request_merge_0123456789ab",
               "mcp__github__pull_request_merge")
OTHER_NAMES = ("pull_request_merge", "t3-codepull_request_merge", "mcp__t3_code__pull_request_read",
               "mcp__t3_code__pull_request_merge_all", "mcp__t3_code__pull_request_merge_0123456789",
               "mcp__t3_code__pull_request_merge_0123456789AB", "xmcp__t3_code__pull_request_merge",
               "mcp__t3_code__pull_request_merge\n", "Bash")
# The canary: refused before any read, and harmless if the hook is not live (no such PR).
CANARY = {"repository": "brandonperfetti/agent-working-agreements", "number": 999999999, "expectedHeadSha": "awa-canary"}


def payload(tool_input, tool_name=TOOL):
    """Codex's PreToolUse input for an MCP call, as Codex 0.174.0's source builds it."""
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool_name, "tool_input": tool_input,
                       "cwd": tempfile.gettempdir(), "session_id": "s", "turn_id": "t"})


def call(number=7, repository="o/r", head=HEAD, **extra):
    return dict({"repository": repository, "number": number, "expectedHeadSha": head, "method": "squash"}, **extra)


def setUpModule():
    import store_check  # scratch never goes in a store (#326)
    store_check.refuse_store_scratch()


class Decide(unittest.TestCase):
    """The wrapper with guard_merge_tool's own decision and a stand-in PR read."""

    def check(self, base, head=HEAD):
        return lambda p: guard_merge_tool.decide(p, read=lambda number, repository: (base, head))

    def test_a_merge_between_feature_branches_passes(self):
        for name in MERGE_NAMES:
            with self.subTest(name):
                self.assertIsNone(guard_merge.decide(payload(call(), name), check=self.check("wave-3")))

    def test_the_matcher_and_the_check_take_the_same_names(self):
        self.assertEqual(install.MERGE_TOOL, guard_merge.MATCHER)
        matcher = re.compile(guard_merge.MATCHER.replace("$", r"\Z"))  # Rust's `$` is the end of the text
        for name in MERGE_NAMES + OTHER_NAMES:
            with self.subTest(name):
                self.assertEqual(bool(matcher.search(name)), name in MERGE_NAMES)
                self.assertEqual(bool(guard_merge.TOOL.match(name)), name in MERGE_NAMES)

    def test_a_refusal_names_the_tool_it_saw(self):
        for name in MERGE_NAMES:
            with self.subTest(name):
                reason = guard_merge.decide(payload(call(), name), check=self.check("main"))
                self.assertTrue(reason.endswith(" Tool: " + name), reason)

    def test_a_merge_into_a_protected_base_is_refused_with_the_guards_reason(self):
        for base in ("develop", "main", "master"):
            with self.subTest(base):
                reason = guard_merge.decide(payload(call()), check=self.check(base))
                self.assertTrue(reason.startswith("Blocked by {}: this is a PR merge into {} through T3's merge tool.".format(
                    guard_merge.GUARD, base)), reason)

    def test_a_head_that_moved_is_refused(self):
        self.assertIn("not the head of the PR", guard_merge.decide(payload(call()), check=self.check("wave-3", "b" * 40)))

    def test_input_the_hook_cannot_read_denies(self):
        passes = self.check("wave-3")
        names = tuple(payload(call(), tool_name=name) for name in OTHER_NAMES)
        for raw in ("", "not json", "[]", "{}", payload("{\"number\": 7}"), payload(None),
                    json.dumps({"tool_name": 7, "tool_input": call()})) + names:
            with self.subTest(raw):
                self.assertIn("hand it back", guard_merge.decide(raw, check=passes).lower())

    def test_the_canary_is_refused_before_any_read(self):
        def no_read(number, repository):
            raise AssertionError("the canary read a PR")
        reason = guard_merge.decide(payload(CANARY), check=lambda p: guard_merge_tool.decide(p, read=no_read))
        self.assertIn("expectedHeadSha is not a full lowercase commit", reason)

    def test_only_none_is_a_pass(self):
        for reason in ("", "x"):
            with self.subTest(reason), unittest.mock.patch.object(guard_merge, "decide", return_value=reason), \
                    unittest.mock.patch.object(sys, "stdin", io.StringIO("{}")):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(guard_merge.main(), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertTrue(err.getvalue().startswith("awa-guard-codex: " + (reason or "denied")))
        with unittest.mock.patch.object(guard_merge, "decide", return_value=None), \
                unittest.mock.patch.object(sys, "stdin", io.StringIO("{}")):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(guard_merge.main(), 0)
            self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))


class Installed(unittest.TestCase):
    """The installed layout, run as Codex runs it, with a stand-in `gh` answering the PR read."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="awa-codex-merge-")
        cls.addClassCleanup(shutil.rmtree, cls.home, True)
        with contextlib.redirect_stdout(io.StringIO()):
            assert install.main(["--codex-dir", cls.home]) == 0
        cls.script = os.path.join(cls.home, install.FOLDER, "guard_merge.py")
        cls.bin = os.path.join(cls.home, "bin")
        os.mkdir(cls.bin)
        with open(os.path.join(cls.bin, "gh"), "w", encoding="utf-8") as handle:
            handle.write('#!/bin/sh\n[ -n "$FAKE_FAIL" ] && exit 1\n'
                         'printf \'{"baseRefName": "%s", "headRefOid": "%s"}\' "$FAKE_BASE" "$FAKE_HEAD"\n')
        os.chmod(os.path.join(cls.bin, "gh"), 0o755)
        cls.empty = os.path.join(cls.home, "empty-bin")
        os.mkdir(cls.empty)

    def run_hook(self, raw, script=None, base="develop", head=HEAD, path=None, fail=""):
        env = dict(os.environ, PATH=path or (self.bin + os.pathsep + os.environ.get("PATH", "")),
                   FAKE_BASE=base, FAKE_HEAD=head, FAKE_FAIL=fail)
        return subprocess.run(["/usr/bin/python3", "-I", script or self.script], input=raw,
                              capture_output=True, text=True, timeout=60, env=env)

    def denied(self, raw, **kwargs):
        """A refusal is exit 2 with the reason on stderr and nothing on stdout."""
        result = self.run_hook(raw, **kwargs)
        self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
        self.assertTrue(result.stderr.startswith("awa-guard-codex: "), result.stderr)
        return result.stderr

    def test_a_merge_between_feature_branches_passes_in_silence(self):
        result = self.run_hook(payload(call()), base="wave-3")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_protected_bases_are_refused_with_the_installed_path(self):
        installed = os.path.join(self.home, install.FOLDER, "guard_merge_tool.py")
        for base in ("develop", "main", "master"):
            with self.subTest(base):
                reason = self.denied(payload(call()), base=base)
                self.assertIn("Blocked by {}: this is a PR merge into {}".format(installed, base), reason)

    def test_the_canary_is_refused_with_no_gh_on_the_path(self):
        self.assertIn("expectedHeadSha is not a full lowercase commit", self.denied(payload(CANARY), path=self.empty))

    def test_calls_the_guard_refuses_without_a_read(self):
        for tool_input, expected in [
            (call(auto=True), "an auto-merge"),
            (call(stack=True), "a stack merge"),
            (call(environmentId="other"), "another machine"),
            ({"expectedHeadSha": HEAD}, "does not name its number"),
            (call(repository="r"), "owner/name"),
        ]:
            with self.subTest(tool_input):
                self.assertIn(expected, self.denied(payload(tool_input), path=self.empty))

    def test_a_failed_read_denies(self):
        self.assertIn("could not be read", self.denied(payload(call()), fail="1"))
        self.assertIn("could not be read", self.denied(payload(call()), path=self.empty))

    def test_a_missing_decision_file_exits_2_with_a_reason(self):
        home = tempfile.mkdtemp(prefix="awa-codex-merge-broken-")
        self.addCleanup(shutil.rmtree, home, True)
        with contextlib.redirect_stdout(io.StringIO()):
            install.main(["--codex-dir", home])
        os.unlink(os.path.join(home, install.FOLDER, "guard_merge_tool.py"))
        result = self.run_hook(payload(call()), os.path.join(home, install.FOLDER, "guard_merge.py"), base="wave-3")
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertTrue(result.stderr.startswith("awa-guard-codex: the merge tool hook failed"), result.stderr)

    def test_the_entry_command_refuses_behind_a_noisy_login_shell(self):
        # Codex runs the entry with `sh -lc`; a profile can print a banner first. Deny JSON behind
        # it would not parse and Codex 0.174.0 would pass the call; exit 2 refuses whatever stdout holds.
        with open(os.path.join(self.home, "hooks.json"), encoding="utf-8") as handle:
            entry, = [h for g in json.load(handle)["hooks"]["PreToolUse"] if g.get("matcher") == install.MERGE_TOOL for h in g["hooks"]]
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get("PATH", ""), FAKE_BASE="master", FAKE_HEAD=HEAD)
        result = subprocess.run(["/bin/sh", "-c", "echo 'Welcome to the Mac mini'; " + entry["command"]],
                                input=payload(call()), capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue(result.stderr.startswith("awa-guard-codex: "), result.stderr)
        self.assertIn("a PR merge into master", result.stderr)


if __name__ == "__main__":
    unittest.main()
