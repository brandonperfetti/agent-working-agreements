#!/usr/bin/python3
"""PreToolUse hook for Codex on T3's merge tool: guard_merge_tool.py decides, and only a clean pass passes.

In a Codex session T3's tool is named `mcp__t3_code__pull_request_merge`, and Codex hands the
hook the call's own arguments as `tool_input` (read in Codex 0.174.0's source). The decision is
the one Claude Code's hook makes, imported from guard_merge_tool.py beside this file, so there is
one decision in one file. This file turns its answer into Codex's: a denial whose reason begins
`awa-guard-codex:`, for every outcome but a pass. Codex runs the call when a hook crashes or prints
something it cannot read unless the entry says `onFailure: "block"`, which the installer writes.
"""
import json
import os
import sys

MARK = "awa-guard-codex"
HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "guard_merge_tool.py")  # installed beside this file
TOOL = "mcp__t3_code__pull_request_merge"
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
    if not isinstance(payload, dict) or payload.get("tool_name") != TOOL:
        # The entry matches this one name. Any other input means the match is not what was read.
        return "a call this hook was not written for; " + HAND_BACK
    denial = check({"tool_input": payload.get("tool_input")})
    if denial is None:
        return None
    return "Blocked by {}: this is {}. {}".format(guard, *denial)


def main():
    """Print Codex's deny decision unless the merge passes."""
    reason = decide(sys.stdin.read())
    if reason is not None:  # only None is a pass; an empty reason is still a denial
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "{}: {}".format(MARK, reason or "denied; " + HAND_BACK),
        }}))


if __name__ == "__main__":
    try:
        main()
    except BaseException as error:  # Codex blocks on exit 2 with a reason on stderr
        sys.stderr.write("{}: the merge tool hook failed ({}); {}\n".format(MARK, type(error).__name__, HAND_BACK))
        sys.exit(2)
