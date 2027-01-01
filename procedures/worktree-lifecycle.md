# Worktree placement and retirement

**Trigger:** Creating, adopting, moving or retiring a worktree; delivery closeout after integration.

**Owner:** The delivery owner; the orchestrator reconciles active lanes and retained dependencies.

**Implements:** A4 isolation, A6 placement and B2 reviewed integration; no new merge authority.

**Stop:** Retain the affected tree when ownership, local content, integration or recovery is unknown.
Independent work continues under B2.

This procedure carries mechanics for a rule in
[`../AGENT-WORKING-AGREEMENTS.md`](../AGENT-WORKING-AGREEMENTS.md); it never overrides Parts A–B,
and a rule here that contradicts one there is the rule that is wrong.

## Placement

On each Sans Faux execution machine, prefer `$AGENT_ROOT/.worktrees/`. Main checkouts remain
under the agent root; receipts remain under `_agent/`. Off-fleet, use the client's supported
location and record it. Scratch clones are separate from worktree lifecycle.

| Manager | Preferred namespace | Lifecycle route |
| --- | --- | --- |
| Plain Git / shell lanes | `manual/<repo>/<task>` | Git worktree creation and non-forced removal |
| T3 | `t3/`, then native layout | Native worktree creation, ownership and cleanup |
| OpenClaw | `openclaw/`, then native layout | Managed worktrees; [lossless removal](openclaw/managed-worktrees.md) |
| Codex desktop | `codex/`, if supported | Native create/archive; retain its native root when customization is unavailable |

Set a custom root only through a supported manager setting, scoped to the intended machine.
Record an unsupported-location exception rather than bypassing a manager. Existing trees keep
registered paths while work finishes; a root-setting change is not a migration. Avoid overlapping
manager roots. A manager cleans only its own inventory, never a sibling namespace; the
[checked sweeper](#checked-sweeper) is the one shared route.

Before creating another tree, reuse a suitable idle one only after its earlier owner and local
state are reconciled. Record manager, repository, absolute path, branch, base and delivery owner
in the existing handoff or task receipt. Native session cwd must agree with that recorded tree.

## Closeout

1. At lane integration, check whether the lane's review/recovery dependencies have ended. After
   the feature PR merges into `develop`, do the same for its delivery tree. Retain a tree with
   `git worktree lock --reason` naming reason, owner and next review point; age alone is
   insufficient.
2. Recheck Git and manager inventories, current PR/integration evidence and active session/process
   ownership. Preserve main/base, locked and manager-protected trees. Verify the entire branch
   tip is integrated into the intended target, including any commits after the PR's reviewed head.
   If ancestry is inconclusive after squash/rebase, retain it pending an explicit equivalence
   disposition; a merged PR alone does not prove all local work was included.
3. Inspect tracked, untracked **and ignored** content. Preserve unique source, `.env`/configuration,
   local evidence and other needed files in an appropriate private recovery location before any
   disposal, and identify rebuildable dependencies and build caches separately (clean status does
   not classify them): written proof goes beside its report, builds are cited. Your own `_agent/`
   folder passes the explicit closeout check (#326). From the AWA checkout, run
   `/usr/bin/python3 hooks/claude-code/store_check.py check --under <folder>`. This checks
   the folder's findings; the whole-store check applies the size cap to each top-level tree.
   Use a relative or ordinary absolute folder path. Special filesystem aliases such as macOS
   file-ID paths are outside the check’s coverage.
   Keep existing client checks, including OpenClaw's empty
   ignored-inclusive status requirement, until their prerequisites are satisfied.
4. Use the owning manager's recoverable archive/lossless removal, or non-forced Git removal for
   an unmanaged tree or, by the [checked sweeper](#checked-sweeper) only, a T3 tree. Preserve
   needed ignored files separately when the snapshot excludes them.
   Check the operation's result and inventory; a refused removal means retain and report.
   Delete a local branch only after successful retirement and reachability-based integration
   checks, using `git branch -d`; retain and report it if that refuses. A squash or rebase
   equivalence disposition alone does not permit branch deletion. Keep remote branches and
   unrelated snapshots outside this cleanup action.

For automatic cleanup, verify actual retention, local-file protection and active-owner behavior
before enabling it. Protect unique ignored content; default-branch heuristics may differ from
feature-to-`develop` integration. Native managers retain their own recovery semantics.

## Checked sweeper

One scheduled sweeper, on the machine and repositories the owner names, may retire trees in the
plain-Git and T3 namespaces that closeout left behind; T3's native cleanup keeps them (#362), so
for T3 trees it is the Git-removal exception in Closeout step 4. It removes a tree only when all
five checks hold, each rechecked just before that tree's removal:

1. Its tip is reachable from the remote integration target, fetched in that run.
2. Tracked and untracked status is empty, no file is marked assume-unchanged or skip-worktree, it
   has no worktree configuration, no submodule, other checkout or registered worktree lies inside
   it, and every ignored file is a known rebuildable output. Dependencies count as rebuildable: a
   file inside `node_modules` passes unless it changed more than a second after that folder's
   last install.
3. No commit in its history, its own HEAD reflog or its per-worktree refs is missing from both
   that target and its upstream branch on the same remote, fetched in that run.
4. No process has a file or working directory open inside it, no resource lease is held or
   queued, and no active or unsettled T3 thread is bound to it, to a folder inside it or to one
   containing it.
5. Nothing in it changed in the last 24 hours.

An input it cannot read keeps every tree not yet removed. It leaves main, base, locked,
manager-protected and OpenClaw-managed trees alone and keeps their branches. It fetches into a
repository of its own and only reads the owner's. It removes with non-forced `git worktree remove`,
and a removal Git refuses stops the run. It then checks again and re-adds the tree at its path on
its branch if a binding or process appeared. The owner accepts two residuals by enabling removal:
what was written or configured there, or a thread or process that entered, in the seconds between
the last check and the removal; and a hand-written file of an artifact type in a build-output
folder, or a hand edit inside `node_modules` made before or within a second of its last install,
which counts as rebuildable. It reports
each tree it kept with the check it failed, and a registration whose folder is gone without pruning
it. It stays report-only until this section has merged, the owner has read a week of its reports,
trees retained before it are locked, and the owner enables removal. Force removal, pruning, raw
directory deletion and any other sweeper stay outside this procedure.
