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

    store_check.py check --under PATH     # closeout: only what lies at or under this folder
    store_check.py scratch PATH           # exit 3 when PATH would be inside a store; scripts call it

As a hook on Claude Code or Codex, and behind the OpenClaw plugin (no arguments, the hook's JSON on
stdin): it denies no command and always exits 0. SessionStart records the store's findings as the
baseline. PreToolUse and PostToolUse record the store paths a call names and when it ran, never its
text. Stop sends the agent back once per finding its own calls made, and reports any other new
finding as inventory, in a message that blocks nothing.

Several sessions share a store, so "new since this session started" is not evidence of who made it.
A finding is this session's only when it is absent from the baseline and, in a finished call that
names it or a folder holding it, either the named path was absent before and present after, or the
finding was born while the call ran. A folder too near the store's root says nothing
(BROAD). It is inventory, not this session's, when another session's recorded call named
the same place, or a folder inside or above it, and started before this call ended. What no call names
(a shell variable, a background process that outlives its call, a client without these hooks) is
inventory too. Every store a call names is checked, not only the one above the working directory.
Records are in STATE_DIR, one place for every client, whatever its TMPDIR.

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
import shlex
import stat
import sys
import tempfile
import time

CAP_GB = 5
BUDGET = 120.0  # seconds the CLI spends measuring sizes before it fails
MAX_LISTED = 10
HOOK_WALK = 20.0  # seconds the hook spends walking the store; a hook entry's timeout is 30
STATE_DIR = "/tmp/awa-store-check-{}".format(os.getuid())  # shared by every client; 0700, ours, or unused
CALL_DAYS = 3  # older call records are not read
CLOCK = 0.05  # seconds of slack between a file's birth time and the hook's clock
READERS = ("Read", "Glob", "Grep", "LS", "read", "view_image", "WebFetch", "WebSearch")
BROAD = {"initiatives": 4}  # parts a folder needs below the store before naming it is evidence; else 2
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
EXCEPTIONS = (
    {
        "path": "evidence/2026-11-18-gateway-13-fs_usage.txt",
        "kind": "large file",
        "reason": "Retain the filesystem trace used as proof in the Gateway 13 investigation.",
        "receipt": "https://github.com/brandonperfetti/agent-working-agreements/issues/326",
    },
)

INVENTORY = ("store_check: new under the _agent/ store, and nothing shows this session made it. Leave it; its owner"
             " handles it at closeout:\n")
NO_BASELINE = ("store_check: no record of the _agent/ store from this session's start, so only what this session's own"
               " calls show it made is reported here; `store_check.py check` lists everything under it.")
FIX = ("_agent/ holds what you wrote and the proof it cites. Copy real proof out beside its report, cite the commit or"
       " PR for anything you can rebuild, then move the rest to your client scratch directory, or remove it if this"
       " session made it and nothing needs it. Run `store_check.py check --under <your folder>` until it exits 0."
       " Where one is not yours after all, leave it and say so in one line. The rule: " + RULE + ".")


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
    run.add_argument("--under", help="report only what lies at or under this folder of a store")
    scratch = sub.add_parser("scratch", help="exit 3 when a scratch path would be inside a store")
    scratch.add_argument("path")
    args = parser.parse_args(argv)
    if args.command == "scratch":
        store = store_of(args.path)
        if store:
            print("store_check: {} is inside the store {}; scratch goes outside it".format(args.path, store), file=sys.stderr)
        return 3 if store else 0
    if args.under is not None:
        return cli_under(args.under)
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


def cli_under(path):
    """Closeout: every finding at or under path, or the tree path lies in."""
    real, store = os.path.realpath(path), store_of(path)
    if not store or not os.path.isdir(real):
        print("store_check: {} is not a folder in an _agent/ store".format(path), file=sys.stderr)
        return 2
    unreadable, sound, lines = [], exceptions()[0], exceptions()[1]
    found, top = [], store
    for part in os.path.relpath(real, store).split(os.sep):
        top = os.path.join(top, part)
        if part == "." or is_app(top, part):
            break
        if tree_kind(part):
            found = [(tree_kind(part), top, None)]
            break
    if not found and not (top != store and is_app(top, os.path.basename(top))):
        found = scan(real, unreadable=unreadable)
    lines += [describe(finding) for finding in found if not exempt(store, finding, sound)]
    lines += ["unmeasured: {}".format(error) for error in unreadable]
    print("\n".join(lines) or "store_check: clean under " + real)
    return 1 if lines else 0


def store_of(path):
    """The outermost existing `_agent/` a path resolves into or is, whether or not the path exists."""
    parts = os.path.realpath(os.path.expanduser(path)).split(os.sep)
    for index, part in enumerate(parts):
        if part == "_agent":
            store = os.sep.join(parts[:index + 1])
            if os.path.isdir(store):
                return store
    return None


def refuse_store_scratch():
    """For the scripts here: stop before any scratch is made when temporary files would go in a store."""
    store = store_of(tempfile.gettempdir())
    if store:
        sys.exit("refused: temporary files would go in the store {}; set TMPDIR outside it".format(store))


def named_paths(payload):
    """Every path inside a store that a tool call names: its file and folder fields, its working
    directory, and each word of its command read against that directory and each `cd` in it."""
    given = payload.get("tool_input")
    given = given if isinstance(given, dict) else {}
    bases = [given.get("workdir") or given.get("cwd") or payload.get("cwd") or os.getcwd()]
    if not isinstance(bases[0], str):
        return []
    words = [given[key] for key in ("file_path", "path", "notebook_path") if isinstance(given.get(key), str)]
    command = given.get("command") or given.get("cmd") or given.get("input") or ""
    if isinstance(command, list):
        command = " ".join(word for word in command if isinstance(word, str))
    if isinstance(command, str):
        for line in command.splitlines():
            lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
            lexer.whitespace_split, lexer.commenters = True, ""
            try:
                tokens = list(lexer)
            except ValueError:
                tokens = line.split()
            if line.startswith("*** "):  # apply_patch: `*** Add File: path`
                tokens = [line.split(": ", 1)[-1]]
            for before, word in zip([""] + tokens, tokens):
                if before == "cd":
                    bases.append(os.path.join(bases[-1], os.path.expanduser(word)))
                words.append(word)
                if "=" in word:
                    words.append(word.split("=", 1)[1])
    found = [base for base in bases if store_of(base)]
    for word in words:
        if word and "\0" not in word and len(word) < 1024 and not set(word) <= set("();<>|&"):
            found.extend(os.path.join(base, os.path.expanduser(word)) for base in bases)
    real = [os.path.realpath(path) for path in found if store_of(path)]
    return list(dict.fromkeys(real))[:200]


def state_dir():
    """STATE_DIR, made if absent; OSError unless it is a real folder of ours that no one else can write."""
    try:
        os.mkdir(STATE_DIR, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(STATE_DIR)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("{} is not a private folder of this user".format(STATE_DIR))
    return STATE_DIR


def record_call(payload, session):
    """Append what a Pre- or PostToolUse says about the store: a call's paths and time, never its text."""
    if payload.get("tool_name") in READERS:
        return
    paths = named_paths(payload)
    if not paths:
        return
    line = {"id": payload.get("tool_use_id"), "at": time.time(), "paths": paths,
            "end": payload["hook_event_name"] == "PostToolUse",
            "there": [path for path in paths if os.path.lexists(path)]}
    fd = os.open(os.path.join(state_dir(), session + ".calls"), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def read_calls(path):
    """The calls of one session: start, end (None while open), the paths named, and those the call made."""
    calls, open_calls = [], {}
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except (OSError, ValueError):
        return []
    for text in lines:
        try:
            line = json.loads(text)
            key, at, paths, there = line["id"], float(line["at"]), list(line["paths"]), set(line["there"])
        except (ValueError, KeyError, TypeError):
            continue  # a line cut short
        if not line.get("end"):
            open_calls[key] = {"start": at, "end": None, "paths": paths, "there": there, "made": []}
            calls.append(open_calls[key])
        elif key is not None and key in open_calls:
            call = open_calls.pop(key)
            call["end"], call["made"] = at, [path for path in call["paths"] if path in there - call["there"]]
    return calls


def within(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def narrow(path, store):
    """True when naming this folder says something about what lies in it."""
    parts = os.path.relpath(path, store).split(os.sep)
    return parts != ["."] and len(parts) >= BROAD.get(parts[0], 2)


def own_call(path, store, calls):
    """The finished call that shows this session made the finding at path, or None."""
    try:
        birth = getattr(os.lstat(path), "st_birthtime", None)
    except OSError:
        return None
    for call in calls:
        if call["end"] is None:
            continue
        # A made folder vouches for what came with it (a move, an unpack), not for a later writer in it.
        if path in call["made"] or birth is not None and birth <= call["end"] + CLOCK and any(
                within(path, made) for made in call["made"]):
            return call
        during = birth is not None and call["start"] - CLOCK <= birth <= call["end"] + CLOCK
        if during and any(within(made, path) for made in call["made"]):  # a file written into a new tree
            return call
        named = any(within(path, folder) and (path == folder or narrow(folder, store)) for folder in call["paths"])
        if named and during:
            return call
    return None


def shared(path, store, call, session):
    """True when another session's recorded call could have made it, so this session is not told it did."""
    for name in sorted(os.listdir(STATE_DIR)):
        full = os.path.join(STATE_DIR, name)
        if not name.endswith(".calls") or name == session + ".calls":
            continue
        try:
            if time.time() - os.lstat(full).st_mtime > CALL_DAYS * 86400:
                continue
        except OSError:
            continue
        for other in read_calls(full):
            overlap = other["end"] is None or other["end"] >= call["start"]
            near = any(within(path, p) or within(p, path) for p in other["paths"] if narrow(p, store) or overlap)
            if near and other["start"] <= call["end"]:
                return True
    return False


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
    event = payload.get("hook_event_name")
    if event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        record_call(dict(payload, hook_event_name="PreToolUse" if event == "PreToolUse" else "PostToolUse"), session)
        return None
    state_path = os.path.join(state_dir(), session + ".json")
    state = load_state(state_path)
    store = find_store(payload.get("cwd") or os.getcwd())
    stores = [store] if store else []
    calls = []
    if event == "Stop":
        calls = read_calls(os.path.join(STATE_DIR, session + ".calls"))
        stores = list(dict.fromkeys(list(state) + stores + [store_of(p) for call in calls for p in call["paths"] if store_of(p)]))
    walk = payload.get("walk_seconds")  # a client whose stop gets less time than ours says so
    deadline = time.monotonic() + (min(walk, HOOK_WALK) if isinstance(walk, (int, float)) else HOOK_WALK)
    mine, messages = [], []
    for store in stores:
        if event != "Stop":
            record_baseline(store, state, state_path, deadline)
            continue
        ours, message = check_session_store(store, state, calls, session, deadline)
        mine.extend((store, finding) for finding in ours)
        messages.extend(message)
    if event == "Stop":
        # Only the findings this reply names are marked, so the next stop names the next ten (#287).
        for store, finding in mine[:MAX_LISTED]:
            state[store]["reported"].append(finding[1])
        save_state(state_path, state)
    mine = [finding for _, finding in mine]
    reply = {}
    if mine:
        reply = block("This session added this to the _agent/ store:\n" + listing(mine, ", named at the next stop") + "\n" + FIX)
    if messages:
        reply["systemMessage"] = "\n".join(messages)
    return reply or None


def record_baseline(store, state, state_path, deadline):
    """At SessionStart: the store's findings, once; a resume or compaction keeps the first record."""
    if store in state:
        return
    try:
        seen = [finding[1] for finding in reported(store, deadline)]
        state[store] = {"seen": seen, "reported": [], "version": VERSION}
    except (OutOfTime, OSError):
        state[store] = {"seen": [], "reported": [], "baseline": False}  # an incomplete walk is no baseline
    save_state(state_path, state)


def check_session_store(store, state, calls, session, deadline):
    """At Stop, one store: the findings this session's calls show it made and has not been told of,
    and the messages that block nothing."""
    snapshot = state.get(store)
    if not isinstance(snapshot, dict):
        snapshot = {"seen": [], "reported": [], "baseline": False}
    # A record from before #326 holds node_modules roots only: what it names was still there before.
    if snapshot.get("version") != VERSION:
        snapshot["baseline"] = False
    state[store] = snapshot
    messages = []
    no_baseline = snapshot.get("baseline") is False
    try:
        findings = reported(store, deadline)
    except (OutOfTime, OSError):
        if not snapshot.get("unwalked"):
            snapshot["unwalked"] = True
            messages.append("store_check: the walk of {} did not finish, so this stop checked nothing there; run"
                            " `store_check.py check --under <your folder>`.".format(store))
        return [], messages
    told = set(snapshot.get("seen", [])) | set(snapshot.get("reported", []))
    mine, rest = [], []
    for finding in findings:
        if finding[1] in told:
            continue
        call = own_call(finding[1], store, calls)
        (mine if call and not shared(finding[1], store, call, session) else rest).append(finding)
    if no_baseline:
        if not snapshot.get("told"):
            messages.append(NO_BASELINE)
    elif rest:
        messages.append(INVENTORY + listing(rest, " (`store_check.py check` lists them all)"))
    snapshot.pop("baseline", None)  # what this walk saw is told or marked, so it is the baseline from here on
    snapshot.update(told=True, version=VERSION, reported=sorted(
        set(snapshot.get("reported", [])) | {finding[1] for finding in rest}))
    return mine, messages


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
    payload = {}
    try:
        payload = json.load(sys.stdin)
        reply = decide(payload)
    except Exception as error:  # a broken check must never trap the agent or fail its command
        print("store_check: {}".format(error), file=sys.stderr)
        if isinstance(payload, dict) and payload.get("hook_event_name") == "Stop":  # never a silent pass
            print(json.dumps({"systemMessage": "store_check: this stop was not checked ({}); run `store_check.py check"
                                               " --under <your folder>`.".format(error)}))
        return 0
    if reply:
        print(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
