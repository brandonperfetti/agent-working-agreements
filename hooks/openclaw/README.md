# OpenClaw relay for `guard_git.py`

`awa-guard-git` is an OpenClaw plugin. It sends every shell command an OpenClaw agent runs
to [`../claude-code/guard_git.py`](../claude-code/guard_git.py), unchanged, through
OpenClaw's `before_tool_call` hook. That covers OpenClaw's own `exec` tool and the Codex-native
shell relayed to the hook. A Code Mode cell is not read as a command: each tool it calls
re-enters the hook as its own call. The guard owns the rules: force-pushes, release-branch pushes, RULE
ZERO, and PR merges into a protected base other than the delegated route's one form. The relay
only carries the command and reads the verdict.

The relay blocks the call unless the guard exits 0 with nothing on stdout. A denial, a nonzero
exit, unreadable output, a missing guard, a timeout and a shell call whose command it cannot read
all block. It also blocks any non-text tool whose parameters name GitHub and a merge, such as an
MCP `execute` or a merge-named tool, because no API call is an equivalent route; any `process`
input to a running shell session that names `git` or `gh`, keys and hex bytes included; and an
`exec` whose own `env` sets a variable that changes git or gh (`GIT_*`, `GH_*`, `GITHUB_*`,
`PATH`, `HOME` and the like), which the guard would not see: put those in the command.

Text is not a merge where the relay knows what the whole call does (#334). A text tool is known by
name; `openclawsessions_send`, as a Codex-harness turn reports it, is one, and so is `sessions_yield`.
Two OpenClaw tools carry prose beside fields that act. In `automations` (also called `cron`), the
plan's `names`, a job's `name`, `displayName` and `description`, and its payload `message` or
`text` are labels and a prompt for a later turn whose own calls are hooked; its `argv`, `command`
or `script` still count, and a job sent as a string counts whole. In `github_publish`, the title,
body and evidence fields are prose; `action` still counts, so its `merge` is refused. These and
`sessions_yield` are also known under the `openclaw`, `openclaw__` and `openclaw_direct` prefixes;
a shell or session tool under `openclaw_direct` is not, so it stays a non-shell tool. A
code-running tool is
not: the relay reads no JavaScript, so it knows three Kody `execute` calls, compared character
for character. Any other code, or the same code with anything added, keeps the rule above, and
so does a content tool the relay does not know.

The first two ask the CMS to save a draft: `draft:true` is fixed in their code, and they have no
publish option. What the CMS does with the save, its hooks included, is the CMS's. Each goes
through `mcp__kody_local_celld__execute`, and is known under that name alone, with exactly one of
these as its `code`. The first saves an article's content, and its `params` are exactly
`{id, content}`:

```js
import {kody} from 'kody:runtime';export default async(p)=>await kody.mcp['bp-portfolio-production-cms'].updatePosts({id:p.id,draft:true,content:p.content})
```

The second saves a project's case study, also with `_status:'draft'` and no lock override fixed in
its code, and its `params` are exactly `{id, caseStudy}` (Brandon, 2026-12-19):

```js
import {kody} from 'kody:runtime';export default async(p)=>await kody.mcp['bp-portfolio-production-cms'].updateProjects({id:p.id,caseStudy:p.caseStudy,draft:true,_status:'draft',depth:0,overrideLock:false})
```

In both, `id` is an integer and the text an object, which the module only passes on.

The third inserts text at the start of one Google Doc, as meeting notes are written (refused
2026-12-18; Brandon, 2026-12-21). Its `params` are exactly `{id, text}`: `id` is the document's id,
letters, digits, `_` and `-` only, and `text` is a string. It is also known as
`kody-local-celld__execute`, the name a Code Mode cell's `MCP.kodyLocalCelld.execute` reports. It
writes and returns; a read-back is its own call:

```js
import {batchUpdateDocument} from 'kody:@brandonperfetti/google/docs';export default async(p)=>await batchUpdateDocument({documentId:p.id,requests:[{insertText:{location:{index:1},text:p.text}}]})
```

A known call may also carry `idempotencyKey` and `responseLimit`, and no other parameter. A new
destination is a reviewed change to `relay.mjs`.

The guard reads the checkout from the call's absolute `workdir` (or `cwd`). The hook is not told
the session's default directory, so a call without one is checked outside any repository: a
command that needs the checkout, such as a push, is then refused. Give `exec` an absolute
`workdir`, or `cd` to an absolute path in the command.

A plugin that is not loaded blocks nothing. So immediately before every delegated merge, the
delivery owner runs the canary `gh pr merge --help` alone, through the tool the merge will use.
Only a refusal whose reason carries `awa-guard-git:` counts. Printed help text is a failure; that,
or a missing or ambiguous refusal, stops the merge and sends it to Brandon. A refusal is evidence
for that one merge only: it never carries across a handoff, a change of tool, or a runtime or
config change.

The merge route is an OpenClaw-runtime turn's Code Mode `exec`, a claude-cli turn's
`mcp__openclaw__exec`, or a Codex-harness turn's `gateway_exec`; the first two were qualified on
OpenClaw 2026.11.1 on 2026-11-16, `gateway_exec` on 2026-11-17. `gateway_exec` runs on the
Gateway host, outside Codex's sandbox, so `gh` reaches GitHub there with no sandbox or approval
change. Codex reports that tool to the hook as `openclawgateway_exec` and the bridge then calls
it as `gateway_exec`; the relay reads both as the shell tool, so each call is checked twice. A
Codex-harness turn's native shell is never the merge tool: Codex's sandbox refuses `gh` there
and its approval reviewer refused the escalation. It still does the lane's ordinary git work.

A delivery owner whose Codex-harness turn has no `gateway_exec` may make the merge step from a
qualified turn: one of the three above, through its named tool. That turn runs its own canary
through that tool, immediately before the merge. It re-reads the PR and confirms the head equals
the accepted head and the base is `develop`. It meets every condition of the route
([Base merges](../../procedures/review-findings.md#base-merges)), among them routine accepted
work, the one form and no open `route-suspended` issue. Where no qualified turn is available, its
canary fails or a condition of the route cannot be met, the merge goes to Brandon.

## Install

From a checkout of the commit to install:

```bash
node hooks/openclaw/install.mjs                 # copies the plugin, relay.mjs and guard_git.py
node hooks/openclaw/install.mjs --print-patch   # the config patch that loads it
node hooks/openclaw/install.mjs --check         # bytes match, and OpenClaw lists it enabled
```

`--check` and `--print-patch` run `~/.openclaw/bin/openclaw`; where that CLI is not the running
Gateway's, name the Gateway's with `--openclaw-bin PATH` or `OPENCLAW_BIN` (the flag wins).

The files go to `~/.openclaw/hooks/awa-guard/`. The installer never edits OpenClaw's config.
The OpenClaw control-plane owner applies the patch (`plugins.allow`, `plugins.load.paths`,
`plugins.entries`) with `openclaw config patch`. Plugin config reloads without a Gateway restart.
Apply it, reload an edited plugin, or re-enable a disabled one at a quiet moment. The change counts
only once the canary is refused with `awa-guard-git:`. If it is not, restart the Gateway: a patch
can persist without reaching the running Gateway, and a second patch then finds nothing to apply.
At the first apply, no guard ran for about three seconds.
The plugin attempts to log blocked calls and guard-checked shell decisions to
`~/.openclaw/logs/awa-guard-git.jsonl` (created with mode `0600`). Logging is best-effort
operational evidence, separate from enforcement: a missing or unwritable parent can leave no
event. The logger creates no parent directories, and a write failure leaves the allow/block
decision unchanged. Each event that is written has only:

- `at`: a locally generated ISO timestamp; `block`: a boolean.
- `tool`: `shell`, `session`, `text` or `unknown`.
- `route`: `guard`, `code-mode`, `shell`, `session`, `text`, `other` or `unknown`.
- `reason`: `allowed`, `guard-error`, `guard-exit`, `guard-denied`, `guard-unreadable`,
  `command-unreadable`, `exec-env`, `shell-command-missing`, `session-input`, `non-shell-merge`
  or `unknown`.

Classifications come from fixed decision branches and allowlists; arbitrary values become
`unknown`. Commands, parameters, environment payloads, guard reason text, context and identifiers
are never persisted in this log. The guard still receives the original command and directory;
its user-facing block reason is unchanged. Qualification commands, outputs and head bindings
belong in separate evidence receipts: a metadata event alone does not prove the route command.

An unset or empty `plugins.allow` is unrestricted, and the printed patch leaves it so.

## Limits

- It inherits the guard's limits: it stops honest mistakes, not a determined bypass.
- Another plugin that rewrites a tool's parameters after this hook has read them is not seen.
  Codex-native calls cannot be rewritten at all.
- Code Mode's default Node executor is not a security boundary, so guest code that reaches
  the host directly instead of through a tool is not seen.
- A command that a file tool writes into a script, and the shell then runs by name, is
  checked by name only.
- Session input split across several `process` calls, so that no one call names `git` or `gh`,
  is not seen.
- An ACP child (`sessions_spawn` with `runtime: "acp"`) is an outside harness whose tool calls
  never reach this hook; only its brief is checked, and a later `sessions_send` to it is not. Its
  merges are its own client's, never this route's.
- A code-running tool's other code is judged by its words, not by what it does. The relay does not
  pin Kody's CMS connection or its Google package, so a change to what a known content write calls
  is not seen.
- A merge through GitHub's MCP tool, the REST API or a Kody `execute` is no route, and stays
  none. The relay refuses the ones it can see, which a `curl` to the API is not:
  [why the shell form is the only route](../codex/README.md#why-the-shell-form-is-the-only-route).

## Tests

```bash
node --test hooks/openclaw/relay.test.mjs
```
