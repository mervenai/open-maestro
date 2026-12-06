/**
 * Owner: S1 (MAE-290). X-1a on the scripted demo: a default model saved on
 * Admin › Models reaches the next run's record without a restart (the
 * `model_not_on_runtime` check is skipped on the demo, DN-e3.1). A console of
 * its own: the saved default would pin every later spec's runs on the shared one.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { collectErrors, OwnConsole, RUN_URL, sessionCookie } from "./fixtures";

test.describe.configure({ mode: "serial" });

test.describe("Admin default model (e3 S1, X-1a)", () => {
  const demo = new OwnConsole("admin-default-model");
  let context: BrowserContext;
  let page: Page;
  let errors: string[];
  let project = "";

  test.beforeAll(async ({ browser }) => {
    const handle = await demo.start();
    context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    page = await context.newPage();
    errors = collectErrors(page);
    await page.goto(handle.launchUrl);
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
    await demo.recordTempDir(await sessionCookie(page, handle.origin));
    project = join(demo.tempDir ?? "", "acme-claims-portal");
  });

  test.afterAll(async () => {
    try {
      await (context as BrowserContext | undefined)?.close();
    } finally {
      await demo.stop();
    }
  });

  test("a saved default reaches the next run's record (X-1a)", async () => {
    await page.getByRole("link", { name: "Admin", exact: true }).click();
    const card = page.getByRole("region", { name: "Default model" });
    await expect(card.getByTestId("default-model-source")).toContainText("No default");
    await expect(card).toContainText("Pins every step: chain, critic and swarm");

    await card.getByLabel("Model").selectOption("claude-haiku");
    const saved = page.waitForResponse((r) => r.url().endsWith("/api/console/settings") && r.request().method() === "PATCH");
    await card.getByRole("button", { name: "Save" }).click();
    expect((await saved).status()).toBe(200);
    await expect(card.getByTestId("default-model-source")).toHaveText("Saved in .open-maestro/console.yaml.");
    await expect(card.getByTestId("default-model-current")).toContainText("claude-haiku");
    expect(readFileSync(join(project, ".open-maestro", "console.yaml"), "utf-8")).toContain("default_model: claude-haiku");

    // The Launch catalogue was refreshed: no reload, and the run takes the pin.
    await page.getByRole("link", { name: "Launch", exact: true }).click();
    await page.getByRole("button", { name: "Select design-001" }).click();
    const sheet = page.getByRole("region", { name: "Confirm launch" });
    await expect(sheet.getByRole("option", { name: "console default (scripted/claude-haiku)" })).toHaveCount(1);
    await sheet.getByRole("button", { name: "Launch", exact: true }).click();
    await page.waitForURL(RUN_URL);
    const runId = page.url().split("/").pop() ?? "";
    await expect(page.getByRole("status", { name: "Status: awaiting input" })).toBeVisible({ timeout: 30_000 });
    await expect(page.locator("dt", { hasText: /^Model$/ }).locator("xpath=following-sibling::dd[1]")).toHaveText("claude-haiku");
    const record = readFileSync(join(project, ".open-maestro", "runs", `${runId}.yaml`), "utf-8");
    expect(record).toMatch(/^model: claude-haiku$/m);
    expect(errors).toEqual([]);
  });
});
