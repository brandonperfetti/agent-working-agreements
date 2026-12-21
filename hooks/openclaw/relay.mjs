// The decision behind the awa-guard-git OpenClaw plugin: every shell command an OpenClaw agent
// runs goes to hooks/claude-code/guard_git.py, unchanged, and anything but a clean pass blocks.
// The guard owns the rules (force-pushes, release-branch pushes, RULE ZERO, PR merges into a
// protected base save the delegated route's one form); this file only carries a command to it
// and reads its verdict, failing closed. It imports nothing from OpenClaw, so it is tested alone.
import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { basename, dirname, isAbsolute, join } from "node:path";

export const PLUGIN_ID = "awa-guard-git";
export const INSTALL_DIR = join(homedir(), ".openclaw", "hooks", "awa-guard");
export const GUARD = join(INSTALL_DIR, "guard_git.py");
export const PYTHON = "/usr/bin/python3";
export const GUARD_TIMEOUT_MS = 10000;

// Shell tools by name, OpenClaw's and Codex-native ones alike: one of these with no command the
// relay can read is blocked, never passed.
export const SHELL_TOOLS = new Set([
  "exec", "bash", "shell", "local_shell", "exec_command", "shell_command", "unified_exec",
  "gateway_exec", "container.exec",
]);
// Tools whose parameters are text: a file, a patch, a message, a search or a plan (`update_plan`,
// renamed `progress_card`, only shows its steps). A merge named in them is prose, not a call. Every
// other tool that names GitHub and a merge (an MCP tool such as Kody's execute, a process write) is
// blocked, but for the text in the known content writes below: no API call is an equivalent route.
export const TEXT_TOOLS = new Set([
  "read", "write", "edit", "apply_patch", "message", "sessions_send", "sessions_spawn", "memory_write",
  "memory_search", "memory_get", "web_search", "web_fetch", "session_status", "tool_search",
  "update_plan", "progress_card", "sessions_yield",
]);
// OpenClaw tools whose prose fields are text but whose other fields act: a scheduled job's prompt
// and labels, and a GitHub publication's title, body and evidence. Only those fields stop counting;
// a job's argv, command or script and the publisher's `action` (its one merge) still count.
// `cron` is the automations tool's other name; add and update both carry the job in `job`.
const JOB_PROSE = { nested: ["job"], fields: ["name", "description", "displayName", "names"], payload: ["message", "text"] };
export const PROSE_FIELDS = new Map([
  ["automations", JOB_PROSE],
  ["cron", JOB_PROSE],
  ["github_publish", { fields: ["title", "body", "evidence", "expectedTitle", "expectedBody"] }],
]);
// Tools that send input to a running shell session: OpenClaw's, and the Codex harness's twin.
export const SESSION_TOOLS = new Set(["process", "gateway_process"]);
// A Codex-harness turn reports an OpenClaw dynamic tool to the hook with its namespace attached
// (`openclawgateway_exec`, measured on OpenClaw 2026.11.1; the model sees `openclaw__gateway_exec`),
// and the bridge then calls it by its own name. Both spellings are the same shell or session tool.
const NAMESPACES = ["openclaw__", "openclaw"];
// Text and prose tools reported with a namespace: refused calls of 2026-11-26, 2026-11-28 and
// December 2026. `openclaw_direct` (`openclaw_directsessions_yield`) is read for these alone; a
// shell or session tool under it is unmeasured, so it stays a non-shell tool.
const DIRECT = "openclaw_direct";
const NAMESPACED_TEXT = new Set(["sessions_yield", ...PROSE_FIELDS.keys()]);
const CODEX_SESSIONS_SEND = "openclawsessions_send";
export function toolOf(name) {
  if (typeof name !== "string") return name;
  if (name === CODEX_SESSIONS_SEND) return "sessions_send";
  if (name.startsWith(DIRECT)) return NAMESPACED_TEXT.has(name.slice(DIRECT.length)) ? name.slice(DIRECT.length) : name;
  for (const prefix of NAMESPACES) {
    const rest = name.slice(prefix.length);
    if (name.startsWith(prefix) && (SHELL_TOOLS.has(rest) || SESSION_TOOLS.has(rest) || NAMESPACED_TEXT.has(rest))) return rest;
  }
  return name;
}
// Kody's execute runs the JavaScript it is given, so what a call does is in its code (#334). The
// relay does not parse JavaScript: it knows three whole modules, compared character for character
// and under their caller's tool name. Two save as a draft in the production CMS one article's
// content or one project's case study (Brandon, 2026-12-19); the third inserts text at the start of
// one Google Doc (meeting notes, refused 2026-12-18; Brandon, 2026-12-21). The text is in `params`,
// which Kody hands the module as JSON. Any other code, these with anything added or changed
// included, keeps the two-word rule in decide.
const KODY_TOOL = "mcp__kody_local_celld__execute";
// The same Kody tool as a Code Mode cell's `MCP.kodyLocalCelld.execute` reports it (2026-12-18).
const KODY_NATIVE = "kody-local-celld__execute";
export const CMS_UPDATE = "import {kody} from 'kody:runtime';export default async(p)=>await kody.mcp['bp-portfolio-production-cms'].updatePosts({id:p.id,draft:true,content:p.content})";
export const CMS_PROJECT_UPDATE = "import {kody} from 'kody:runtime';export default async(p)=>await kody.mcp['bp-portfolio-production-cms'].updateProjects({id:p.id,caseStudy:p.caseStudy,draft:true,_status:'draft',depth:0,overrideLock:false})";
export const DOCS_INSERT = "import {batchUpdateDocument} from 'kody:@brandonperfetti/google/docs';export default async(p)=>await batchUpdateDocument({documentId:p.id,requests:[{insertText:{location:{index:1},text:p.text}}]})";
const isDocId = (value) => typeof value === "string" && /^[A-Za-z0-9_-]+$/.test(value);
const isString = (value) => typeof value === "string";
// Each known module: the tool names it is known under, the one field beside `id` that carries its
// text, and what `id` and that text must be.
const KNOWN_WRITES = new Map([
  [CMS_UPDATE, { tools: [KODY_TOOL], field: "content", id: Number.isInteger, text: isRecord }],
  [CMS_PROJECT_UPDATE, { tools: [KODY_TOOL], field: "caseStudy", id: Number.isInteger, text: isRecord }],
  [DOCS_INSERT, { tools: [KODY_TOOL, KODY_NATIVE], field: "text", id: isDocId, text: isString }],
]);
const WRITE_KEYS = new Set(["code", "params", "idempotencyKey", "responseLimit"]);

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** A plain record, as JSON makes one: its prototype is Object's own, or none. */
function isRecord(value) {
  if (!isObject(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

/** A tool call's parameters with its prose fields left out (PROSE_FIELDS); anything else as given. */
export function countedArgs(toolName, args) {
  const spec = PROSE_FIELDS.get(toolName);
  if (!spec) return args;
  const strip = (object, keys) => (isObject(object) ? Object.fromEntries(Object.entries(object).filter(([key]) => !keys.includes(key))) : object);
  const counted = strip(args, spec.fields);
  for (const key of spec.nested ?? []) {
    if (!isObject(counted[key])) continue;
    const inner = strip(counted[key], spec.fields);
    if (spec.payload && isObject(inner.payload)) inner.payload = strip(inner.payload, spec.payload);
    counted[key] = inner;
  }
  return counted;
}

/** Whether a tool call is, whole, one of the known content writes. */
export function isContentWrite(toolName, args) {
  const { code, params, idempotencyKey, responseLimit } = args;
  const write = typeof code === "string" ? KNOWN_WRITES.get(code) : undefined;
  if (write === undefined || !write.tools.includes(toolName)) return false;
  if (!Object.keys(args).every((key) => WRITE_KEYS.has(key))) return false;
  if (idempotencyKey !== undefined && typeof idempotencyKey !== "string") return false;
  if (responseLimit !== undefined && !Number.isInteger(responseLimit)) return false;
  if (!isRecord(params) || Object.keys(params).length !== 2) return false;
  return Object.hasOwn(params, "id") && write.id(params.id) && Object.hasOwn(params, write.field) && write.text(params[write.field]);
}

// Codex reports its native apply_patch to the hook under that name, with the raw patch in `command`
// and no other field; it parses and applies the patch, and no part of it is run (#344; read on
// OpenClaw 2026.11.9 with Codex 0.172.0). This is Codex's documented grammar, whole. Anything else,
// what only its lenient parser takes included (a heredoc, CRLF, space around the envelope, an
// environment line), keeps the command path in decide.
const FILE_LINE = /^\*\*\* (Add|Delete|Update) File: [!-~]/;
const MOVE_LINE = /^\*\*\* Move to: [!-~]/;
export function isPatch(text) {
  if (text.includes("\r")) return false;
  const lines = text.split("\n");
  if (lines.at(-1) === "") lines.pop();
  if (lines.length < 3 || lines[0] !== "*** Begin Patch" || lines.at(-1) !== "*** End Patch") return false;
  let operation; // of the file the line belongs to
  let previous; // what the line before was
  // An added or updated file has a line, and a context marker is followed by one.
  const open = () => operation === undefined || previous === "context" || (operation !== "Delete" && (previous === "file" || previous === "move"));
  for (const line of lines.slice(1, -1)) {
    const file = FILE_LINE.exec(line);
    if (file) {
      if (operation !== undefined && open()) return false;
      operation = file[1];
      previous = "file";
      continue;
    }
    if (previous === "end") return false;
    if (operation === "Add" ? line.startsWith("+") : operation === "Update" && /^[-+ ]/.test(line)) previous = "change";
    else if (operation !== "Update") return false;
    else if (previous !== "context" && (line === "@@" || line.startsWith("@@ "))) previous = "context";
    else if (previous === "file" && MOVE_LINE.test(line)) previous = "move";
    else if (previous === "change" && line === "*** End of File") previous = "end";
    else return false;
  }
  return !open();
}

/** Whether a tool call is, whole, a native Codex patch: the name as it was called, and one field. */
export function isNativePatch(calledAs, params) {
  if (calledAs !== "apply_patch" || !isObject(params)) return false;
  return Reflect.ownKeys(params).length === 1 && Object.hasOwn(params, "command") && typeof params.command === "string" && isPatch(params.command);
}

const SHELL_BINARIES = new Set(["bash", "sh", "zsh"]);
const MERGE = /merge/i;
const GITHUB = /(^|[^A-Za-z0-9_-])gh([^A-Za-z0-9_-]|$)|github|pulls?\b|pull_?request/i;
// Any case: on a case-insensitive disk `GIT` runs git.
const SHELL_WORD = /(^|[^A-Za-z0-9_-])(git|gh)([^A-Za-z0-9_-]|$)/i;

export function shellQuote(word) {
  return /^[A-Za-z0-9_./@=:+,%-]+$/.test(word) ? word : "'" + word.replaceAll("'", "'\\''") + "'";
}

/** The command a tool call would run: a string, null when a command field cannot be read, or
 * undefined when the call carries no command field at all. */
export function commandOf(params) {
  for (const key of ["command", "cmd"]) {
    if (!Object.hasOwn(params, key)) continue;
    const value = params[key];
    if (typeof value === "string") return value;
    if (Array.isArray(value) && value.length > 0 && value.every((w) => typeof w === "string")) {
      // `bash -lc '<script>'` runs the script; anything else is an argv, quoted back into words.
      if (value.length === 3 && SHELL_BINARIES.has(basename(value[0])) && /^-[A-Za-z]*c[A-Za-z]*$/.test(value[1])) {
        return value[2];
      }
      return value.map(shellQuote).join(" ");
    }
    return null;
  }
  return undefined;
}

/** The text a `process` call sends to a running session's stdin: write's `data`, send-keys'
 * `literal` and `hex`, paste's `text`. Named keys carry no command text. */
export function sessionInput(params) {
  const str = (v) => (typeof v === "string" ? v : "");
  // send-keys sends literal, then hex bytes, then keys, with nothing between them (OpenClaw's
  // encodeKeySequence): a hex byte may carry a `0x` prefix, and a key token that is not a named
  // key is sent as its own text.
  const list = (v) => (Array.isArray(v) ? v : typeof v === "string" ? [v] : []).filter((x) => typeof x === "string");
  const hex = list(params.hex).map((h) => h.trim().toLowerCase().replace(/^0x/, "")).filter((h) => /^[0-9a-f]{1,2}$/.test(h));
  const bytes = Buffer.from(hex.map((h) => Number.parseInt(h, 16))).toString("latin1");
  const keys = list(params.keys).map(keyText).join("");
  return [str(params.data), str(params.text), str(params.literal) + bytes + keys].join("\n");
}

// A key token as the text it types, as OpenClaw's encodeKeyToken builds it: modifier prefixes
// (C-, M-, S-) come off; a named key, a control character or an Alt chord ends a word (a line
// break here); a single character takes Shift's capital; any other base is sent as its own text.
function keyText(raw) {
  const token = raw.trim();
  if (!token) return "";
  if (token.length === 2 && token.startsWith("^") && isCtrlable(token[1])) return "\n";
  let rest = token;
  const mods = { c: false, m: false, s: false };
  while (rest.length > 2 && rest[1] === "-" && "cms".includes(rest[0].toLowerCase())) {
    mods[rest[0].toLowerCase()] = true;
    rest = rest.slice(2);
  }
  const lower = rest.toLowerCase();
  if (lower === "space" && !mods.c && !mods.m) return " ";
  if (NAMED_KEYS.has(lower)) return "\n";
  if (rest.length === 1) {
    if ((mods.c && isCtrlable(rest)) || mods.m) return "\n";
    return mods.s ? rest.toUpperCase() : rest;
  }
  return rest;
}
function isCtrlable(char) {
  const code = char.toUpperCase().charCodeAt(0);
  return char === "?" || char === " " || (code >= 64 && code <= 95);
}
// OpenClaw's namedKeyMap (2026.11.1), Space handled above.
const NAMED_KEYS = new Set([
  "up", "down", "right", "left", "home", "end", "pageup", "pgup", "ppage", "pagedown", "pgdn",
  "npage", "insert", "ic", "delete", "del", "dc", "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8",
  "f9", "f10", "f11", "f12", "enter", "return", "tab", "escape", "esc", "space", "bspace",
  "backspace", "btab", "kp/", "kp*", "kp-", "kp+", "kp7", "kp8", "kp9", "kp4", "kp5", "kp6", "kp1",
  "kp2", "kp3", "kp0", "kp.", "kpenter",
]);

// exec's own `env` reaches the command but not the guard. A variable that changes what git or gh
// does, or which binary runs, is refused there; others pass, as they do as a command's prefix.
const GIT_ENV = /^(GIT_|GH_|GITHUB_)|^(PATH|HOME|XDG_CONFIG_HOME|XDG_CONFIG_DIRS|ZDOTDIR|BASH_ENV|ENV)$/;
function envProblem(env) {
  if (env === undefined || env === null) return null;
  if (typeof env !== "object" || Array.isArray(env)) return "an exec env the relay cannot read";
  const named = Object.keys(env).filter((k) => GIT_ENV.test(k));
  return named.length ? `exec's env sets ${named.join(", ")}, which the guard cannot see; set it in the command itself` : null;
}

function block(reason, reasonCode, route) {
  return { block: true, reason: `${PLUGIN_ID}: ${reason}`, reasonCode, route };
}

function allow(route) {
  return { block: false, reasonCode: "allowed", route };
}

/** Read guard_git.py's answer: a pass is exit 0 with nothing on stdout, a denial is its deny JSON;
 * anything else blocks. */
export function verdict(result) {
  if (result.error) return block(`the guard could not run (${result.error}); hand it back rather than routing around this`, "guard-error", "guard");
  if (result.code !== 0) return block(`the guard exited ${result.code}; hand it back rather than routing around this`, "guard-exit", "guard");
  const out = (result.stdout || "").trim();
  if (out === "") return allow("guard");
  try {
    const decision = JSON.parse(out).hookSpecificOutput;
    if (decision && decision.permissionDecision === "deny" && typeof decision.permissionDecisionReason === "string") {
      return block(decision.permissionDecisionReason.replace("~/.claude/hooks/guard_git.py", GUARD), "guard-denied", "guard");
    }
  } catch {
    // fall through: unreadable output blocks
  }
  return block("the guard's verdict could not be read; hand it back rather than routing around this", "guard-unreadable", "guard");
}

/** Decide one tool call. `runGuard(command, cwd)` resolves to { code, stdout, error }. A Code Mode
 * cell (`kind` code_mode_exec, or JavaScript input) is not a shell command: each tool it calls
 * re-enters OpenClaw and this hook as its own call, and is decided there. */
export async function decide(calledAs, params, runGuard, { kind, inputKind } = {}) {
  const toolName = toolOf(calledAs);
  if (kind === "code_mode_exec" || inputKind === "javascript") return allow("code-mode");
  const args = params && typeof params === "object" && !Array.isArray(params) ? params : {};
  const command = commandOf(args);
  if (command === null) return block("a shell command the relay cannot read", "command-unreadable", "shell");
  if (SESSION_TOOLS.has(toolName) && SHELL_WORD.test(sessionInput(args))) {
    return block("input to a running shell session that names git or gh; run git and gh through exec, where the guard reads the whole command", "session-input", "session");
  }
  // A sessions_spawn brief is text when the child is an OpenClaw subagent, whose tools are hooked;
  // an ACP child is an outside harness this hook never sees, so its brief is checked.
  const textTool = TEXT_TOOLS.has(toolName) && !(toolName === "sessions_spawn" && args.runtime === "acp");
  if (!SHELL_TOOLS.has(toolName) && !textTool) {
    // The tool's own name counts: a merge tool's parameters need not say "merge". An incidental
    // command field cannot turn a non-shell merge call into guarded shell execution.
    // In a known content write the text in `params` is data; every other parameter counts.
    const counted = isContentWrite(toolName, args) ? { ...args, params: undefined } : countedArgs(toolName, args);
    const text = `${toolName} ${JSON.stringify(counted)}`;
    if (MERGE.test(text) && GITHUB.test(text)) {
      return block(`a GitHub merge through ${toolName}, not the shell; no API call is an equivalent route`, "non-shell-merge", "other");
    }
  }
  if (isNativePatch(calledAs, params)) return allow("text");
  if (typeof command === "string") {
    const env = envProblem(args.env);
    if (env) return block(env, "exec-env", "shell");
    // Only an absolute directory names the checkout the command runs in: the hook is not told the
    // session's default directory, and a relative one would resolve against the Gateway's. Without
    // one the guard is run outside any repository (runGuard), so a check that needs one blocks.
    const cwd = [args.workdir, args.cwd].find((v) => typeof v === "string" && isAbsolute(v));
    return verdict(await runGuard(command, cwd));
  }
  if (SHELL_TOOLS.has(toolName)) return block("a shell tool call with no command the relay can read", "shell-command-missing", "shell");
  return allow(textTool ? "text" : SESSION_TOOLS.has(toolName) ? "session" : "other");
}

/** Run guard_git.py on one command, as Claude Code's PreToolUse hook would. With no directory it
 * runs in `noRepoDir`, a directory outside any repository (git may not search above it), never in
 * the Gateway's own directory; a check that needs the checkout then blocks. */
export function runGuard(command, cwd, { guard = GUARD, python = PYTHON, timeoutMs = GUARD_TIMEOUT_MS, noRepoDir = INSTALL_DIR } = {}) {
  return new Promise((resolve) => {
    const dir = cwd || noRepoDir;
    const env = cwd ? process.env : { ...process.env, GIT_CEILING_DIRECTORIES: dirname(noRepoDir) };
    let child;
    try {
      child = spawn(python, ["-I", guard], { cwd: cwd ? undefined : noRepoDir, env, stdio: ["pipe", "pipe", "pipe"] });
    } catch (error) {
      resolve({ error: String(error && error.message ? error.message : error) });
      return;
    }
    let stdout = "";
    let settled = false;
    const finish = (result) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        resolve(result);
      }
    };
    const timer = setTimeout(() => {
      child.kill("SIGKILL");
      finish({ error: `timed out after ${timeoutMs} ms` });
    }, timeoutMs);
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.resume();
    child.on("error", (error) => finish({ error: error.message }));
    child.on("close", (code, signal) => finish(signal ? { error: `killed by ${signal}` } : { code, stdout }));
    child.stdin.on("error", () => {});
    child.stdin.end(JSON.stringify({ tool_input: { command }, cwd: dir }));
  });
}
