# Codex hooks: the guards and the store check

`guard.py` is a Codex `PreToolUse` hook, matcher `Bash`. It sends every shell command a Codex
session runs to [`../claude-code/guard_git.py`](../claude-code/guard_git.py), unchanged, and
denies the command unless the guard passes it. It covers the Codex CLI and a T3-hosted Codex
session, which read the same `~/.codex` but can run different Codex versions (below). The guard
owns the rules:
force-pushes, release-branch pushes, RULE ZERO, and PR merges into a protected base other than
the delegated route's one form. This file only carries the command and reads the verdict.

Codex runs a command when its hook exits 1, times out or prints something Codex cannot read
(measured on 0.169.0); only a denial, or exit 2 with a reason on stderr, blocks. So `guard.py`
turns every outcome but a clean pass into a denial: a guard that denies, exits nonzero, hangs
past 10 s, is missing, or prints an unreadable verdict, and hook input with no command it can
read. A denial's reason begins `awa-guard-codex:`.

## The merge tool guard

`guard_merge.py` is a second `PreToolUse` hook, matcher
`^mcp__.*__pull_request_merge(_[0-9a-f]{12})?$`: any MCP tool named `pull_request_merge`. Codex
names an MCP tool `mcp__<namespace>__<tool>`; the namespace can carry a hash of the environment,
and a name that collides in its namespace gains a `_<12 hex>` suffix. In a T3-hosted session on
0.180.0 the tool was `mcp__t3_code__pull_request_merge`, reachable only through Code Mode's
`exec`, and the hook refused it there. Each refusal ends with `Tool:` and the name Codex gave. It
hands each call to the decision in
[`../claude-code/guard_merge_tool.py`](../claude-code/guard_merge_tool.py), the one Claude Code's
hook makes. That refuses a merge into `develop`, `main` or `master`, and any call that does not
name its repository, number and full head. A merge between feature branches whose PR reads on
github.com with that head passes. Every other outcome, a crash included, exits 2 with a reason on
stderr that begins `awa-guard-codex:`. It refuses that way, not with deny JSON on stdout, because
Codex runs hooks through a login shell: a profile's banner ahead of the JSON would leave stdout
unparsed, which Codex can complete as a pass, while exit 2 with a reason on stderr blocks whatever
stdout holds. The shell guard still answers with JSON. The merge tool entry carries
`onFailure: "block"`, so Codex 0.173.0 or later also blocks the call on a run it counts as
failed: a hook that cannot
start, hangs past its timeout, exits with a code other than 0 or 2, exits 2 with nothing on
stderr, or exits 0 with trimmed stdout that Codex cannot accept as `PreToolUse` output: text that
begins with `{` or `[` and does not parse, or output that parses with a value Codex does not
support. An exit 0 with empty stdout, or plain text Codex ignores, completes as a pass whatever
this field says; valid deny JSON on exit 0 still blocks. This hook's only exit 0 is a pass in
silence. Codex reads that field from 0.173.0 on; an older Codex
loads the entry, ignores the field and runs the call on those failures, as for the shell guard.
A T3-hosted Codex session runs the app-server Codex installs under
`~/.codex/packages/app-server-daemon/`, not the CLI, and the two can differ: 0.180.0 and 0.174.0
here. This entry was reviewed against both. The shell guard's entry predates the option and keeps
its text, so its trust holds. An install from before the matcher changed left an entry under
`mcp__t3_code__pull_request_merge`. It runs the same guard on that one name, so it refuses nothing
the new entry passes; disable it in `/hooks` rather than deleting it, since Codex keys trust by
position and a deletion can leave the new entry untrusted. Check `/hooks` after any edit.

## The store check

[`store_check.py`](../claude-code/store_check.py) runs at `SessionStart` and `Stop`.
It reports new shared inventory without assigning ownership or sending the session back. New
hooks require trust. Run the explicit folder check from the AWA checkout at closeout as described
in [worktree lifecycle](../../procedures/worktree-lifecycle.md#closeout).

## The canary

A hook that Codex does not run blocks nothing, and Codex says nothing about it. So immediately
before every delegated merge, the delivery owner runs `gh pr merge --help` alone, in the session
that will merge. Only a refusal whose reason carries `awa-guard-codex:` counts. Printed help
text is a failure; that, or a missing or ambiguous refusal, stops the merge and sends it to
Brandon. A refusal is evidence for that one merge only.

The merge tool guard has its own canary, run after each install and each Codex upgrade, in a new
T3-hosted Codex session: call `pull_request_merge` with repository
`brandonperfetti/agent-working-agreements`, number `999999999` and `expectedHeadSha`
`awa-canary`. The hook refuses it before any read, with `awa-guard-codex:` and "expectedHeadSha is
not a full lowercase commit", ending with the tool's name. If the hook is not live, the call
reaches T3 for a PR that does not exist and fails there. No merge route uses this tool, so it
needs no canary before a merge.

## Install

From a checkout of the commit to install:

```bash
/usr/bin/python3 hooks/codex/install.py            # copies the files, registers the hooks
/usr/bin/python3 hooks/codex/install.py --dry-run  # says what would change, writes nothing
/usr/bin/python3 hooks/codex/install.py --check    # exit 1 if the installed copy differs
```

The files go to `~/.codex/hooks/awa-guard/`. The installer adds the two guards' entries and the
check's two to `~/.codex/hooks.json`, backed up beside itself first, each when no entry with
exactly that command is there under its event and matcher. It reads the file again just before
replacing it; if another writer changed it in between, it stops with that file untouched, and
you run it again. The check is best effort: a write that lands after that read and before the
rename is not seen. It never removes or rewrites an entry, and it never edits `config.toml`. If
a later version writes a different entry, the old one stays: disable it in `/hooks` rather than
deleting it, then check the new entry is trusted and run its canary again. `--check` reports an
entry with the guard's command and other settings, and a missing one.

**Codex skips each hook until its user trusts it.** After an install that adds entries, Brandon
opens the Codex CLI, runs `/hooks` and trusts them. The installer only appends, so a trusted guard
entry keeps its place and text. Trust is tied to the entry's text and its position in the file,
so an update that changes only the scripts needs no new trust; one that changes or moves the
entry does. The
install counts only once each guard's canary is refused in a new session. `--check` compares bytes
and the entries, and refuses a file Codex would not load: a `timeout` on a `command` or
`mcp_tool` hook, under an event Codex reads, that is not a whole number from 0 to 2^63−1
(2^64−1 under `SessionEnd` and `Interrupt`, which Codex caps at 3 seconds first). It
also refuses a repeated key anywhere in the file, even where Codex accepts one, because a
rewrite would keep only one of them. It checks nothing else of others' hooks and cannot read
trust.

`gh` needs the network. A T3 Codex session runs with full access, so `gh` works there. A Codex
CLI session in its default sandbox refuses the network: run it with full access, or approve the
`gh` call when Codex asks.

## Limits

- It inherits the guard's limits: it stops honest mistakes, not a determined bypass.
- **Codex fails open where this file cannot answer.** The command runs when `guard.py` cannot
  start (no `/usr/bin/python3`, a login shell that fails), when Codex stops it at the entry's
  30 s timeout, or when the hook is untrusted, disabled, or switched off with `features.hooks`.
  The canary detects a hook that is not live. It does not detect a single failed run. A managed
  hook in `/etc/codex/requirements.toml` cannot be switched off by the user and needs no trust;
  it is the stronger option if this proves too weak.
- The merge tool guard inherits `guard_merge_tool.py`'s limits. The host T3 merges on is not
  seen: T3 takes it from the project's forge remote or a uniquely matching linked PR, and the hook
  reads github.com, so a PR on another forge with the same repository name, number and head is
  passed here and merged there. A merge queue can queue a merge without `auto`, and a retarget
  after the read is missed.
  It reads the PR with `gh` over the network, so a read that fails or takes longer than 6 s
  denies the merge. It matches any MCP server's `pull_request_merge`, so another server's tool of
  that name meets the same rule; a T3 tool renamed to anything else is not seen, nor is a name
  Codex shortens to fit 128 characters. It sees what Codex's model calls, directly, after a tool
  search or from Code Mode; an MCP call the app-server's client makes itself is not a model
  call and reaches no hook.
- Only shell commands and MCP tools named `pull_request_merge`, T3's included, are checked. A
  merge through a tool of another name, such as GitHub's `merge_pull_request` or a Kody
  `execute`, is not seen here, and is no route: see below.
- Another Codex hook that rewrites a call (`updatedInput`) is applied after these have read the
  original, so a rewritten command, or rewritten merge tool arguments, is not checked. A hook
  matching either tool must leave its input as it is.
- Input typed into a command that is already running (`write_stdin`) is not checked again.
- The ChatGPT desktop app's Codex was not measured.

## Why the shell form is the only route

A merge through GitHub's MCP tool or the REST API was considered and rejected (Brandon,
2026-11-17). Its arguments can carry the expected head and the merge method. They cannot carry
the author email: neither `merge_pull_request` nor `PUT /pulls/{n}/merge` takes one, so GitHub
chooses the merge commit's author address, and RULE ZERO needs it to be
`brandon@brandonperfetti.com`, exactly. `gh pr merge --author-email` sets it. A Kody `execute`
is arbitrary code, which no hook can read word for word. An API route would also need a second
decision engine beside `guard_git.py`.

## Tests

```bash
/usr/bin/python3 -m unittest discover -s hooks/codex
```
