/**
 * @slow: the scripted demo at real speed (no OPEN_MAESTRO_SCRIPT_FAST). The
 * rest of the suite runs the script with zero delays, which proves content but
 * not liveness; this test watches Run detail while design-001 streams: the
 * Elapsed clock ticks, the header pill counts, and log lines arrive
 * incrementally (build plan §6 "E2E"). About 30 s, so it only runs with
 * E2E_SLOW=1 (`npm run e2e:slow`); CI skips it.
 */
import { expect, test } from "@playwright/test";
import { OwnConsole, RUN_URL, sessionCookie } from "./fixtures";

const CLOCK = /^\d\d:\d\d$/;

test.describe("live run at real speed @slow", () => {
  const demo = new OwnConsole("slow", false);

  test.beforeAll(async () => {
    await demo.start();
  });

  test.afterAll(async () => {
    await demo.stop();
  });

  test("Elapsed ticks and the log grows while design-001 runs @slow", async ({ page }) => {
    test.setTimeout(180_000);
    const handle = demo.handle;
    if (!handle) throw new Error("console not started");
    await page.goto(handle.launchUrl);
    await demo.recordTempDir(await sessionCookie(page, handle.origin));
    await page.getByRole("link", { name: "Launch", exact: true }).click();
    await page.getByRole("button", { name: "Select design-001" }).click();
    await page.getByRole("region", { name: "Confirm launch" }).getByRole("button", { name: "Launch", exact: true }).click();
    await page.waitForURL(RUN_URL);

    const elapsed = page.getByTestId("metric-elapsed").locator(".v");
    const lines = page.getByRole("log", { name: "Run event log" }).locator(".log-line");
    await expect(elapsed).toHaveText(CLOCK);
    const first = await elapsed.innerText();
    const before = await lines.count();
    await expect.poll(() => elapsed.innerText(), { timeout: 10_000 }).not.toBe(first);
    await expect(page.locator(".lock-pill")).toHaveText(/^Running design-001 · \d\d:\d\d$/);
    await expect.poll(() => lines.count(), { timeout: 20_000 }).toBeGreaterThan(before);
    await expect(page.getByRole("status", { name: "Status: awaiting input" })).toBeVisible({ timeout: 150_000 });
    expect(await lines.count()).toBeGreaterThanOrEqual(20);
    // Finished: the strip shows Duration instead of the ticking clock.
    await expect(page.getByTestId("metric-duration")).toBeVisible();
  });
});
