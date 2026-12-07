/**
 * Starts and stops a real `maestro --ui --demo --no-browser --ui-port 0`
 * process for the Playwright suite (MAE-131, design §12, build plan C3).
 *
 * The console prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` to
 * stderr once the loopback socket is bound (ui/launch.py). We send the child's
 * stdout and stderr to a log file under `e2e/test-results/` (uploaded by CI on
 * failure), poll that file for the line, and return the URL and the token.
 *
 * `stop()` sends SIGINT to the spawned process, like Ctrl+C in a terminal
 * (`uv run` forwards it to the Python console and exits with its status, 0);
 * the demo's temporary project directory must be gone afterwards. The child
 * runs in its own process group so a hung console can be killed as a whole.
 */
import { spawn, type ChildProcess } from "node:child_process";
import { existsSync, mkdirSync, openSync, closeSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
export const UI_DIR = resolve(HERE, "..");
export const REPO_ROOT = resolve(UI_DIR, "..");
export const SPA_INDEX = join(REPO_ROOT, "src/open_maestro/ui/static/index.html");
export const STATE_DIR = join(HERE, ".state");
export const LOG_DIR = join(HERE, "test-results");

const CONSOLE_LINE = /Maestro console: (http:\/\/[^\s#]+)#t=(\S+)/;
const START_TIMEOUT_MS = 60_000;
const STOP_TIMEOUT_MS = 20_000;

export interface ConsoleHandle {
  /** Base URL without the fragment, e.g. `http://127.0.0.1:54321`. */
  origin: string;
  /** The single-use launch token from the `#t=` fragment. */
  token: string;
  /** The launch URL exactly as printed (`<origin>/#t=<token>`). */
  launchUrl: string;
  pid: number;
  logFile: string;
  child: ChildProcess;
}

/**
 * Why: CI runs `uv sync --all-extras` and then `uv run maestro`; a developer
 * may prefer another entry point (`MAESTRO_E2E_CMD="python -m open_maestro.cli"`).
 * What: the argv used to start the console.
 * Test: unset → ["uv", "run", "maestro", "--ui", "--demo", ...].
 */
function consoleArgv(): string[] {
  const base = (process.env.MAESTRO_E2E_CMD ?? "uv run maestro").split(/\s+/).filter(Boolean);
  return [...base, "--ui", "--demo", "--no-browser", "--ui-port", "0"];
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

/**
 * Why: every spec needs a running console; most share the global one, specs
 * that need a fresh token or pristine demo state start their own.
 * What: spawns the demo console (OPEN_MAESTRO_SCRIPT_FAST=1 unless `fast` is
 * false), waits for the console line, returns the handle. Throws with the log
 * tail when the process exits early or the line never appears.
 * Test: global-setup.ts uses it; a broken entry point fails setup with the log.
 */
export async function startConsole(name: string, { fast = true } = {}): Promise<ConsoleHandle> {
  if (!existsSync(SPA_INDEX)) {
    throw new Error(`The SPA is not built (${SPA_INDEX} missing). Run \`npm run build\` in ui/ first.`);
  }
  mkdirSync(LOG_DIR, { recursive: true });
  const logFile = join(LOG_DIR, `console-${name}.log`);
  const fd = openSync(logFile, "w");
  const [cmd, ...args] = consoleArgv();
  if (!cmd) throw new Error("MAESTRO_E2E_CMD is empty");
  const env: NodeJS.ProcessEnv = { ...process.env, PYTHONUNBUFFERED: "1" };
  if (fast) env.OPEN_MAESTRO_SCRIPT_FAST = "1";
  else delete env.OPEN_MAESTRO_SCRIPT_FAST;
  const child = spawn(cmd, args, { cwd: REPO_ROOT, env, stdio: ["ignore", fd, fd], detached: true });
  closeSync(fd);
  let exited: number | null | undefined;
  child.on("exit", (code) => {
    exited = code;
  });
  const deadline = Date.now() + START_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const text = readFileSync(logFile, "utf8");
    const m = CONSOLE_LINE.exec(text);
    if (m?.[1] && m[2]) {
      const origin = m[1].replace(/\/$/, "");
      return { origin, token: m[2], launchUrl: `${origin}/#t=${m[2]}`, pid: child.pid ?? -1, logFile, child };
    }
    if (exited !== undefined) {
      throw new Error(`console '${name}' exited with ${String(exited)} before printing its URL:\n${text.slice(-2000)}`);
    }
    await sleep(100);
  }
  stopGroup(child.pid, "SIGKILL");
  throw new Error(`console '${name}' printed no URL within ${START_TIMEOUT_MS} ms:\n${readFileSync(logFile, "utf8").slice(-2000)}`);
}

function stopGroup(pid: number | undefined, signal: NodeJS.Signals): void {
  if (!pid || pid < 0) return;
  try {
    process.kill(-pid, signal); // the whole group: uv and the Python child
  } catch {
    /* already gone */
  }
}

function groupAlive(pid: number): boolean {
  try {
    process.kill(-pid, 0); // any member of the process group
    return true;
  } catch {
    return false;
  }
}

/**
 * Why: the demo must clean up after Ctrl+C (design §9: the temp copy is deleted).
 * What: SIGINT to the console, waits for the exit (SIGKILL to the group after
 * 20 s, then throws), returns the exit code.
 * Test: global-teardown.ts asserts the code and that the temp dir is gone.
 */
export async function stopConsole(handle: ConsoleHandle): Promise<number | null> {
  const { child } = handle;
  if (child.exitCode !== null || child.signalCode !== null) return child.exitCode;
  const done = new Promise<number | null>((r) => child.once("exit", (code) => { r(code); }));
  // Only the direct child: `uv run` forwards SIGINT and exits with the
  // console's code. Signalling the whole group makes uv itself exit 130.
  child.kill("SIGINT");
  const timeout = sleep(STOP_TIMEOUT_MS).then(() => "timeout" as const);
  const result = await Promise.race([done, timeout]);
  if (result === "timeout") {
    stopGroup(handle.pid, "SIGKILL");
    throw new Error(`console did not exit within ${STOP_TIMEOUT_MS} ms of SIGINT (log: ${handle.logFile})`);
  }
  // uv exits with the console's status; wait until no group member is left.
  for (let i = 0; i < 50 && groupAlive(handle.pid); i++) await sleep(100);
  if (groupAlive(handle.pid)) {
    stopGroup(handle.pid, "SIGKILL");
    throw new Error(`a process of the console's group outlived it by 5 s (log: ${handle.logFile})`);
  }
  return result;
}

/** MAE-179: the per-session secret header (ui/auth.py SESSION_HEADER) and its SPA storage key (ui/src/api/client.ts). */
export const SESSION_HEADER = "X-Maestro-Session";
export const SESSION_SECRET_KEY = "maestro.sessionSecret";

/** A console session as the SPA holds it: the HttpOnly cookie plus the secret (MAE-179). */
export interface ConsoleSession {
  name: string;
  value: string;
  secret: string;
}

/**
 * Why: tests that do not drive the browser's own `#t=` handoff still need a
 * session, and the token is single-use (design §7.10).
 * What: POST /api/auth like the SPA does, returns the session cookie pair and
 * the secret from the 200 body (MAE-179).
 * Test: a second call with the same token fails with 401 bad_token.
 */
export async function exchangeToken(handle: ConsoleHandle): Promise<ConsoleSession> {
  const res = await fetch(`${handle.origin}/api/auth`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Origin: handle.origin },
    body: JSON.stringify({ token: handle.token }),
  });
  if (res.status !== 200) throw new Error(`POST /api/auth -> ${res.status} ${await res.text()}`);
  const { session_secret: secret } = (await res.json()) as { session_secret: string };
  const cookie = res.headers.get("set-cookie") ?? "";
  const m = /^([^=;\s]+)=([^;]*)/.exec(cookie);
  if (!m?.[1] || m[2] === undefined) throw new Error(`no session cookie in: ${cookie}`);
  return { name: m[1], value: m[2], secret };
}

/**
 * Why: teardown must prove the demo removed its temporary project.
 * What: GET /api/project with the session cookie and secret; returns the project path.
 * Test: the path ends with `/acme-claims-portal` and exists while serving.
 */
export async function projectPath(origin: string, session: ConsoleSession): Promise<string> {
  const res = await fetch(`${origin}/api/project`, {
    headers: { Cookie: `${session.name}=${session.value}`, [SESSION_HEADER]: session.secret },
  });
  if (!res.ok) throw new Error(`GET /api/project -> ${res.status}`);
  const body = (await res.json()) as { path: string; demo: boolean };
  if (!body.demo) throw new Error("console is not in demo mode");
  return body.path;
}
