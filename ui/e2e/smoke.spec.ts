/**
 * Smoke test (build plan X-3): the shared console boots, the demo banner
 * shows, every v1 route renders its heading, the health endpoint answers, and
 * the browser logs no errors.
 */
import { collectErrors, expect, SCREENS, test } from "./fixtures";

test("every v1 route renders without console errors", async ({ page }) => {
  const errors = collectErrors(page);
  for (const screen of SCREENS) {
    await page.goto(screen.path);
    await expect(page.getByRole("heading", { name: screen.heading, level: 1 })).toBeVisible();
  }
  await expect(page.getByText("Scripted runtime · no tokens used")).toBeVisible();
  await page.goto("/no-such-page");
  await expect(page.getByRole("heading", { name: "Not found", level: 1 })).toBeVisible();
  expect(errors).toEqual([]);
});

test("GET /api/health answers 200", async ({ request }) => {
  const res = await request.get("/api/health");
  expect(res.status()).toBe(200);
});
