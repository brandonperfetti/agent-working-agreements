#!/usr/bin/python3
"""Tests for install.py and agreements_after_compact.py. Run: /usr/bin/python3 test_install.py"""
import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import install  # noqa: E402

OTHER_SETTINGS = {
    "theme": "dark",
    "includeCoAuthoredBy": False,
    "hooks": {
        "PreToolUse": [
            {"matcher": "Edit", "hooks": [{"type": "command", "command": "echo edit"}]},
        ],
        "Stop": [{"hooks": [{"type": "command", "command": "say done"}]}],
    },
}


def commands(settings, event):
    return [h["command"] for g in settings["hooks"].get(event, []) for h in g["hooks"]]


def setUpModule():
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import store_check  # scratch never goes in a store (#326)
    store_check.refuse_store_scratch()


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.claude = os.path.join(self.tmp.name, "claude")
        os.makedirs(self.claude)
        self.settings_path = os.path.join(self.claude, "settings.json")
        self.git_hooks = os.path.join(self.tmp.name, "git-hooks")
        # A scratch global git config, so no test touches the real ~/.gitconfig.
        self.gitconfig = os.path.join(self.tmp.name, "gitconfig")
        open(self.gitconfig, "w").close()
        patcher = unittest.mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": self.gitconfig, "GIT_CONFIG_SYSTEM": os.devnull, "HOME": self.tmp.name, "XDG_CONFIG_HOME": self.tmp.name})  # git before 2.32 reads HOME only
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = install.main(["--claude-dir", self.claude, "--git-hooks-dir", self.git_hooks] + list(args))
        return code, out.getvalue()

    def write_settings(self, settings):
        with open(self.settings_path, "w") as handle:
            json.dump(settings, handle, indent=2)

    def read_settings(self):
        with open(self.settings_path) as handle:
            return json.load(handle)

    def hooks_path(self):
        result = subprocess.run(["git", "config", "--global", "--get", "core.hooksPath"], capture_output=True, text=True)
        return result.stdout.strip()

    def test_git_hook_is_copied_executable_and_hooks_path_set_once(self):
        self.assertEqual(self.run_install()[0], 0)
        target = os.path.join(self.git_hooks, "commit-msg")
        self.assertTrue(os.access(target, os.X_OK))
        self.assertTrue(os.access(os.path.join(self.git_hooks, "chain-repo-hook"), os.X_OK))
        for name in ("pre-commit", "pre-push", "post-checkout"):
            link = os.path.join(self.git_hooks, name)
            self.assertEqual(os.readlink(link), "chain-repo-hook")
            self.assertTrue(os.access(link, os.X_OK))
        self.assertEqual(os.readlink(os.path.join(self.git_hooks, "applypatch-msg")), "commit-msg")
        with open(target, "a") as handle:
            handle.write("# an older revision of ours\n")  # still carries the ownership line: updated, not a conflict
        code, out = self.run_install()
        self.assertEqual(code, 0)
        self.assertIn("copy", out)
        self.assertEqual(os.path.realpath(self.hooks_path()), os.path.realpath(self.git_hooks))
        self.assertEqual(self.run_install("--check")[0], 0)
        code, out = self.run_install()
        self.assertEqual((code, "Already installed." in out), (0, True))

    def test_a_foreign_hook_in_the_folder_stops_the_install(self):
        os.makedirs(self.git_hooks)
        foreign = os.path.join(self.git_hooks, "pre-push")
        with open(foreign, "w") as handle:
            handle.write("#!/bin/sh\nexit 0\n")
        with self.assertRaises(SystemExit):
            self.run_install()
        with open(foreign) as handle:
            self.assertIn("exit 0", handle.read())  # untouched
        self.assertFalse(os.path.exists(os.path.join(self.git_hooks, "commit-msg")))
        self.assertEqual(self.hooks_path(), "")
        code, out = self.run_install("--check")
        self.assertEqual(code, 1)
        self.assertIn("conflict", out)
        os.unlink(foreign)
        os.symlink("/usr/local/bin/their-hook", foreign)  # a foreign link is a conflict too
        with self.assertRaises(SystemExit):
            self.run_install()
        os.unlink(foreign)
        subprocess.run(["git", "config", "--global", "core.hooksPath", ""], check=True)
        code, out = self.run_install()  # an explicitly empty setting is reported, not replaced
        self.assertEqual((code, self.hooks_path()), (0, ""))
        self.assertIn("set but empty", out)
        subprocess.run(["git", "config", "--global", "--unset", "core.hooksPath"], check=True)
        with open(os.path.join(self.git_hooks, "commit-msg"), "w") as handle:
            handle.write("#!/bin/sh\nexit 0\n")  # a different commit-msg hook is a conflict too
        with self.assertRaises(SystemExit):
            self.run_install()

    def test_an_existing_hooks_path_is_reported_not_overridden(self):
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        subprocess.run(["git", "config", "--global", "core.hooksPath", elsewhere], check=True)
        code, out = self.run_install()
        self.assertEqual(code, 0)
        self.assertEqual(self.hooks_path(), elsewhere)
        self.assertIn("not active", out)
        self.assertTrue(os.path.exists(os.path.join(self.git_hooks, "commit-msg")))  # the copy still lands

    def test_fresh_install_copies_and_registers(self):
        self.assertEqual(self.run_install()[0], 0)
        for script in ("guard_git.py", "guard_merge_tool.py", "agreements_after_compact.py", "look_again.py", "store_check.py"):
            self.assertTrue(os.path.exists(os.path.join(self.claude, "hooks", script)))
        settings = self.read_settings()
        self.assertEqual(settings["hooks"]["PreToolUse"][0]["matcher"], "Bash")
        self.assertEqual(settings["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"], "block")
        self.assertEqual(settings["hooks"]["SessionStart"][0]["matcher"], "compact")
        self.assertNotIn("matcher", settings["hooks"]["Stop"][0])
        self.assertIn("look_again.py", settings["hooks"]["Stop"][0]["hooks"][0]["command"])
        self.assertIn("store_check.py", settings["hooks"]["Stop"][0]["hooks"][1]["command"])
        self.assertNotIn("matcher", settings["hooks"]["SessionStart"][1])
        self.assertIn("store_check.py", settings["hooks"]["SessionStart"][1]["hooks"][0]["command"])
        self.assertEqual(self.run_install("--check")[0], 0)

    def test_a_custom_claude_dir_registers_its_own_hooks(self):
        self.run_install()
        command = self.read_settings()["hooks"]["Stop"][0]["hooks"][0]["command"]
        script = os.path.join(os.path.abspath(self.claude), "hooks", "look_again.py")
        self.assertEqual(shlex.split(command), ["/usr/bin/python3", "-I", script])
        self.assertIn('"$HOME/.claude/hooks/look_again.py"', install.hook_entry("look_again.py", {})["command"])

    def test_the_store_check_is_registered_for_every_event_and_never_in_the_guards_group(self):
        self.run_install()
        hooks = self.read_settings()["hooks"]
        for event, seconds in (("SessionStart", 30), ("Stop", 30)):
            (group, entry), = [(g, h) for g in hooks[event] for h in g["hooks"] if "store_check.py" in h["command"]]
            self.assertNotIn("matcher", group)
            self.assertEqual(entry["timeout"], seconds)
            self.assertNotIn("onFailure", entry)
        self.assertEqual(hooks["PreToolUse"][0], {"matcher": "Bash", "hooks": [
            install.hook_entry("guard_git.py", {"timeout": 10, "onFailure": "block"}, os.path.join(self.claude, "hooks"))]})
        # The name Claude Code 2.1.346 gave the tool in a session transcript, not the installer's own constant.
        self.assertEqual(hooks["PreToolUse"][1], {"matcher": "mcp__t3-code__pull_request_merge", "hooks": [
            install.hook_entry("guard_merge_tool.py", {"timeout": 10, "onFailure": "block"}, os.path.join(self.claude, "hooks"))]})
        self.assertEqual(len(hooks["PreToolUse"]), 2, "the two guards are the only pre-tool hooks")
        self.assertNotIn("PostToolUse", hooks)
        self.assertNotIn("PostToolUseFailure", hooks)

    def test_the_registered_merge_tool_command_denies_a_protected_base(self):
        # The command as settings.json carries it, run as Claude Code runs it: a shell, stdin, stdout.
        self.run_install()
        (group,) = [g for g in self.read_settings()["hooks"]["PreToolUse"] if g.get("matcher") == "mcp__t3-code__pull_request_merge"]
        (entry,) = group["hooks"]
        stubs = os.path.join(self.tmp.name, "stubs")
        os.makedirs(stubs)
        head = "a" * 40
        with open(os.path.join(stubs, "gh"), "w") as handle:
            handle.write("#!/bin/sh\ncat <<'EOF'\n{}\nEOF\n".format(json.dumps({"baseRefName": "master", "headRefOid": head})))
        os.chmod(os.path.join(stubs, "gh"), 0o755)
        call = json.dumps({"tool_name": "mcp__t3-code__pull_request_merge",
                           "tool_input": {"repository": "o/r", "number": 3, "expectedHeadSha": head}})
        result = subprocess.run(entry["command"], shell=True, input=call, capture_output=True, text=True, timeout=30,
                                env=dict(os.environ, PATH=stubs + os.pathsep + "/usr/bin:/bin"))
        self.assertEqual(result.returncode, 0)
        decision = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("into master", decision["permissionDecisionReason"])

    def test_a_store_check_that_is_missing_or_broken_denies_nothing(self):
        self.run_install()
        script = os.path.join(self.claude, "hooks", "store_check.py")
        entry, = [c for c in commands(self.read_settings(), "Stop") if "store_check" in c]
        for source in (None, "def broken(:\n", "raise SystemExit(2)\n"):
            with self.subTest(source):
                if source is None:
                    os.unlink(script)
                else:
                    with open(script, "w") as handle:
                        handle.write(source)
                result = subprocess.run(["/bin/sh", "-c", entry], input="{}", capture_output=True, text=True)
                self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_an_existing_install_is_updated_and_keeps_every_other_hook(self):
        before = json.loads(json.dumps(OTHER_SETTINGS))
        with unittest.mock.patch.object(install, "REPORT_ONLY", set()):
            self.write_settings(before)
            self.run_install()
        old = self.read_settings()
        self.run_install()
        new = self.read_settings()

        def others(settings):
            return {event: [(g.get("matcher"), h) for g in settings["hooks"].get(event, []) for h in g["hooks"]
                            if "store_check.py" not in h["command"]] for event in settings["hooks"]}
        kept = others(new)
        self.assertEqual({event: kept[event] for event in old["hooks"]}, others(old))
        for event in old["hooks"]:
            self.assertEqual(len([c for c in commands(new, event) if "store_check.py" in c]),
                             int(event in ("SessionStart", "Stop")), event)
        self.assertIn("Already installed.", self.run_install()[1])
        self.assertEqual(self.read_settings(), new)

    def test_keeps_foreign_store_check_hooks_with_the_same_basename(self):
        foreign = {"type": "command", "command": "/usr/bin/python3 /foreign/store_check.py", "timeout": 9}
        events = ("SessionStart", "Stop")
        settings = {"hooks": {event: [{"hooks": [foreign]}] for event in events}}
        merged = install.merge_hooks(settings, "/fixture/hooks")
        for event in events:
            with self.subTest(event=event):
                entries = merged["hooks"][event][0]["hooks"]
                self.assertEqual(entries[0], foreign)
                self.assertEqual(sum("/fixture/hooks/store_check.py" in entry["command"] for entry in entries), 1)
        self.assertEqual(merged, install.merge_hooks(merged, "/fixture/hooks"))

    def test_updates_its_existing_home_spellings_without_duplicates(self):
        home = os.path.expanduser("~")
        for spelling in (home, "~", "$HOME", "${HOME}"):
            with self.subTest(spelling=spelling):
                operand = f"{spelling}/.claude/hooks/store_check.py"
                if spelling == home:
                    operand = shlex.quote(operand)
                existing = {"type": "command", "command": f"/usr/bin/python3 -I {operand}"}
                merged = install.merge_hooks({"hooks": {"Stop": [{"hooks": [existing]}]}})
                self.assertEqual(len(commands(merged, "Stop")), 2)
                self.assertNotIn(existing["command"], commands(merged, "Stop"))
                self.assertEqual(merged, install.merge_hooks(merged))

    def test_keeps_other_settings_and_hooks(self):
        self.write_settings(OTHER_SETTINGS)
        self.run_install()
        settings = self.read_settings()
        self.assertEqual(settings["theme"], "dark")
        self.assertIs(settings["includeCoAuthoredBy"], False)
        self.assertIn("echo edit", commands(settings, "PreToolUse"))
        self.assertEqual(commands(settings, "Stop")[0], "say done")
        self.assertIn("look_again.py", commands(settings, "Stop")[1])
        self.assertEqual(len(settings["hooks"]["Stop"]), 1, "joins the existing matcherless group")
        backups = [name for name in os.listdir(self.claude) if ".bak-" in name]
        self.assertEqual(len(backups), 1)

    def test_rerun_registers_once(self):
        self.write_settings(OTHER_SETTINGS)
        self.run_install()
        first = self.read_settings()
        code, out = self.run_install()
        self.assertEqual((code, self.read_settings()), (0, first))
        self.assertIn("Already installed", out)
        guards = [c for c in commands(first, "PreToolUse") if "guard_git.py" in c]
        self.assertEqual(len(guards), 1)

    def test_existing_entry_is_updated_in_place(self):
        stale = {"type": "command", "command": "python3 ~/.claude/hooks/guard_git.py"}
        self.write_settings({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [stale]}]}})
        self.run_install()
        hooks = self.read_settings()["hooks"]["PreToolUse"]
        self.assertEqual([g.get("matcher") for g in hooks], ["Bash", install.MERGE_TOOL])
        hooks_dir = os.path.join(self.claude, "hooks")
        self.assertEqual(hooks[0]["hooks"], [install.hook_entry("guard_git.py", install.HOOKS[0][3], hooks_dir)])

    def test_a_hook_whose_name_ends_in_ours_is_left_alone(self):
        theirs = {"type": "command", "command": "python3 ~/bin/my_guard_git.py --strict"}
        self.write_settings({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [theirs]}]}})
        self.run_install()
        self.assertEqual(self.read_settings()["hooks"]["PreToolUse"][0]["hooks"][0], theirs)
        self.assertEqual(len(self.read_settings()["hooks"]["PreToolUse"][0]["hooks"]), 2)

    def test_a_hook_that_only_names_our_script_is_left_alone(self):
        theirs = [
            {"type": "command", "command": "echo guard_git.py"},
            {"type": "command", "command": "python3 -c 'print(\"guard_git.py\")'"},
            {"type": "command", "command": "python3 ~/bin/lint.py guard_git.py"},
        ]
        self.write_settings({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": list(theirs)}]}})
        self.run_install()
        hooks = self.read_settings()["hooks"]["PreToolUse"][0]["hooks"]
        self.assertEqual(hooks[:3], theirs)
        self.assertEqual(len(hooks), 4)

    def test_runs_script_reads_the_executed_script(self):
        for command, runs in (
            ('/usr/bin/python3 -I "$HOME/.claude/hooks/guard_git.py"', True),
            ("python3 ~/.claude/hooks/guard_git.py", True),
            ("python3 -W ignore -I guard_git.py", True),
            ("~/.claude/hooks/guard_git.py", True),
            ("echo guard_git.py", False),
            ("python3 -m guard_git.py", False),
            ("python3 ~/bin/my_guard_git.py", False),
            ("python-lint guard_git.py", False),
            ("python3 'unbalanced", False),
        ):
            with self.subTest(command=command):
                self.assertEqual(install.runs_script(command, "guard_git.py"), runs)

    def test_settings_symlink_is_written_through(self):
        target = os.path.join(self.claude, "dotfiles-settings.json")
        with open(target, "w") as handle:
            json.dump({"theme": "dark"}, handle)
        os.symlink(target, self.settings_path)
        self.run_install()
        self.assertTrue(os.path.islink(self.settings_path))
        with open(target) as handle:
            self.assertIn("PreToolUse", json.load(handle)["hooks"])

    def test_a_linked_hook_copy_is_replaced_not_written_through(self):
        clone = os.path.join(self.claude, "clone-guard_git.py")
        with open(clone, "w") as handle:
            handle.write("# a clone's tracked file\n")
        os.makedirs(os.path.join(self.claude, "hooks"))
        os.symlink(clone, os.path.join(self.claude, "hooks", "guard_git.py"))
        self.run_install()
        self.assertFalse(os.path.islink(os.path.join(self.claude, "hooks", "guard_git.py")))
        with open(clone) as handle:
            self.assertEqual(handle.read(), "# a clone's tracked file\n")

    def test_unexpected_shape_is_left_alone(self):
        for settings in (
            [],
            {"hooks": None},
            {"hooks": {"PreToolUse": {}}},
            {"hooks": {"PreToolUse": ["x"]}},
            {"hooks": {"PreToolUse": [{"hooks": None}]}},
            {"hooks": {"PreToolUse": [{"hooks": [{"command": None}]}]}},
        ):
            with self.subTest(settings=settings):
                self.write_settings(settings)
                with self.assertRaises(SystemExit):
                    self.run_install()
                self.assertEqual(self.read_settings(), settings)

    def test_non_ascii_is_kept_as_written(self):
        self.write_settings({"note": "café →"})
        self.run_install()
        with open(self.settings_path, encoding="utf-8") as handle:
            self.assertIn("café →", handle.read())

    def test_dry_run_and_check_write_nothing(self):
        self.write_settings(OTHER_SETTINGS)
        before = self.read_settings()
        self.assertEqual(self.run_install("--dry-run")[0], 0)
        self.assertEqual(self.run_install("--check")[0], 1)
        self.assertEqual(self.read_settings(), before)
        self.assertFalse(os.path.exists(os.path.join(self.claude, "hooks")))

    def test_check_sees_an_edited_copy(self):
        self.run_install()
        with open(os.path.join(self.claude, "hooks", "guard_git.py"), "a") as handle:
            handle.write("# local edit\n")
        code, out = self.run_install("--check")
        self.assertEqual(code, 1)
        self.assertIn("guard_git.py", out)

    def test_invalid_settings_are_left_alone(self):
        with open(self.settings_path, "w") as handle:
            handle.write("{not json")
        with self.assertRaises(SystemExit):
            self.run_install()
        with open(self.settings_path) as handle:
            self.assertEqual(handle.read(), "{not json")

    def test_settings_mode_is_kept(self):
        self.write_settings(OTHER_SETTINGS)
        os.chmod(self.settings_path, 0o600)
        self.run_install()
        self.assertEqual(os.stat(self.settings_path).st_mode & 0o777, 0o600)


class CompactHookTest(unittest.TestCase):
    def test_restates_rule_zero(self):
        script = os.path.join(HERE, "agreements_after_compact.py")
        out = subprocess.run(
            ["/usr/bin/python3", "-I", script], capture_output=True, text=True, check=True
        ).stdout
        output = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "SessionStart")
        self.assertIn("brandon@brandonperfetti.com", output["additionalContext"])
        self.assertIn("Agent: <client> \u00b7 <model id> \u00b7 <effort>", output["additionalContext"])
        self.assertIn("No Co-Authored-By", output["additionalContext"])

    def test_restates_the_merge_route_not_a_blanket_ban(self):
        # The develop route is active for Claude Code (profile `delegated merge route`); the
        # restatement once said only Brandon merges develop.
        script = os.path.join(HERE, "agreements_after_compact.py")
        out = subprocess.run(
            ["/usr/bin/python3", "-I", script], capture_output=True, text=True, check=True
        ).stdout
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("Only Brandon merges develop", context)
        self.assertIn("every develop merge no active route covers", context)
        # The route covers every repository under brandonperfetti/ (#300), and names none.
        self.assertIn("only Brandon merges into main or master", context)
        self.assertIn("a repository under brandonperfetti/", context)
        self.assertNotIn("claude-skills", context)
        self.assertIn("never a change to authority, review or merge controls", context)
        self.assertIn("its own instructions keep the merge Brandon's", context)
        self.assertIn("read before each merge; an unreadable read counts as suspended", context)
        self.assertIn("route-suspended", context)
        self.assertIn("procedures/review-findings.md", context)


if __name__ == "__main__":
    unittest.main()
