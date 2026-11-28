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

    def test_an_unreadable_hook_walk_leaves_the_snapshot_unchanged(self):
        self.hook("SessionStart")
        self.make("evidence", "node_modules", "a.js")
        with mock.patch.object(store_check, "scan", side_effect=PermissionError(13, "Permission denied", self.store)):
            self.assertIsNone(self.hook("Stop"))
        self.assertEqual(self.hook("Stop")["decision"], "block")

    def test_cli_with_no_store_is_a_usage_error(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            result = subprocess.run([sys.executable, "-I", SCRIPT, "check"], cwd=elsewhere, capture_output=True)
        self.assertEqual(result.returncode, 2)

    # the hook pair

    def test_a_tree_made_this_session_blocks_once_with_the_fix(self):
        self.assertIsNone(self.hook("SessionStart"))
        self.make("initiatives", "fleet-a", "analysis", "repin", "node_modules", "a.js")
        reply = self.hook("Stop")
        self.assertEqual(reply["decision"], "block")
        self.assertIn(os.path.join("repin", "node_modules"), reply["reason"])
        self.assertIn("client scratch directory", reply["reason"])
        self.assertIn("receipts, logs and hashes", reply["reason"])
        self.assertIn("agent-workspace-layout.md", reply["reason"])
        self.assertIsNone(self.hook("Stop"), "reported once")

    def test_roots_past_the_tenth_are_named_at_the_next_stop(self):
        self.hook("SessionStart")
        roots = [os.path.dirname(self.make("evidence", "run-{:02d}".format(n), "node_modules", "a.js")) for n in range(11)]
        first = self.hook("Stop")
        self.assertEqual(first["decision"], "block")
        for root in roots[:10]:
            self.assertIn("- node_modules: {}\n".format(root), first["reason"])
        self.assertNotIn(roots[10], first["reason"])
        self.assertIn("and 1 more", first["reason"])
        second = self.hook("Stop")
        self.assertEqual(second["decision"], "block")
        self.assertIn("- node_modules: {}\n".format(roots[10]), second["reason"])
        self.assertNotIn(roots[0], second["reason"])
        self.assertIsNone(self.hook("Stop"))

    def test_trees_already_there_at_session_start_never_block(self):
        self.make("initiatives", "fleet-a", "analysis", "old", "node_modules", "a.js")
        self.hook("SessionStart")
        self.assertIsNone(self.hook("Stop"))

    def test_a_resume_or_compaction_keeps_the_first_snapshot(self):
        self.hook("SessionStart")
        self.make("initiatives", "fleet-a", "analysis", "new", "node_modules", "a.js")
        self.hook("SessionStart")  # compaction re-fires SessionStart
        self.assertEqual(self.hook("Stop")["decision"], "block")

    def test_stop_checks_the_recorded_store_after_moving_to_scratch(self):
        self.hook("SessionStart")
        self.make("evidence", "node_modules", "a.js")
        with tempfile.TemporaryDirectory() as scratch:
            payload = {"hook_event_name": "Stop", "session_id": "s1", "cwd": scratch}
            reply = store_check.decide(payload)
            self.assertEqual(reply["decision"], "block")
            self.assertIn(self.store, reply["reason"])
            self.assertIsNone(store_check.decide(payload))

    def test_stop_keeps_both_stores_when_the_session_changes_fleets(self):
        self.hook("SessionStart")
        with tempfile.TemporaryDirectory() as other:
            second = os.path.join(other, "_agent")
            os.makedirs(second)
            payload = {"hook_event_name": "SessionStart", "session_id": "s1", "cwd": other}
            self.assertIsNone(store_check.decide(payload))
            self.make("evidence", "node_modules", "a.js")
            os.makedirs(os.path.join(second, "node_modules"))
            payload.update(hook_event_name="Stop", cwd="/")
            replies = [store_check.decide(payload), store_check.decide(payload)]
            self.assertTrue(all(reply and reply["decision"] == "block" for reply in replies))
            reasons = "\n".join(reply["reason"] for reply in replies)
            self.assertIn(self.store, reasons)
            self.assertIn(os.path.realpath(second), reasons)
            self.assertIsNone(store_check.decide(payload))

    def test_a_stop_with_no_record_from_the_start_says_it_has_no_baseline(self):
        # a hook installed mid-session, or a start that timed out under a version that recorded nothing
        old = os.path.dirname(self.make("initiatives", "fleet-a", "analysis", "old", "node_modules", "a.js"))
        reply = self.hook("Stop")
        self.assertEqual(reply["decision"], "block")
        self.assertIn("no baseline", reply["reason"])
        self.assertIn("- node_modules: {}\n".format(old), reply["reason"])
        self.assertIsNone(self.hook("Stop"))
        self.make("initiatives", "fleet-a", "analysis", "new", "node_modules", "a.js")
        reply = self.hook("Stop")
        self.assertEqual(reply["decision"], "block")
        self.assertNotIn("no baseline", reply["reason"])

    def test_a_stop_with_no_record_and_a_walk_that_fails_says_so_once(self):
        self.make("evidence", "node_modules", "a.js")
        with mock.patch.object(store_check, "HOOK_WALK", -1):
            reply = self.hook("Stop")
            self.assertIn("no baseline", reply["reason"])
            self.assertIn("store_check.py check", reply["reason"])
            self.assertIsNone(self.hook("Stop"))

    def test_a_stop_with_no_record_and_no_installs_still_says_it_has_no_baseline(self):
        reply = self.hook("Stop")
        self.assertIn("no baseline", reply["reason"])
        self.assertIn("nothing to move", reply["reason"])
        self.make("evidence", "node_modules", "a.js")
        self.assertNotIn("no baseline", self.hook("Stop")["reason"])

    def test_a_walk_past_its_budget_never_blocks(self):
        self.hook("SessionStart")
        self.make("initiatives", "fleet-a", "node_modules", "a.js")
        with mock.patch.object(store_check, "HOOK_WALK", -1):
            self.assertIsNone(self.hook("Stop"))
        self.assertEqual(self.hook("Stop")["decision"], "block", "the snapshot still holds")

    def test_a_start_walk_that_fails_leaves_no_baseline_and_the_stop_says_so(self):
        failures = {"out of time": mock.patch.object(store_check, "HOOK_WALK", -1),
                    "unreadable": mock.patch.object(store_check, "scan", side_effect=PermissionError(13, "Permission denied", self.store))}
        old = os.path.dirname(self.make("initiatives", "fleet-a", "analysis", "old", "node_modules", "a.js"))
        for session, failure in failures.items():
            with self.subTest(session):
                with failure:
                    self.assertIsNone(self.hook("SessionStart", session))
                    self.assertIsNone(self.hook("SessionStart", session), "a resume keeps the no-baseline record")
                reply = self.hook("Stop", session)
                self.assertEqual(reply["decision"], "block")
                self.assertIn("no baseline", reply["reason"])
                self.assertIn("- node_modules: {}\n".format(old), reply["reason"])
                self.assertIsNone(self.hook("Stop", session), "what it listed is the baseline from here on")
                new = os.path.dirname(self.make("evidence", session.replace(" ", "-"), "node_modules", "a.js"))
                reply = self.hook("Stop", session)
                self.assertIn("- node_modules: {}\n".format(new), reply["reason"])
                self.assertNotIn("no baseline", reply["reason"])

    def test_no_baseline_lists_ten_roots_and_points_at_the_cli_for_the_rest(self):
        for n in range(12):
            self.make("evidence", "run-{:02d}".format(n), "node_modules", "a.js")
        with mock.patch.object(store_check, "HOOK_WALK", -1):
            self.hook("SessionStart")
        reply = self.hook("Stop")
        self.assertEqual(reply["reason"].count("node_modules\n"), 10)
        self.assertIn("and 2 more", reply["reason"])
        self.assertIn("store_check.py check", reply["reason"])
        self.assertIsNone(self.hook("Stop"), "roots that may predate the session do not hold every stop")

    def test_no_baseline_and_a_stop_walk_that_fails_too_is_said_once(self):
        self.make("evidence", "node_modules", "a.js")
        with mock.patch.object(store_check, "HOOK_WALK", -1):
            self.hook("SessionStart")
            reply = self.hook("Stop")
            self.assertEqual(reply["decision"], "block")
            self.assertIn("no baseline", reply["reason"])
            self.assertIn("store_check.py check", reply["reason"])
            self.assertIsNone(self.hook("Stop"))
        self.assertIn(os.path.join("evidence", "node_modules"), self.hook("Stop")["reason"], "a later walk still lists what it sees")

    def test_no_baseline_and_a_store_with_no_installs_is_said_once(self):
        with mock.patch.object(store_check, "HOOK_WALK", -1):
            self.hook("SessionStart")
        reply = self.hook("Stop")
        self.assertEqual(reply["decision"], "block")
        self.assertIn("no baseline", reply["reason"])
        self.assertIn("nothing to move", reply["reason"])
        self.assertIsNone(self.hook("Stop"))

    def test_findings_of_the_new_kinds_already_there_never_block(self):
        self.make("evidence", "old", ".next", "x")
        self.make("evidence", "old", "clone", ".git", "HEAD")
        self.sized("evidence", "old", "seed.tar.gz", size=11 * 2**20)
        self.sized("evidence", "old", "capture.json", size=51 * 2**20)
        self.hook("SessionStart")
        self.assertIsNone(self.hook("Stop"))

    def test_findings_of_the_new_kinds_made_this_session_are_named(self):
        self.make("evidence", "old", "dist", "x")
        self.hook("SessionStart")
        made = [os.path.dirname(self.make("evidence", "new", ".turbo", "x")),
                os.path.dirname(self.make("evidence", "new", "clone", ".git", "HEAD")),
                self.sized("evidence", "new", "app.db", size=11 * 2**20),
                self.sized("evidence", "new", "capture.json", size=51 * 2**20)]
        reply = self.hook("Stop")
        self.assertEqual(reply["decision"], "block")
        for path in made:
            self.assertIn(path, reply["reason"])
        self.assertNotIn(os.path.join("old", "dist"), reply["reason"])
        self.assertIn("- archive: {} (11.0 MiB > 10 MiB)\n".format(made[2]), reply["reason"])
        self.assertIsNone(self.hook("Stop"), "reported once")

    def test_a_file_that_grows_past_its_threshold_this_session_is_named(self):
        path = self.sized("evidence", "grow.zip", size=2**20)
        self.hook("SessionStart")
        self.assertIsNone(self.hook("Stop"))
        os.truncate(path, 11 * 2**20)
        self.assertIn(path, self.hook("Stop")["reason"])

    def test_a_record_from_before_the_new_kinds_is_no_baseline(self):
        old = self.sized("evidence", "seed.tar.gz", size=11 * 2**20)
        store_check.save_state(os.path.join(store_check.STATE_DIR, "s1.json"),
                               {self.store: {"seen": [], "reported": []}})  # the shape before #326
        self.assertIsNone(self.hook("SessionStart"), "the first record holds")
        reply = self.hook("Stop")
        self.assertIn("no baseline", reply["reason"])
        self.assertIn("cannot tell", reply["reason"])
        self.assertIn(old, reply["reason"])
        self.assertIsNone(self.hook("Stop"))

    def test_a_broken_payload_never_traps_the_agent(self):
        with mock.patch("sys.stdin", io.StringIO("not json")), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(store_check.main([]), 1)

    def test_the_hook_prints_its_reply_as_json(self):
        self.hook("SessionStart")
        self.make("initiatives", "fleet-a", "node_modules", "a.js")
        payload = json.dumps({"hook_event_name": "Stop", "session_id": "s1", "cwd": self.cwd})
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(payload)), mock.patch("sys.stdout", out):
            self.assertEqual(store_check.main([]), 0)
        self.assertEqual(json.loads(out.getvalue())["decision"], "block")


if __name__ == "__main__":
    unittest.main()
