/**
 * Owner: S2 (MAE-291, MAE-292). Admin › Models on the shared demo console:
 * the table renders the demo catalogue, and an edit made through the sheet
 * lands in the demo's `.open-maestro/capabilities.yaml` with its comments and
 * the original backed up. The edit is a price on an openai-sdk row
 * (`openai-gpt4o-mini`): prices are read-only on claude-cli rows (DN-e3.3), and
 * `claude-haiku`'s routing order stays 2.0 so the scripted demo is unaffected.
 */
import { existsSync, readFileSync } from "node:fs";
import { collectErrors, expect, sharedSessionHeaders, test } from "./fixtures";

test("Admin models: table, a price edit written with comments kept, and the backup", async ({ page }) => {
  const errors = collectErrors(page);
  const listed = await page.request.get("/api/admin/models", { headers: sharedSessionHeaders() });
  expect(listed.ok()).toBe(true);
  const file = ((await listed.json()) as { project_file: { path: string } }).project_file.path;
  const original = readFileSync(file, "utf8");
  expect(original).toContain("# Same value as the packaged default");

  await page.goto("/admin/models");
  const table = page.getByRole("table", { name: "Model catalogue" });
  await expect(table.getByText("claude-haiku", { exact: true })).toBeVisible();
  await expect(table.getByText("deepseek-flash", { exact: true })).toBeVisible();
  await expect(page.getByText(/Clears this console only/)).toBeVisible();
  await expect(page.getByRole("region", { name: "Other measurements" })).toBeVisible();

  // claude-cli reports its own cost: the price fields are read-only there.
  await page.getByRole("button", { name: "Edit claude-haiku" }).click();
  const haiku = page.getByRole("region", { name: "Edit claude-haiku" });
  await expect(haiku.getByLabel(/Input price/)).toBeDisabled();
  await expect(haiku.getByRole("note")).toContainText("This file has comments");
  await haiku.getByRole("button", { name: "Close" }).click();

  await page.getByRole("button", { name: "Edit openai-gpt4o-mini" }).click();
  const sheet = page.getByRole("region", { name: "Edit openai-gpt4o-mini" });
  const price = sheet.getByLabel(/Input price/);
  const next = (await price.inputValue()) === "0.2" ? "0.25" : "0.2";
  await price.fill(next);
  const patched = page.waitForResponse((r) => r.request().method() === "PATCH" && r.url().endsWith("/api/admin/capabilities/openai-gpt4o-mini"));
  await sheet.getByRole("button", { name: "Save" }).click();
  expect((await patched).status()).toBe(200);
  await expect(sheet.getByRole("status")).toHaveText(/Saved\. Comments kept\./);

  const text = readFileSync(file, "utf8");
  expect(text).toContain("  openai-gpt4o-mini:\n    capabilities:\n");
  expect(text).toContain(`price_input_per_million: ${next}`);
  expect(text).toContain("# Same value as the packaged default");
  // Anchored to the claude-haiku block: only lines indented under it, never the next model's.
  expect(text).toMatch(/\n {2}claude-haiku:\n(?: {4}.*\n)*? {6}relative_cost: 2\.0\n/);
  const bak = `${file}.bak`;
  expect(existsSync(bak), `${bak} keeps the original`).toBe(true);
  expect(readFileSync(bak, "utf8")).toContain("# Same value as the packaged default");
  expect(errors).toEqual([]);
});

test("Admin models: Quota cell within 1440px viewport (QA F-3)", async ({ page }) => {
  const errors = collectErrors(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/admin/models");
  const table = page.getByRole("table", { name: "Model catalogue" });
  await expect(table.getByText("claude-haiku", { exact: true })).toBeVisible();
  const headers = await table.getByRole("columnheader").allTextContents();
  const firstRow = table.locator("tbody tr").first();
  for (const name of ["Quota", "API key"]) {
    const box = await firstRow.locator("td").nth(headers.indexOf(name)).boundingBox();
    expect(box, `${name} cell is rendered`).not.toBeNull();
    if (!box) continue;
    expect(box.x, `${name} cell left edge`).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width, `${name} cell right edge within 1440px`).toBeLessThanOrEqual(1440);
  }
  expect(errors).toEqual([]);
});
