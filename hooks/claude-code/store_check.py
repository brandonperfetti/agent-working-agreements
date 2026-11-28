#!/usr/bin/python3
"""Keep installs, build output, clones, archives and oversized files out of the `_agent/` store (#283, #326).

The rule is "Clones" in procedures/agent-workspace-layout.md: no clone, worktree, package install,
`node_modules` or build output under `_agent/`. This file checks it two ways. It only reports: it
never deletes, moves or rewrites anything.

As a CLI, for a person or a scheduled pulse on any client:

    /usr/bin/python3 store_check.py check [--store PATH] [--cap-gb 5] [--budget 120]

It exits 1 and lists, one line each as `<kind>: <path>`, every finding under the store:

- a tree: the outermost folder named `node_modules` or with `node_modules` in its name
  (`baseline-node_modules`), `.next`, `dist`, `build`, `.turbo`, `.expo` or `.pnpm-store`, and a
  nested `.git`, folder or file (a clone or a worktree);
- `archive`: a file over 10 MiB whose name ends in `.tar.gz`, `.tgz`, `.zip`, `.dmg`, `.jar`,
  `.sqlite` or `.db`, or in one of those followed by `.bak` (then `-` or `.` and anything: a dated
  backup), `-wal` or `-shm`, in any case;
- `large file`: any other file over 50 MiB;
- `over cap`: a top-level tree over the cap. A top-level tree is a folder directly under
  `_agent/`, or under `_agent/initiatives/` (one initiative). Its size is disk usage, as `du`
  counts it; a file's is its length.
- `unmeasured`: a path it cannot read, or a size walk that outran its budget;
- `bad exception`: an entry of EXCEPTIONS (below) that breaks its format. It is not applied.

With no --store it uses the agent root found by walking upward from the working directory.

As a Claude Code hook pair (no arguments, the hook's JSON on stdin): at SessionStart it records the
store's findings once per session; at Stop it blocks when a finding has appeared since, naming it
and the fix. It names ten at a stop and the rest at the stops after. Findings that were already
there never block, so a store still being cleaned does not hold every session. A Stop with no
baseline (the walk at SessionStart failed, there is no record from the start, or the record is
from a version that checked only `node_modules`) says so once and lists the findings it sees, which
are the baseline from then on. Tree sizes are the CLI's alone: measuring them is too slow for every
turn.

An app is not scanned: a folder whose name ends in `.app`, or one holding `Resources/app.asar`
(an app's contents copied without their `.app` folder), except one named `node_modules`. The walk does not enter it, and never
follows a symlink; a symlink is never a finding. A hard-linked file counts once, as `du` counts it.

Exceptions. A finding is exempt only through an entry of EXCEPTIONS, a reviewed change to this
file. Each entry is a dict of four non-empty strings:

    {"path": "evidence/2026-11-30-x/app-db.sqlite",   # relative to _agent/, `/`-separated
     "kind": "archive",                                # the finding's kind, as the CLI prints it
     "reason": "why this copy is retained proof",
     "receipt": "https://github.com/<owner>/<repo>/issues/<n>#issuecomment-<id>"}

`path` starts with `evidence/` and names something below it, never `evidence/` itself. It is an
exact path, or a prefix ending in `/` that covers what lies below it. It holds no glob character
(`*?[]{}`), no `\\`, no `.` or `..` segment and no empty one. `kind` is a tree, `archive` or
`large file` kind; `over cap` and `unmeasured` are never exempt. `receipt` is an `https://` link to
the decision. An entry that breaks any of this is reported as `bad exception` and exempts nothing.
"""
import argparse
import json
import os
import re
import stat
import sys
import tempfile
import time

CAP_GB = 5
BUDGET = 120.0  # seconds the CLI spends measuring sizes before it fails
MAX_LISTED = 10
HOOK_WALK = 20.0  # seconds the hook spends walking the store; a hook entry's timeout is 30
STATE_DIR = os.path.join(tempfile.gettempdir(), "claude-store-check")
VERSION = 2  # a hook record without it holds node_modules roots only, so it is no baseline (#326)
RULE = "procedures/agent-workspace-layout.md, \"Clones\", in agent-working-agreements"

TREES = (".next", "dist", "build", ".turbo", ".expo", ".pnpm-store", ".git")  # and *node_modules*
FILE_MIB = 50  # any file over this many MiB (Brandon, 2026-11-28, #326)
ARCHIVE_MIB = 10  # an archive or database over this many MiB
ARCHIVES = tuple(base + form for base in (".tar.gz", ".tgz", ".zip", ".dmg", ".jar", ".sqlite", ".db")
                 for form in ("", ".bak", "-wal", "-shm"))
DATED_BACKUP = re.compile(r"\.bak[-.][^/]*$")  # `x.sqlite.bak-pre-fix-20261027` reads as `x.sqlite.bak`
EXEMPTIBLE = ("node_modules",) + TREES + ("archive", "large file")
FIELDS = ("path", "kind", "reason", "receipt")
EXCEPTIONS = ()  # documented evidence/ exceptions, in the format the docstring gives; none yet

NO_BASELINE = "This check has no record of the _agent/ store from this session's start, so it has no baseline."
FIX = ("Move each tree or file this session made, with the app or consumer that holds it, to your client scratch"
       " directory (the scratchpad your session names), and keep only its receipts, logs and hashes in the"
       " store. A brief that says \"move, don't delete\" still means out of _agent/. Leave what another"
       " session made, and say so in one line. The rule: " + RULE + ".")


class OutOfTime(Exception):
    pass


def raise_walk_error(error):
    """Propagate an unreadable directory instead of treating its contents as absent."""
    raise error


def find_store(start):
    """The `_agent/` directory of the agent root above start, or None off-fleet."""
    path = os.path.abspath(start)
    while True:
        candidate = os.path.join(path, "_agent")
        if os.path.isdir(candidate) and not os.path.islink(candidate):
            return os.path.realpath(candidate)
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent


def tree_kind(name):
    """The kind of a folder that is a finding by its name, or None."""
    if "node_modules" in name:
        return "node_modules"
    return name if name in TREES else None


def file_kind(name, size):
    """The kind of a file that is a finding by its name and length, or None."""
    if DATED_BACKUP.sub(".bak", name.lower()).endswith(ARCHIVES):
        return "archive" if size > ARCHIVE_MIB * 2**20 else None
    return "large file" if size > FILE_MIB * 2**20 else None


def is_app(path, name):
    """A `*.app` bundle, or an app's contents copied without it: a folder holding Resources/app.asar."""
    if name.endswith(".app"):
        return True
    if name == "node_modules":
        return False  # an install, whatever it holds
    try:
        return stat.S_ISREG(os.lstat(os.path.join(path, "Resources", "app.asar")).st_mode)
    except OSError:
        return False


def scan(store, deadline=None, unreadable=None):
    """Every finding under store as (kind, path, size), sorted by path; size is None for a tree.
    A tree is listed outermost only, and an app is not entered. OutOfTime past the deadline. A
    directory that cannot be read raises, or with an `unreadable` list its error is added there and
    the walk goes on."""
    found, stack = [], [store]
    while stack:
        if deadline is not None and time.monotonic() > deadline:
            raise OutOfTime(store)
        top = stack.pop()
        try:
            with os.scandir(top) as listing:
                entries = list(listing)
        except OSError as error:
            if isinstance(error, FileNotFoundError) and top != store:
                continue  # removed since its parent was listed: another session's temporary folder
            if unreadable is None:
                raise
            unreadable.append(error)
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if is_app(entry.path, entry.name):
                        continue
                    kind = tree_kind(entry.name)
                    if kind:
                        found.append((kind, entry.path, None))
                    else:
                        stack.append(entry.path)
                elif entry.name == ".git":  # a worktree's or submodule's pointer file
                    found.append((".git", entry.path, None))
                elif entry.is_file(follow_symlinks=False):
                    size = entry.stat(follow_symlinks=False).st_size
                    kind = file_kind(entry.name, size)
                    if kind:
                        found.append((kind, entry.path, size))
            except FileNotFoundError:
                continue  # removed since it was listed
            except OSError as error:
                if unreadable is None:
                    raise
                unreadable.append(error)
    return sorted(found, key=lambda finding: finding[1])


def describe(finding):
    """One finding as the CLI prints it."""
    kind, path, size = finding
    if size is None:
        return "{}: {}".format(kind, path)
    cap = ARCHIVE_MIB if kind == "archive" else FILE_MIB
    return "{}: {} ({:.1f} MiB > {} MiB)".format(kind, path, size / 2**20, cap)


def exception_problem(entry):
    """Why an EXCEPTIONS entry is malformed, or None when it is sound."""
    if not isinstance(entry, dict) or set(entry) != set(FIELDS):
        return "an entry has exactly the fields " + ", ".join(FIELDS)
    if not all(isinstance(entry[field], str) and entry[field].strip() for field in FIELDS):
        return "each field is a non-empty string"
    path = entry["path"]
    if set(path) & set("*?[]{}\\"):
        return "the path holds a glob character or a backslash"
    segments = (path[:-1] if path.endswith("/") else path).split("/")
    if segments[0] != "evidence" or len(segments) < 2:
        return "the path is not below evidence/"
    if any(segment in ("", ".", "..") for segment in segments):
        return "the path has an empty, . or .. segment"
    if entry["kind"] not in EXEMPTIBLE:
        return "the kind is not one of " + ", ".join(EXEMPTIBLE)
    if not entry["receipt"].startswith("https://"):
        return "the receipt is not an https:// link"
    return None


def exceptions():
    """The sound EXCEPTIONS entries, and a `bad exception` line for each other one."""
    sound, problems = [], []
    for index, entry in enumerate(EXCEPTIONS):
        why = exception_problem(entry)
        if why:
            path = entry.get("path") if isinstance(entry, dict) else None
            problems.append("bad exception: EXCEPTIONS[{}] (path {!r}): {}".format(index, path, why))
        else:
            sound.append(entry)
    return sound, problems


def exempt(store, finding, sound):
    """True when a sound exception names this finding's kind and its exact path or a prefix of it."""
    kind, path, _ = finding
    relative = os.path.relpath(path, store).replace(os.sep, "/")
    for entry in sound:
        if entry["kind"] != kind:
            continue
        if relative == entry["path"] or (entry["path"].endswith("/") and relative.startswith(entry["path"])):
            return True
    return False


def reported(store, deadline=None, unreadable=None):
    """The findings under store that no exception covers."""
    sound, _ = exceptions()
    return [finding for finding in scan(store, deadline, unreadable) if not exempt(store, finding, sound)]


def top_trees(store, unreadable):
    """The folders a size cap applies to: each child of the store, each initiative in place of
    `initiatives/` itself. A listing that fails adds its error to `unreadable` and the rest go on."""
    def folders(parent):
        try:
            names = sorted(os.listdir(parent))
        except OSError as error:
            unreadable.append(error)
            return []
        paths = [os.path.join(parent, name) for name in names]
        return [path for path in paths if os.path.isdir(path) and not os.path.islink(path)]

    trees = []
    for path in folders(store):
        trees.extend(folders(path) if os.path.basename(path) == "initiatives" else [path])
    return trees


def disk_usage(path, deadline):
    """Bytes on disk under path, as du counts them; OutOfTime past the deadline."""
    total, seen = 0, set()
    for top, dirs, files in os.walk(path, onerror=raise_walk_error):
        if time.monotonic() > deadline:
            raise OutOfTime(path)
        for name in dirs + files:
            if time.monotonic() > deadline:
                raise OutOfTime(path)
            info = os.lstat(os.path.join(top, name))
            if info.st_nlink > 1:
                if (info.st_dev, info.st_ino) in seen:
                    continue
                seen.add((info.st_dev, info.st_ino))
            total += info.st_blocks * 512
    if time.monotonic() > deadline:
        raise OutOfTime(path)
    return total


def check(store, cap_bytes, budget):
    """The problems found, one line each; empty when the store is clean."""
    unreadable = []
    problems = exceptions()[1]
    problems.extend(describe(finding) for finding in reported(store, unreadable=unreadable))
    trees = top_trees(store, unreadable)
    problems.extend(dict.fromkeys("unmeasured: {}".format(error) for error in unreadable))  # each path once
    deadline = time.monotonic() + budget
    for tree in trees:
        try:
            size = disk_usage(tree, deadline)
        except OutOfTime:
            problems.append("unmeasured: {} (the size walk ran out of its {:g} s budget)".format(tree, budget))
            break
        except OSError as error:  # one tree's read error keeps the findings before and after it
            problems.append("unmeasured: {} ({})".format(tree, error))
            continue
        if size > cap_bytes:
            problems.append("over cap: {} ({:.1f} GB > {:g} GB)".format(tree, size / 1e9, cap_bytes / 1e9))
    return problems


def cli(argv):
    parser = argparse.ArgumentParser(prog="store_check.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("check", help="list installs, build output, clones, archives and oversized trees and files")
    run.add_argument("--store", help="the _agent/ directory (default: found above the working directory)")
    run.add_argument("--cap-gb", type=float, default=CAP_GB, help="size cap per top-level tree, in GB")
    run.add_argument("--budget", type=float, default=BUDGET, help="seconds allowed for the size walk")
    args = parser.parse_args(argv)
    store = args.store or find_store(os.getcwd())
    if not store or not os.path.isdir(store):
        print("store_check: no _agent/ store found", file=sys.stderr)
        return 2
    problems = check(os.path.abspath(store), args.cap_gb * 1e9, args.budget)
    for line in problems:
        print(line)
    if problems:
        print("store_check: {} problem(s) under {}; the rule: {}".format(len(problems), store, RULE), file=sys.stderr)
        return 1
    return 0


def load_state(path):
    """The session's state ({store: {"seen": [...], "reported": [...], "version": 2}}, with
    "baseline": false while a store has none), or {} when unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    """Write state atomically, leaving no temp file behind on failure."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".state-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def decide(payload):
    """The hook's JSON reply, or None."""
    session = os.path.basename(str(payload.get("session_id") or "unknown"))
    state_path = os.path.join(STATE_DIR, session + ".json")
    state = load_state(state_path)
    store = find_store(payload.get("cwd") or os.getcwd())
    stores = [store] if store else []
    if payload.get("hook_event_name") == "Stop":
        stores = list(dict.fromkeys(list(state) + stores))
    deadline = time.monotonic() + HOOK_WALK
    for store in stores:
        reply = check_session_store(payload, store, state, state_path, deadline)
        if reply:
            return reply
    return None


def check_session_store(payload, store, state, state_path, deadline):
    """Check one recorded store, even after cwd leaves it, within the shared hook budget."""
    snapshot = state.get(store)
    stop = payload.get("hook_event_name") == "Stop"
    if not stop and snapshot is not None:
        return None  # the first snapshot holds: a resume or compaction keeps it
    # A stop with no record has no baseline either: the start walk failed under a version that
    # recorded nothing, the hook was installed mid-session, or the session came to this store later.
    # A record from before #326 holds node_modules roots only, so it is no baseline for the rest.
    if snapshot is None or (snapshot.get("baseline") is not False and snapshot.get("version") != VERSION):
        snapshot = {"seen": [], "reported": [], "baseline": False}
    no_baseline = snapshot.get("baseline") is False
    try:
        findings = reported(store, deadline)
    except (OutOfTime, OSError):
        # An incomplete walk cannot be the baseline, or replace one; the CLI reports the gap.
        if not stop or (no_baseline and not snapshot.get("told")):
            snapshot["told"] = stop
            state[store] = snapshot
            save_state(state_path, state)
            if stop:
                return block(NO_BASELINE + " The walk did not finish at this stop either, so run"
                             " `store_check.py check` for the findings under it. " + FIX)
        return None
    current = [finding[1] for finding in findings]
    if no_baseline:
        state[store] = {"seen": current, "reported": [], "version": VERSION}  # the baseline from here on
        save_state(state_path, state)
        if not stop:
            return None
        if findings:
            return block(NO_BASELINE + " These findings are under it now, and this check cannot tell"
                         " which of them this session made:\n" + listing(findings, " (`store_check.py check` lists them all)")
                         + "\n" + FIX)
        return None if snapshot.get("told") else block(
            NO_BASELINE + " It finds nothing under the store now, so there is nothing to move.")
    done = set(snapshot.get("reported", []))
    seen = set(snapshot.get("seen", []))
    fresh = [finding for finding in findings if finding[1] not in seen and finding[1] not in done]
    if not fresh:
        return None
    # Only the findings this reply names are marked, so the next stop names the next ten (#287).
    snapshot["reported"] = sorted(done | {finding[1] for finding in fresh[:MAX_LISTED]})
    save_state(state_path, state)
    return block("An install, build output, a clone, an archive or a large file appeared under the _agent/ store"
                 " since this session started:\n" + listing(fresh, ", named at the next stop") + "\n" + FIX)


def listing(findings, rest):
    """The first MAX_LISTED findings, one per line, then how many more and where they are named."""
    lines = ["- " + describe(finding) for finding in findings[:MAX_LISTED]]
    if len(findings) > MAX_LISTED:
        lines.append("- and {} more{}".format(len(findings) - MAX_LISTED, rest))
    return "\n".join(lines)


def block(reason):
    return {"decision": "block", "reason": reason}


def main(argv):
    if argv:
        return cli(argv)
    try:
        reply = decide(json.load(sys.stdin))
    except Exception as error:  # a broken check must never trap the agent
        print("store_check: {}".format(error), file=sys.stderr)
        return 1
    if reply:
        print(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
