/**
 * Owner: S3 (MAE-293, MAE-294). Admin › Agents, Sources & skills and MCP on the
 * shared demo console: the tables render from the demo fixtures, the demo
 * `mcp.json`'s dummy secrets (TRACKER_TOKEN's value, the Authorization header,
 * the URL's userinfo and query) appear nowhere in the DOM or the API bodies,
 * and Sync now is disabled with its reason (the API refuses it too).
 */
import { expect, sharedSessionHeaders, test } from "./fixtures";

const DEMO_SECRET = "demo-secret-not-real";

test("Admin › Agents lists the demo's agents with origin and the fallback note (MAE-293)", async ({ page }) => {
  await page.goto("/admin/agents");
  const table = page.getByRole("table", { name: "Agents" });
  await expect(table.getByRole("row").nth(1)).toBeVisible();
  expect(await table.getByRole("row").count()).toBeGreaterThan(2);
  await expect(table.getByText("bundled").first()).toBeVisible();
  await expect(page.getByText("Declared model: Fallback only: the router picks first; used when it finds no model.")).toBeVisible();
});

test("Admin › MCP shows names with values hidden and no demo secret anywhere (MAE-293 AC3/AC4)", async ({ page }) => {
  await page.goto("/admin/mcp");
  const table = page.getByRole("table", { name: "MCP servers" });
  const tracker = table.getByRole("row").filter({ hasText: "demo-tracker" });
  await expect(tracker.getByText("TRACKER_TOKEN (value hidden)")).toBeVisible();
  await expect(tracker.getByText("flags --api-key; 1 value hidden")).toBeVisible();
  const http = table.getByRole("row").filter({ hasText: "demo-http" });
  await expect(http.getByText("Authorization (value hidden)")).toBeVisible();
  await expect(http.getByText("https://example.invalid/…")).toBeVisible();
  await expect(page.getByText(/Contents of .*mcp\.json/)).toBeVisible();
  expect(await page.content()).not.toContain(DEMO_SECRET);

  for (const path of ["agents", "sources", "skills", "mcp"]) {
    const res = await page.request.get(`/api/admin/${path}`, { headers: sharedSessionHeaders() });
    expect(res.status(), path).toBe(200);
    expect(await res.text(), path).not.toContain(DEMO_SECRET);
  }
});

test("Admin › Sources & skills: Sync now is disabled in demo, with the reason, and the API refuses it (MAE-294)", async ({ page, baseURL }) => {
  await page.goto("/admin/sources");
  const sources = page.getByRole("table", { name: "Sources" });
  const button = sources.getByRole("button", { name: /^Sync now .*\(disabled in demo\)$/ }).first();
  await expect(button).toBeDisabled();
  await expect(button).toHaveText("Sync now: disabled in demo");
  await expect(page.getByRole("table", { name: "Skills" })).toBeVisible();
  expect(await page.content()).not.toContain(DEMO_SECRET);

  const listed = (await (await page.request.get("/api/admin/sources", { headers: sharedSessionHeaders() })).json()) as { sources: { kind: string; name: string }[] };
  const first = listed.sources[0];
  expect(first).toBeDefined();
  const res = await page.request.post(`/api/admin/sources/${first?.kind ?? "skills"}/${first?.name ?? "x"}/sync`, {
    headers: { Origin: baseURL ?? "", ...sharedSessionHeaders() },
  });
  expect(res.status()).toBe(409);
  expect(((await res.json()) as { error: string }).error).toBe("disabled_in_demo");
});
