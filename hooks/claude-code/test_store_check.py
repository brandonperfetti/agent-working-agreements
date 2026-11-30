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
        names = {name: name for name in (".next", "dist", "build", ".turbo", ".expo", ".pnpm-store", ".git")}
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

    def test_literal_archive_suffix_takes_precedence_over_backup_name_normalization(self):
        path = self.sized("evidence", "dataset.bak-2024.ZIP", size=11 * 2**20)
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
        for name in ("state.sqlite.bak-pre-doctor-fix-20261027T181103", "app.db.bak.1", "a.tar.gz.bak-2", "dataset.bak-2024.zip.bak-2025"):
            with self.subTest(name):
                path = self.sized("evidence", name, size=10 * 2**20 + 1)
                self.assertIn(("archive", path, 10 * 2**20 + 1), store_check.scan(self.store))
        self.sized("evidence", "notes.bakery", size=11 * 2**20)
        self.sized("evidence", "a.zip.bakery", size=11 * 2**20)
        self.assertEqual(len(self.paths()), 4)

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

    def test_symlinked_resources_does_not_make_an_app(self):
        tree = os.path.dirname(self.make("evidence", "x", "dist", "y"))
        resources = os.path.join(self.root, "resources")
        os.mkdir(resources)
        with open(os.path.join(resources, "app.asar"), "w"):
            pass
        os.symlink(resources, os.path.join(self.store, "evidence", "x", "Resources"))

        self.assertEqual(store_check.scan(self.store), [("dist", tree, None)])
        result = self.run_cli("check", "--under", tree)
        self.assertEqual((result.returncode, result.stdout.strip()), (1, "dist: " + tree))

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

    # the hooks: reporting inventory in a shared store (#326)

    def path(self, *parts):
        return os.path.join(self.store, *parts)

    def mkdir(self, *parts):
        return lambda: os.makedirs(self.path(*parts), exist_ok=True)

    def test_stop_lists_shared_inventory_without_sending_back_or_recording_tool_data(self):
        self.hook("SessionStart")
        credential = "synthetic-credential"
        path = self.path("evidence", "run", "dist")
        os.makedirs(path)
        for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
            for tool in ("Bash", "Write", "apply_patch"):
                reply = store_check.decide({
                    "hook_event_name": event, "session_id": "s1", "cwd": os.path.dirname(path),
                    "tool_name": tool, "tool_input": {"command": credential}, "tool_response": credential,
                })
                self.assertIsNone(reply)
        self.assertEqual(os.listdir(store_check.STATE_DIR), ["s1.json"])
        reply = self.hook("Stop")
        self.assertEqual(list(reply), ["systemMessage"])
        self.assertIn(path, reply["systemMessage"])
        self.assertIn("new shared inventory", reply["systemMessage"])
        self.assertIn("check --under <your folder>", reply["systemMessage"])
        with open(os.path.join(store_check.STATE_DIR, "s1.json"), encoding="utf-8") as handle:
            self.assertNotIn(credential, handle.read())
        self.assertIsNone(self.hook("Stop"))

    def test_replacements_before_stop_are_never_attributed(self):
        self.hook("SessionStart")
        path = self.make("evidence", "x.zip", size=4)
        replacement = self.sized("evidence", "replacement", size=11 * 2**20)
        os.replace(replacement, path)
        reply = self.hook("Stop")
        self.assertEqual(list(reply), ["systemMessage"])
        self.assertIn(path, reply["systemMessage"])

    def test_findings_present_at_session_start_are_not_reported(self):
        self.make("evidence", "old", "dist", "x")
        self.hook("SessionStart")
        self.assertIsNone(self.hook("Stop"))

    def test_a_client_may_shorten_the_walk_and_never_lengthen_it(self):
        for given, limit in ((11, 11), (999, store_check.HOOK_WALK), ("x", store_check.HOOK_WALK)):
            with mock.patch.object(store_check, "check_session_store", return_value=[]) as walk, \
                    mock.patch.object(store_check.time, "monotonic", return_value=0.0):
                store_check.decide({"hook_event_name": "Stop", "session_id": "w", "cwd": self.cwd, "walk_seconds": given})
            self.assertEqual(walk.call_args[0][2], limit)

    def test_inventory_lists_ten_and_points_to_a_complete_walk(self):
        self.hook("SessionStart")
        for n in range(11):
            self.make("evidence", "r{:02d}".format(n), "dist", "x")
        message = self.hook("Stop")["systemMessage"]
        self.assertIn("and 1 more (run the whole-store check to list all)", message)
        self.assertNotIn("r10", message)
        self.assertIsNone(self.hook("Stop"))

    def test_stop_can_check_both_stores_if_each_has_a_baseline(self):
        second = os.path.join(self.root, "workspace", "_agent")
        os.makedirs(second)
        self.hook("SessionStart")
        store_check.decide({"hook_event_name": "SessionStart", "session_id": "s1", "cwd": os.path.dirname(second)})
        self.make("evidence", "a", "dist", "x")
        os.makedirs(os.path.join(second, "evidence", "b", "dist"))
        message = self.hook("Stop")["systemMessage"]
        self.assertIn("/a/dist", message)
        self.assertIn("/b/dist", message)

    def test_a_resume_keeps_the_first_baseline(self):
        self.hook("SessionStart")
        self.make("evidence", "run", "dist", "x")
        self.hook("SessionStart")
        self.assertIn("dist", self.hook("Stop")["systemMessage"])

    def test_no_baseline_says_so_once_and_reports_later_inventory(self):
        self.make("evidence", "old", "dist", "x")
        reply = self.hook("Stop")
        self.assertEqual(list(reply), ["systemMessage"])
        self.assertIn("no record", reply["systemMessage"])
        self.assertIsNone(self.hook("Stop"))
        path = os.path.dirname(self.make("evidence", "new", "dist", "x"))
        self.assertIn(path, self.hook("Stop")["systemMessage"])

    def test_a_record_from_before_the_new_kinds_gets_a_fresh_baseline(self):
        self.sized("evidence", "seed.tar.gz", size=11 * 2**20)
        store_check.state_dir()
        store_check.save_state(os.path.join(store_check.STATE_DIR, "s1.json"), {self.store: {"seen": [], "reported": []}})
        self.hook("SessionStart")
        reply = self.hook("Stop")
        self.assertEqual(list(reply), ["systemMessage"])
        self.assertIn("no record", reply["systemMessage"])

    def test_a_walk_that_fails_says_so_once_and_then_reports_when_it_recovers(self):
        for failure in (mock.patch.object(store_check, "HOOK_WALK", -1),
                        mock.patch.object(store_check, "scan", side_effect=PermissionError(13, "denied", self.store))):
            session = "w{}".format(id(failure))
            self.hook("SessionStart", session)
            self.make("evidence", session, "dist", "x")
            with failure:
                self.assertIn("checked nothing", self.hook("Stop", session)["systemMessage"])
                self.assertIsNone(self.hook("Stop", session))
            self.assertIn(session, self.hook("Stop", session)["systemMessage"])

    def test_a_state_folder_others_can_write_is_refused_out_loud(self):
        os.makedirs(store_check.STATE_DIR)
        os.chmod(store_check.STATE_DIR, 0o777)
        for event, spoken in (("PostToolUse", False), ("Stop", True)):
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

    def test_closeout_detects_enclosing_clone_and_worktree(self):
        self.make("evidence", "clone", ".git", "HEAD")
        self.make("evidence", "worktree", ".git")
        for folder in ("clone", "worktree"):
            with self.subTest(folder=folder):
                self.make("evidence", folder, "docs", "nested", "report.md")
                result = self.run_cli("check", "--under", self.path("evidence", folder, "docs", "nested"))
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout.strip(), ".git: " + self.path("evidence", folder, ".git"))

    def test_closeout_rejects_multiple_folders(self):
        dirty = os.path.dirname(self.make("evidence", "dirty", "dist", "x"))
        clean = os.path.dirname(self.make("evidence", "clean", "x"))
        result = self.run_cli("check", "--under", os.path.dirname(dirty), "--under", clean)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--under accepts exactly one folder", result.stderr)

    def test_closeout_detects_a_clone_marker_at_the_store_root(self):
        marker = self.make(".git")
        folder = os.path.dirname(self.make("evidence", "mine", "report.md"))
        result = self.run_cli("check", "--under", folder)
        self.assertEqual((result.returncode, result.stdout.strip()), (1, ".git: " + marker))

    def test_closeout_identifies_the_stored_spelling_of_a_tree(self):
        stored = os.path.dirname(self.make("evidence", "dist", "x"))
        alias = self.path("evidence", "DIST")
        if not os.path.isdir(alias):
            self.skipTest("filesystem does not resolve a case variant")
        result = self.run_cli("check", "--under", alias)
        self.assertEqual((result.returncode, result.stdout.strip()), (1, "dist: " + stored))

    def test_closeout_rejects_whole_store_options(self):
        folder = os.path.dirname(self.make("evidence", "mine", "report.md"))
        for option, value in (("--store", self.store), ("--cap-gb", "0.000001"), ("--budget", "0")):
            with self.subTest(option=option):
                result = self.run_cli("check", "--under", folder, option, value)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--under cannot be used", result.stderr)
        self.assertIn("per-tree size cap not checked", self.run_cli("check", "--under", folder).stdout)

    def test_closeout_of_no_store_folder_is_a_usage_error(self):
        for path in (self.cwd, self.path("evidence", "absent"), ""):
            self.assertEqual(self.run_cli("check", "--under", path).returncode, 2, path)

    def test_case_alias_resolves_to_the_outer_store_for_scratch_and_closeout(self):
        alias = os.path.join(self.root, "_AGENT")
        if not os.path.isdir(alias):
            self.skipTest("filesystem does not resolve a case variant")
        clone = ("evidence", "clone")
        marker = self.make(*clone, ".git")
        self.make(*clone, "_agent", "evidence", "mine", "report.md")
        inner = os.path.join(alias, *clone, "_agent", "evidence", "mine")
        result = self.run_cli("check", "--under", inner)
        self.assertEqual((result.returncode, result.stdout.strip()), (1, ".git: " + marker))
        result = self.run_cli("scratch", os.path.join(alias, "missing", "scratch"))
        self.assertEqual(result.returncode, 3)
        self.assertIn(self.store, result.stderr)
        with mock.patch.object(store_check.tempfile, "gettempdir", return_value=inner):
            with self.assertRaisesRegex(SystemExit, "temporary files would go in the store " + self.store):
                store_check.refuse_store_scratch()

    def test_unverified_store_boundary_fails_without_reporting_clean(self):
        folder = os.path.dirname(self.make("evidence", "mine", "report.md"))
        err = PermissionError(13, "denied", self.root)
        for argv in (["check", "--under", folder], ["scratch", self.path("new", "scratch")]):
            out, errors = io.StringIO(), io.StringIO()
            with mock.patch.object(store_check.os, "scandir", side_effect=err), \
                    mock.patch("sys.stdout", out), mock.patch("sys.stderr", errors):
                self.assertEqual(store_check.cli(argv), 2)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("cannot verify", errors.getvalue())

    def test_scratch_uses_literal_tilde_like_a_shell_variable(self):
        os.makedirs(self.path("~", "scratch"))
        result = subprocess.run([sys.executable, "-I", SCRIPT, "scratch", "~/scratch"], cwd=self.store,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 3)
        self.assertIn(self.store, result.stderr)

    def test_scratch_allows_ordinary_directory_with_an_agent_symlink_beside_it(self):
        parent = os.path.join(self.root, "outside")
        ordinary = os.path.join(parent, "docs")
        os.makedirs(ordinary)
        os.symlink("docs", os.path.join(parent, "_agent"))
        result = self.run_cli("scratch", os.path.join(ordinary, "new"))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_runbook_test_harness_refuses_a_failed_or_empty_mktemp_before_cleanup(self):
        harness = os.path.join(HERE, "..", "..", "scripts", "openclaw", "runbook.test.sh")
        stub_dir = os.path.join(self.root, "bin")
        os.mkdir(stub_dir)
        marker = os.path.join(self.cwd, "preserve")
        with open(marker, "w") as handle:
            handle.write("checkout sentinel")
        env = dict(os.environ, PATH=stub_dir + os.pathsep + os.environ["PATH"], TMPDIR=self.root)
        for name, shell in (("rm", "#!/bin/sh\necho cleanup-attempted >&2\nexit 99\n"),
                            ("mktemp", '#!/bin/sh\nexit "$MKTEMP_EXIT"\n')):
            path = os.path.join(stub_dir, name)
            with open(path, "w") as handle:
                handle.write(shell)
            os.chmod(path, 0o700)
        for status, diagnostic in (("1", "cannot create a scratch directory"),
                                   ("0", "mktemp returned an invalid fixture path")):
            with self.subTest(status=status):
                result = subprocess.run(["bash", harness], cwd=self.cwd, capture_output=True, text=True,
                                        env=dict(env, MKTEMP_EXIT=status), timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertIn(diagnostic, result.stderr)
                self.assertNotIn("cleanup-attempted", result.stderr)
                self.assertEqual(os.listdir(self.cwd), ["preserve"])

        newline_parent = self.store + "\n"
        os.mkdir(newline_parent)
        allocator = os.path.join(stub_dir, "mktemp")
        with open(allocator, "w") as handle:
            handle.write('#!/bin/sh\nprintf "%s\\n" "$2" >&2\nexit 1\n')
        result = subprocess.run(["bash", harness], cwd=self.cwd, capture_output=True, text=True,
                                env=dict(env, TMPDIR=newline_parent), timeout=10)
        expected = os.path.realpath(newline_parent) + "/openclaw-runbook-test.XXXXXX"
        self.assertEqual(result.returncode, 1)
        self.assertIn(expected + "\n", result.stderr)
        self.assertNotIn("cleanup-attempted", result.stderr)
        self.assertEqual(os.listdir(self.cwd), ["preserve"])

        startup = os.path.join(self.root, "bash-env")
        with open(startup, "w") as handle:
            handle.write("readonly PWD\n")
        result = subprocess.run(["bash", harness], cwd=self.store, capture_output=True, text=True,
                                env=dict(env, TMPDIR=newline_parent, BASH_ENV=startup, LC_ALL="C"), timeout=10)
        self.assertEqual(result.returncode, 1)
        if "openclaw-runbook-test." in result.stderr:
            self.assertIn(expected + "\n", result.stderr)
        else:
            # Bash 5 can refuse cd when it cannot update its read-only PWD.
            self.assertIn("PWD: readonly variable", result.stderr)
        self.assertNotIn("cleanup-attempted", result.stderr)

        for name in ("-h", "--help"):
            with self.subTest(name=name):
                os.mkdir(self.path(name))
                result = subprocess.run(["bash", harness], cwd=self.store, capture_output=True,
                                        text=True, env=dict(env, TMPDIR=name), timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertIn("inside the store", result.stderr)
                self.assertNotIn("openclaw-runbook-test.", result.stderr)
                self.assertNotIn("cleanup-attempted", result.stderr)
                cli = subprocess.run([sys.executable, "-I", SCRIPT, "scratch", "--", name],
                                     cwd=self.store, capture_output=True, text=True)
                self.assertEqual(cli.returncode, 3, cli.stderr)

    def test_scratch_inside_a_store_is_refused_through_relative_paths_and_symlinks(self):
        os.symlink(self.path("evidence"), os.path.join(self.root, "link"))
        for path in (self.store, self.path("evidence", "new", "x"), os.path.join(self.root, "link", "x"),
                     os.path.join(self.cwd, "..", "..", "_agent", "x")):
            self.assertEqual(self.run_cli("scratch", path).returncode, 3, path)
        for path in (self.cwd, self.root, os.path.join(self.root, "_agent-notes")):
            self.assertEqual(self.run_cli("scratch", path).returncode, 0, path)


if __name__ == "__main__":
    unittest.main()
