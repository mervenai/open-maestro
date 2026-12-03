/**
 * Smoke test (build plan X-3): the shared console boots, the demo banner
 * shows, every v1 route renders its heading, the health endpoint answers, and
 * the browser logs no errors. The e2 screens (Gates & Review with its three
 * views, Todos & Notes) are also smoked on their own (e2 B4.2, X-11).
 */
import type { Page } from "@playwright/test";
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

/** Per-view ready locator, so networkidle is not the only wait on the lazy views. */
const E2_ROUTES = [
  { path: "/gates", heading: "Gates & Review", ready: (page: Page) => page.getByRole("heading", { name: "Gates & Review", level: 1 }) },
  {
    path: "/gates?view=artifacts",
    heading: "Gates & Review",
    ready: (page: Page) => page.getByTestId("artifact-base").or(page.locator("p.notice[role=status]")),
  },
  {
    path: "/gates?view=reviews",
    heading: "Gates & Review",
    ready: (page: Page) => page.getByRole("table", { name: "Persona reviews" }).or(page.getByText("No persona reviews yet")),
  },
  { path: "/todos", heading: "Todos & Notes", ready: (page: Page) => page.getByRole("heading", { name: "Todos & Notes", level: 1 }) },
] as const;

for (const route of E2_ROUTES) {
  test(`${route.path} renders without console errors`, async ({ page }) => {
    const errors = collectErrors(page);
    await page.goto(route.path);
    await expect(page.getByRole("heading", { name: route.heading, level: 1 })).toBeVisible();
    await expect(route.ready(page)).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(errors).toEqual([]);
  });
}

test("GET /api/health answers 200", async ({ request }) => {
  const res = await request.get("/api/health");
  expect(res.status()).toBe(200);
});
