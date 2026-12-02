/**
 * Todos & Notes on the demo (e2 B3.3, MAE-135; DN-e2-11 (5) seeds three todos).
 *
 * Against the shared demo console: open the screen from the sidebar, see the
 * seeded todos, add one through the real API (it is written to the demo's
 * temp `todos.json` and comes back from the server), and see the calm
 * "Memory not available" notice (memory is off in demo mode, DN-e2-8) with no
 * failed request and no console error.
 */
import { collectErrors, expect, test } from "./fixtures";

test("open Todos & Notes and add a todo", async ({ page }) => {
  const errors = collectErrors(page);
  const failed: string[] = [];
  page.on("response", (res) => {
    if (res.url().includes("/api/") && res.status() >= 400) failed.push(`${String(res.status())} ${res.url()}`);
  });
  await page.goto("/");
  await page.getByRole("link", { name: "Todos & Notes" }).click();
  await expect(page.getByRole("heading", { name: "Todos & Notes", level: 1 })).toBeVisible();

  const table = page.getByRole("table", { name: "Project todos" });
  await expect(table).toContainText("Confirm the claims intake SLA with operations");
  await expect(table).toContainText("Draft the error model for the intake API");

  const title = `Book the blueprint review ${String(Date.now())}`;
  await page.getByRole("textbox", { name: "New todo" }).fill(title);
  const posted = page.waitForResponse((res) => res.url().endsWith("/api/todos") && res.request().method() === "POST");
  await page.getByRole("button", { name: "Add todo" }).click();
  expect((await posted).status()).toBe(201);
  await expect(table.getByRole("row").filter({ hasText: title })).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "Todo added · written to todos.json" })).toBeVisible();

  await expect(page.getByRole("note", { name: "Memory not available" })).toContainText("Demo mode");
  expect(failed).toEqual([]);
  expect(errors).toEqual([]);
});
