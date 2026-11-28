// OpenClaw plugin: hands tool calls and the natural end of a turn to hooks/claude-code/store_check.py,
// which says what this session added to an `_agent/` store (#326). It denies no call: every handler
// answers before OpenClaw's own timeout and swallows every failure, because a before_tool_call handler
// that throws or times out blocks the call. An embedded turn drops a revision after a tool call with
// side effects (measured on OpenClaw 2026.11.9), so there the closeout check is the control.
// Not installed: no installer copies it, and before_agent_finalize needs a grant nobody has given.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

export const PLUGIN_ID = "awa-store-check";
const BESIDE = fileURLToPath(new URL("./store_check.py", import.meta.url));
const CHECK = existsSync(BESIDE) ? BESIDE : fileURLToPath(new URL("../claude-code/store_check.py", import.meta.url));
const TOOL_MS = 3000;
const STOP_MS = 13000; // before_agent_finalize gets 15 s, and store_check's own walk budget is longer

// The check's JSON reply, or undefined: no python, a crash, a hang and unreadable output all say nothing.
export function ask(payload, ms, check = CHECK) {
  return new Promise((resolve) => {
    let out = "";
    let child;
    const done = (value) => { clearTimeout(timer); resolve(value); };
    const timer = setTimeout(() => { child?.kill("SIGKILL"); resolve(undefined); }, ms);
    try {
      child = spawn("/usr/bin/python3", ["-I", check], { stdio: ["pipe", "pipe", "ignore"] });
      child.on("error", () => done(undefined));
      child.stdin.on("error", () => {});
      child.stdout.on("data", (chunk) => { out += chunk; });
      child.on("close", (code) => { try { done(out || code ? JSON.parse(out) : {}); } catch { done(undefined); } });
      child.stdin.end(JSON.stringify(payload));
    } catch {
      done(undefined);
    }
  });
}

// One OpenClaw tool event as a client hook's input. An embedded call carries no working directory:
// `/` then makes every relative path resolve outside the store, so none is guessed at.
export function toolPayload(name, event, ctx) {
  const params = event?.params && typeof event.params === "object" ? event.params : {};
  const own = [params.workdir, params.cwd].find((path) => typeof path === "string" && path.startsWith("/"));
  return {
    hook_event_name: name,
    session_id: ctx?.sessionId,
    cwd: own ?? "/",
    tool_name: event?.toolName,
    tool_use_id: event?.toolCallId ?? ctx?.toolCallId,
    tool_input: { ...params, workdir: own, cwd: own },
  };
}

export function finalizeDecision(reply, log) {
  if (reply?.systemMessage) log?.(reply.systemMessage);
  if (reply?.decision !== "block") return undefined;
  log?.(reply.reason);
  return {
    action: "revise",
    reason: reply.reason,
    retry: { instruction: reply.reason, idempotencyKey: PLUGIN_ID, maxAttempts: 1 },
  };
}

export default {
  id: PLUGIN_ID,
  name: "AWA store check",
  description: "Reports what a session added to an _agent/ store; denies nothing.",
  register(api) {
    const quiet = async (work) => { try { return await work(); } catch { return undefined; } };
    const record = (name) => async (event, ctx) => {
      await quiet(() => ctx?.sessionId && ask(toolPayload(name, event, ctx), TOOL_MS));
      return undefined;
    };
    api.on("before_tool_call", record("PreToolUse"), { timeoutMs: 10000 });
    api.on("after_tool_call", record("PostToolUse"));
    api.on("before_agent_finalize", (event, ctx) => quiet(async () => {
      const session = event?.sessionId ?? ctx?.sessionId;
      if (!session) return undefined;
      const cwd = event?.cwd ?? ctx?.workspaceDir ?? "/";
      const reply = await ask({ hook_event_name: "Stop", session_id: session, cwd, walk_seconds: 11 }, STOP_MS) ??
        { systemMessage: "store_check: this turn was not checked; run `store_check.py check --under <your folder>`." };
      return finalizeDecision(reply, (text) => api.logger?.warn?.(text));
    }));
  },
};
