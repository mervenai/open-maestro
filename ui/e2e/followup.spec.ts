/**
 * e2.1 S3 on the scripted demo (MAE-272/AC1, MAE-213/AC1).
 *
 * After the Inbox rulings follow-up starts, design-001 reads "completed" and
 * "answered in <run>" on Run detail and the Runs list, not "awaiting input"
 * (DN-e2.1-5); then the follow-up box on design-001's Run detail starts a run
 * that resumes design-001's session. A console of its own: the spec launches
 * runs and answers the Inbox, so it needs pristine demo state.
 */
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { collectErrors, OwnConsole, RUN_URL, sessionCookie } from "./fixtures";

test.describe.configure({ mode: "serial" });

test.describe("Run detail follow-up and the answered source (e2.1 S3)", () => {
  const demo = new OwnConsole("followup");
  let context: BrowserContext;
  let page: Page;
  let errors: string[];
  let designRun = "";
  let designSession = "";
  let rulingsRun = "";
  let origin = "";

  test.beforeAll(async ({ browser }) => {
    const handle = await demo.start();
    origin = handle.origin;
    context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    page = await context.newPage();
    errors = collectErrors(page);
    await page.goto(handle.launchUrl);
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
    await demo.recordTempDir(await sessionCookie(page, handle.origin));
  });

  test.afterAll(async () => {
    try {
      await (context as BrowserContext | undefined)?.close();
    } finally {
      await demo.stop();
    }
  });

  test("design-001 asks two questions; after the rulings follow-up it no longer reads awaiting input", async () => {
    await page.getByRole("link", { name: "Launch", exact: true }).click();
    await page.getByRole("button", { name: "Select design-001" }).click();
    await page.getByRole("region", { name: "Confirm launch" }).getByRole("button", { name: "Launch", exact: true }).click();
    await page.waitForURL(RUN_URL);
    designRun = page.url().split("/").pop() ?? "";
    await expect(page.getByRole("status", { name: "Status: awaiting input" })).toBeVisible({ timeout: 30_000 });
    designSession = (await page.getByTestId("run-session").innerText()).trim();
    expect(designSession).not.toBe("—");

    await page.getByRole("link", { name: /^Inbox\s*,\s*2 pending$/ }).click();
    await page.getByRole("group", { name: "Decision for question 1" }).getByRole("button", { name: "Defer" }).click();
    await page.getByRole("group", { name: "Decision for question 2" }).getByRole("button", { name: "Defer" }).click();
    await page.getByRole("button", { name: "Send as next turn" }).click();
    await page.waitForURL((u) => RUN_URL.test(u.pathname) && !u.pathname.endsWith(designRun));
    rulingsRun = page.url().split("/").pop() ?? "";
    await expect(page.getByRole("status", { name: "Status: completed" })).toBeVisible({ timeout: 30_000 });

    await page.goto(`${origin}/runs/${designRun}`);
    await expect(page.getByRole("status", { name: "Status: completed" })).toBeVisible();
    const answered = page.getByTestId("run-answered");
    await expect(answered).toContainText("2 questions · answered in");
    await expect(answered.getByRole("link")).toHaveAttribute("href", `/runs/${rulingsRun}`);
    await expect(page.getByText("Awaiting input", { exact: true })).toHaveCount(0);

    await page.getByRole("link", { name: "Runs", exact: true }).click();
    const row = page.getByRole("row").filter({ has: page.locator(`a[href="/runs/${designRun}"]`) });
    await expect(row).toContainText("completed");
    await expect(row).toContainText("answered in");
    await expect(row).not.toContainText("awaiting input");
  });

  test("the follow-up box on design-001 starts a run that resumes its session", async () => {
    await page.goto(`${origin}/runs/${designRun}`);
    const box = page.getByRole("region", { name: "Follow up" });
    await box.getByRole("textbox").fill("Save the blueprint summary to docs/summary.md.");
    const posted = page.waitForResponse((r) => r.url().endsWith(`/api/runs/${designRun}/follow-up`));
    await box.getByRole("button", { name: "Send follow-up" }).click();
    const response = await posted;
    expect(response.status()).toBe(202);
    expect(((await response.json()) as { seeded: boolean }).seeded).toBe(false);
    const started = box.getByRole("status", { name: "Follow-up started" });
    await expect(started).toContainText("continues this run's session");
    await started.getByRole("link").click();
    await page.waitForURL((u) => RUN_URL.test(u.pathname) && !u.pathname.endsWith(designRun));
    await expect(page.getByRole("status", { name: "Status: completed" })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("run-session")).toHaveText(designSession);
    expect(errors).toEqual([]);
  });
});
