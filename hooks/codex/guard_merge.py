#!/usr/bin/python3
"""PreToolUse hook for Codex on T3's merge tool: guard_merge_tool.py decides, and only a clean pass passes.

Codex names an MCP tool for hooks `mcp__<namespace>__<tool>`, and the namespace is not fixed: in a
T3-hosted session (Codex 0.180.0) T3's server reaches Codex through the thread's config, and the
namespace can carry an environment hash, and a name that collides in its namespace gains a
`_<12 hex>` suffix (codex-mcp tools.rs). So the entry's matcher, MATCHER, takes any MCP tool named
`pull_request_merge`, suffix or not, and a refusal names the tool it saw. Codex hands the hook the call's own
arguments as `tool_input`. The decision is
the one Claude Code's hook makes, imported from guard_merge_tool.py beside this file, so there is
one decision in one file. This file turns its answer into Codex's: for every outcome but a pass,
exit 2 with a reason on stderr that begins `awa-guard-codex:`. From Codex 0.173.0 the entry's
`onFailure: "block"`, which the installer writes, also blocks a hook that cannot start or hangs.
"""
import json
import os
import re
import sys

MARK = "awa-guard-codex"
HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "guard_merge_tool.py")  # installed beside this file
MATCHER = r"^mcp__.*__pull_request_merge(_[0-9a-f]{12})?$"  # the installer writes it; a regex, so Codex anchors nothing itself
TOOL = re.compile(r"mcp__.*__pull_request_merge(_[0-9a-f]{12})?\Z")  # MATCHER as Rust reads it: `.` skips a newline, `$` is the end
HAND_BACK = "hand it back rather than routing around this"

def load_check(folder=HERE):
    """guard_merge_tool.decide, imported from `folder`. Called inside main's crash handling, so a
    missing or broken copy exits 2 with a reason rather than failing before it."""
    if folder not in sys.path:
        sys.path.insert(0, folder)  # -I leaves this file's folder off the path
    import guard_merge_tool
    return guard_merge_tool.decide


def decide(raw, check=None, guard=GUARD):
    """Why this tool call is denied, or None when guard_merge_tool.py passes it."""
    check = check or load_check()
    try:
        payload = json.loads(raw)
    except ValueError:
        return "the hook input could not be read; " + HAND_BACK
    name = payload.get("tool_name") if isinstance(payload, dict) else None
    if not isinstance(name, str) or not TOOL.match(name):
        # The entry matches MATCHER. Any other input means the match is not what was read.
        return "a call this hook was not written for; " + HAND_BACK
    denial = check({"tool_input": payload.get("tool_input")})
    if denial is None:
        return None
    return "Blocked by {}: this is {}. {} Tool: {}".format(guard, *denial, name)


def main():
    """0 in silence when the merge passes; otherwise the reason on stderr and 2.

    A refusal is exit 2 with its reason on stderr, not deny JSON on stdout. Codex runs the hook
    through a login shell, and an exit 0 whose stdout does not parse, such as deny JSON behind a
    profile's banner, completes as a pass (Codex 0.174.0, pre_tool_use.rs). Exit 2 with a reason
    on stderr blocks whatever stdout holds."""
    reason = decide(sys.stdin.read())
    if reason is None:  # only None is a pass; an empty reason is still a denial
        return 0
    sys.stderr.write("{}: {}\n".format(MARK, reason or "denied; " + HAND_BACK))
    return 2


if __name__ == "__main__":
    try:
        code = main()
    except BaseException as error:  # a crash refuses too: exit 2 with a reason on stderr
        sys.stderr.write("{}: the merge tool hook failed ({}); {}\n".format(MARK, type(error).__name__, HAND_BACK))
        code = 2
    sys.exit(code)
