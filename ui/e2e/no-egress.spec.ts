/**
 * "Nothing leaves this machine" (design §7.10, trust note): while every v1
 * screen and a past run are opened, every request the page makes goes to the
 * console's own origin. Fonts are bundled (`@fontsource`), so not even Google
 * Fonts is contacted.
 */
import { expect, SCREENS, test } from "./fixtures";

test("every request targets the console origin", async ({ page, baseURL }) => {
  const origin = new URL(baseURL ?? "").origin;
  const urls: string[] = [];
  page.context().on("request", (r) => urls.push(r.url()));

  for (const screen of SCREENS) {
    await page.goto(screen.path);
    await expect(page.getByRole("heading", { name: screen.heading, level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
  }
  // A past run's detail page loads its record and NDJSON event log.
  await page.goto("/runs");
  await page.getByRole("table", { name: "Run records, newest first" }).locator("tbody tr a").first().click();
  await expect(page.getByRole("heading", { name: "Run detail", level: 1 })).toBeVisible();
  await page.waitForLoadState("networkidle");

  const http = urls.filter((u) => !u.startsWith("data:") && !u.startsWith("blob:"));
  expect(http.length).toBeGreaterThan(20);
  const foreign = http.filter((u) => new URL(u).origin !== origin);
  expect(foreign, "requests to another origin").toEqual([]);
});
