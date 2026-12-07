/**
 * Local auth in a real browser (design §7.10, MAE-118): the launch URL's
 * `#t=` token is exchanged for an HttpOnly SameSite=Strict cookie and removed
 * from the address bar; the token is single-use, so opening the URL again in
 * a fresh browser shows "Session expired"; in the same browser it opens the
 * console (MAE-274), and Session expired offers "Reopen console" first.
 *
 * Needs an unspent token, so this spec starts its own console.
 */
import { expect, test, type Browser, type BrowserContext } from "@playwright/test";
import { collectErrors, OwnConsole, sessionCookie } from "./fixtures";

test.describe.configure({ mode: "serial" });

test.describe("launch-token handoff", () => {
  const demo = new OwnConsole("auth");
  let launchUrl = "";
  let origin = "";
  /** The browser that did the real handoff in the first test, kept for the sibling-tab case. */
  let handoff: BrowserContext | null = null;
  let liveSecret = "";

  test.beforeAll(async () => {
    const handle = await demo.start();
    launchUrl = handle.launchUrl;
    origin = handle.origin;
  });

  test.afterAll(async () => {
    await handoff?.close();
    await demo.stop();
  });

  async function freshPage(browser: Browser) {
    const context = await browser.newContext();
    return { context, page: await context.newPage() };
  }

  test("the #t= fragment is exchanged and stripped from the address bar", async ({ browser }) => {
    const { context, page } = await freshPage(browser);
    const errors = collectErrors(page);
    const auth = page.waitForResponse((r) => r.url() === `${origin}/api/auth` && r.request().method() === "POST");
    const stream = page.waitForResponse((r) => r.url().startsWith(`${origin}/api/events?`));
    await page.goto(launchUrl);
    expect((await auth).status()).toBe(200);
    // MAE-179: the live stream opens with a single-use ticket, not the cookie alone.
    const opened = await stream;
    expect(opened.status()).toBe(200);
    expect(new URL(opened.url()).searchParams.get("ticket")).toBeTruthy();
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
    expect(page.url()).toBe(`${origin}/`);
    expect(await page.evaluate(() => window.location.hash)).toBe("");

    const cookie = await sessionCookie(page, origin);
    expect(cookie.httpOnly).toBe(true);
    expect(cookie.sameSite).toBe("Strict");
    expect(await page.evaluate(() => document.cookie)).not.toContain(cookie.name);
    await demo.recordTempDir(cookie);

    // MAE-179: the secret is in this tab's sessionStorage, never localStorage,
    // and the cookie alone (what another 127.0.0.1 port would receive) opens nothing.
    expect(cookie.secret.length).toBeGreaterThanOrEqual(32);
    expect(await page.evaluate(() => window.localStorage.length)).toBe(0);
    const replay = await page.request.get(`${origin}/api/project`);
    expect(replay.status()).toBe(401);
    expect(((await replay.json()) as { error: string }).error).toBe("session_mismatch");
    expect((await page.request.get(`${origin}/api/events`)).status()).toBe(401);
    const reused = await page.request.get(opened.url()); // a spent ticket
    expect(reused.status()).toBe(401);
    const withSecret = await page.request.get(`${origin}/api/project`, { headers: { "X-Maestro-Session": cookie.secret } });
    expect(withSecret.status()).toBe(200);

    // The session survives a reload with no token in the URL.
    await page.reload();
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();

    // A second tab opened at a plain URL borrows the secret from this one.
    const second = await context.newPage();
    const secondErrors = collectErrors(second);
    await second.goto(`${origin}/milestones`);
    await expect(second.getByRole("heading", { name: "Milestones", level: 1 })).toBeVisible();
    expect(await second.evaluate(() => window.sessionStorage.getItem("maestro.sessionSecret"))).toBe(cookie.secret);
    expect(secondErrors).toEqual([]);
    await second.close();

    expect(errors).toEqual([]);

    // MAE-274: opening the spent launch URL again in a new tab of the same
    // browser opens the console (the exchange 401s, the cookie check passes),
    // not Session expired.
    const again = await context.newPage();
    const againErrors = collectErrors(again);
    const spent = again.waitForResponse((r) => r.url() === `${origin}/api/auth` && r.request().method() === "POST");
    await again.goto(launchUrl);
    expect((await spent).status()).toBe(401);
    await expect(again.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
    await expect(again.getByRole("heading", { name: "Session expired", level: 1 })).toHaveCount(0);
    expect(again.url()).toBe(`${origin}/`);
    expect(againErrors.filter((e) => !e.includes("401"))).toEqual([]);
    handoff = context; // still holds the signed-in tabs (`page`, `again`)
    liveSecret = cookie.secret;
  });

  test("a tab whose secret the server rejects borrows the live one from a sibling tab (critique L-2)", async () => {
    if (!handoff) throw new Error("needs the handoff browser from the first test");
    // No fixture seeding: the secret came from the real #t= handoff above.
    const tab = await handoff.newPage();
    const errors = collectErrors(tab);
    await tab.goto(`${origin}/runs`);
    await expect(tab.getByRole("heading", { name: "Runs", level: 1 })).toBeVisible();
    // A secret the server no longer accepts (a restarted console on a fixed
    // port, a replaced session): the reload must not end on Session expired.
    await tab.evaluate((key) => {
      window.sessionStorage.setItem(key, "stale-secret-from-an-old-session");
    }, "maestro.sessionSecret");
    const rejected = tab.waitForResponse((r) => r.url().startsWith(`${origin}/api/`) && r.status() === 401);
    await tab.reload();
    expect(((await (await rejected).json()) as { error: string }).error).toBe("session_mismatch");
    await expect(tab.getByRole("heading", { name: "Runs", level: 1 })).toBeVisible();
    await expect(tab.getByRole("heading", { name: "Session expired", level: 1 })).toHaveCount(0);
    expect(await tab.evaluate((key) => window.sessionStorage.getItem(key), "maestro.sessionSecret")).toBe(liveSecret);
    expect(errors.filter((e) => !e.includes("401"))).toEqual([]);
    await handoff.close();
    handoff = null;
  });

  test("the spent token shows Session expired in a fresh browser", async ({ browser }) => {
    const { context, page } = await freshPage(browser);
    const auth = page.waitForResponse((r) => r.url() === `${origin}/api/auth` && r.request().method() === "POST");
    await page.goto(launchUrl);
    expect((await auth).status()).toBe(401);
    await expect(page.getByRole("heading", { name: "Session expired", level: 1 })).toBeVisible();
    expect(await page.evaluate(() => window.location.hash)).toBe("");
    expect(await context.cookies(origin)).toEqual([]);
    await context.close();
  });

  test("no token and no cookie shows Session expired", async ({ browser }) => {
    const { context, page } = await freshPage(browser);
    await page.goto(`${origin}/milestones`);
    await expect(page.getByRole("heading", { name: "Session expired", level: 1 })).toBeVisible();
    const res = await page.request.get(`${origin}/api/project`);
    expect(res.status()).toBe(401);

    // MAE-274/AC2-3: Reopen console (/, no fragment) is offered first; with no
    // cookie it lands back here and says a fresh launch URL is needed.
    const reopen = page.getByRole("link", { name: "Reopen console" });
    await expect(reopen).toHaveAttribute("href", "/");
    await reopen.click();
    await expect(page.getByText(/a fresh launch URL is needed/)).toBeVisible();
    await expect(page.getByRole("link", { name: "Reopen console" })).toHaveCount(0);
    await context.close();
  });
});
