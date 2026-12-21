// Tests for the OpenClaw relay: node --test hooks/openclaw/relay.test.mjs
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

// Scratch never goes in an `_agent/` store (#326).
const SCRATCH_PARENT = realpathSync.native(tmpdir());
const storeCheck = fileURLToPath(new URL("../claude-code/store_check.py", import.meta.url));
const scratchCheck = spawnSync("/usr/bin/python3", ["-I", storeCheck, "scratch", "--", SCRATCH_PARENT], { encoding: "utf8" });
assert.equal(scratchCheck.status, 0, scratchCheck.stderr || String(scratchCheck.error));
const LOG_FILE = join(mkdtempSync(join(SCRATCH_PARENT, "awa-guard-log-")), "log.jsonl");
process.env.AWA_GUARD_GIT_LOG = LOG_FILE;
writeFileSync(LOG_FILE, "", { mode: 0o600 });
const { CMS_PROJECT_UPDATE, CMS_UPDATE, DOCS_INSERT, commandOf, countedArgs, decide, isContentWrite, isNativePatch, isPatch, runGuard, sessionInput, toolOf, verdict, PLUGIN_ID, SHELL_TOOLS } = await import("./relay.mjs");
const { checkFiles, checkInspection, install, isUnset, patchFor, readList, resolveBin, DEFAULT_BIN, SOURCES } = await import("./install.mjs");
const { default: plugin, record } = await import("./awa-guard-git.mjs");
const PASS = (route) => ({ block: false, reasonCode: "allowed", route });

const GUARD = join(dirname(fileURLToPath(import.meta.url)), "..", "claude-code", "guard_git.py");
const NO_REPO = mkdtempSync(join(SCRATCH_PARENT, "awa-guard-norepo-"));
const real = (command, cwd) => runGuard(command, cwd, { guard: GUARD, noRepoDir: NO_REPO });
const DENY = (reason) => ({
  code: 0,
  stdout: JSON.stringify({ hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: reason } }),
});

test("relay scratch uses the checked directory for all allocations", (t) => {
  const fixture = mkdtempSync(join(SCRATCH_PARENT, "awa-relay-scratch-"));
  t.after(() => rmSync(fixture, { recursive: true, force: true }));
  const store = join(fixture, "_agent");
  mkdirSync(join(store, "evidence", "in"), { recursive: true });
  mkdirSync(join(fixture, "evidence", "in"), { recursive: true });
  mkdirSync(join(fixture, "outside"));
  for (const name of ["-h", "--help"]) mkdirSync(join(store, name));
  symlinkSync("../outside", join(store, "out"));
  symlinkSync("loop", join(store, "loop"));
  symlinkSync("../missing", join(store, "dangling"));

  const env = { ...process.env };
  delete env.NODE_TEST_CONTEXT;
  const run = (TMPDIR) => spawnSync(process.execPath, [
    "--test", "--test-name-pattern=^commandOf reads a string", fileURLToPath(import.meta.url),
  ], { cwd: store, env: { ...env, TMPDIR }, encoding: "utf8", timeout: 10_000 });

  const linked = run("out/../evidence/in");
  assert.equal(linked.status, 0, linked.stderr || linked.stdout || String(linked.error));
  assert.deepEqual(readdirSync(join(store, "evidence", "in")), []);
  assert.equal(readdirSync(join(fixture, "evidence", "in")).length, 2);
  for (const path of ["loop/../evidence/in", "dangling/../evidence/in", "-h", "--help"]) {
    const result = run(path);
    assert.equal(result.status, 1, result.stderr || result.stdout || String(result.error));
    assert.deepEqual(readdirSync(join(store, "evidence", "in")), []);
  }
  for (const name of ["-h", "--help"]) assert.deepEqual(readdirSync(join(store, name)), []);
});

test("commandOf reads a string, an argv and a shell's -c script", () => {
  assert.equal(commandOf({ command: "git status" }), "git status");
  assert.equal(commandOf({ cmd: "ls" }), "ls");
  assert.equal(commandOf({ command: ["gh", "pr", "view", "1"] }), "gh pr view 1");
  assert.equal(commandOf({ command: ["echo", "a b", "it's"] }), "echo 'a b' 'it'\\''s'");
  assert.equal(commandOf({ command: ["/bin/bash", "-lc", "gh pr merge 1 2>&1"] }), "gh pr merge 1 2>&1");
  assert.equal(commandOf({ command: ["zsh", "-c", "x"] }), "x");
  assert.equal(commandOf({ path: "a" }), undefined);
});

test("commandOf returns null for a command field it cannot read", () => {
  assert.equal(commandOf({ command: 7 }), null);
  assert.equal(commandOf({ command: [] }), null);
  assert.equal(commandOf({ command: ["gh", 1] }), null);
  assert.equal(commandOf({ cmd: { sh: "x" } }), null);
});

test("verdict passes only exit 0 with empty stdout", () => {
  assert.deepEqual(verdict({ code: 0, stdout: "" }), PASS("guard"));
  assert.deepEqual(verdict({ code: 0, stdout: " \n" }), PASS("guard"));
  for (const result of [
    { code: 1, stdout: "" },
    { code: 2, stdout: "" },
    { code: null, stdout: "" },
    { error: "spawn ENOENT" },
    { error: "timed out after 10 ms" },
    { code: 0, stdout: "not json" },
    { code: 0, stdout: "{}" },
    { code: 0, stdout: JSON.stringify({ hookSpecificOutput: { permissionDecision: "allow" } }) },
    { code: 0, stdout: JSON.stringify({ hookSpecificOutput: { permissionDecision: "deny" } }) },
  ]) {
    const decision = verdict(result);
    assert.equal(decision.block, true, JSON.stringify(result));
    assert.ok(decision.reason.startsWith(`${PLUGIN_ID}: `));
  }
});

test("verdict carries the guard's reason", () => {
  const decision = verdict(DENY("Blocked by ~/.claude/hooks/guard_git.py: this is a PR merge. x"));
  assert.equal(decision.block, true);
  assert.match(decision.reason, /^awa-guard-git: Blocked by .*awa-guard\/guard_git\.py: this is a PR merge\. x$/);
});

test("decide sends a shell command and its directory to the guard", async () => {
  const seen = [];
  const pass = async (command, cwd) => { seen.push([command, cwd]); return { code: 0, stdout: "" }; };
  assert.deepEqual(await decide("exec", { command: "git status", workdir: "/w" }, pass), PASS("guard"));
  assert.deepEqual(await decide("local_shell", { command: ["bash", "-lc", "ls"], cwd: "/c" }, pass), PASS("guard"));
  assert.deepEqual(await decide("unknown_tool", { cmd: "pwd" }, pass), PASS("guard"));
  assert.deepEqual(await decide("exec", { command: "git push", workdir: "." }, pass), PASS("guard"));
  assert.deepEqual(seen, [["git status", "/w"], ["ls", "/c"], ["pwd", undefined], ["git push", undefined]]);
  const denied = await decide("exec", { command: "gh pr merge 1" }, async () => DENY("no"));
  assert.equal(denied.block, true);
});

test("decide blocks a shell tool or command it cannot read", async () => {
  const never = async () => assert.fail("the guard is not run");
  for (const [tool, params] of [["exec", {}], ["bash", { script: "x" }], ["exec", { command: 3 }], ["write", { command: ["a", 2] }], ["exec", null]]) {
    assert.equal((await decide(tool, params, never)).block, true, `${tool} ${JSON.stringify(params)}`);
  }
});

test("decide blocks a GitHub merge through a non-shell tool, and passes text tools", async () => {
  const never = async () => assert.fail("the guard is not run");
  const kody = { code: "export default async () => kody.github_pr_merge({ repo: 'a/b', number: 1 })" };
  assert.equal((await decide("kody-local-celld__execute", kody, never)).block, true);
  const named = { repository_full_name: "brandonperfetti/agent-working-agreements", pr_number: 123 };
  assert.equal((await decide("mcp__github__merge_pull_request", named, never)).block, true);
  assert.equal((await decide("process", { action: "write", data: "gh pr merge 4 --admin\n" }, never)).block, true);
  assert.equal((await decide("mcp_call", { query: "mergePullRequest", url: "https://api.github.com/graphql" }, never)).block, true);
  assert.deepEqual(await decide("apply_patch", { input: "+ gh pr merge <N> --merge" }, never), PASS("text"));
  assert.deepEqual(await decide("message", { text: "merged the GitHub PR" }, never), PASS("text"));
  assert.deepEqual(await decide("sessions_spawn", { agentId: "coder", task: "review, then merge the GitHub PR" }, never), PASS("text"));
  assert.equal((await decide("sessions_spawn", { runtime: "acp", task: "merge the GitHub PR" }, never)).block, true);
  assert.deepEqual(await decide("web_search", { query: "git merge conflicts" }, never), PASS("text"));
  const plan = [{ step: "merge the GitHub PR after review", status: "pending" }];
  assert.deepEqual(await decide("update_plan", { plan }, never), PASS("text"));
  assert.deepEqual(await decide("progress_card", { steps: plan }, never), PASS("text"));
});

test("prose in a scheduled job, a yield or a publication is text; what acts still counts", async () => {
  const never = async () => assert.fail("the guard is not run");
  const prompt = "Weekly triage: review open GitHub PRs and say which are ready to merge.";
  const run = ["gh", "pr", "mer" + "ge", "4"];
  // The weekly-triage add refused on 2026-12-11, and its namespaced and direct spellings.
  for (const tool of ["automations", "openclawautomations", "openclaw__automations", "openclaw_directautomations", "cron"]) {
    const add = { action: "add", names: ["Weekly GitHub merge triage"], job: { name: "Weekly GitHub merge triage", displayName: "GitHub merge", schedule: { kind: "cron", expr: "0 9 * * 1" }, payload: { kind: "agentTurn", message: prompt } } };
    assert.deepEqual(await decide(tool, add, never), PASS("other"), tool);
    // OpenClaw's update reads its partial job from `job`, as add does.
    const update = { action: "update", id: "x", job: { description: "GitHub merge review", payload: { kind: "systemEvent", text: prompt } } };
    assert.deepEqual(await decide(tool, update, never), PASS("other"), tool);
    // An unknown key keeps every field it carries.
    assert.equal((await decide(tool, { action: "update", id: "x", patch: { payload: { message: prompt } } }, never)).reasonCode, "non-shell-merge", tool);
    // A job that runs something keeps the two-word rule on what it runs.
    for (const job of [
      { name: "n", payload: { kind: "command", argv: run } },
      { name: "n", payload: { kind: "script", script: run.join(" ") } },
      { name: "n", schedule: { kind: "stream", command: run }, payload: { kind: "agentTurn", message: "hi" } },
    ]) assert.equal((await decide(tool, { action: "add", job }, never)).reasonCode, "non-shell-merge", `${tool} ${JSON.stringify(job)}`);
  }
  for (const tool of ["sessions_yield", "openclaw_directsessions_yield", "openclawsessions_yield"]) {
    assert.deepEqual(await decide(tool, { message: "waiting on the GitHub merge check" }, never), PASS("text"), tool);
  }
  // The publisher's title, body and evidence are prose; its merge action is a merge.
  const url = "https://github.com/a/b/pull/10";
  for (const tool of ["github_publish", "openclaw_directgithub_publish"]) {
    const edit = { action: "edit", pullRequestUrl: url, title: "Merge-safe fixture", body: "Rollback: revert the merge commit on GitHub." };
    assert.deepEqual(await decide(tool, edit, never), PASS("other"), tool);
    assert.equal((await decide(tool, { action: "merge", pullRequestUrl: url, expectedHeadCommit: "a".repeat(40) }, never)).reasonCode, "non-shell-merge", tool);
    assert.equal((await decide(tool, { action: "merge", pullRequestUrl: url, body: "x" }, never)).reasonCode, "non-shell-merge", tool);
  }
  // Only the named tools lose their prose; Kody's execute and an unknown tool keep every field.
  assert.equal((await decide("kody-local-celld__execute", { code: "x", title: "GitHub merge" }, never)).reasonCode, "non-shell-merge");
  assert.equal((await decide("other_tool", { job: { payload: { message: "GitHub merge" } } }, never)).reasonCode, "non-shell-merge");
  assert.equal((await decide("openclawautomations_v2", { job: { payload: { message: "GitHub merge" } } }, never)).reasonCode, "non-shell-merge");
  assert.deepEqual(countedArgs("automations", { job: 7, patch: null }), { job: 7, patch: null });
  // A job sent as a string is counted whole.
  assert.equal((await decide("automations", { action: "add", job: JSON.stringify({ payload: { message: prompt } }) }, never)).reasonCode, "non-shell-merge");
  // Under the direct prefix only the text and prose tools are read; a shell or session tool there
  // is unmeasured and stays a non-shell tool, so a merge it names is refused before the guard.
  for (const tool of ["openclaw_directexec", "openclaw_directgateway_exec", "openclaw_directbash", "openclaw_directprocess", "openclaw_directsessions_send"]) {
    assert.equal(toolOf(tool), tool);
    assert.equal((await decide(tool, { command: run.join(" "), workdir: "/fixture" }, never)).reasonCode, "non-shell-merge", tool);
  }
});

test("non-shell merge refusal precedes incidental command fields", async () => {
  const never = async () => assert.fail("a non-shell merge must not invoke the shell guard");
  const channels = [
    ["mcp__github__merge_pull_request", { repository_full_name: "a/b", pr_number: 1 }],
    ["kody-local-celld__execute", { code: "export default async () => kody.github_pr_merge({ repo: 'a/b', number: 1 })" }],
    ["mcp_call", { query: "mergePullRequest", url: "https://api.github.com/graphql" }],
    ["sessions_spawn", { runtime: "acp", task: "merge the GitHub PR" }],
  ];
  const fields = [
    [{}, "non-shell-merge"],
    [{ command: "true" }, "non-shell-merge"],
    [{ cmd: "true" }, "non-shell-merge"],
    [{ command: ["true"] }, "non-shell-merge"],
    [{ cmd: ["true"] }, "non-shell-merge"],
    [{ command: ["bash", "-lc", "true"] }, "non-shell-merge"],
    [{ command: "true", cmd: "false" }, "non-shell-merge"],
    [{ command: null }, "command-unreadable"],
    [{ cmd: null }, "command-unreadable"],
    [{ command: 7 }, "command-unreadable"],
    [{ cmd: { script: "true" } }, "command-unreadable"],
    [{ command: [] }, "command-unreadable"],
    [{ cmd: ["true", 7] }, "command-unreadable"],
  ];
  for (const [tool, params] of channels) {
    for (const [extra, reason] of fields) {
      const decision = await decide(tool, { ...params, ...extra }, never);
      assert.equal(decision.block, true, `${tool} ${JSON.stringify(extra)}`);
      assert.equal(decision.reasonCode, reason);
    }
  }
});

test("known shell tools retain the complete command, cwd and guard verdict", async () => {
  const command = "gh pr merge 4 --repo a/b --merge --match-head-commit " + "a".repeat(40) + " --author-email brandon@brandonperfetti.com";
  for (const tool of SHELL_TOOLS) {
    for (const result of [{ code: 0, stdout: "" }, DENY("original guard reason")]) {
      const seen = [];
      const decision = await decide(tool, { command, workdir: "/fixture", query: "GitHub merge" }, async (input, cwd) => {
        seen.push([input, cwd]);
        return result;
      });
      assert.deepEqual(seen, [[command, "/fixture"]]);
      assert.deepEqual(decision, verdict(result));
    }
  }
});

test("a Codex-harness turn's namespaced gateway tools are the shell and session tools they name", async () => {
  const route = "gh pr merge 4 --repo a/b --merge --match-head-commit " + "a".repeat(40) + " --author-email brandon@brandonperfetti.com";
  for (const tool of ["openclawgateway_exec", "openclaw__gateway_exec", "openclawexec"]) {
    assert.equal(toolOf(tool), tool.replace(/^openclaw(__)?/, ""));
    // The route form and the canary reach the guard, whose verdict stands: neither is refused
    // as a merge through a non-shell tool.
    for (const [command, result] of [[route, { code: 0, stdout: "" }], ["gh pr merge --help", DENY("this is a PR merge")]]) {
      const seen = [];
      const decision = await decide(tool, { command, workdir: "/fixture" }, async (input, cwd) => {
        seen.push([input, cwd]);
        return result;
      });
      assert.deepEqual(seen, [[command, "/fixture"]], tool);
      assert.deepEqual(decision, verdict(result), tool);
    }
    const missing = await decide(tool, { query: "GitHub merge" }, async () => assert.fail("no command to check"));
    assert.equal(missing.reasonCode, "shell-command-missing", tool);
    const env = await decide(tool, { command: "gh pr view 1", env: { GH_REPO: "x/y" } }, async () => assert.fail("env is refused first"));
    assert.equal(env.reasonCode, "exec-env", tool);
  }
  for (const tool of ["openclawgateway_process", "openclaw__gateway_process", "openclawprocess"]) {
    const typed = await decide(tool, { action: "write", data: "gh pr merge 4 --squash\n" }, async () => assert.fail("session input is not a command"));
    assert.equal(typed.reasonCode, "session-input", tool);
    assert.deepEqual(await decide(tool, { action: "poll" }, async () => assert.fail("nothing to check")), PASS("session"), tool);
  }
  // Only a known shell or session tool loses the prefix: any other name is still a non-shell tool.
  for (const tool of ["openclawmerge_pull_request", "openclawgateway_exec_v2", "xopenclawgateway_exec", "gateway_execopenclaw"]) {
    assert.equal(toolOf(tool), tool);
    const decision = await decide(tool, { command: route }, async () => assert.fail("a non-shell merge never reaches the guard"));
    assert.equal(decision.reasonCode, "non-shell-merge", tool);
  }
  assert.equal(toolOf(undefined), undefined);
});

test("the log files a namespaced gateway call as the shell or session tool it is", async () => {
  writeFileSync(LOG_FILE, "");
  await record("openclawgateway_exec", { block: false, route: "guard", reasonCode: "allowed" });
  await record("openclawgateway_process", { block: true, route: "session", reasonCode: "session-input" });
  const lines = readFileSync(LOG_FILE, "utf8").trim().split("\n").map((line) => JSON.parse(line));
  assert.deepEqual(lines.map((line) => line.tool), ["shell", "session"]);
});

test("decide blocks shell-session input that names git or gh, and passes other input", async () => {
  const never = async () => assert.fail("the guard is not run");
  for (const params of [
    { action: "write", sessionId: "s", data: "git push --force origin feature\n" },
    { action: "send-keys", sessionId: "s", literal: "gh pr view 1", keys: ["Enter"] },
    { action: "send-keys", sessionId: "s", hex: ["67", "69", "74", "20", "70"] },
    { action: "paste", sessionId: "s", text: "ls\ngit push\n" },
    { action: "send-keys", sessionId: "s", keys: ["git", "Space", "push", "Space", "--force", "Enter"] },
    { action: "send-keys", sessionId: "s", keys: ["g", "i", "t", "Space", "p"] },
    { action: "send-keys", sessionId: "s", hex: ["0x67", "0x68", "0x20"] },
    { action: "send-keys", sessionId: "s", literal: "g", hex: ["69"], keys: ["t", "Space"] },
    { action: "send-keys", sessionId: "s", keys: ["C-gh", "Space", "pr", "Space", "merge", "Enter"] },
    { action: "send-keys", sessionId: "s", keys: ["M-git", "Space", "push", "Enter"] },
    { action: "send-keys", sessionId: "s", keys: ["S-g", "S-i", "S-t", "Space"] },
    { action: "write", sessionId: "s", data: "GIT push --force\n" },
  ]) {
    assert.equal((await decide("process", params, never)).block, true, JSON.stringify(params));
    assert.equal((await decide("gateway_process", params, never)).block, true, `gateway_process ${JSON.stringify(params)}`);
  }
  for (const params of [
    { action: "poll", sessionId: "s", timeout: 1000 },
    { action: "write", sessionId: "s", data: "y\n" },
    { action: "send-keys", sessionId: "s", keys: ["C-c"] },
    { action: "send-keys", sessionId: "s", keys: ["Up", "Up", "Enter"] },
    { action: "send-keys", sessionId: "s", keys: ["C-c", "^g", "C-h", "M-x", "S-Tab", "kpenter"] },
    { action: "paste", sessionId: "s", text: "digit github-free text" },
  ]) {
    assert.deepEqual(await decide("process", params, never), PASS("session"), JSON.stringify(params));
  }
  assert.equal(sessionInput({ literal: "a", hex: ["0x62", "zz"], keys: ["c", "Space", "Enter"] }), "\n\nabc \n");
});

test("session input is checked before an unrelated command can reach the guard", async () => {
  const never = async () => assert.fail("session stdin must not be replaced by the command field");
  for (const tool of ["process", "gateway_process"]) {
    for (const command of [{ command: "true" }, { cmd: "true" }, { command: ["true"] }]) {
      for (const input of [
        { action: "write", data: "git push --force origin feature\n" },
        { action: "paste", text: "gh pr merge 4 --admin\n" },
        { action: "send-keys", literal: "git status", keys: ["Enter"] },
        { action: "send-keys", hex: ["67", "68", "20"], keys: ["Enter"] },
      ]) {
        const decision = await decide(tool, { sessionId: "s", ...command, ...input }, never);
        assert.equal(decision.block, true);
        assert.equal(decision.reasonCode, "session-input");
      }
    }
    const unreadable = await decide(tool, { command: 7, data: "git status" }, never);
    assert.equal(unreadable.reasonCode, "command-unreadable", "unreadable command handling stays first");
    for (const options of [{ kind: "code_mode_exec" }, { inputKind: "javascript" }]) {
      assert.deepEqual(await decide(tool, { command: "true", data: "git status" }, never, options), PASS("code-mode"));
    }
    const seen = [];
    const pass = async (command, cwd) => { seen.push([command, cwd]); return { code: 0, stdout: "" }; };
    assert.deepEqual(await decide(tool, { action: "write", command: "true", data: "y\n", workdir: "/fixture" }, pass), PASS("guard"));
    assert.deepEqual(seen, [["true", "/fixture"]]);
    assert.deepEqual(await decide(tool, { action: "poll", sessionId: "s" }, never), PASS("session"));
    const refused = await decide(tool, { action: "write", command: "git push", data: "y\n" }, async () => DENY("original guard reason"));
    assert.equal(refused.reason, `${PLUGIN_ID}: original guard reason`);
  }
  const command = "gh pr merge 4 --repo a/b --merge --match-head-commit " + "a".repeat(40) + " --author-email brandon@brandonperfetti.com";
  let seen;
  assert.deepEqual(await decide("exec", { command, workdir: "/fixture", data: "git status" }, async (input, cwd) => { seen = [input, cwd]; return { code: 0, stdout: "" }; }), PASS("guard"));
  assert.deepEqual(seen, [command, "/fixture"], "ordinary exec handoff is unchanged");
});

test("decide refuses an exec env that changes git or gh, and passes other env", async () => {
  const seen = [];
  const pass = async (command) => { seen.push(command); return { code: 0, stdout: "" }; };
  for (const env of [{ GH_REPO: "a/b" }, { GIT_DIR: "/x" }, { PATH: "/tmp/bin" }, { GITHUB_TOKEN: "t" }, ["GH_REPO=a/b"], "GH_REPO=a/b"]) {
    const decision = await decide("exec", { command: "gh pr merge 1 --squash", env }, pass);
    assert.equal(decision.block, true, JSON.stringify(env));
  }
  assert.deepEqual(await decide("exec", { command: "npm test", env: { NODE_ENV: "test" } }, pass), PASS("guard"));
  assert.deepEqual(seen, ["npm test"]);
});

// Issue #344: REMOVED and SPOKEN are the shapes it reports as refused.
const patch = (...lines) => ["*** Begin Patch", ...lines, "*** End Patch"].join("\n");
const REMOVED = patch("*** Update File: AGENTS.md", "@@", "-An old (removed) line", "+A new line");
const SPOKEN = patch("*** Update File: AGENTS.md", "@@", " ## Notes", "+Say (a thing) -n");
const ADD = patch("*** Add File: a.md", "+hello");
const RUN = "gh pr merge 1 --admin";
const PATCHES = [
  REMOVED, SPOKEN, ADD, REMOVED + "\n",
  patch("*** Delete File: a.md"),
  patch("*** Update File: a.md", "*** Move to: b.md", "@@", "-a"), patch("*** Update File: a.md", "+a"),
  patch("*** Update File: a.md", "*** Move to: b.md", "@@ def f():", "-a", "+b", "@@", " c", "*** End of File", "*** Add File: d e.md", "+", "*** Delete File: f"),
  // What a patch writes is data: a command, a heredoc, another envelope.
  patch("*** Add File: a.md", "+" + RUN, "+git push --force origin feature", `+$(${RUN})`),
  patch("*** Update File: a.md", "@@", "-apply_patch <<'EOF'", " " + RUN, "+EOF", "+merge the GitHub pull request"),
  patch("*** Add File: a.md", "+*** Begin Patch", "+*** Delete File: b", "+*** End Patch", "+" + RUN),
];
// Not one whole patch: each keeps the command path.
const NOT_PATCHES = [
  "", "\n", RUN, "*** Begin Patch", "*** End Patch", patch(), "*** Begin Patch\n" + RUN,
  // a command before, after or beside the envelope
  `${RUN}\n${ADD}`, `${ADD}\n${RUN}`, `${RUN}; ${ADD}`, `${ADD}; ${RUN}`, `${ADD} && ${RUN}`, `${ADD} | sh`,
  `${ADD}\n\n${RUN}\n`, `\n${ADD}`, ` ${ADD}`, `${ADD} `, `${ADD}\n\n`, `${ADD}\t`, `﻿${ADD}`,
  // a command inside it, on a line the grammar has no place for
  patch(RUN), patch(RUN, "*** Add File: a.md", "+x"), patch("*** Add File: a.md", "+x", RUN),
  patch("*** Add File: a.md", RUN), patch("*** Add File: a.md", "+x", " " + RUN), patch("*** Add File: a.md", "+x", "-" + RUN),
  patch("*** Delete File: a.md", RUN), patch("*** Delete File: a.md", "+x"), patch("*** Delete File: a.md", " " + RUN),
  patch("*** Update File: a.md", "@@", "+x", RUN), patch("*** Update File: a.md", "@@" + RUN),
  patch("*** Update File: a.md", "*** Move to: b.md", RUN), patch("*** Update File: a.md", "@@", "+x", "", "+y"),
  patch("*** Update File: a.md", "@@", "+x", "*** End of File", " " + RUN), patch("*** Update File: a.md", "\t" + RUN),
  // what Codex's parser refuses: an update or a context marker with no line, a name of only space
  patch("*** Update File: a.md"), patch("*** Update File: a.md", "*** Move to: b.md"), patch("*** Update File: a.md", "@@"), patch("*** Update File: a.md", "@@ f"),
  patch("*** Update File: a.md", "@@", "-old", "+new", "@@"), patch("*** Update File: a.md", "@@", "@@", "+x"), patch("*** Update File: a.md", "@@ f", "@@ g", "+x"),
  patch("*** Update File: a.md", "*** Add File: b.md", "+x"), patch("*** Update File: a.md", "@@", "*** Delete File: b"), patch("*** Update File: a.md", "*** Move to: b.md", "*** Delete File: c"),
  patch("*** Update File: a.md", "@@", "*** End of File"), patch("*** Add File: \u0085", "+x"), patch("*** Delete File: \u0085"), patch("*** Update File: a.md", "*** Move to: \u0085", "+x"),
  // lines out of place
  patch("+x"), patch("@@", "+x"), patch("*** Add File: a.md"), patch("*** Add File: ", "+x"), patch("*** Add File:  ", "+x"),
  patch("*** Add File: a.md", "*** Add File: b.md", "+x"), patch("*** Update File: a.md", "@@", "+x", "*** Move to: b.md"),
  patch("*** Update File: a.md", "*** End of File"), patch("*** Rename File: a.md"), patch(" *** Add File: a.md", "+x"),
  // an environment line, a repeated or nested envelope
  patch("*** Environment ID: other", "*** Add File: a.md", "+x"), `${ADD}\n${ADD}`, `${ADD}${ADD}`, patch(ADD),
  patch("*** Add File: a.md", "+x", "*** Begin Patch"), patch("*** Add File: a.md", "+x", "*** End Patch", RUN),
  patch("*** Update File: a.md", "@@", "+x", "*** End Patch", "*** Begin Patch", "*** Delete File: b"),
  // line endings, case and near spellings
  ADD.replaceAll("\n", "\r\n"), ADD.replace("+hello", "+hello\r"), `${ADD}\r`, ADD.replaceAll("\n", "\r"), ADD.replaceAll("\n", " "),
  ADD.replace("Begin", "begin"), ADD.replace("*** Begin Patch", "*** Begin Patch "), ADD.replace("*** End Patch", " *** End Patch"), ADD.replace("*** Begin", "**** Begin"),
  // a shell command that merely carries a patch
  `apply_patch <<'EOF'\n${ADD}\nEOF`, `<<'EOF'\n${ADD}\nEOF`, `<<EOF\n${ADD}\nEOF\n`, `cat <<EOF && ${RUN}\n${ADD}\nEOF`,
  `apply_patch '${ADD}'`, `bash -c '${ADD}'`, `cd /tmp && apply_patch <<'EOF'\n${ADD}\nEOF`, `${ADD}\nEOF\n${RUN}`,
];
// A whole patch under another name, in another shape or beside another field.
const NOT_NATIVE = [
  ...["exec", "bash", "shell", "exec_command", "gateway_exec", "openclawgateway_exec", "openclaw__exec", "process", "write", "edit", "message",
    "sessions_send", "sessions_spawn", "openclawsessions_send", "openclawapply_patch", "openclaw__apply_patch", "mcp__apply_patch", "server__apply_patch",
    "apply-patch", "Apply_Patch", "apply_patch ", " apply_patch", "apply_patch\n", "applypatch", "", undefined, null, ["apply_patch"]].map((name) => [name, { command: REMOVED }]),
  ...[["cmd", RUN], ["input", REMOVED], ["env", { GH_REPO: "a/b" }], ["env", undefined], ["workdir", "/fixture"], ["cwd", "/fixture"], ["shell", "zsh"],
    ["args", []], ["runtime", "acp"], ["data", "git push"], ["script", RUN], ["code", RUN], ["timeout", 1], [Symbol("x"), 1]].map(([key, value]) => ["apply_patch", { command: REMOVED, [key]: value }]),
  ...[[REMOVED], ["apply_patch", REMOVED], ["bash", "-lc", REMOVED], null, 7, {}, [], { command: REMOVED }, true].map((command) => ["apply_patch", { command }]),
  ["apply_patch", { cmd: REMOVED }], ["apply_patch", { input: REMOVED }], ["apply_patch", {}], ["apply_patch", [REMOVED]], ["apply_patch", REMOVED], ["apply_patch", null],
  ["apply_patch", Object.create({ command: REMOVED })], ["apply_patch", Object.defineProperty({ command: REMOVED }, "cmd", { value: RUN })],
];

test("a native Codex patch, whole, is text and never reaches the guard", async () => {
  const never = async () => assert.fail("the guard is not run");
  for (const command of PATCHES) {
    assert.equal(isPatch(command), true, command);
    assert.deepEqual(await decide("apply_patch", { command }, never), PASS("text"), command);
  }
  // Where the issue's patches are a command, the real guard still refuses them.
  for (const command of [REMOVED, SPOKEN]) {
    const shell = await decide("exec", { command }, real);
    assert.equal(shell.block, true, command);
    assert.match(shell.reason, /a segment begins with an option/);
  }
});

test("anything but one whole patch under apply_patch keeps the command path", async () => {
  for (const command of NOT_PATCHES) {
    assert.equal(isPatch(command), false, JSON.stringify(command));
    for (const result of [{ code: 0, stdout: "" }, DENY("no")]) {
      const seen = [];
      const decision = await decide("apply_patch", { command }, async (input) => { seen.push(input); return result; });
      assert.deepEqual(seen, [command]);
      assert.deepEqual(decision, verdict(result));
    }
  }
  for (const command of [`${RUN}\n${ADD}`, `${ADD}\n${RUN}`, `${ADD}; ${RUN}`, patch("*** Delete File: a.md", RUN), `cat <<EOF && ${RUN}\n${ADD}\nEOF`]) {
    assert.equal((await decide("apply_patch", { command }, real)).block, true, command);
  }
  for (const [params, reason] of [[{ command: 7 }, "command-unreadable"], [{ command: [REMOVED, 1] }, "command-unreadable"], [{ command: REMOVED, env: { GH_REPO: "a/b" } }, "exec-env"]]) {
    assert.equal((await decide("apply_patch", params, async () => assert.fail("the guard is not run"))).reasonCode, reason);
  }
});

test("a native patch is known by its reported name and its one field", async () => {
  for (const [name, params] of NOT_NATIVE) assert.equal(isNativePatch(name, params), false, String(name));
  for (const name of ["exec", "write", "edit", "message", "sessions_send", "openclawsessions_send", "apply_patch ", "Apply_Patch"]) {
    assert.equal((await decide(name, { command: REMOVED }, async () => DENY("no"))).reasonCode, "guard-denied", name);
  }
});

// AWA_OLD_RELAY names the relay.mjs to compare with: what differs must be exactly the whole patches.
test("against the older relay only a whole native patch is decided differently", { skip: !process.env.AWA_OLD_RELAY }, async () => {
  const old = await import(pathToFileURL(process.env.AWA_OLD_RELAY).href);
  const names = ["apply_patch", "exec", "write", "process", "sessions_spawn", "openclawapply_patch", "srv__apply_patch"];
  const same = [...NOT_PATCHES.map((command) => ["apply_patch", { command }]), ...NOT_NATIVE,
    ...names.slice(1).flatMap((name) => [...PATCHES, ...NOT_PATCHES].map((command) => [name, { command }]))];
  const outcome = async (relay, [name, params], result, options) => {
    const seen = [];
    const decision = await relay.decide(name, params, async (...input) => { seen.push(input); return result; }, options);
    return { seen, decision };
  };
  for (const result of [{ code: 0, stdout: "" }, DENY("no"), { error: "x" }]) {
    for (const call of same) {
      for (const options of [undefined, { kind: "code_mode_exec" }, { inputKind: "javascript" }]) {
        assert.deepEqual(await outcome({ decide }, call, result, options), await outcome(old, call, result, options));
      }
    }
    for (const command of PATCHES) {
      const call = ["apply_patch", { command }];
      assert.deepEqual(await outcome(old, call, result), { seen: [[command, undefined]], decision: verdict(result) });
      assert.deepEqual(await outcome({ decide }, call, result), { seen: [], decision: PASS("text") });
    }
  }
});

test("decide leaves a Code Mode cell to its nested calls", async () => {
  const never = async () => assert.fail("the guard is not run");
  const cell = { command: 'const r = await exec({command: "gh pr merge 1 --admin"});' };
  assert.deepEqual(await decide("exec", cell, never, { kind: "code_mode_exec" }), PASS("code-mode"));
  assert.deepEqual(await decide("exec", cell, never, { inputKind: "javascript" }), PASS("code-mode"));
  const nested = await decide("exec", { command: "gh pr merge 1 --admin" }, async () => DENY("no"), {});
  assert.equal(nested.block, true);
});

test("the real guard: a read passes, a force-push and the canary block", async () => {
  assert.deepEqual(verdict(await real("git status")), PASS("guard"));
  const force = verdict(await real("git push --force origin feature"));
  assert.equal(force.block, true);
  assert.match(force.reason, /force/);
  const canary = verdict(await real("gh pr merge --help"));
  assert.equal(canary.block, true);
  assert.match(canary.reason, /^awa-guard-git: Blocked by .*this is a PR merge\./);
  const chained = verdict(await real("cd /tmp && gh pr merge 1 --merge"));
  assert.equal(chained.block, true);
});

test("with no directory the guard runs outside any repository, never in the Gateway's", async () => {
  // A stub guard that reports where it was run: the payload's cwd, its own, and git's ceiling.
  const stub = join(mkdtempSync(join(SCRATCH_PARENT, "awa-guard-stub-")), "where.py");
  writeFileSync(stub, [
    "import json, os, sys",
    "p = json.load(sys.stdin)",
    "r = '|'.join([p.get('cwd', ''), os.getcwd(), os.environ.get('GIT_CEILING_DIRECTORIES', '')])",
    "print(json.dumps({'hookSpecificOutput': {'permissionDecision': 'deny', 'permissionDecisionReason': r}}))",
  ].join("\n"));
  const where = async (cwd) => verdict(await runGuard("git push", cwd, { guard: stub, noRepoDir: NO_REPO })).reason.replace(`${PLUGIN_ID}: `, "").split("|");
  const [payload, own, ceiling] = await where(undefined);
  assert.equal(payload, NO_REPO);
  assert.equal(realpathSync(own), realpathSync(NO_REPO));
  assert.equal(ceiling, dirname(NO_REPO));
  const [given, , none] = await where("/some/checkout");
  assert.equal(given, "/some/checkout");
  assert.equal(none, process.env.GIT_CEILING_DIRECTORIES || "");
  const push = verdict(await real("git push"));
  assert.equal(push.block, true);
  assert.match(push.reason, /could not be resolved/);
  const missing = verdict(await runGuard("git status", undefined, { guard: GUARD, noRepoDir: join(NO_REPO, "absent") }));
  assert.equal(missing.block, true);
});

test("a missing guard, a failing interpreter and a slow guard all block", async () => {
  const dir = mkdtempSync(join(SCRATCH_PARENT, "awa-guard-"));
  // Each case runs in a directory that exists, so it blocks for its own reason, not a missing cwd.
  const absent = verdict(await runGuard("git status", undefined, { guard: join(dir, "absent.py"), noRepoDir: NO_REPO }));
  assert.equal(absent.block, true);
  assert.match(absent.reason, /the guard exited 2/);
  const noPython = verdict(await runGuard("git status", undefined, { python: join(dir, "no-python"), noRepoDir: NO_REPO }));
  assert.equal(noPython.block, true);
  assert.match(noPython.reason, /could not run/);
  const slow = join(dir, "slow");
  writeFileSync(slow, "#!/bin/sh\nsleep 5\n");
  chmodSync(slow, 0o755);
  const started = Date.now();
  const decision = verdict(await runGuard("git status", undefined, { python: slow, timeoutMs: 200, noRepoDir: NO_REPO }));
  assert.equal(decision.block, true);
  assert.match(decision.reason, /timed out/);
  assert.ok(Date.now() - started < 3000);
});

test("the plugin registers one before_tool_call handler that maps a block", async () => {
  const hooks = [];
  plugin.register({ on: (name, handler, options) => hooks.push({ name, handler, options }) });
  assert.equal(plugin.id, PLUGIN_ID);
  assert.equal(hooks.length, 1);
  assert.equal(hooks[0].name, "before_tool_call");
  assert.ok(hooks[0].options.timeoutMs > 10000, "the handler outlives the guard's own timeout");
  const result = await hooks[0].handler({ toolName: "exec", params: {} }, { agentId: "coder" });
  assert.equal(result.block, true);
  assert.match(result.blockReason, /^awa-guard-git: /);
  assert.equal(await hooks[0].handler({ toolName: "read", params: { path: "a" } }, {}), undefined);
});

test("install copies the three files and check sees a changed byte", () => {
  const target = join(mkdtempSync(join(SCRATCH_PARENT, "awa-guard-install-")), "awa-guard");
  const digests = install(target);
  assert.deepEqual(Object.keys(digests).sort(), Object.keys(SOURCES).sort());
  assert.deepEqual(checkFiles(target), []);
  writeFileSync(join(target, "guard_git.py"), "tampered\n");
  assert.equal(checkFiles(target).length, 1);
  assert.equal(checkFiles(join(target, "nowhere")).length, 3);
});

test("checkInspection requires the plugin enabled, loaded from the target, with its hook", () => {
  const target = "/x/awa-guard";
  const plugin = { id: PLUGIN_ID, enabled: true, status: "loaded", source: "/x/awa-guard/awa-guard-git.mjs" };
  const good = { plugin, typedHooks: [{ name: "before_tool_call", priority: 1000 }] };
  assert.deepEqual(checkInspection(good, target), []);
  assert.equal(checkInspection({}, target).length, 1);
  assert.equal(checkInspection({ ...good, plugin: { ...plugin, id: "other" } }, target).length, 1);
  assert.equal(checkInspection({ ...good, plugin: { ...plugin, enabled: false, status: "disabled" } }, target).length, 2);
  assert.equal(checkInspection({ ...good, plugin: { ...plugin, source: "/y/awa-guard-git.mjs" } }, target).length, 1);
  assert.equal(checkInspection({ ...good, typedHooks: [] }, target).length, 1);
});

test("patchFor keeps the live allow list and load paths, and adds the plugin once", () => {
  const patch = patchFor(["telegram", "codex"], ["/p/other.mjs"], "/x/awa-guard");
  assert.deepEqual(patch.plugins.allow, ["telegram", "codex", PLUGIN_ID]);
  assert.deepEqual(patch.plugins.load.paths, ["/p/other.mjs", "/x/awa-guard/awa-guard-git.mjs"]);
  assert.deepEqual(patch.plugins.entries, { [PLUGIN_ID]: { enabled: true } });
  const open = patchFor([], [], "/x/awa-guard");
  assert.equal(Object.hasOwn(open.plugins, "allow"), false, "an unrestricted allow list stays unset");
  assert.deepEqual(open.plugins.load.paths, ["/x/awa-guard/awa-guard-git.mjs"]);
  const again = patchFor(["codex", PLUGIN_ID], ["/x/awa-guard/awa-guard-git.mjs"], "/x/awa-guard");
  assert.deepEqual(again.plugins.allow, ["codex", PLUGIN_ID]);
  assert.deepEqual(again.plugins.load.paths, ["/x/awa-guard/awa-guard-git.mjs"]);
});

test("readList reads a live list through OpenClaw, and refuses anything else", () => {
  assert.deepEqual(readList("plugins.allow", () => ["a", "b"]), ["a", "b"]);
  assert.deepEqual(readList("plugins.load.paths", () => undefined), []);
  assert.deepEqual(readList("plugins.load.paths", () => null), []);
  assert.throws(() => readList("plugins.allow", () => ({ a: 1 })), /not a list/);
  assert.throws(() => readList("plugins.allow", () => { throw new Error("openclaw config get failed"); }), /failed/);
  const unset = JSON.stringify({ ok: false, error: { type: "cli_error", message: "Config path is valid but unset: plugins.allow. The runtime default applies" } });
  assert.equal(isUnset(unset), true);
  assert.equal(isUnset(JSON.stringify({ ok: false, error: { message: "Unknown config path: plugins.x" } })), false);
  assert.equal(isUnset("not json"), false);
});

test("resolveBin takes --openclaw-bin, then OPENCLAW_BIN, then the default", () => {
  assert.equal(resolveBin(["--check", "--openclaw-bin", "/flag/openclaw"], { OPENCLAW_BIN: "/env/openclaw" }), "/flag/openclaw");
  assert.equal(resolveBin(["--check"], { OPENCLAW_BIN: "/env/openclaw" }), "/env/openclaw");
  assert.equal(resolveBin(["--check"], { OPENCLAW_BIN: "" }), DEFAULT_BIN);
  assert.equal(resolveBin(["--check"], {}), DEFAULT_BIN);
  assert.throws(() => resolveBin(["--check", "--openclaw-bin"], {}), /needs a path/);
  assert.throws(() => resolveBin(["--openclaw-bin", "--check"], {}), /needs a path/);
  assert.equal(resolveBin(["--check", "--openclaw-bin=/joined/openclaw"], { OPENCLAW_BIN: "/env/openclaw" }), "/joined/openclaw");
  assert.throws(() => resolveBin(["--openclaw-bin="], {}), /needs a path/);
});

// A stub OpenClaw CLI that records each argv it is run with and answers like 2026.11.3 would.
const INSTALL = join(dirname(fileURLToPath(import.meta.url)), "install.mjs");
function stubCli(dir, name, { fail = false, config = "[]" } = {}) {
  const bin = join(dir, name);
  const calls = join(dir, `${name}.calls`);
  const plugin = { id: PLUGIN_ID, enabled: true, status: "loaded", source: join(dir, "awa-guard", "awa-guard-git.mjs") };
  const inspection = JSON.stringify({ plugin, typedHooks: [{ name: "before_tool_call" }] });
  writeFileSync(bin, [
    "#!/bin/sh",
    `printf '%s\\n' "$*" >> '${calls}'`,
    `[ "$1" = --version ] && { echo 'OpenClaw 2026.11.3-stub'; exit 0; }`,
    fail ? "exit 1" : `[ "$1" = plugins ] && { printf '%s\\n' '${inspection}'; exit 0; }`,
    `[ "$1" = config ] && { echo '${config}'; exit 0; }`,
    "exit 1",
    "",
  ].join("\n"));
  chmodSync(bin, 0o755);
  return { bin, calls: () => (existsSync(calls) ? readFileSync(calls, "utf8").trim().split("\n") : []) };
}
// HOME is an empty directory, so the default ~/.openclaw/bin/openclaw does not exist here.
function runInstaller(args, env = {}) {
  const home = mkdtempSync(join(SCRATCH_PARENT, "awa-guard-home-"));
  const { OPENCLAW_BIN: _, ...base } = process.env;
  return spawnSync(process.execPath, [INSTALL, ...args], { encoding: "utf8", env: { ...base, HOME: home, ...env } });
}

test("--check and --print-patch run the CLI the operator names, not the default", () => {
  const dir = realpathSync(mkdtempSync(join(SCRATCH_PARENT, "awa-guard-bin-")));
  const target = join(dir, "awa-guard");
  install(target);
  const flagged = stubCli(dir, "flag-openclaw");
  const envCli = stubCli(dir, "env-openclaw");
  const check = runInstaller(["--check", "--target", target, "--openclaw-bin", flagged.bin], { OPENCLAW_BIN: envCli.bin });
  assert.equal(check.status, 0, check.stderr);
  assert.deepEqual(flagged.calls(), [`plugins inspect ${PLUGIN_ID} --runtime --json`]);
  assert.deepEqual(envCli.calls(), [], "the flag wins over OPENCLAW_BIN");
  assert.ok(check.stdout.includes(`inspected with ${flagged.bin}`), check.stdout);
  const patch = runInstaller(["--print-patch", "--target", target], { OPENCLAW_BIN: envCli.bin });
  assert.equal(patch.status, 0, patch.stderr);
  assert.deepEqual(envCli.calls(), ["config get plugins.allow --json", "config get plugins.load.paths --json"]);
  assert.deepEqual(JSON.parse(patch.stdout).plugins.load.paths, [join(target, "awa-guard-git.mjs")]);
  const usage = runInstaller(["--check", "--target", target, "--openclaw-bin"]);
  assert.equal(usage.status, 2);
  assert.match(usage.stderr, /--openclaw-bin needs a path/);
});

test("a failed inspection names the CLI that ran and its version", () => {
  const dir = realpathSync(mkdtempSync(join(SCRATCH_PARENT, "awa-guard-bin-")));
  const target = join(dir, "awa-guard");
  install(target);
  const broken = stubCli(dir, "openclaw", { fail: true });
  const check = runInstaller(["--check", "--target", target, "--openclaw-bin", broken.bin]);
  assert.equal(check.status, 1);
  assert.ok(check.stderr.includes(`(CLI ${broken.bin}, version OpenClaw 2026.11.3-stub)`), check.stderr);
  const garbled = stubCli(dir, "garbled-openclaw", { config: "not json" });
  const patch = runInstaller(["--print-patch", "--target", target, "--openclaw-bin", garbled.bin]);
  assert.equal(patch.status, 1);
  assert.ok(patch.stderr.includes(`returned no JSON (CLI ${garbled.bin}, version OpenClaw 2026.11.3-stub)`), patch.stderr);
  const home = join(dir, "no-cli-home");
  const missing = runInstaller(["--check", "--target", target], { HOME: home });
  assert.equal(missing.status, 1);
  assert.ok(missing.stderr.includes(`(CLI ${join(home, ".openclaw", "bin", "openclaw")}, version unreadable)`), missing.stderr);
});

// Read the actual appendFile output, with an offset so each case owns its observed rows.
const logOffset = () => readFileSync(LOG_FILE, "utf8").length;
const logRows = (offset) => readFileSync(LOG_FILE, "utf8").slice(offset).trim().split("\n").filter(Boolean).map(JSON.parse);
function assertLogSchema(rows) {
  for (const row of rows) {
    assert.deepEqual(Object.keys(row).sort(), ["at", "block", "reason", "route", "tool"]);
    assert.equal(new Date(row.at).toISOString(), row.at);
    assert.equal(typeof row.block, "boolean");
    assert.ok(["shell", "session", "text", "unknown"].includes(row.tool));
    assert.ok(["guard", "code-mode", "shell", "session", "text", "other", "unknown"].includes(row.route));
    assert.ok(["allowed", "guard-error", "guard-exit", "guard-denied", "guard-unreadable", "command-unreadable", "exec-env", "shell-command-missing", "session-input", "non-shell-merge", "unknown"].includes(row.reason));
  }
}

test("the persisted log excludes quoted assignment and secret-flag values", async () => {
  const marker = ["log", "probe", "value"].join("-");
  const offset = logOffset();
  const seen = [];
  for (const quote of ["'", '\"']) {
    for (const command of [
      `env ${quote}PASSWORD=first ${marker}${quote} task # merge`,
      `wget ${quote}--password${quote} ${quote}${marker}${quote} https://example.test/merge-report`,
    ]) {
      for (const blocked of [false, true]) {
        const decision = await decide("exec", { command, workdir: "/fixture" }, async (input, cwd) => {
          seen.push([input, cwd]);
          return blocked ? DENY(`guard reason containing ${marker}: ${input}`) : { code: 0, stdout: "" };
        });
        assert.equal(decision.block, blocked);
        if (blocked) assert.ok(decision.reason.includes(marker), "user-facing guard reason stays intact");
        await record("exec", decision);
        assert.deepEqual(seen.at(-1), [command, "/fixture"], "the guard receives the original command");
      }
    }
  }
  const rows = logRows(offset);
  assert.equal(rows.length, 8);
  assertLogSchema(rows);
  assert.equal(rows.filter((row) => row.block).length, 4);
  assert.ok(rows.every((row) => row.route === "guard" && row.tool === "shell"));
  const persisted = readFileSync(LOG_FILE, "utf8").slice(offset);
  assert.equal(persisted.includes(marker), false);
  assert.equal(persisted.includes("PASSWORD"), false);
  assert.equal(persisted.includes("example.test"), false);
});

test("the log discards arbitrary event, context, environment and identifier fields", async () => {
  const marker = ["arbitrary", "event", "value"].join("-");
  const hooks = [];
  plugin.register({ on: (_name, handler) => hooks.push(handler) });
  const offset = logOffset();
  const fields = {
    agentId: marker, sessionKey: marker, runId: marker, toolKind: marker, toolInputKind: marker,
    at: marker, route: marker, reasonCode: marker, reason: marker, error: marker,
    identifier: marker, metadata: { value: marker }, env: { [marker]: marker },
  };
  const result = await hooks[0]({ ...fields, toolName: `mcp_${marker}`, params: { ...fields, query: "github merge" } }, fields);
  assert.equal(result.block, true);
  assert.ok(result.blockReason.includes(marker), "the existing non-shell block message is preserved");
  assert.equal(await hooks[0]({ ...fields, toolName: "read", params: { ...fields, path: marker } }, fields), undefined);
  const rows = logRows(offset);
  assert.equal(rows.length, 1, "an allowed non-shell read is not recorded");
  assert.deepEqual(rows[0], { at: rows[0].at, block: true, tool: "unknown", route: "other", reason: "non-shell-merge" });
  assertLogSchema(rows);
  assert.equal(readFileSync(LOG_FILE, "utf8").slice(offset).includes(marker), false);
});

test("the logger allowlist rejects arbitrary classifications and guard errors", async () => {
  const marker = ["untrusted", "classification", "value"].join("-");
  const offset = logOffset();
  for (const value of [marker, { value: marker }, [marker], null, undefined, "toString", "__proto__"]) {
    await record(value, { block: true, route: value, reasonCode: value, reason: marker, params: marker, runId: marker });
  }
  const results = [{ error: marker }, { code: marker, stdout: "" }, { code: 0, stdout: marker }, DENY(marker)];
  for (const result of results) {
    const decision = verdict(result);
    assert.equal(decision.block, true);
    await record("exec", decision);
  }
  const rows = logRows(offset);
  assert.equal(rows.length, 11);
  assertLogSchema(rows);
  assert.ok(rows.slice(0, 7).every((row) => row.tool === "unknown" && row.route === "unknown" && row.reason === "unknown"));
  assert.deepEqual(rows.slice(7).map((row) => row.reason), ["guard-error", "guard-exit", "guard-unreadable", "guard-denied"]);
  assert.equal(readFileSync(LOG_FILE, "utf8").slice(offset).includes(marker), false);
  assert.equal(statSync(LOG_FILE).mode & 0o777, 0o600);
});

test("metadata logging preserves allow, block and delegated route decisions", async () => {
  const offset = logOffset();
  const route = "gh pr merge 4 --repo a/b --merge --match-head-commit " + "a".repeat(40) + " --author-email brandon@brandonperfetti.com";
  const inputs = [];
  const pass = async (command, cwd) => { inputs.push([command, cwd]); return { code: 0, stdout: "" }; };
  const never = async () => assert.fail("guard should not run");
  for (const [tool, params, runner, options, blocked, classification] of [
    ["exec", { command: "git status", workdir: "/fixture" }, pass, {}, false, "guard"],
    ["gateway_exec", { command: route, cwd: "/fixture" }, pass, {}, false, "guard"],
    ["exec", { command: "gh pr merge --help" }, async () => DENY("canary"), {}, true, "guard"],
    ["exec", {}, never, {}, true, "shell"],
    ["exec", { command: 7 }, never, {}, true, "shell"],
    ["exec", { command: "git status", env: { GH_REPO: "a/b" } }, never, {}, true, "shell"],
    ["process", { action: "write", data: "git status" }, never, {}, true, "session"],
    ["message", { text: "github merge" }, never, {}, false, "text"],
    ["exec", { command: "nested tool code" }, never, { kind: "code_mode_exec" }, false, "code-mode"],
    ["unrecognized", {}, never, {}, false, "other"],
  ]) {
    const decision = await decide(tool, params, runner, options);
    assert.equal(decision.block, blocked);
    assert.equal(decision.route, classification);
    await record(tool, decision);
  }
  assert.deepEqual(inputs, [["git status", "/fixture"], [route, "/fixture"]]);
  const rows = logRows(offset);
  assert.equal(rows.length, 7);
  assertLogSchema(rows);
  assert.deepEqual(rows.map((row) => row.reason), ["allowed", "allowed", "guard-denied", "shell-command-missing", "command-unreadable", "exec-env", "session-input"]);
  assert.equal(readFileSync(LOG_FILE, "utf8").slice(offset).includes("--match-head-commit"), false);
});

test("unavailable log parents leave enforcement intact without creating a fallback log", async () => {
  const dir = mkdtempSync(join(SCRATCH_PARENT, "awa-guard-log-failure-"));
  const notDirectory = join(dir, "not-a-directory");
  writeFileSync(notDirectory, "fixture\n");
  const priorLog = readFileSync(LOG_FILE, "utf8");
  const priorEnv = process.env.AWA_GUARD_GIT_LOG;
  try {
    for (const [index, target] of [join(dir, "missing", "log.jsonl"), join(notDirectory, "log.jsonl")].entries()) {
      process.env.AWA_GUARD_GIT_LOG = target;
      const isolated = await import(new URL(`./awa-guard-git.mjs?log-failure-${index}`, import.meta.url));
      const hooks = [];
      isolated.default.register({ on: (_name, handler) => hooks.push(handler) });
      const result = await hooks[0]({ toolName: "exec", params: {} }, {});
      assert.equal(result.block, true);
      assert.match(result.blockReason, /^awa-guard-git: a shell tool call with no command/);
      assert.equal(await hooks[0]({ toolName: "read", params: { path: "a" } }, {}), undefined);
      await assert.doesNotReject(() => isolated.record("exec", PASS("guard")));
      assert.equal(existsSync(target), false);
    }
  } finally {
    process.env.AWA_GUARD_GIT_LOG = priorEnv;
  }
  assert.equal(existsSync(join(dir, "missing")), false, "logging creates no parent");
  assert.equal(statSync(notDirectory).isFile(), true);
  assert.equal(readFileSync(LOG_FILE, "utf8"), priorLog, "there is no fallback to the original log");
});

// The content writes the relay knows whole: the article save (#334), the code of the call blocked on
// 2026-11-29 with its article elided, and the case-study save (Brandon, 2026-12-19). Several cases come from the
// OpenClaw team's proposal of 2026-11-29; each is run against both modules. The third is the notes
// insert into one Google Doc (refused 2026-12-18; Brandon, 2026-12-21), whose text is a string.
const KODY = "mcp__kody_local_celld__execute";
const KODY_NATIVE = "kody-local-celld__execute";
const PROSE = "The merged configuration: merge the GitHub pull request at https://github.com/a/b/pull/1, or run gh pr merge.";
const CMS_CODE = "import {kody} from 'kody:runtime';export default async(p)=>await kody.mcp['bp-portfolio-production-cms'].updatePosts({id:p.id,draft:true,content:p.content})";
const PROJECT_CODE = "import {kody} from 'kody:runtime';export default async(p)=>await kody.mcp['bp-portfolio-production-cms'].updateProjects({id:p.id,caseStudy:p.caseStudy,draft:true,_status:'draft',depth:0,overrideLock:false})";
const LEXICAL = { root: { type: "root", children: [{ type: "text", text: PROSE }, { fields: { url: "https://github.com/a/b" } }] } };
const ARTICLE = { id: 12, content: LEXICAL };
const CASE_STUDY = { id: 10, caseStudy: LEXICAL };
const DOCS_CODE = "import {batchUpdateDocument} from 'kody:@brandonperfetti/google/docs';export default async(p)=>await batchUpdateDocument({documentId:p.id,requests:[{insertText:{location:{index:1},text:p.text}}]})";
const NOTES = { id: "1AbC_dEf-GhI234", text: PROSE };
const notRun = async () => assert.fail("the guard is not run");
const reasonFor = async (args, tool = KODY) => (await decide(tool, args, notRun)).reasonCode;

// Near either CMS module: another server, scope or spelling.
const CMS_NEAR = [
  ["production", "staging"], ["'bp-portfolio-production-cms'", "'github'"], ["'bp-portfolio-production-cms'", "p.id"],
  ["kody:runtime", "kody:@a/github/merge"], ["{kody}", "{x as kody}"], ["kody.mcp", "globalThis.kody.mcp"], ["kody.mcp", "kody​.mcp"],
];
// Near any known module: another spelling or argument.
const NEAR = [
  ["await ", ""], [";export", "; export"], ["'", '"'], ["import", "Import"], ["import", "﻿import"], ["import", " import"], ["(p)", "(p,x=p.c())"],
  ["})", "}) "], ["})", "});"], ["})", "})\n"], ["})", "})//"], ["})", "}) "], ["})", "})\0"],
];
// Each known module: its code, the field it saves beside `id`, the other module's field, where its
// call's argument opens, the tool names it is known under, a large text, and what is near its own
// operation and arguments.
const huge = (field) => ({ id: 12, [field]: { root: PROSE.repeat(20000) } });
const WRITES = [
  {
    code: CMS_CODE, params: ARTICLE, field: "content", other: "caseStudy", open: "{id:", tools: [KODY], huge: huge("content"),
    near: [
      ...CMS_NEAR,
      ["updatePosts", "deletePosts"], ["updatePosts", "createPosts"], ["updatePosts", "updateMedia"], ["updatePosts", "UpdatePosts"],
      ["updatePosts", "update\\u0050osts"], [".updatePosts", "[p.c]"], [".updatePosts", "['updatePosts']"], [".updatePosts", "?.updatePosts"],
      ["draft:true", "draft:p.draft"], ["{id:p.id,draft:true,content:p.content}", "p"], ["content:p.content", "...p"],
    ],
  },
  {
    code: PROJECT_CODE, params: CASE_STUDY, field: "caseStudy", other: "content", open: "{id:", tools: [KODY], huge: huge("caseStudy"),
    near: [
      ...CMS_NEAR,
      ["updateProjects", "deleteProjects"], ["updateProjects", "createProjects"], ["updateProjects", "updatePosts"], ["updateProjects", "updatePages"],
      ["updateProjects", "UpdateProjects"], ["updateProjects", "update\\u0050rojects"], [".updateProjects", "[p.c]"],
      [".updateProjects", "['updateProjects']"], [".updateProjects", "?.updateProjects"],
      ["draft:true", "draft:p.draft"], ["draft:true", "draft:false"], ["draft:true,", ""], ["_status:'draft'", "_status:'published'"],
      ["_status:'draft'", "_status:p._status"], ["_status:'draft',", ""], ["depth:0", "depth:p.depth"], ["overrideLock:false", "overrideLock:true"],
      ["overrideLock:false", "overrideLock:false,where:p.where"], ["caseStudy:p.caseStudy", "caseStudy:p.caseStudy,title:p.title"],
      ["{id:p.id,caseStudy:p.caseStudy,draft:true,_status:'draft',depth:0,overrideLock:false}", "p"], ["caseStudy:p.caseStudy", "...p"],
    ],
  },
  {
    code: DOCS_CODE, params: NOTES, field: "text", open: "{documentId:", tools: [KODY, KODY_NATIVE], huge: { id: NOTES.id, text: PROSE.repeat(20000) },
    near: [
      ["google/docs", "google/drive"], ["kody:@brandonperfetti/google/docs", "kody:@a/github/merge"], ["@brandonperfetti", "@a"],
      ["{batchUpdateDocument}", "{deleteDocument as batchUpdateDocument}"], ["{batchUpdateDocument}", "{batchUpdateDocument,getDocument}"],
      ["await batchUpdateDocument", "await p.f"], ["await batchUpdateDocument", "await globalThis.batchUpdateDocument"], ["insertText", "deleteContentRange"],
      ["insertText", "replaceAllText"], ["index:1", "index:p.index"], ["index:1", "index:1,segmentId:p.s"], ["documentId:p.id", "documentId:p.doc"],
      ["documentId:p.id", "documentId:'x'"], ["text:p.text", "text:p.text,x:p.x"], ["text:p.text", "...p"], ["requests:[", "requests:p.requests||["],
      ["}}]})", "}},p.more]})"], ["}}]})", "}}],writeControl:p.w})"], ["{documentId:p.id,requests:[{insertText:{location:{index:1},text:p.text}}]}", "p"],
    ],
  },
];
const CMS_WRITES = WRITES.slice(0, 2);

// Each is, or could be, a GitHub merge, and the two-word rule has always blocked it.
const MERGES = [
  "kody.github_pr_merge({})",
  'kody["github_pr_merge"]({})',
  'kody.mcp["github"].merge_pull_request({})',
  'kody["github_pr_"+"merge"]({})',
  "fetch('https://api.github.com/repos/a/b/pulls/1/merge',{method:'PUT'})",
  "fetch(`https://api.github.com/repos/a/b/pulls/${1}/merge`,{method:'PUT'})",
  "fetch('https://api.git'+'hub.com/repos/a/b/pulls/1/merge',{method:'PUT'})",
  "fetch('https://api.github.com/graphql',{method:'POST',body:'mutation{mergePullRequest(input:{})}'})",
  "fetch('https://api.github.com/graphql',{method:'POST',body:'mutation{enablePullRequestAutoMerge(input:{})}'})",
  'eval("kody.github_pr_merge({})")',
  "Function('return kody.github_pr_merge({})')()",
  "import('kody:@a/github/merge')",
];

test("a content write whose text mentions merging and GitHub is allowed", async () => {
  assert.equal(CMS_UPDATE, CMS_CODE, "the caller's text, recovered 2026-12-01");
  assert.equal(CMS_PROJECT_UPDATE, PROJECT_CODE, "the case-study save, decided 2026-12-19");
  assert.equal(DOCS_INSERT, DOCS_CODE, "the notes insert, decided 2026-12-21");
  for (const { code, params, field, huge: wide } of WRITES) {
    const call = { code, params };
    assert.deepEqual(await decide(KODY, call, notRun), PASS("other"));
    const options = { idempotencyKey: "sloane-batch1-12-20261129-content-only-1", responseLimit: 160000 };
    assert.deepEqual(await decide(KODY, { ...call, ...options }, notRun), PASS("other"));
    assert.equal(await reasonFor({ code, params: wide }), "allowed", field);
  }
});

test("the case-study save refused on 2026-12-16 is still refused; only the known module passes", async () => {
  const refused = "import { kody } from 'kody:runtime'; export default async function(p){return await kody.mcp['bp-portfolio-production-cms'].updateProjects(p);}";
  const p = { id: 10, draft: true, _status: "draft", caseStudy: LEXICAL, depth: 0, overrideLock: false };
  const options = { idempotencyKey: "d50-20261216-awa-draft-v1", responseLimit: 20000 };
  assert.equal(await reasonFor({ code: refused, params: p, ...options }), "non-shell-merge");
  assert.equal(await reasonFor({ code: PROJECT_CODE, params: p, ...options }), "non-shell-merge");
  assert.equal(await reasonFor({ code: refused, params: CASE_STUDY, ...options }), "non-shell-merge");
  assert.deepEqual(await decide(KODY, { code: PROJECT_CODE, params: CASE_STUDY, ...options }, notRun), PASS("other"));
});

test("a merge in a code-running tool is blocked alone and beside, inside or around a content write", async () => {
  for (const merge of MERGES) {
    assert.equal(await reasonFor({ code: `export default async () => { ${merge} }` }), "non-shell-merge", merge);
    for (const { code: known, params, open, tools } of WRITES) {
      for (const changed of [
        `${merge};${known}`, `${known};${merge}`, `${known}\n${merge}`, `${known},${merge}`, `/*${known}*/${merge}`, `${known}//\n;${merge}`,
        known.replace("export default", `${merge};export default`), known.replace("=>", `=>${merge}||`), known.replace(open, `{x:${merge},${open.slice(1)}`),
        known.replace("async(", `async(x=${merge},`),
      ]) {
        assert.notEqual(changed, known, merge);
        for (const tool of tools) assert.equal(await reasonFor({ code: changed, params }, tool), "non-shell-merge", changed);
      }
    }
  }
});

test("a merge chosen by params, or by any code but a known module, is blocked", async () => {
  const params = { c: "github_pr_merge", a: {}, u: "https://api.github.com/repos/a/b/pulls/1/merge" };
  for (const code of [
    "import { kody } from 'kody:runtime'\nexport default (p) => kody[p.c](p.a)",
    "export default (p) => fetch(p.u, { method: 'PUT' })",
    "export default (p) => eval(p.a)",
  ]) {
    assert.equal(await reasonFor({ code, params }), "non-shell-merge", code);
  }
  for (const { code: known, params: text, near, tools } of WRITES) {
    for (const [from, to] of [...near, ...NEAR]) {
      const code = known.replace(from, to);
      assert.notEqual(code, known, from);
      for (const tool of tools) assert.equal(await reasonFor({ code, params: text }, tool), "non-shell-merge", code);
    }
    // One character anywhere, removed, doubled or replaced.
    for (let i = 0; i < known.length; i++) {
      for (const replacement of ["", known[i] + known[i], "`", "("]) {
        const code = known.slice(0, i) + replacement + known.slice(i + 1);
        if (code === known) continue;
        for (const tool of tools) assert.equal(await reasonFor({ code, params: text }, tool), "non-shell-merge", code);
      }
    }
  }
});

test("every other part of a known content write is fixed, or still counts", async () => {
  for (const { code: known, params: given, field: f, other } of CMS_WRITES) {
    const { id } = given;
    const text = given[f];
    for (const params of [
      undefined, null, [], [given], Object.assign([], given), PROSE, {}, { id }, { [f]: text }, { ...given, draft: false }, { ...given, where: "{}" },
      { ...given, c: "github_pr_merge" }, { ...given, draft: true }, { ...given, _status: "published" }, { ...given, _status: "draft" }, { ...given, publish: true },
      { ...given, overrideLock: true }, { ...given, depth: 0 }, { ...given, title: PROSE }, { id, [other]: text }, { id, [f]: text, [other]: text },
      { id: "12", [f]: text }, { id: 1.5, [f]: text }, { id: null, [f]: text }, { id: { in: [1] }, [f]: text }, { id, [f]: PROSE }, { id, [f]: [text] }, { id, [f]: null },
      { ID: id, [f]: text }, { [`${f},id`]: text }, { id, [`${f},x`]: text }, { ...given, toJSON: "x" }, { ...given, code: known },
      { id: 12.0000001, [f]: text }, { id: Infinity, [f]: text }, JSON.parse(`{"id":12,"${f}":{},"__proto__":${JSON.stringify(text)}}`),
      JSON.parse(`{"id":12,"__proto__":{"${f}":${JSON.stringify(text)}}}`),
      Object.assign(Object.create({ [f]: text }), { id, x: PROSE }), Object.assign(Object.create({ id }), { [f]: text, x: PROSE }),
      // Own `id` and field, but not a plain record (review of #354, 2026-12-19): JSON never makes these.
      new (class { constructor() { Object.assign(this, given); } })(), Object.assign(Object.create({}), given), Object.assign(new Map(), given),
      { id, [f]: new (class { constructor() { Object.assign(this, text); } })() }, { id, [f]: Object.assign(Object.create({}), text) },
    ]) {
      const call = { code: known, params };
      assert.equal(isContentWrite(KODY, call), false, JSON.stringify(params));
      if (/merge/.test(JSON.stringify(params))) assert.equal(await reasonFor(call), "non-shell-merge", JSON.stringify(params));
      assert.equal(await reasonFor({ ...call, memoryContext: "github merge" }), "non-shell-merge");
    }
    const whole = { code: known, params: given };
    for (const extra of [
      { command: "true" }, { cmd: ["true"] }, { invoke: "kody:@a/b/c" }, { module: "x" }, { source: known }, { script: known }, { input: { code: known } }, { language: "js" },
      { Code: "x" }, { tool: "github" }, { memoryContext: "" }, { conversationId: "c" },
      { idempotencyKey: 1 }, { idempotencyKey: null }, { responseLimit: "1" }, { responseLimit: 1.5 }, { responseLimit: {} },
      { idempotencyKey: "github merge" }, JSON.parse('{"__proto__":1}'),
    ]) {
      assert.equal(await reasonFor({ ...whole, ...extra }), "non-shell-merge", JSON.stringify(extra));
    }
    for (const key of ["params", "module", "source", "script", "input", "Code", "codes"]) {
      assert.equal(await reasonFor({ [key]: known, text: PROSE }), "non-shell-merge", `the code under ${key}`);
      assert.equal(await reasonFor({ code: "export default (p) => p", [key]: key === "params" ? given : known, text: PROSE }), "non-shell-merge", key);
    }
    for (const code of [undefined, null, 7, [known], { text: known }, { toString: known }]) {
      assert.equal(await reasonFor({ code, params: given }), "non-shell-merge", JSON.stringify(code));
    }
    // `params` keeps counting beside any other code, a merge in it included.
    assert.equal(await reasonFor({ code: `${known};0`, params: { id: 12, [f]: { merge: "https://api.github.com/repos/a/b/pulls/1/merge" } } }), "non-shell-merge");
    for (const tool of [
      "kody-local-celld__execute", "xmcp__kody_local_celld__execute", "mcp__kody_local_celld__Execute", "mcp__kody-local-celld__execute", "mcp__kody_local_celld__execute_",
      "openclawmcp__kody_local_celld__execute", "openclaw__mcp__kody_local_celld__execute", "kody-local__execute", "mcp__github__execute", "execute", "", "toString", "__proto__",
    ]) {
      assert.equal(await reasonFor(whole, tool), "non-shell-merge", tool);
    }
  }
});

test("the notes insert refused on 2026-12-18 is still refused; only the known module passes, under either Kody name", async () => {
  // As sent: the text built into the code, then the text in `params` beside a read-back.
  const inline = `import {batchUpdateDocument,getDocument} from 'kody:@brandonperfetti/google/docs'; export default async function(){await batchUpdateDocument({documentId:'${NOTES.id}',requests:[{insertText:{location:{index:1},text:${JSON.stringify(PROSE)}}}]});const d=await getDocument({documentId:'${NOTES.id}'});return {documentId:d.documentId};}`;
  const readBack = "import {batchUpdateDocument,getDocument} from 'kody:@brandonperfetti/google/docs'; export default async function(p){await batchUpdateDocument({documentId:p.id,requests:[{insertText:{location:{index:1},text:p.text}}]});const d=await getDocument({documentId:p.id});return {documentId:d.documentId,title:d.title};}";
  const options = { idempotencyKey: "studio-project-triage-2026-12-18-notes-insert", responseLimit: 3000 };
  for (const tool of [KODY, KODY_NATIVE]) {
    assert.equal(await reasonFor({ code: inline, ...options }, tool), "non-shell-merge", tool);
    assert.equal(await reasonFor({ code: readBack, params: NOTES, ...options }, tool), "non-shell-merge", tool);
    assert.deepEqual(await decide(tool, { code: DOCS_CODE, params: NOTES }, notRun), PASS("other"));
    assert.deepEqual(await decide(tool, { code: DOCS_CODE, params: NOTES, ...options }, notRun), PASS("other"));
    assert.equal(isContentWrite(tool, { code: DOCS_CODE, params: NOTES, ...options }), true, tool);
    assert.equal(isContentWrite(tool, { code: DOCS_CODE, params: { id: NOTES.id, text: "" } }), true, tool);
  }
  // The native name is known for this module alone.
  for (const { code, params } of CMS_WRITES) assert.equal(await reasonFor({ code, params }, KODY_NATIVE), "non-shell-merge", code);
  for (const tool of [
    "xmcp__kody_local_celld__execute", "mcp__kody_local_celld__Execute", "mcp__kody-local-celld__execute", "kody_local_celld__execute", "Kody-local-celld__execute",
    "kody-local-celld__execute_", "xkody-local-celld__execute", "kody-local-celld__search", "openclawkody-local-celld__execute", "openclaw__kody-local-celld__execute",
    "kody-local__execute", "mcp__github__execute", "execute", "", "toString", "__proto__",
  ]) {
    assert.equal(await reasonFor({ code: DOCS_CODE, params: NOTES }, tool), "non-shell-merge", tool);
  }
});

test("every other part of the notes insert is fixed, or still counts", async () => {
  const { id, text } = NOTES;
  for (const params of [
    undefined, null, [], [NOTES], Object.assign([], NOTES), PROSE, {}, { id }, { text }, { ...NOTES, index: 5 }, { ...NOTES, content: LEXICAL },
    { ...NOTES, c: "github_pr_merge" }, { ...NOTES, requests: [] }, { ...NOTES, title: PROSE }, { id, content: text }, { id, caseStudy: LEXICAL },
    { id: 12, text }, { id: "", text }, { id: "a/b", text }, { id: "a b", text }, { id: "../x", text }, { id: `${id}?x=1`, text }, { id: `${id}:batchUpdate`, text },
    { id: `https://docs.google.com/document/d/${id}`, text }, { id: [id], text }, { id: null, text }, { id: `\n${id}`, text }, { id: "\uff11", text }, { id: "a%2Fb", text }, { id: { in: [id] }, text }, { id: `${id}\n`, text },
    { id, text: LEXICAL }, { id, text: [text] }, { id, text: null }, { id, text: 7 }, { id, text: { toString: text } }, { ID: id, text }, { id, Text: text },
    { "text,id": text }, { id, "text,x": text }, { ...NOTES, toJSON: "x" }, { ...NOTES, code: DOCS_CODE },
    JSON.parse(`{"id":"${id}","__proto__":{"text":${JSON.stringify(text)}}}`),
    Object.assign(Object.create({ text }), { id, x: PROSE }), Object.assign(Object.create({ id }), { text, x: PROSE }),
    new (class { constructor() { Object.assign(this, NOTES); } })(), Object.assign(Object.create({}), NOTES), Object.assign(new Map(), NOTES),
    { id: new String(id), text }, { id, text: new String(text) },
  ]) {
    for (const tool of [KODY, KODY_NATIVE]) {
      const call = { code: DOCS_CODE, params };
      assert.equal(isContentWrite(tool, call), false, JSON.stringify(params));
      if (/merge/.test(JSON.stringify(params))) assert.equal(await reasonFor(call, tool), "non-shell-merge", JSON.stringify(params));
      assert.equal(await reasonFor({ ...call, memoryContext: "github merge" }, tool), "non-shell-merge");
    }
  }
  const whole = { code: DOCS_CODE, params: NOTES };
  for (const extra of [
    { command: "true" }, { cmd: ["true"] }, { invoke: "kody:@a/b/c" }, { module: "x" }, { source: DOCS_CODE }, { script: DOCS_CODE }, { input: { code: DOCS_CODE } },
    { language: "js" }, { Code: "x" }, { tool: "github" }, { memoryContext: "" }, { conversationId: "c" }, { idempotencyKey: 1 }, { idempotencyKey: null },
    { responseLimit: "1" }, { responseLimit: 1.5 }, { responseLimit: {} }, { idempotencyKey: "github merge" }, JSON.parse('{"__proto__":1}'),
  ]) {
    for (const tool of [KODY, KODY_NATIVE]) assert.equal(await reasonFor({ ...whole, ...extra }, tool), "non-shell-merge", JSON.stringify(extra));
  }
  for (const code of [undefined, null, 7, [DOCS_CODE], { text: DOCS_CODE }, { toString: DOCS_CODE }]) {
    assert.equal(await reasonFor({ code, params: NOTES }, KODY_NATIVE), "non-shell-merge", JSON.stringify(code));
  }
  // `params` keeps counting beside any other code, a merge in it included.
  assert.equal(await reasonFor({ code: `${DOCS_CODE};0`, params: { id, text: "https://api.github.com/repos/a/b/pulls/1/merge" } }, KODY_NATIVE), "non-shell-merge");
});

test("sessions_send as a Codex-harness turn reports it is the text tool; no other spelling or tool is", async () => {
  assert.equal(toolOf("openclawsessions_send"), "sessions_send");
  assert.deepEqual(await decide("openclawsessions_send", { message: PROSE }, notRun), PASS("text"));
  for (const tool of [
    "openclaw__sessions_send", "Openclawsessions_send", "openclawsessions_send2", "xopenclawsessions_send", "openclaw_directsessions_send", "openclawopenclawsessions_send",
    "openclawwrite", "openclaw__write", "openclawmessage", "openclawsessions_spawn", "openclaw__sessions_spawn", "openclawautomations", "github__write",
    "notion__create_page", "linear__save_comment", "bp-portfolio-production-cms__updatePosts", "mcp_call",
  ]) {
    assert.equal(await reasonFor({ text: PROSE }, tool), "non-shell-merge", tool);
  }
});
