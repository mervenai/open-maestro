/**
 * Layout checks on the shared console: at a 400 px phone width no screen
 * scrolls the page sideways (wide tables and the board scroll inside their own
 * containers), and the header's Theme button switches to dark and is
 * remembered across a reload.
 */
import { expect, SCREENS, test } from "./fixtures";

// The walkthrough screens (design §9), plus Gates & Review's Artifacts (e2 B1.6, step 9) and Reviews (B1.5) views.
const NARROW = [
  ...SCREENS.filter((s) => s.path !== "/ask").map((s) => ({ ...s, name: s.heading })),
  { path: "/gates?view=artifacts", heading: "Gates & Review", name: "Gates & Review Artifacts view" },
  { path: "/gates?view=reviews", heading: "Gates & Review", name: "Gates & Review Reviews view" },
  // e3 Admin (MAE-288): the shell and its widest tab row.
  { path: "/admin/models", heading: "Admin", name: "Admin Models tab" },
  { path: "/admin/usage", heading: "Admin", name: "Admin Usage tab" },
];

test("Admin: the sidebar opens Models, a typed tab URL opens that tab and survives a reload (MAE-288)", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
  await page.getByRole("navigation", { name: "Console" }).getByRole("link", { name: "Admin" }).click();
  await expect(page).toHaveURL(/\/admin\/models$/);
  await expect(page.getByRole("heading", { name: "Models", level: 2 })).toBeVisible();

  await page.goto("/admin/usage");
  const tabs = page.getByRole("navigation", { name: "Admin sections" });
  await expect(page.getByRole("heading", { name: "Usage", level: 2 })).toBeVisible();
  await expect(tabs.getByRole("link", { name: "Usage" })).toHaveAttribute("aria-current", "page");
  await page.reload();
  await expect(page.getByRole("heading", { name: "Usage", level: 2 })).toBeVisible();
  await expect(tabs.getByRole("link", { name: "Usage" })).toHaveAttribute("aria-current", "page");
});

test.describe("400 px viewport", () => {
  test.use({ viewport: { width: 400, height: 860 } });

  for (const screen of NARROW) {
    test(`${screen.name} has no page-level horizontal overflow`, async ({ page }) => {
      await page.goto(screen.path);
      await expect(page.getByRole("heading", { name: screen.heading, level: 1 })).toBeVisible();
      await page.waitForLoadState("networkidle");
      const { scrollWidth, clientWidth } = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
      }));
      expect(scrollWidth, `${screen.path}: document wider than the viewport`).toBeLessThanOrEqual(clientWidth);
    });
  }
});

test("Theme toggles to dark and the choice survives a reload", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
  const html = page.locator("html");
  const bodyBg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  const lightBg = await bodyBg();

  await page.getByRole("button", { name: /^Theme\s*,\s*switch to dark$/ }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await expect.poll(bodyBg).not.toBe(lightBg);
  const darkBg = await bodyBg();

  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "dark");
  expect(await bodyBg()).toBe(darkBg);

  await page.getByRole("button", { name: /^Theme\s*,\s*switch to light$/ }).click();
  await expect(html).toHaveAttribute("data-theme", "light");
  await expect.poll(bodyBg).toBe(lightBg);
});
