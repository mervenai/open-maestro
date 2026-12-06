/**
 * Shared Playwright fixtures for the console e2e suite.
 *
 * `test` points `baseURL` and `storageState` at the shared console started by
 * global-setup.ts, so a spec can `page.goto("/milestones")` already signed in.
 * `OwnConsole` is for specs that need their own process: a fresh single-use
 * token (auth.spec.ts) or untouched demo state (demo-walkthrough.spec.ts).
 */
import { existsSync } from "node:fs";
import { dirname } from "node:path";
import { test as base, expect, type Page } from "@playwright/test";
import { exchangeToken, projectPath, SESSION_HEADER, SESSION_SECRET_KEY, startConsole, stopConsole, type ConsoleHandle, type ConsoleSession } from "./console";

function requireEnv(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is not set; run the suite through \`npm run e2e\` (global-setup.ts)`);
  return value;
}

// Playwright requires an object pattern as a fixture's first parameter.
/* eslint-disable no-empty-pattern */
export const test = base.extend({
  baseURL: async ({}, provide) => {
    await provide(requireEnv("MAESTRO_E2E_URL"));
  },
  storageState: async ({}, provide) => {
    await provide(requireEnv("MAESTRO_E2E_STORAGE"));
  },
  // MAE-179: the cookie alone opens nothing; seed each page's sessionStorage
  // with the shared session's secret, where the SPA keeps it after a handoff.
  // A shortcut for speed (critique L-6): specs using this fixture never exercise
  // the SPA's own secret persistence. The real #t= handoff, reload, sibling-tab
  // borrowing and stale-secret recovery are covered by auth.spec.ts, and the
  // 10-step demo-walkthrough.spec.ts signs in through the real handoff too.
  context: async ({ context }, provide) => {
    await context.addInitScript(
      ([key, secret]) => {
        window.sessionStorage.setItem(key, secret);
      },
      [SESSION_SECRET_KEY, requireEnv("MAESTRO_E2E_SECRET")] as const,
    );
    await provide(context);
  },
});
/* eslint-enable no-empty-pattern */

export { expect };

/** Why/What: the secret header for `page.request` calls on the shared console (MAE-179). */
export function sharedSessionHeaders(): Record<string, string> {
  return { [SESSION_HEADER]: requireEnv("MAESTRO_E2E_SECRET") };
}

/** Why/What: the secret header a page signed in through its own `#t=` handoff holds (MAE-179). */
export async function pageSessionHeaders(page: Page): Promise<Record<string, string>> {
  const secret = await page.evaluate((key) => window.sessionStorage.getItem(key), SESSION_SECRET_KEY);
  if (!secret) throw new Error("this page holds no session secret");
  return { [SESSION_HEADER]: secret };
}

/** The v1 routes and the h1 each renders (design §6, ui/src/App.tsx). */
export const SCREENS = [
  { path: "/", heading: "Dashboard" },
  { path: "/projects", heading: "Projects" },
  { path: "/milestones", heading: "Milestones" },
  { path: "/launch", heading: "Launch" },
  { path: "/ask", heading: "Ask" },
  { path: "/runs", heading: "Runs" },
  { path: "/gates", heading: "Gates & Review" },
  { path: "/inbox", heading: "Inbox" },
  { path: "/todos", heading: "Todos & Notes" },
] as const;

/** A 26-character Crockford ULID at the end of a Run detail URL. */
export const RUN_URL = /\/runs\/[0-9A-HJKMNP-TV-Z]{26}$/;

/**
 * Why: a spec-owned console must also shut down cleanly, with the demo's
 * temporary directory removed (the same check as global-teardown.ts).
 * What: start() spawns and records the temp dir (spending a token copy only
 * when `withSession` asks for a cookie); stop() sends SIGINT and asserts.
 * Test: used in beforeAll/afterAll of auth and walkthrough specs.
 */
export class OwnConsole {
  handle: ConsoleHandle | null = null;
  tempDir: string | null = null;

  constructor(
    private readonly name: string,
    private readonly fast = true,
  ) {}

  async start(): Promise<ConsoleHandle> {
    this.handle = await startConsole(this.name, { fast: this.fast });
    return this.handle;
  }

  /** Records the temp dir from GET /api/project using an existing session. */
  async recordTempDir(cookie: ConsoleSession): Promise<void> {
    if (!this.handle) throw new Error("console not started");
    this.tempDir = dirname(await projectPath(this.handle.origin, cookie));
  }

  /** Spends the token over HTTP (no browser) and records the temp dir. */
  async session(): Promise<ConsoleSession> {
    if (!this.handle) throw new Error("console not started");
    const cookie = await exchangeToken(this.handle);
    await this.recordTempDir(cookie);
    return cookie;
  }

  async stop(): Promise<void> {
    if (!this.handle) return;
    const code = await stopConsole(this.handle);
    expect(code, `console exit code after SIGINT (log: ${this.handle.logFile})`).toBe(0);
    if (this.tempDir) expect(existsSync(this.tempDir), `demo temp dir removed: ${this.tempDir}`).toBe(false);
    this.handle = null;
  }
}

/**
 * Why: the page's session is the only way to read the temp dir in a spec that
 * did the browser handoff itself.
 * What: the console cookie from the page's context (HttpOnly, so not from JS)
 * and the secret from the page's sessionStorage (MAE-179).
 */
export async function sessionCookie(page: Page, origin: string): Promise<ConsoleSession & { httpOnly: boolean; sameSite: string }> {
  const name = `om_session_${new URL(origin).port}`; // ui/auth.py cookie_name(port)
  const cookies = await page.context().cookies(origin);
  const c = cookies.find((x) => x.name === name);
  if (!c) throw new Error(`no console cookie among: ${cookies.map((x) => x.name).join(", ")}`);
  const secret = (await pageSessionHeaders(page))[SESSION_HEADER] ?? "";
  return { ...c, secret };
}

/**
 * Why: every spec asserts the console logs no errors while it is used.
 * What: collects console.error messages and uncaught page errors.
 */
export function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  page.on("pageerror", (e) => errors.push(String(e)));
  return errors;
}
