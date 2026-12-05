/**
 * Local auth in a real browser (design §7.10, MAE-118): the launch URL's
 * `#t=` token is exchanged for an HttpOnly SameSite=Strict cookie and removed
 * from the address bar; the token is single-use, so opening the URL again in
 * a fresh browser shows "Session expired"; in the same browser it opens the
 * console (MAE-274), and Session expired offers "Reopen console" first.
 *
 * Needs an unspent token, so this spec starts its own console.
 */
import { expect, test, type Browser } from "@playwright/test";
import { collectErrors, OwnConsole, sessionCookie } from "./fixtures";

test.describe.configure({ mode: "serial" });

test.describe("launch-token handoff", () => {
  const demo = new OwnConsole("auth");
  let launchUrl = "";
  let origin = "";

  test.beforeAll(async () => {
    const handle = await demo.start();
    launchUrl = handle.launchUrl;
    origin = handle.origin;
  });

  test.afterAll(async () => {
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
    await page.goto(launchUrl);
    expect((await auth).status()).toBe(204);
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
    expect(page.url()).toBe(`${origin}/`);
    expect(await page.evaluate(() => window.location.hash)).toBe("");

    const cookie = await sessionCookie(page, origin);
    expect(cookie.httpOnly).toBe(true);
    expect(cookie.sameSite).toBe("Strict");
    expect(await page.evaluate(() => document.cookie)).not.toContain(cookie.name);
    await demo.recordTempDir(cookie);

    // The session survives a reload with no token in the URL.
    await page.reload();
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();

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
    await context.close();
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
