#!/usr/bin/python3
"""Tests for store_check.py. Run: /usr/bin/python3 test_store_check.py"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import store_check  # noqa: E402


def setUpModule():
    store_check.refuse_store_scratch()

SCRIPT = os.path.join(HERE, "store_check.py")


class StoreCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)  # the agent root of a disposable fleet
        self.store = os.path.join(self.root, "_agent")
        os.makedirs(os.path.join(self.store, "initiatives", "fleet-a", "analysis"))
        os.makedirs(os.path.join(self.store, "evidence"))
        self.cwd = os.path.join(self.root, ".worktrees", "repo")
        os.makedirs(self.cwd)
        self.state_dir = store_check.STATE_DIR
        store_check.STATE_DIR = os.path.join(self.root, "state")

    def tearDown(self):
        store_check.STATE_DIR = self.state_dir
        self.tmp.cleanup()

    def make(self, *parts, size=0):
        path = os.path.join(self.store, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(b"x" * size)
        return path

    def sized(self, *parts, size):
        """A sparse file of this length: its length counts, not its blocks."""
        path = self.make(*parts)
        os.truncate(path, size)
        return path

    def paths(self):
        return [finding[1] for finding in store_check.scan(self.store)]

    def hook(self, event, session="s1"):
        return store_check.decide({"hook_event_name": event, "session_id": session, "cwd": self.cwd})

    def cli(self, *args):
        result = subprocess.run(
            [sys.executable, "-I", SCRIPT, "check", "--store", self.store, *args],
            capture_output=True, text=True,
        )
        return result.returncode, result.stdout

    def cli_here(self, *args):
        """The CLI in this process, so a patched EXCEPTIONS applies."""
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
            code = store_check.cli(["check", "--store", self.store, *args])
        return code, out.getvalue()

    # the walk

    def test_finds_the_store_above_a_worktree(self):
        self.assertEqual(store_check.find_store(self.cwd), self.store)

    def test_off_fleet_has_no_store_and_never_blocks(self):
        self.assertIsNone(store_check.find_store("/"))  # the filesystem root has no _agent/
        self.make("initiatives", "fleet-a", "node_modules", "a.js")  # this fleet's store is not above /
        for event in ("SessionStart", "Stop"):
            self.assertIsNone(store_check.decide({"hook_event_name": event, "session_id": "s", "cwd": "/"}))

    def test_lists_outermost_node_modules_only(self):
        self.make("initiatives", "fleet-a", "analysis", "run-1", "web", "node_modules", "react", "node_modules", "x.js")
        self.assertEqual(
            self.paths(),
            [os.path.join(self.store, "initiatives", "fleet-a", "analysis", "run-1", "web", "node_modules")],
        )

    def test_a_node_modules_inside_an_app_bundle_is_exempt(self):
        self.make("evidence", "rollback", "T3 Code.app", "Contents", "Resources", "node_modules", "a.js")
        self.sized("evidence", "rollback", "T3 Code.app", "Contents", "Resources", "app.asar", size=200 * 2**20)
        self.assertEqual(self.paths(), [])

    def test_unpacked_app_contents_holding_resources_app_asar_are_exempt(self):
        self.make("evidence", "rollback", "previous-app-contents", "Resources", "node_modules", "a.js")
        self.make("evidence", "rollback", "previous-app-contents", "Resources", "app.asar")
        self.sized("evidence", "rollback", "previous-app-contents", "Frameworks", "big.dylib", size=200 * 2**20)
        self.assertEqual(self.paths(), [])

    def test_app_contents_without_resources_app_asar_are_not_exempt(self):
        path = self.make("evidence", "rollback", "previous-app-contents", "Resources", "node_modules", "a.js")
        self.make("evidence", "rollback", "previous-app-contents", "app.asar")  # not under Resources/
        self.assertEqual(self.paths(), [os.path.dirname(path)])

    def test_a_symlinked_node_modules_is_not_followed(self):
        outside = os.path.join(self.root, "scratch", "node_modules")
        os.makedirs(os.path.join(outside, "pkg"))
        os.symlink(os.path.join(self.root, "scratch"), os.path.join(self.store, "evidence", "link"))
        self.assertEqual(self.paths(), [])

    def test_a_symlink_named_node_modules_is_not_an_install(self):
        os.makedirs(os.path.join(self.root, "scratch", "pkg"))
        os.symlink(os.path.join(self.root, "scratch"), os.path.join(self.store, "evidence", "node_modules"))
        self.assertEqual(self.paths(), [])

    def test_a_hard_linked_file_counts_once(self):
        first = self.make("evidence", "a.bin", size=300_000)
        for n in range(4):
            os.link(first, os.path.join(self.store, "evidence", "link{}.bin".format(n)))
        one = os.lstat(first).st_blocks * 512
        self.assertLess(store_check.disk_usage(os.path.join(self.store, "evidence"), float("inf")), 2 * one)

    # the kinds (#326)

    def test_each_build_install_and_clone_tree_is_reported_by_kind(self):
        names = {name: name for name in store_check.TREES}
        names.update({"baseline-node_modules": "node_modules", "node_modules.before-repin": "node_modules"})
        for n, (name, kind) in enumerate(names.items()):
            with self.subTest(name):
                path = os.path.dirname(self.make("initiatives", "fleet-a", "analysis", "lane-{}".format(n), name, "x"))
                self.assertIn((kind, path, None), store_check.scan(self.store))
                code, out = self.cli()
                self.assertEqual(code, 1)
                self.assertIn("{}: {}".format(kind, path), out.splitlines())

    def test_a_tree_is_reported_outermost_only(self):
        self.make("evidence", "run", "dist", "node_modules", ".next", "big.zip")
        self.sized("evidence", "run", "dist", "huge.bin", size=60 * 2**20)
        self.assertEqual(store_check.scan(self.store), [("dist", os.path.join(self.store, "evidence", "run", "dist"), None)])

    def test_a_nested_git_folder_or_worktree_file_is_a_clone(self):
        clone = os.path.dirname(self.make("initiatives", "fleet-a", "analysis", "copy", ".git", "HEAD"))
        pointer = self.make("evidence", "lane", ".git")
        self.assertEqual(store_check.scan(self.store), [(".git", pointer, None), (".git", clone, None)])

    def test_an_archive_or_database_over_ten_mib_is_reported_and_one_at_ten_is_not(self):
        self.assertEqual(len(store_check.ARCHIVES), 28)
        for suffix in store_check.ARCHIVES:
            with self.subTest(suffix):
                over = self.sized("evidence", "over", "a" + suffix, size=10 * 2**20 + 1)
                at = self.sized("evidence", "at", "a" + suffix, size=10 * 2**20)
                found = store_check.scan(self.store)
                self.assertIn(("archive", over, 10 * 2**20 + 1), found)
                self.assertNotIn(at, [finding[1] for finding in found])
        self.assertIn("archive: {} (10.0 MiB > 10 MiB)".format(over), self.cli()[1].splitlines())

    def test_archive_names_match_without_regard_to_case(self):
        path = self.sized("evidence", "Bundle.ZIP", size=11 * 2**20)
        self.assertEqual(store_check.scan(self.store), [("archive", path, 11 * 2**20)])

    def test_any_file_over_fifty_mib_is_reported_and_one_at_fifty_is_not(self):
        over = self.sized("initiatives", "fleet-a", "analysis", "capture.json", size=50 * 2**20 + 1)
        self.sized("initiatives", "fleet-a", "analysis", "at.mp4", size=50 * 2**20)
        self.sized("initiatives", "fleet-a", "analysis", "eleven.mp4", size=11 * 2**20)  # not an archive
        self.assertEqual(store_check.scan(self.store), [("large file", over, 50 * 2**20 + 1)])
        self.assertIn("large file: {} (50.0 MiB > 50 MiB)".format(over), self.cli()[1].splitlines())

    def test_a_symlinked_large_file_is_not_a_finding(self):
        target = os.path.join(self.root, "scratch.zip")
        with open(target, "wb") as handle:
            handle.truncate(60 * 2**20)
        os.symlink(target, os.path.join(self.store, "evidence", "linked.zip"))
        self.assertEqual(store_check.scan(self.store), [])

    def test_a_dated_backup_of_an_archive_or_database_is_one_too(self):
        for name in ("state.sqlite.bak-pre-doctor-fix-20261027T181103", "app.db.bak.1", "a.tar.gz.bak-2"):
            with self.subTest(name):
                path = self.sized("evidence", name, size=10 * 2**20 + 1)
                self.assertIn(("archive", path, 10 * 2**20 + 1), store_check.scan(self.store))
        self.sized("evidence", "notes.bakery", size=11 * 2**20)
        self.sized("evidence", "a.zip.bakery", size=11 * 2**20)
        self.assertEqual(len(self.paths()), 3)

    def test_an_app_is_an_app_whatever_its_folder_is_called(self):
        self.make("evidence", "node_modules-viewer.app", "Contents", "x")
        self.make("evidence", "build", "Resources", "app.asar")
        self.assertEqual(self.paths(), [])
        tree = os.path.dirname(self.make("evidence", "x", "node_modules", "y"))
        self.make("evidence", "x", "node_modules", "Resources", "app.asar")
        self.assertEqual(self.paths(), [tree], "a node_modules is an install, whatever it holds")

    def test_app_asar_that_is_not_a_regular_file_makes_no_app(self):
        tree = os.path.dirname(self.make("evidence", "x", "dist", "y"))
        os.makedirs(os.path.join(self.store, "evidence", "x", "Resources", "app.asar"))
        self.assertEqual(self.paths(), [tree])

    def test_an_entry_that_vanishes_during_the_walk_is_not_an_error(self):
        path = self.sized("evidence", "seed.zip", size=11 * 2**20)
        gone = os.path.join(self.store, "evidence", "gone")
        os.makedirs(gone)
        original = os.scandir

        def racing(top):
            if top == gone:
                raise FileNotFoundError(2, "No such file or directory", gone)
            return original(top)

        with mock.patch.object(os, "scandir", side_effect=racing):
            self.assertEqual(self.paths(), [path])
            unreadable = []
            store_check.scan(self.store, unreadable=unreadable)
        self.assertEqual(unreadable, [])

    def test_an_exception_with_keys_that_are_not_strings_is_reported(self):
        self.assertIsNotNone(store_check.exception_problem({1: "a", "path": "evidence/x"}))

    # evidence/ exceptions (#326)

    def exception(self, path, kind="archive", **fields):
        entry = {"path": path, "kind": kind, "reason": "retained proof",
                 "receipt": "https://github.com/brandonperfetti/agent-working-agreements/issues/326"}
        entry.update(fields)
        return entry

    def test_an_exception_exempts_its_exact_path_and_kind(self):
        kept = self.sized("evidence", "2026-11-30-db", "app.sqlite", size=11 * 2**20)
        other = self.sized("evidence", "2026-11-30-db", "app.sqlite.bak", size=11 * 2**20)
        with mock.patch.object(store_check, "EXCEPTIONS", (self.exception("evidence/2026-11-30-db/app.sqlite"),)):
            code, out = self.cli_here()
            self.assertEqual(code, 1)
            self.assertNotIn(kept + " ", out)
            self.assertIn("archive: " + other + " ", out)
            self.assertEqual(store_check.check(self.store, 5e9, 60), ["archive: {} (11.0 MiB > 10 MiB)".format(other)])

    def test_a_prefix_exception_covers_what_lies_below_it_and_nothing_beside_it(self):
        below = self.sized("evidence", "kept", "run", "a.zip", size=11 * 2**20)
        beside = self.sized("evidence", "kept-too", "a.zip", size=11 * 2**20)
        with mock.patch.object(store_check, "EXCEPTIONS", (self.exception("evidence/kept/"),)):
            self.assertEqual([finding[1] for finding in store_check.reported(self.store)], [beside])
        self.assertIn(below, self.paths())

    def test_an_exception_that_does_not_match_exempts_nothing(self):
        path = self.sized("evidence", "kept", "a.zip", size=11 * 2**20)
        tree = os.path.dirname(self.make("evidence", "kept", "dist", "x"))
        misses = (self.exception("evidence/kept/a.zip", kind="large file"),  # the wrong kind
                  self.exception("evidence/kept"),                            # exact, not a prefix
                  self.exception("evidence/kept/a.zi"),                       # a string prefix, not a path
                  self.exception("evidence/kept/dist/", kind="dist"))         # below the tree, not the tree
        with mock.patch.object(store_check, "EXCEPTIONS", misses):
            self.assertEqual(store_check.check(self.store, 5e9, 60),
                             ["archive: {} (11.0 MiB > 10 MiB)".format(path), "dist: " + tree])

    def test_an_exception_outside_evidence_or_escaping_it_is_reported_and_applies_nowhere(self):
        path = self.sized("initiatives", "fleet-a", "analysis", "seed.tar.gz", size=11 * 2**20)
        bad = {
            "initiatives/fleet-a/analysis/seed.tar.gz": self.exception("initiatives/fleet-a/analysis/seed.tar.gz"),
            "an initiative's own evidence/": self.exception("initiatives/fleet-a/evidence/x.zip"),
            "the whole of evidence/": self.exception("evidence/"),
            "a glob": self.exception("evidence/*"),
            "a glob that escapes": self.exception("evidence/../initiatives/*"),
            "a .. segment": self.exception("evidence/../initiatives/fleet-a/analysis/seed.tar.gz"),
            "a . segment": self.exception("evidence/./x.zip"),
            "an empty segment": self.exception("evidence//x.zip"),
            "an absolute path": self.exception("/evidence/x.zip"),
            "a backslash": self.exception("evidence\\..\\x.zip"),
            "over cap is never exempt": self.exception("evidence/x", kind="over cap"),
            "no receipt link": self.exception("evidence/x.zip", receipt="see issue 326"),
            "an empty reason": self.exception("evidence/x.zip", reason=" "),
            "an extra field": self.exception("evidence/x.zip", glob="*"),
            "not a dict": "evidence/x.zip",
        }
        for name, entry in bad.items():
            with self.subTest(name), mock.patch.object(store_check, "EXCEPTIONS", (entry,)):
                self.assertIsNotNone(store_check.exception_problem(entry))
                code, out = self.cli_here()
                self.assertEqual(code, 1)
                lines = out.splitlines()
                self.assertTrue(lines[0].startswith("bad exception: EXCEPTIONS[0]"), lines)
                self.assertIn("archive: {} (11.0 MiB > 10 MiB)".format(path), lines)

    def test_the_shipped_exceptions_are_sound(self):
        self.assertEqual(store_check.exceptions()[1], [])
        for entry in store_check.EXCEPTIONS:
            self.assertTrue(entry["path"].startswith("evidence/"))

    def test_the_hook_honours_exceptions_too(self):
        self.hook("SessionStart")
        self.sized("evidence", "kept", "a.zip", size=11 * 2**20)
        with mock.patch.object(store_check, "EXCEPTIONS", (self.exception("evidence/kept/a.zip"),)):
            self.assertIsNone(self.hook("Stop"))

    # report-only (#326)

    def listing(self):
        out = []
        for top, dirs, files in os.walk(self.store):
            for name in dirs + files:
                info = os.lstat(os.path.join(top, name))
                out.append((os.path.join(top, name), info.st_size, info.st_mtime_ns))
        return sorted(out)

    def test_the_check_only_reports_and_keeps_its_exit_codes(self):
        self.make("evidence", "receipt.json", size=100)
        self.assertEqual(self.cli(), (0, ""))
        self.make("evidence", "run", ".next", "x")
        self.sized("evidence", "run", "db.sqlite-wal", size=11 * 2**20)
        self.sized("evidence", "run", "trace.bin", size=51 * 2**20)
        os.makedirs(os.path.join(self.store, "evidence", "clone", ".git"))
        before = self.listing()
        code, out = self.cli()
        self.hook("SessionStart")
        self.hook("Stop")
        self.assertEqual(code, 1)
        self.assertEqual(len(out.splitlines()), 4)
        self.assertEqual(self.listing(), before, "nothing under the store is moved, deleted or rewritten")

    # the CLI

    def test_cli_passes_a_clean_store(self):
        self.make("evidence", "receipt.json", size=100)
        self.assertEqual(self.cli(), (0, ""))

    def test_cli_fails_on_a_node_modules(self):
        self.make("initiatives", "fleet-a", "analysis", "node_modules", "a.js")
        code, out = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("node_modules: " + os.path.join(self.store, "initiatives", "fleet-a"), out)

    def test_cli_fails_on_an_initiative_over_the_cap(self):
        self.make("initiatives", "fleet-a", "analysis", "big.bin", size=200_000)
        self.make("evidence", "small.bin", size=10)
        code, out = self.cli("--cap-gb", "0.0001")  # 100 kB
        self.assertEqual(code, 1)
        self.assertIn("over cap: " + os.path.join(self.store, "initiatives", "fleet-a"), out)
        self.assertNotIn("evidence", out)

    def test_cli_fails_when_the_size_walk_outruns_its_budget(self):
        self.make("evidence", "a.bin", size=10)
        code, out = self.cli("--budget", "-1")
        self.assertEqual(code, 1)
        self.assertIn("unmeasured: ", out)

    def test_cli_fails_when_a_positive_budget_expires_during_the_final_stat(self):
        path = self.make("initiatives", "fleet-a", "analysis", "receipt.json", size=100)
        clock = [0.0]
        original = os.lstat

        def slow_stat(name, *args, **kwargs):
            info = original(name, *args, **kwargs)
            if name == path:
                clock[0] += 2.0
            return info

        out = io.StringIO()
        with mock.patch.object(os, "lstat", side_effect=slow_stat), mock.patch.object(store_check.time, "monotonic", side_effect=lambda: clock[0]), mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(store_check.cli(["check", "--store", self.store, "--budget", "1"]), 1)
        self.assertIn("unmeasured: ", out.getvalue())

    @unittest.skipIf(os.geteuid() == 0, "root can read a mode-000 directory")
    def test_cli_fails_when_an_unreadable_tree_hides_an_install(self):
        path = self.make("evidence", "locked", "node_modules", "a.js", size=131_072)
        locked = os.path.dirname(os.path.dirname(path))
        os.chmod(locked, 0)
        try:
            code, out = self.cli("--cap-gb", "0.000065536")
            self.assertEqual(code, 1)
            self.assertIn("unmeasured: ", out)
            self.assertIn(locked, out)
        finally:
            os.chmod(locked, 0o700)

    def test_cli_reports_a_size_read_error_as_unmeasured(self):
        path = self.make("evidence", "receipt.json", size=100)
        original = os.lstat

        def fail_on_receipt(name, *args, **kwargs):
            if name == path:
                raise PermissionError(13, "Permission denied", path)
            return original(name, *args, **kwargs)

        out = io.StringIO()
        with mock.patch.object(os, "lstat", side_effect=fail_on_receipt), mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(store_check.cli(["check", "--store", self.store]), 1)
        self.assertIn("unmeasured: ", out.getvalue())
        self.assertIn(path, out.getvalue())

    def test_cli_keeps_its_other_findings_when_a_size_read_fails(self):
        install = os.path.dirname(self.make("initiatives", "fleet-a", "analysis", "node_modules", "a.js"))
        path = self.make("evidence", "receipt.json", size=100)
        self.make("reviews", "big.bin", size=200_000)  # walked after the tree that fails
        original = os.lstat

        def fail_on_receipt(name, *args, **kwargs):
            if name == path:
                raise FileNotFoundError(2, "No such file or directory", path)
            return original(name, *args, **kwargs)

        out = io.StringIO()
        with mock.patch.object(os, "lstat", side_effect=fail_on_receipt), mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(store_check.cli(["check", "--store", self.store, "--cap-gb", "0.0001"]), 1)
        lines = out.getvalue().splitlines()
        self.assertIn("node_modules: " + install, lines)
        self.assertTrue([line for line in lines if line.startswith("unmeasured: " + os.path.join(self.store, "evidence"))], lines)
        self.assertTrue([line for line in lines if line.startswith("over cap: " + os.path.join(self.store, "reviews"))], lines)

    @unittest.skipIf(os.geteuid() == 0, "root can read a mode-000 directory")
    def test_cli_lists_an_install_beside_a_folder_it_cannot_read(self):
        install = os.path.dirname(self.make("initiatives", "fleet-a", "analysis", "node_modules", "a.js"))
        locked = os.path.join(self.store, "evidence", "locked")
        os.makedirs(locked)
        os.chmod(locked, 0)
        try:
            code, out = self.cli()
        finally:
            os.chmod(locked, 0o700)
        self.assertEqual(code, 1)
        self.assertIn("node_modules: " + install, out.splitlines())
        self.assertTrue([line for line in out.splitlines() if line.startswith("unmeasured: ") and locked in line], out)

    @unittest.skipIf(os.geteuid() == 0, "root can read a mode-000 directory")
    def test_cli_measures_the_other_trees_when_initiatives_cannot_be_listed(self):
        self.make("evidence", "big.bin", size=200_000)
        self.make("reviews", "big.bin", size=200_000)
        locked = os.path.join(self.store, "initiatives")
        os.chmod(locked, 0)
        try:
            code, out = self.cli("--cap-gb", "0.0001")
        finally:
            os.chmod(locked, 0o700)
        lines = out.splitlines()
        self.assertEqual(code, 1)
        for name in ("evidence", "reviews"):
            self.assertTrue([line for line in lines if line.startswith("over cap: " + os.path.join(self.store, name))], out)
        self.assertEqual(len([line for line in lines if line.startswith("unmeasured: ") and locked in line]), 1, out)

    def test_cli_with_no_store_is_a_usage_error(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            result = subprocess.run([sys.executable, "-I", SCRIPT, "check"], cwd=elsewhere, capture_output=True)
        self.assertEqual(result.returncode, 2)

    # the hooks: attribution in a shared store (#326)

    def call(self, command, act=None, session="s1", tool="Bash", cwd=None, **fields):
        """One tool call as a client reports it: PreToolUse, the act, PostToolUse."""
        self.n = getattr(self, "n", 0) + 1
        payload = {"session_id": session, "cwd": cwd or self.root, "tool_name": tool, "tool_use_id": "t%d" % self.n,
                   "tool_input": dict({"command": command}, **fields)}
        self.assertIsNone(store_check.decide(dict(payload, hook_event_name="PreToolUse")))
        if act:
            act()
        self.assertIsNone(store_check.decide(dict(payload, hook_event_name="PostToolUse")))

    def path(self, *parts):
        return os.path.join(self.store, *parts)

    def mkdir(self, *parts):
        return lambda: os.makedirs(self.path(*parts), exist_ok=True)

    def blocked(self, session="s1"):
        return (self.hook("Stop", session) or {}).get("reason", "")

    def birth(self, start):
        """Whatever the platform records, every file's birth time reads as `start`."""
        original = os.lstat

        def lstat(path, *args, **kwargs):
            info = original(path, *args, **kwargs)
            return mock.Mock(wraps=info, st_mode=info.st_mode, st_uid=info.st_uid, st_mtime=info.st_mtime, st_birthtime=start)
        return mock.patch.object(store_check.os, "lstat", side_effect=lstat)

    def test_each_kind_this_sessions_call_made_sends_it_back_once(self):
        self.hook("SessionStart")
        acts = {(".turbo",): self.mkdir("evidence", "run", ".turbo"),
                ("clone", ".git"): self.mkdir("evidence", "run", "clone", ".git"),
                ("node_modules",): self.mkdir("evidence", "run", "node_modules"),
                ("a.db",): lambda: self.sized("evidence", "run", "a.db", size=11 * 2**20),
                ("c.json",): lambda: self.sized("evidence", "run", "c.json", size=51 * 2**20)}
        for parts, act in acts.items():
            self.call("make _agent/evidence/run/" + "/".join(parts), act)
        reply = self.hook("Stop")
        self.assertEqual(reply["decision"], "block")
        self.assertNotIn("systemMessage", reply)
        for parts in acts:
            self.assertIn(self.path("evidence", "run", *parts), reply["reason"])
        for text in ("--under", "cite the commit or PR", "client scratch directory", "agent-workspace-layout.md"):
            self.assertIn(text, reply["reason"])
        self.assertIsNone(self.hook("Stop"), "told once")

    def test_a_finding_no_call_of_this_session_names_is_inventory_and_blocks_nothing(self):
        self.hook("SessionStart")
        self.mkdir("evidence", "theirs", ".next")()
        self.call("ls _agent/evidence/mine", self.mkdir("evidence", "theirs", "dist"))
        reply = self.hook("Stop")
        self.assertEqual(list(reply), ["systemMessage"])
        self.assertIn(self.path("evidence", "theirs", ".next"), reply["systemMessage"])
        self.assertIn("nothing shows this session made it", reply["systemMessage"])
        self.assertIsNone(self.hook("Stop"))

    def test_looking_at_another_sessions_tree_does_not_make_it_mine(self):
        self.hook("SessionStart")
        self.mkdir("evidence", "theirs", ".next")()
        with self.birth(1000.0):  # born long before the call that names it
            self.call("ls _agent/evidence/theirs/.next; chmod -R u+w _agent/evidence/theirs/.next")
            self.assertEqual(self.blocked(), "")

    def test_a_build_run_in_a_named_folder_is_mine_by_its_birth_time(self):
        self.mkdir("evidence", "run")()
        self.hook("SessionStart")
        self.call("npm run build", self.mkdir("evidence", "run", "dist"), cwd=self.path("evidence", "run"))
        with self.birth(store_check.time.time()):
            self.assertIn(self.path("evidence", "run", "dist"), self.blocked())

    def test_naming_a_folder_near_the_root_is_no_evidence(self):
        self.mkdir("evidence")()
        self.hook("SessionStart")
        for folder in ("_agent", "_agent/evidence", "_agent/initiatives/fleet-a/analysis"):
            self.call("du -sh " + folder, self.mkdir("evidence", "theirs", ".next"))
        with self.birth(store_check.time.time()):
            self.assertEqual(self.blocked(), "")

    def test_a_moved_tree_is_mine_though_its_birth_time_is_old(self):
        self.hook("SessionStart")
        with self.birth(1000.0):
            self.call("mv /x/nm _agent/evidence/run/node_modules", self.mkdir("evidence", "run", "node_modules"))
            self.assertIn(self.path("evidence", "run", "node_modules"), self.blocked())

    def test_a_folder_i_made_vouches_for_what_came_with_it_and_for_no_later_writer(self):
        for born, mine in ((1000.0, True), (store_check.time.time() + 3600, False)):
            with self.subTest(born):
                run = "run-%d" % mine
                self.hook("SessionStart")
                self.call("mv /x/run _agent/evidence/" + run, self.mkdir("evidence", run, "dist"))
                with self.birth(born):
                    self.assertEqual(self.path("evidence", run, "dist") in self.blocked(), mine)

    def test_a_file_written_into_a_new_tree_makes_the_tree_mine_and_into_an_old_one_does_not(self):
        for born, mine in ((None, True), (1000.0, False)):
            with self.subTest(born):
                run = "w%d" % mine
                page = self.path("evidence", run, ".next", "page.js")
                self.hook("SessionStart", run)
                start = store_check.time.time()
                self.call("", lambda: self.make("evidence", run, ".next", "page.js"), session=run, tool="Write", file_path=page)
                with self.birth(born or start):
                    self.assertEqual(self.path("evidence", run, ".next") in self.blocked(run), mine)

    def test_another_session_naming_the_same_place_leaves_it_unattributed(self):
        for command in ("npm i --prefix _agent/evidence/run", "touch _agent/evidence/two/.next/x"):
            with self.subTest(command):
                session = "a" + str(len(command))
                self.hook("SessionStart", session)
                self.call(command, session="other" + session)
                tree = ".next" if ".next" in command else "dist"
                run = "two" if tree == ".next" else "run"
                self.call("mkdir _agent/evidence/{}/{}".format(run, tree), self.mkdir("evidence", run, tree), session=session)
                self.assertEqual(self.blocked(session), "")

    def test_a_call_still_open_in_another_session_over_the_whole_store_leaves_it_unattributed(self):
        self.hook("SessionStart")
        store_check.decide({"session_id": "o", "cwd": self.root, "tool_name": "Bash", "tool_use_id": "z", "hook_event_name": "PreToolUse",
                            "tool_input": {"command": "./sync _agent"}})
        self.call("mkdir _agent/evidence/run/dist", self.mkdir("evidence", "run", "dist"))
        self.assertEqual(self.blocked(), "")

    def test_two_sessions_in_different_folders_are_each_told_their_own(self):
        for session in ("s1", "s2"):
            self.hook("SessionStart", session)
        for session in ("s1", "s2"):
            self.call("mkdir _agent/evidence/{}/dist".format(session), self.mkdir("evidence", session, "dist"), session=session)
        for session, other in (("s1", "s2"), ("s2", "s1")):
            reply = self.hook("Stop", session)
            self.assertIn(self.path("evidence", session, "dist"), reply["reason"])
            self.assertNotIn(self.path("evidence", other, "dist"), reply["reason"])
            self.assertIn(self.path("evidence", other, "dist"), reply["systemMessage"])

    def test_a_later_call_of_another_session_does_not_excuse_mine(self):
        self.hook("SessionStart")
        self.call("mkdir _agent/evidence/run/dist", self.mkdir("evidence", "run", "dist"))
        self.call("ls _agent/evidence/run", session="reviewer")
        self.assertIn(self.path("evidence", "run", "dist"), self.blocked())

    def test_an_open_call_is_not_evidence(self):
        self.hook("SessionStart")
        store_check.decide({"session_id": "s1", "cwd": self.root, "tool_name": "Bash", "tool_use_id": "z", "hook_event_name": "PreToolUse",
                            "tool_input": {"command": "mkdir _agent/evidence/run/dist"}})
        self.mkdir("evidence", "run", "dist")()
        self.assertEqual(self.blocked(), "")

    def test_a_shell_variable_is_not_guessed_at(self):
        self.hook("SessionStart")
        self.call("mkdir $STORE/run/dist", self.mkdir("evidence", "run", "dist"))
        self.assertEqual(self.blocked(), "")

    def test_a_reading_tool_records_nothing(self):
        self.call("", tool="Read", file_path=self.path("evidence", "x"))
        self.assertFalse(os.path.exists(os.path.join(store_check.STATE_DIR, "s1.calls")))

    def test_the_record_keeps_paths_and_no_command_text(self):
        self.call("TOKEN=hunter2 curl -H 'x: secret-word' -o _agent/evidence/run/a.zip")
        with open(os.path.join(store_check.STATE_DIR, "s1.calls"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("hunter2", text)
        self.assertNotIn("secret-word", text)
        self.assertEqual(os.stat(os.path.join(store_check.STATE_DIR, "s1.calls")).st_mode & 0o777, 0o600)

    def test_findings_there_at_the_start_never_block_even_when_a_call_names_them(self):
        self.mkdir("evidence", "old", ".next")()
        self.sized("evidence", "old", "seed.tar.gz", size=11 * 2**20)
        self.hook("SessionStart")
        self.call("touch _agent/evidence/old/.next/x _agent/evidence/old/seed.tar.gz")
        self.assertIsNone(self.hook("Stop"))

    def test_both_stores_are_checked_wherever_the_session_stands(self):
        second = os.path.join(self.root, "workspace", "_agent")
        os.makedirs(os.path.join(second, "evidence"))
        self.hook("SessionStart")
        self.call("mkdir _agent/evidence/run/dist", self.mkdir("evidence", "run", "dist"))
        self.call("mkdir {}/evidence/run/.next".format(second), lambda: os.makedirs(second + "/evidence/run/.next"))
        with tempfile.TemporaryDirectory() as scratch:
            reply = store_check.decide({"hook_event_name": "Stop", "session_id": "s1", "cwd": scratch})
        self.assertIn(self.path("evidence", "run", "dist"), reply["reason"])
        self.assertIn(second + "/evidence/run/.next", reply["reason"])
        self.assertIn("no record", reply["systemMessage"], "the second store had no baseline, and the stop says so")

    def test_a_cd_and_an_apply_patch_are_read(self):
        self.hook("SessionStart")
        self.call("cd _agent/evidence/run && mkdir dist", self.mkdir("evidence", "run", "dist"))
        self.call("*** Begin Patch\n*** Add File: _agent/evidence/p/.git\n+x\n", lambda: self.make("evidence", "p", ".git"), tool="apply_patch")
        reason = self.blocked()
        self.assertIn(self.path("evidence", "run", "dist"), reason)
        self.assertIn(self.path("evidence", "p", ".git"), reason)
        for command, parts in (("cd _agent/evidence/run && mkdir dist", ("run", "dist")),
                               ("*** Add File: _agent/evidence/a b/x.db", ("a b", "x.db"))):
            payload = {"cwd": self.root, "tool_input": {"command": command}}
            self.assertIn(self.path("evidence", *parts), store_check.named_paths(payload))
            payload = {"cwd": "/", "tool_input": {"command": command, "workdir": self.root}}
            self.assertIn(self.path("evidence", *parts), store_check.named_paths(payload))

    def test_a_path_a_call_made_is_mine_where_the_platform_records_no_birth_time(self):
        self.hook("SessionStart")
        with self.birth(None):
            self.call("mkdir _agent/evidence/run/dist", self.mkdir("evidence", "run", "dist"))
            self.assertIn(self.path("evidence", "run", "dist"), self.blocked())

    def test_a_session_silent_for_longer_than_its_record_lasts_excuses_nothing(self):
        self.call("npm i --prefix _agent/evidence/run", session="old")
        old = store_check.time.time() - (store_check.CALL_DAYS + 1) * 86400
        os.utime(os.path.join(store_check.STATE_DIR, "old.calls"), (old, old))
        self.hook("SessionStart")
        self.call("mkdir _agent/evidence/run/dist", self.mkdir("evidence", "run", "dist"))
        self.assertIn(self.path("evidence", "run", "dist"), self.blocked())

    def test_a_client_may_shorten_the_walk_and_never_lengthen_it(self):
        for given, limit in ((11, 11), (999, store_check.HOOK_WALK), ("x", store_check.HOOK_WALK)):
            with mock.patch.object(store_check, "check_session_store", return_value=([], [])) as walk, \
                    mock.patch.object(store_check.time, "monotonic", return_value=0.0):
                store_check.decide({"hook_event_name": "Stop", "session_id": "w", "cwd": self.cwd, "walk_seconds": given})
            self.assertEqual(walk.call_args[0][4], limit)

    def test_findings_past_the_tenth_are_named_at_the_next_stop(self):
        self.hook("SessionStart")
        for n in range(11):
            self.call("mkdir _agent/evidence/r{:02d}/dist".format(n), self.mkdir("evidence", "r{:02d}".format(n), "dist"))
        first, second = self.blocked(), self.blocked()
        self.assertIn("and 1 more", first)
        self.assertNotIn("r10", first)
        self.assertIn("r10", second)
        self.assertIsNone(self.hook("Stop"))

    def test_the_ten_named_are_counted_across_both_stores(self):
        second = os.path.join(self.root, "workspace", "_agent")
        os.makedirs(second)
        self.hook("SessionStart")
        for n in range(6):
            self.call("mkdir _agent/evidence/a{}/dist".format(n), self.mkdir("evidence", "a%d" % n, "dist"))
            path = "{}/evidence/b{}/dist".format(second, n)
            self.call("mkdir " + path, lambda: os.makedirs(path))
        text = self.blocked() + self.blocked()
        for n in range(6):
            self.assertEqual(text.count("/a{}/dist".format(n)), 1)
            self.assertEqual(text.count("/b{}/dist".format(n)), 1)

    def test_a_resume_keeps_the_first_baseline(self):
        self.hook("SessionStart")
        self.call("mkdir _agent/evidence/run/dist", self.mkdir("evidence", "run", "dist"))
        self.hook("SessionStart")
        self.assertIn("dist", self.blocked())

    def test_no_baseline_says_so_once_blames_nobody_and_still_names_what_a_call_made(self):
        self.mkdir("evidence", "old", "dist")()
        reply = self.hook("Stop")
        self.assertEqual(list(reply), ["systemMessage"])
        self.assertIn("no record", reply["systemMessage"])
        self.assertIsNone(self.hook("Stop"))
        self.call("mkdir _agent/evidence/run/dist", self.mkdir("evidence", "run", "dist"))
        self.assertIn(self.path("evidence", "run", "dist"), self.blocked())

    def test_a_record_from_before_the_new_kinds_blames_nobody(self):
        self.sized("evidence", "seed.tar.gz", size=11 * 2**20)
        self.call("true")
        store_check.state_dir()
        store_check.save_state(os.path.join(store_check.STATE_DIR, "s1.json"), {self.store: {"seen": [], "reported": []}})
        self.hook("SessionStart")
        reply = self.hook("Stop")
        self.assertEqual(list(reply), ["systemMessage"])
        self.assertIn("no record", reply["systemMessage"])

    def test_a_walk_that_fails_blocks_nothing_and_says_so_once(self):
        for failure in (mock.patch.object(store_check, "HOOK_WALK", -1),
                        mock.patch.object(store_check, "scan", side_effect=PermissionError(13, "denied", self.store))):
            session = "w{}".format(id(failure))
            self.hook("SessionStart", session)
            self.call("mkdir _agent/evidence/{}/dist".format(session), self.mkdir("evidence", session, "dist"), session=session)
            with failure:
                self.assertIn("checked nothing", self.hook("Stop", session)["systemMessage"])
                self.assertIsNone(self.hook("Stop", session))
            self.assertIn(session, self.blocked(session), "a later walk still names it")

    def test_a_state_folder_others_can_write_is_refused_out_loud(self):
        os.makedirs(store_check.STATE_DIR)
        os.chmod(store_check.STATE_DIR, 0o777)
        for event, spoken in (("PreToolUse", False), ("Stop", True)):
            payload = {"hook_event_name": event, "session_id": "s", "cwd": self.root, "tool_name": "Bash", "tool_use_id": "t",
                       "tool_input": {"command": "ls _agent/evidence/run"}}
            out = io.StringIO()
            with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(store_check.main([]), 0)
            self.assertEqual("not checked" in out.getvalue(), spoken)

    def test_no_hook_input_denies_a_command_or_fails(self):
        for text in ("not json", "[]", "{}", '{"hook_event_name":"PreToolUse","tool_input":{"command":"x \'"},"cwd":"/"}',
                     '{"hook_event_name":"PreToolUse","tool_input":7,"cwd":3}', '{"hook_event_name":"PreToolUse","tool_input":{"command":"\\u0000"}}'):
            out = io.StringIO()
            with mock.patch("sys.stdin", io.StringIO(text)), mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(store_check.main([]), 0, text)
            self.assertNotIn("block", out.getvalue())
            self.assertNotIn("deny", out.getvalue())

    # closeout and scratch (#326)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True)

    def test_closeout_reports_only_what_lies_under_the_folder(self):
        self.mkdir("evidence", "theirs", "dist")()
        self.make("evidence", "mine", "report.md")
        self.assertEqual(self.run_cli("check", "--under", self.path("evidence", "mine")).returncode, 0)
        self.make("evidence", "mine", ".next", "deep", "x")
        for folder in (("evidence", "mine"), ("evidence", "mine", ".next"), ("evidence", "mine", ".next", "deep")):
            result = self.run_cli("check", "--under", self.path(*folder))
            self.assertEqual((result.returncode, result.stdout), (1, ".next: {}\n".format(self.path("evidence", "mine", ".next"))))

    def test_closeout_of_no_store_folder_is_a_usage_error(self):
        for path in (self.cwd, self.path("evidence", "absent"), ""):
            self.assertEqual(self.run_cli("check", "--under", path).returncode, 2, path)

    def test_scratch_inside_a_store_is_refused_however_it_is_spelled(self):
        os.symlink(self.path("evidence"), os.path.join(self.root, "link"))
        for path in (self.store, self.path("evidence", "new", "x"), os.path.join(self.root, "link", "x"),
                     os.path.join(self.cwd, "..", "..", "_agent", "x")):
            self.assertEqual(self.run_cli("scratch", path).returncode, 3, path)
        for path in (self.cwd, self.root, os.path.join(self.root, "_agent-notes")):
            self.assertEqual(self.run_cli("scratch", path).returncode, 0, path)


if __name__ == "__main__":
    unittest.main()
