#!/usr/bin/python3
"""PreToolUse guard for T3's `pull_request_merge` tool: no merge into a protected base.

guard_git.py reads shell commands only, so a merge made through this tool never reached it. On
2026-12-28 an unattended worker merged into develop and into master of a disposable fixture with
it. The profile names no MCP tool as a merge route, so here a merge into develop, main or master
is refused. A merge between feature, wave, lane or hotfix branches passes, as it does through
`gh`, when the hook can tell it reads the PR the tool will merge.

T3 fills an omitted number from the thread's branch and an omitted repository from the thread's
project, neither of which the hook can see. So a call passes only when it names its repository
and number, runs on this machine, and gives the full head commit: the hook reads that PR on
github.com with `gh pr view` and requires the head it reads to be the `expectedHeadSha` the tool
itself enforces on its own target. A call that asks for an auto-merge or a stack merge is refused.

Its limits. T3 takes the host from its project's forge remote or, where the project has none,
from a linked PR that uniquely matches the call; the hook sees neither. So a PR on another forge
with the same repository name, number and head as one on github.com is read there and merged
elsewhere. A base with a merge queue can queue the merge without `auto`, and a retarget between
the read and the landing is not seen, as for `gh` in guard_git.py.

It adds no route and decides no eligibility. Every outcome but a clean pass is a denial: an input
or an answer it cannot read, a failed or slow read, a crash (exit 2).
"""
import json
import re
import subprocess
import sys

PROTECTED_BASES = {"develop", "main", "master"}  # as guard_git.py; test_guard_merge_tool.py holds them equal
HOST = "github.com"  # named on every read, so gh's own host settings never choose another
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+")
FULL_SHA = re.compile(r"[0-9a-f]{40}")
NAME_IT = "Name the PR in full: repository as owner/name, number, and the full head commit as expectedHeadSha."
HAND_BACK = (
    "Only Brandon merges into main or master, and into develop the one route is the delegated "
    "gh form (procedures/review-findings.md, Base merges). Hand it back rather than routing "
    "around this."
)


def read_pr(number, repository, timeout=6):
    """(base branch, head commit) of the PR on github.com as `gh pr view` reports them, or None when the read
    fails or its answer is anything but one JSON object carrying both as text."""
    args = ["gh", "pr", "view", str(number), "--repo", HOST + "/" + repository, "--json", "baseRefName,headRefOid"]
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            return None
        answer = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(answer, dict) or set(answer) != {"baseRefName", "headRefOid"}:
        return None
    base, head = answer["baseRefName"], answer["headRefOid"]
    if not (isinstance(base, str) and base and base == base.strip() and isinstance(head, str)):
        return None
    return base, head


def decide(payload, read=read_pr):
    """(reason, advice) for a denial, or None when the PR read is the one named, its head is the
    one the tool will require, and its base is not protected."""
    tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
    if not isinstance(tool_input, dict):
        return "a merge tool call whose input could not be read", HAND_BACK
    if tool_input.get("auto") not in (None, False):
        return "a call that asks for an auto-merge, whose base can change before it lands", HAND_BACK
    if tool_input.get("stack") not in (None, False):
        return "a stack merge, whose lower layers are not read", "Merge one layer at a time. " + NAME_IT
    if tool_input.get("environmentId") is not None:
        return "a PR merge on another machine, which this hook cannot read", "Run it from a session on that machine."
    number, repository, head = tool_input.get("number"), tool_input.get("repository"), tool_input.get("expectedHeadSha")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        return "a PR merge that does not name its number", NAME_IT
    if not (isinstance(repository, str) and REPOSITORY.fullmatch(repository)):
        return "a PR merge that does not name its repository as owner/name", NAME_IT
    if not (isinstance(head, str) and FULL_SHA.fullmatch(head)):
        return "a PR merge whose expectedHeadSha is not a full lowercase commit", NAME_IT
    answer = read(number, repository)
    if answer is None:
        return "a PR merge whose base branch could not be read", HAND_BACK
    base, read_head = answer
    if read_head != head:
        return "a PR merge whose expectedHeadSha is not the head of the PR this hook read", "Read the PR again and pass its current head."
    if base in PROTECTED_BASES:
        return "a PR merge into {} through T3's merge tool".format(base), HAND_BACK
    return None


def main():
    """Read the PreToolUse payload from stdin and print a deny decision unless the merge passes."""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = None
    denial = decide(payload)
    if denial is not None:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "Blocked by ~/.claude/hooks/guard_merge_tool.py: this is {}. {}".format(*denial),
        }}))


if __name__ == "__main__":
    try:
        main()
    except BaseException as error:  # exit 2 with a reason blocks the call in Claude Code and in Codex
        sys.stderr.write("guard_merge_tool.py failed ({}); the merge is refused. {}\n".format(type(error).__name__, HAND_BACK))
        sys.exit(2)
