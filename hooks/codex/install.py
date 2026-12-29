#!/usr/bin/python3
"""Install the Codex hooks: the shell guard, the merge tool guard and the report-only store check.

Copies guard.py, guard_merge.py, ../claude-code/guard_git.py, ../claude-code/guard_merge_tool.py
and ../claude-code/store_check.py into ~/.codex/hooks/awa-guard/ and adds to ~/.codex/hooks.json
each entry of ENTRIES (the shell guard under PreToolUse, matcher Bash; the merge tool guard under
PreToolUse, matcher T3's merge tool; the store check at SessionStart and Stop) when no entry with
exactly that command is there under its event and matcher. It never removes or rewrites entries. For the current command,
--check reports duplicates and settings that differ. Remove obsolete commands by hand. It reads hooks.json again just before it replaces
it, and stops when the file has changed since the first read; a write that lands after that
read and before the rename is not seen. It never edits config.toml and
cannot trust a hook: Codex skips each one until its user trusts it in the CLI's /hooks screen, and
the proof the guard is live is the canary.

    /usr/bin/python3 install.py            # install or update
    /usr/bin/python3 install.py --dry-run  # say what would change, write nothing
    /usr/bin/python3 install.py --check    # exit 1 if the installed copy differs
"""
import argparse
import copy
import filecmp
import json
import os
import shlex
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = {
    "guard.py": os.path.join(HERE, "guard.py"),
    "guard_merge.py": os.path.join(HERE, "guard_merge.py"),
    "guard_git.py": os.path.join(os.path.dirname(HERE), "claude-code", "guard_git.py"),
    "guard_merge_tool.py": os.path.join(os.path.dirname(HERE), "claude-code", "guard_merge_tool.py"),
    "store_check.py": os.path.join(os.path.dirname(HERE), "claude-code", "store_check.py"),
}
FOLDER = os.path.join("hooks", "awa-guard")
EVENT, MATCHER, SCRIPT = "PreToolUse", "Bash", "guard.py"
HOOK_TIMEOUT = 30  # seconds; guard.py gives the guard 10 and must answer before Codex stops it
MERGE_TOOL = r"^mcp__.*__pull_request_merge(_[0-9a-f]{12})?$"  # guard_merge.MATCHER: any MCP server's pull_request_merge, T3's included
REPORT_ONLY = {"store_check.py"}  # what only reports never denies
# event, matcher (None: every tool, in a group with no matcher key), script, seconds, extra fields.
# Each entry is only ever appended, so an entry already trusted keeps its place and text. The
# merge tool guard's entry blocks when the hook itself fails; the shell guard's predates that
# option and keeps its text, so its trust holds.
ENTRIES = [
    (EVENT, MATCHER, SCRIPT, HOOK_TIMEOUT, {}),
    ("SessionStart", None, "store_check.py", 30, {}),
    ("Stop", None, "store_check.py", 30, {}),
    (EVENT, MERGE_TOOL, "guard_merge.py", HOOK_TIMEOUT, {"onFailure": "block"}),
]


def hook_entry(codex_dir=None, script=SCRIPT, timeout=HOOK_TIMEOUT, extra=None):
    """One hooks.json entry; codex_dir is given only for a Codex home other than ~/.codex."""
    if codex_dir is None:
        command = '/usr/bin/python3 -I "$HOME/.codex/{}/{}"'.format(FOLDER, script)
    else:
        command = "/usr/bin/python3 -I {}".format(shlex.quote(os.path.join(os.path.abspath(codex_dir), FOLDER, script)))
    if script in REPORT_ONLY:  # a missing script exits 2, which is a denial: what only reports never denies
        command += " || true"
    return dict({"type": "command", "command": command, "timeout": timeout}, **(extra or {}))


def well_formed(config):
    """True when hooks.json has the shape merge_hook walks: events of groups of hooks."""
    if not isinstance(config, dict) or not isinstance(config.get("hooks", {}), dict):
        return False
    for groups in config.get("hooks", {}).values():
        if not isinstance(groups, list):
            return False
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks", []), list):
                return False
    return True


def registered(config, entry, event=EVENT, matcher=MATCHER):
    """The entries already under this event and matcher whose command is exactly
    the string this installer writes. Nothing is parsed, so no other command is ever taken for it."""
    return [hook
            for group in config.get("hooks", {}).get(event, []) if group.get("matcher") == matcher
            for hook in group.get("hooks", [])
            if isinstance(hook, dict) and hook.get("command") == entry["command"]]


CODEX_EVENTS = {  # the events Codex 0.174.0 reads (protocol/src/hooks.rs, HookEventsToml)
    "PreModelRequest", "PostModelRequest", "PreToolUse", "PermissionRequest", "PostToolUse",
    "PreCompact", "PostCompact", "SessionStart", "SessionEnd", "UserPromptSubmit",
    "SubagentStart", "SubagentStop", "Stop", "Interrupt",
}
TIMED_HANDLERS = {"command", "mcp_tool"}  # the handler types that carry a `timeout`; prompt and agent ignore it
# Codex reads `timeout` as a u64, and one above the signed 64-bit range panicked while building the
# hook's identity (measured on 0.174.0 by round 5's reviewer), so the largest safe value is 2**63 - 1.
MAX_TIMEOUT = 2 ** 63 - 1  # past it, building the hook's trust identity panics (0.174.0)
MAX_PARSED = 2 ** 64 - 1  # past it, the timeout does not parse
CLAMPED_EVENTS = {"SessionEnd", "Interrupt"}  # Codex caps these at 3 s before that build


def bad_timeouts(config):
    """Every hook in the file, ours or not, whose `timeout` Codex cannot read: under an event it
    reads, a `command` or `mcp_tool` handler's timeout is an unsigned integer, and one that does
    not parse makes it skip the whole hooks.json (0.174.0), and one past MAX_TIMEOUT panics it
    unless the event is one Codex clamps first. This is the one field checked across the file;
    the canary is the proof the hooks load."""
    found = []
    for event, groups in config.get("hooks", {}).items():
        if event not in CODEX_EVENTS:
            continue
        ceiling = MAX_PARSED if event in CLAMPED_EVENTS else MAX_TIMEOUT
        for g, group in enumerate(groups):
            for h, hook in enumerate(group.get("hooks", [])):
                if not isinstance(hook, dict) or hook.get("type") not in TIMED_HANDLERS:
                    continue
                timeout = hook.get("timeout")
                if timeout is not None and (type(timeout) is not int or not 0 <= timeout <= ceiling):
                    found.append("{} group {} hook {} has timeout {}".format(event, g, h, json.dumps(timeout)))
    return found


def no_duplicate_keys(pairs):
    """A JSON object as a dict, or ValueError when a key repeats. Python keeps the last value;
    Codex rejects the whole hooks.json, so a repeated key must never read as clean."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key {!r}".format(key))
        result[key] = value
    return result


def same_json(value):
    """`value` as JSON text, for comparing entries as Codex reads them. Python counts 30.0 and
    True equal to 30 and 1; Codex reads `timeout` as an unsigned integer and skips the whole
    hooks.json when a value does not parse."""
    return json.dumps(value, sort_keys=True)


def merge_hook(config, codex_dir=None):
    """Return hooks.json's content with each entry of ENTRIES added, or `config` itself when every
    one is already there. Add-only: no entry is ever removed, moved or rewritten."""
    merged = copy.deepcopy(config)
    for event, matcher, script, timeout, extra in ENTRIES:
        entry = hook_entry(codex_dir, script, timeout, extra)
        if registered(merged, entry, event, matcher):
            continue
        groups = merged.setdefault("hooks", {}).setdefault(event, [])
        group = next((g for g in groups if g.get("matcher") == matcher), None)
        if group is None:
            groups.append({"hooks": [entry]} if matcher is None else {"matcher": matcher, "hooks": [entry]})
        else:
            group.setdefault("hooks", []).append(entry)
    return config if merged == config else merged


def read_bytes(path):
    """The file's bytes, or None when there is no file."""
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def write_atomic(path, data, mode=0o644, unchanged=None):
    """Write `data` to `path` through a temporary file, so a reader never sees half a file. Given
    `unchanged`, it is called as the last step before the rename, and a false answer raises
    RuntimeError with nothing written."""
    fd, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".install-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
        os.chmod(temp, mode)
        if unchanged is not None and not unchanged():
            raise RuntimeError(path)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def main(argv=None):
    """Plan the copies and the hooks.json change; report them; write them unless --dry-run or --check."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="say what would change")
    parser.add_argument("--check", action="store_true", help="exit 1 on any drift")
    parser.add_argument("--codex-dir", default=os.path.expanduser("~/.codex"))
    args = parser.parse_args(argv)

    target_dir = os.path.join(args.codex_dir, FOLDER)
    hooks_path = os.path.join(args.codex_dir, "hooks.json")
    copies = []
    for name, source in sorted(SOURCES.items()):
        if not os.path.isfile(source):
            sys.exit("source {} is missing; nothing written.".format(source))
        target = os.path.join(target_dir, name)
        if not os.path.exists(target) or not filecmp.cmp(source, target, shallow=False):
            copies.append((source, target))

    config = {}
    # Where hooks.json leads (itself, or a link's target) and its bytes: both are read again just
    # before the write, so a file or link another writer changed in between is left to them.
    real_path = os.path.realpath(hooks_path)
    read = read_bytes(real_path)
    if read is not None:
        try:
            config = json.loads(read.decode("utf-8"), object_pairs_hook=no_duplicate_keys)
        except ValueError as error:
            sys.exit("{} is not valid JSON ({}); nothing written.".format(hooks_path, error))
    if not well_formed(config):
        sys.exit("{} has no hooks block of the expected shape; nothing written.".format(hooks_path))
    unloadable = bad_timeouts(config)
    if unloadable:
        sys.exit("{} would not load in Codex, so none of its hooks would run: {}; nothing written.".format(
            hooks_path, "; ".join(unloadable)))
    default = os.path.realpath(os.path.expanduser("~/.codex")) == os.path.realpath(args.codex_dir)
    home = None if default else args.codex_dir
    merged = merge_hook(config, home)
    # An entry with our command but other settings (a timeout from another version, a second
    # copy) is reported and left for its owner: this installer adds, and changes nothing.
    altered, missing = [], []
    for event, matcher, script, timeout, extra in ENTRIES:
        wanted = hook_entry(home, script, timeout, extra)
        found = registered(config, wanted, event, matcher)
        if not found:
            missing.append((event, matcher, script))
        elif [same_json(hook) for hook in found] != [same_json(wanted)]:
            altered.append((event, script, wanted))

    for source, target in copies:
        print("{} {} -> {}".format("differs:" if args.check else "copy", source, target))
    if merged != config:
        print("{} hooks block of {}".format("differs:" if args.check else "update", hooks_path))
    for event, matcher, script in missing:
        print("{} the {} entry for {}{}".format("missing:" if args.check else "add", event, script,
                                                 "" if matcher is None else ", matcher " + matcher))
    for event, script, wanted in altered:
        print("differs: the {} entry for {} in {} is not the one this version writes; edit it by hand to {}".format(
            event, script, hooks_path, json.dumps(wanted)))
    changed = bool(copies) or merged != config
    if args.check:
        return 1 if changed or altered else 0
    if args.dry_run or not changed:
        if not changed and not altered:
            print("Already installed.")
        return 0

    os.makedirs(target_dir, exist_ok=True)
    for source, target in copies:
        with open(source, encoding="utf-8") as handle:
            write_atomic(target, handle.read())
    if merged != config:
        mode = 0o644
        if read is not None and os.path.exists(hooks_path):
            mode = os.stat(hooks_path).st_mode & 0o777
            backup = "{}.bak-{}".format(hooks_path, time.strftime("%Y%m%d-%H%M%S"))
            shutil.copy2(hooks_path, backup)
            print("backup {}".format(backup))
        try:
            write_atomic(real_path, json.dumps(merged, indent=2, ensure_ascii=False) + "\n", mode,
                         lambda: os.path.realpath(hooks_path) == real_path and read_bytes(real_path) == read)
        except RuntimeError:
            sys.exit("{} changed while installing; nothing written to it. Run the installer again.".format(hooks_path))
    print("Installed. Codex skips each hook until you trust it: run /hooks in the Codex CLI and trust each")
    print("new entry. Then, in a new session, check that `gh pr merge --help` is refused with `awa-guard-codex:`,")
    print("and that the merge tool canary in hooks/codex/README.md is too.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
