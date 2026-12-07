/**
 * Playwright globalSetup (MAE-131, build plan C3): builds nothing. It expects
 * the SPA in src/open_maestro/ui/static (run `npm run build` first), starts
 * one shared demo console, spends its launch token for a session cookie, and
 * hands the tests the URL and a storage state through the environment:
 *
 * - MAESTRO_E2E_URL      the console origin, e.g. http://127.0.0.1:54321
 * - MAESTRO_E2E_STORAGE  a Playwright storageState file holding the cookie
 * - MAESTRO_E2E_SECRET   the session's secret (MAE-179); `fixtures.ts` puts it
 *                        in each page's sessionStorage, as the SPA keeps it
 *
 * Specs that need a fresh token (auth) or pristine demo state (the
 * walkthrough, which launches runs and completes a milestone) start their own
 * console through `e2e/fixtures.ts`.
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { exchangeToken, projectPath, startConsole, STATE_DIR, stopConsole, type ConsoleHandle, type ConsoleSession } from "./console";

export const GLOBAL_KEY = Symbol.for("maestro.e2e.globalConsole");
export const GLOBAL_STATE = join(STATE_DIR, "global.json");
export const STORAGE_STATE = join(STATE_DIR, "storage.json");

export interface GlobalConsoleState {
  origin: string;
  pid: number;
  /** The demo's temporary directory (parent of the project copy). */
  tempDir: string;
  logFile: string;
}

export default async function globalSetup(): Promise<void> {
  const handle = await startConsole("global");
  (globalThis as Record<symbol, ConsoleHandle | undefined>)[GLOBAL_KEY] = handle;
  let cookie: ConsoleSession;
  let root: string;
  try {
    cookie = await exchangeToken(handle);
    root = await projectPath(handle.origin, cookie);
  } catch (err) {
    // Teardown has nothing to work with yet: stop the console here.
    await stopConsole(handle).catch(() => undefined);
    throw err;
  }
  const host = new URL(handle.origin).hostname;
  mkdirSync(STATE_DIR, { recursive: true });
  const storage = {
    cookies: [
      { name: cookie.name, value: cookie.value, domain: host, path: "/", expires: -1, httpOnly: true, secure: false, sameSite: "Strict" },
    ],
    origins: [],
  };
  writeFileSync(STORAGE_STATE, JSON.stringify(storage, null, 2));
  const state: GlobalConsoleState = { origin: handle.origin, pid: handle.pid, tempDir: dirname(root), logFile: handle.logFile };
  writeFileSync(GLOBAL_STATE, JSON.stringify(state, null, 2));
  process.env.MAESTRO_E2E_URL = handle.origin;
  process.env.MAESTRO_E2E_STORAGE = STORAGE_STATE;
  process.env.MAESTRO_E2E_SECRET = cookie.secret;
}
