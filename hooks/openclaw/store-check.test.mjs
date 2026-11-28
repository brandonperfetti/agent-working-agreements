// Tests for the OpenClaw store check: node --test hooks/openclaw/store-check.test.mjs
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import plugin, { ask, finalizeDecision, toolPayload } from "./awa-store-check.mjs";

// Scratch never goes in an `_agent/` store (#326).
assert.equal(spawnSync("/usr/bin/python3", ["-I", new URL("../claude-code/store_check.py", import.meta.url).pathname, "scratch", tmpdir()]).status, 0);
const script = (text) => {
  const path = join(mkdtempSync(join(tmpdir(), "awa-store-check-")), "check.py");
  writeFileSync(path, text);
  return path;
};

test("a crash, a hang, a missing check and unreadable output all say nothing", async () => {
  assert.equal(await ask({}, 3000, script("raise SystemExit(3)")), undefined);
  assert.equal(await ask({}, 300, script("import time; time.sleep(30)")), undefined);
  assert.equal(await ask({}, 3000, "/nonexistent/check.py"), undefined);
  assert.equal(await ask({}, 3000, script("print('x')")), undefined);
  assert.deepEqual(await ask({}, 3000, script("")), {});
});

test("a call with no working directory resolves relative paths outside every store", () => {
  const payload = toolPayload("PreToolUse", { toolName: "exec", params: { command: "ls _agent/x" }, toolCallId: "c" }, { sessionId: "s" });
  assert.equal(payload.cwd, "/");
  assert.equal(toolPayload("PreToolUse", { params: { workdir: "/w" } }, {}).cwd, "/w");
  assert.equal(toolPayload("PreToolUse", { params: { workdir: "rel" } }, {}).cwd, "/");
});

test("only a block revises, once, under this plugin's own key", () => {
  assert.equal(finalizeDecision(undefined), undefined);
  assert.equal(finalizeDecision({ systemMessage: "inventory" }), undefined);
  const decision = finalizeDecision({ decision: "block", reason: "r" });
  assert.deepEqual([decision.action, decision.retry.maxAttempts, decision.retry.idempotencyKey], ["revise", 1, "awa-store-check"]);
});

test("no tool handler ever returns a decision, whatever it is given", async () => {
  const handlers = {};
  plugin.register({ on: (name, handler) => { handlers[name] = handler; } });
  assert.deepEqual(Object.keys(handlers).sort(), ["after_tool_call", "before_agent_finalize", "before_tool_call"]);
  for (const name of ["before_tool_call", "after_tool_call"]) {
    for (const [event, ctx] of [[undefined, undefined], [{}, {}], [{ params: 7 }, { sessionId: "awa-test" }], [{ toolName: "exec", params: { command: "ls /tmp" } }, { sessionId: "awa-test" }]]) {
      assert.equal(await handlers[name](event, ctx), undefined);
    }
  }
  assert.equal(await handlers.before_agent_finalize({}, {}), undefined);
});
