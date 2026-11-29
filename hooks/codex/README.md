# Codex hooks: the guard and the store check

`guard.py` is a Codex `PreToolUse` hook, matcher `Bash`. It sends every shell command a Codex
session runs to [`../claude-code/guard_git.py`](../claude-code/guard_git.py), unchanged, and
denies the command unless the guard passes it. It covers the Codex CLI and a T3-hosted Codex
session, which run the same binary against the same `~/.codex`. The guard owns the rules:
force-pushes, release-branch pushes, RULE ZERO, and PR merges into a protected base other than
the delegated route's one form. This file only carries the command and reads the verdict.

Codex runs a command when its hook exits 1, times out or prints something Codex cannot read
(measured on 0.169.0); only a denial, or exit 2 with a reason on stderr, blocks. So `guard.py`
turns every outcome but a clean pass into a denial: a guard that denies, exits nonzero, hangs
past 10 s, is missing, or prints an unreadable verdict, and hook input with no command it can
read. A denial's reason begins `awa-guard-codex:`.

## The store check

[`../claude-code/store_check.py`](../claude-code/README.md) runs under `SessionStart`,
`PostToolUse` and `Stop`. A successful `apply_patch` result can identify a new finding at the
exact file it wrote. Shell additions appear as inventory and take the explicit folder check at
closeout. The store check denies no tool command: its command ends in `|| true`, because Codex
reads a missing script's exit 2 as a denial. New hooks require trust. Independently run the
folder check from the AWA checkout at closeout as described in
[worktree lifecycle](../../procedures/worktree-lifecycle.md#closeout).

## The canary

A hook that Codex does not run blocks nothing, and Codex says nothing about it. So immediately
before every delegated merge, the delivery owner runs `gh pr merge --help` alone, in the session
that will merge. Only a refusal whose reason carries `awa-guard-codex:` counts. Printed help
text is a failure; that, or a missing or ambiguous refusal, stops the merge and sends it to
Brandon. A refusal is evidence for that one merge only.

## Install

From a checkout of the commit to install:

```bash
/usr/bin/python3 hooks/codex/install.py            # copies the files, registers the hooks
/usr/bin/python3 hooks/codex/install.py --dry-run  # says what would change, writes nothing
/usr/bin/python3 hooks/codex/install.py --check    # exit 1 if the installed copy differs
```

The files go to `~/.codex/hooks/awa-guard/`. The installer adds the guard's entry and the
check's four to `~/.codex/hooks.json`, backed up beside itself first, each when no entry with
exactly that command is there under its event and matcher. It reads the file again just before
replacing it; if another writer changed it in between, it stops with that file untouched, and
you run it again. The check is best effort: a write that lands after that read and before the
rename is not seen. It never removes or rewrites an entry, and it never edits `config.toml`. If
a later version writes a different entry, remove the old one by hand: `--check` reports an entry
with the guard's command and other settings, and a missing one.

**Codex skips each hook until its user trusts it.** After an install that adds entries, Brandon
opens the Codex CLI, runs `/hooks` and trusts them. The installer only appends, so a trusted guard
entry keeps its place and text. Trust is tied to the entry's text, so an update
that changes only the scripts needs no new trust; one that changes the entry does. The
install counts only once the canary is refused in a new session. `--check` compares bytes and
the entry; it cannot read trust.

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
- Only shell commands are checked. A merge through an MCP tool, such as GitHub's
  `merge_pull_request` or a Kody `execute`, is not seen here, and is no route: see below.
- Another Codex hook that rewrites a command (`updatedInput`) is applied after this one has read
  the original, so the rewritten command is not checked.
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
