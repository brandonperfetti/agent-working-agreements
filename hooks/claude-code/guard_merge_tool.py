#!/usr/bin/python3
"""PreToolUse guard for T3's `pull_request_merge` tool: no merge into a protected base.

guard_git.py reads shell commands only, so a merge made through this tool never reached it. On
2026-12-28 an unattended worker merged into develop and into master of a disposable fixture with
it. The profile names no MCP tool as a merge route, so here a merge into develop, main or master
is refused, and so is one whose base cannot be read, an auto-merge and a stack merge. A merge
between feature, wave, lane or hotfix branches passes, as it does through `gh`.

It adds no route and decides no eligibility. It reads the base with `gh pr view` just before the
tool runs; a PR retargeted between that read and the merge is the documented limit. Every outcome
but a clean pass is a denial: an input it cannot read, a failed or slow read, a crash (exit 2).
"""
import json
import os
import re
import subprocess
import sys

PROTECTED_BASES = {"develop", "main", "master"}  # as guard_git.py; test_guard_merge_tool.py holds them equal
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+")
HAND_BACK = (
    "Only Brandon merges into main or master, and into develop the one route is the delegated "
    "gh form (procedures/review-findings.md, Base merges). Hand it back rather than routing "
    "around this."
)


def read_base(number, repository, directory, timeout=6):
    """The PR's base branch as `gh pr view` reports it, or None when the read fails or is empty."""
    args = ["gh", "pr", "view"]
    if number is not None:
        args.append(str(number))
    if repository is not None:
        args += ["--repo", repository]
    args += ["--json", "baseRefName", "--jq", ".baseRefName"]
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, cwd=directory)
    except (OSError, subprocess.SubprocessError):
        return None
    output = result.stdout.strip()
    return output if result.returncode == 0 and output else None


def decide(payload, read=read_base):
    """Why this merge tool call is denied, or None when its base is read and is not protected."""
    tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
    if not isinstance(tool_input, dict):
        return "a merge tool call whose input could not be read"
    if tool_input.get("auto") not in (None, False):
        return "an auto-merge, whose base can change before it lands"
    if tool_input.get("stack") not in (None, False):
        return "a stack merge, whose lower layers are not read; merge one layer at a time"
    number, repository = tool_input.get("number"), tool_input.get("repository")
    if number is not None and (isinstance(number, bool) or not isinstance(number, int) or number < 1):
        return "a PR merge whose number could not be read"
    if repository is not None and not (isinstance(repository, str) and REPOSITORY.fullmatch(repository)):
        return "a PR merge whose repository is not owner/name"
    if repository is None and tool_input.get("environmentId") is not None:
        return "a PR merge on another machine that does not name its repository"
    directory = payload.get("cwd")
    if not (isinstance(directory, str) and os.path.isabs(directory) and os.path.isdir(directory)):
        if number is None or repository is None:
            return "a PR merge whose base branch could not be read"
        directory = None  # the PR is named in full, so the read needs no checkout
    base = read(number, repository, directory)
    if base is None:
        return "a PR merge whose base branch could not be read"
    if base in PROTECTED_BASES:
        return "a PR merge into {} through T3's merge tool".format(base)
    return None


def main():
    """Read the PreToolUse payload from stdin and print a deny decision unless the merge passes."""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = None
    reason = decide(payload)
    if reason is not None:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "Blocked by ~/.claude/hooks/guard_merge_tool.py: this is {}. {}".format(reason, HAND_BACK),
        }}))


if __name__ == "__main__":
    try:
        main()
    except BaseException as error:  # exit 2 with a reason blocks the call in Claude Code and in Codex
        sys.stderr.write("guard_merge_tool.py failed ({}); the merge is refused. {}\n".format(type(error).__name__, HAND_BACK))
        sys.exit(2)
