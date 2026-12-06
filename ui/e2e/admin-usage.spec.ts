/**
 * Owner: S4 (MAE-296). X-6 on the scripted demo: per-milestone spend with its
 * coverage (MAE-295/AC1, MAE-296/AC1, AC3-AC5).
 *
 * Admin › Usage lists the seeded milestone groups and the coverage line; a
 * design-001 run (attributed by the playbook), the Inbox rulings that answer
 * it and a follow-up from its Run detail (both attributed from their source)
 * each raise the design-blueprint row;
 * the Dashboard shows the same per-milestone spend; and a run finishing while
 * the Dashboard or Admin › Usage is open updates it in place, with no reload
 * (MAE-296/AC5, critique M5). A console of its own: the spec launches runs,
 * so it needs pristine demo state.
 *
 * Completion is read from `GET /api/runs/{id}` (QA F-1): right after
 * `waitForURL(<follow-up>)` the page can still show the source run's
 * "Status: completed", so a status-badge wait can pass before the follow-up's
 * record is final.
 */
import { expect, test, type BrowserContext, type Locator, type Page } from "@playwright/test";
import { pageSessionHeaders, collectErrors, OwnConsole, RUN_URL, sessionCookie } from "./fixtures";

test.describe.configure({ mode: "serial" });

interface Group {
  key: string;
  label: string;
  runs: number;
  cost: number | null;
  by_basis: Record<string, number>;
}
interface Rollup {
  groups: Group[];
  coverage: { runs: number; unattributed_runs: number; keep: number };
}

const DESIGN = "default/design-blueprint";

test.describe("Admin usage: per-milestone spend with coverage (X-6)", () => {
  const demo = new OwnConsole("usage");
  let context: BrowserContext;
  let page: Page;
  let errors: string[];
  let origin = "";
  let designRun = "";
  const before: { runs: number; cost: number } = { runs: 0, cost: 0 };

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

  async function rollup(): Promise<Rollup> {
    const response = await page.request.get(`${origin}/api/usage?group_by=milestone`, { headers: await pageSessionHeaders(page) });
    expect(response.status()).toBe(200);
    return (await response.json()) as Rollup;
  }

  /** Why/What: waits until the run's record is final (QA F-1); returns it. Test: this spec. */
  async function waitCompleted(id: string): Promise<Record<string, unknown>> {
    let record: Record<string, unknown> = {};
    await expect
      .poll(
        async () => {
          record = (await (await page.request.get(`${origin}/api/runs/${id}`, { headers: await pageSessionHeaders(page) })).json()) as Record<string, unknown>;
          return record.status;
        },
        { timeout: 30_000 },
      )
      .toBe("completed");
    return record;
  }

  /** Why/What: starts a follow-up of `source` over the API, so the open screen is not navigated. Test: this spec. */
  async function followUpByApi(source: string, text: string): Promise<string> {
    const response = await page.request.post(`${origin}/api/runs/${source}/follow-up`, { data: { text }, headers: await pageSessionHeaders(page) });
    expect(response.status()).toBe(202);
    return ((await response.json()) as { run_id: string }).run_id;
  }

  function designRow(table: Locator): Locator {
    return table.getByRole("row").filter({ has: page.getByRole("cell", { name: DESIGN, exact: true }) });
  }

  test("Usage lists the seeded milestone groups with coverage and scripted spend", async () => {
    await page.goto(`${origin}/admin/usage`);
    const region = page.getByRole("region", { name: "Usage" });
    const table = region.getByRole("table", { name: "Spend by milestone" });
    const firstCells = table.getByRole("row").locator("td:first-child");
    await expect(firstCells).toHaveText(["default/intake-discovery", DESIGN, "default/execution-planning", "Unattributed"]);
    await expect(designRow(table)).toContainText("$0.73 scripted");
    const coverage = region.getByRole("note", { name: "Coverage" });
    await expect(coverage).toHaveText(/^Over the last 11 runs since \d{4}-\d{2}-\d{2}; 1 unattributed to a milestone\.$/);
    // Quoted for the PR / QA report.
    console.log(`[admin-usage] coverage: ${await coverage.innerText()}`);
    console.log(`[admin-usage] ${DESIGN} row: ${(await designRow(table).innerText()).replace(/\s+/g, " ")}`);

    const body = await rollup();
    expect(body.coverage.runs).toBe(11);
    const design = body.groups.find((g) => g.label === DESIGN);
    expect(design?.runs).toBe(4);
    before.runs = design?.runs ?? 0;
    before.cost = design?.cost ?? 0;

    await region.getByRole("combobox", { name: "Group by" }).selectOption("runtime");
    await expect(region.getByRole("table", { name: "Spend by runtime" })).toContainText("claude-cli");
    expect(errors).toEqual([]);
  });

  test("a design-001 run, its Inbox rulings and its follow-up all count under design-blueprint", async () => {
    await page.getByRole("link", { name: "Launch", exact: true }).click();
    await page.getByRole("button", { name: "Select design-001" }).click();
    await page.getByRole("region", { name: "Confirm launch" }).getByRole("button", { name: "Launch", exact: true }).click();
    await page.waitForURL(RUN_URL);
    designRun = page.url().split("/").pop() ?? "";
    await expect(page.getByRole("status", { name: "Status: awaiting input" })).toBeVisible({ timeout: 30_000 });

    const afterRun = (await rollup()).groups.find((g) => g.label === DESIGN);
    expect(afterRun?.runs).toBe(before.runs + 1);
    expect(afterRun?.cost ?? 0).toBeGreaterThan(before.cost);

    // The Inbox path: the rulings follow-up is attributed from its source (MAE-295/AC1).
    await page.getByRole("link", { name: /^Inbox\s*,\s*2 pending$/ }).click();
    await page.getByRole("group", { name: "Decision for question 1" }).getByRole("button", { name: "Defer" }).click();
    await page.getByRole("group", { name: "Decision for question 2" }).getByRole("button", { name: "Defer" }).click();
    await page.getByRole("button", { name: "Send as next turn" }).click();
    await page.waitForURL((u) => RUN_URL.test(u.pathname) && !u.pathname.endsWith(designRun));
    const rulingsId = page.url().split("/").pop() ?? "";
    const rulings = await waitCompleted(rulingsId);
    await expect(page.getByRole("status", { name: "Status: completed" })).toBeVisible();
    expect(rulings).toMatchObject({ milestone_id: "design-blueprint", attributed_from: designRun });

    // The Run detail path: a follow-up from design-001 (MAE-295/AC1).
    await page.goto(`${origin}/runs/${designRun}`);
    const box = page.getByRole("region", { name: "Follow up" });
    await box.getByRole("textbox").fill("Summarise the blueprint in three bullets.");
    const posted = page.waitForResponse((r) => r.url().endsWith(`/api/runs/${designRun}/follow-up`));
    await box.getByRole("button", { name: "Send follow-up" }).click();
    const followId = ((await (await posted).json()) as { run_id: string }).run_id;
    await box.getByRole("status", { name: "Follow-up started" }).getByRole("link").click();
    await page.waitForURL((u) => u.pathname.endsWith(followId));
    const record = await waitCompleted(followId);
    await expect(page.getByRole("status", { name: "Status: completed" })).toBeVisible();
    expect(record).toMatchObject({ epic_id: "default", milestone_id: "design-blueprint", attributed_from: designRun, cost_basis: "scripted" });

    const afterFollow = (await rollup()).groups.find((g) => g.label === DESIGN);
    expect(afterFollow?.runs).toBe(before.runs + 3);
    expect(afterFollow?.cost ?? 0).toBeGreaterThan(afterRun?.cost ?? 0);

    // A fresh load shows the settled rollup; the live, no-reload refresh is the last test.
    await page.goto(`${origin}/admin/usage`);
    const table = page.getByRole("region", { name: "Usage" }).getByRole("table", { name: "Spend by milestone" });
    await expect(designRow(table).getByRole("cell").nth(1)).toHaveText(String(before.runs + 3));
    await expect(page.getByRole("note", { name: "Coverage" })).toContainText("Over the last 14 runs since");
    console.log(`[admin-usage] after design-001, rulings and follow-up: ${(await designRow(table).innerText()).replace(/\s+/g, " ")}`);
    expect(errors).toEqual([]);
  });

  test("the Dashboard shows per-milestone spend of the focus epic with coverage", async () => {
    await page.goto(`${origin}/`);
    const usage = page.getByRole("region", { name: "Usage" });
    const list = usage.getByRole("list", { name: "Spend per milestone" });
    const design = list.getByRole("listitem").filter({ hasText: "Design Blueprint" });
    await expect(design).toContainText(`${before.runs + 3} runs`);
    await expect(design).toContainText("scripted");
    await expect(usage.getByLabel("Usage coverage")).toContainText("Over the last 14 runs since");
    console.log(`[admin-usage] Dashboard: ${(await list.innerText()).replace(/\s+/g, " ")}`);
    expect(errors).toEqual([]);
  });

  test("a run finishing while the Dashboard or Usage is open updates it in place, without a reload (MAE-296/AC5)", async () => {
    // On the Dashboard since the previous test; no page.goto from here on.
    const design = page.getByRole("region", { name: "Usage" }).getByRole("list", { name: "Spend per milestone" }).getByRole("listitem").filter({ hasText: "Design Blueprint" });
    await expect(design).toContainText(`${before.runs + 3} runs`);
    // A marker on this document: a reload or a page.goto would drop it.
    await page.evaluate(() => {
      document.documentElement.dataset.liveMarker = "1";
    });

    const dashRun = await followUpByApi(designRun, "One more line for the Dashboard.");
    await waitCompleted(dashRun);
    await expect(design).toContainText(`${before.runs + 4} runs`);
    await expect(page.getByLabel("Usage coverage")).toContainText("Over the last 15 runs since");

    // Client-side to Admin › Usage (a link, not a reload), then another run finishes there.
    await page.getByRole("link", { name: "All usage" }).click();
    const region = page.getByRole("region", { name: "Usage" });
    const table = region.getByRole("table", { name: "Spend by milestone" });
    await expect(designRow(table).getByRole("cell").nth(1)).toHaveText(String(before.runs + 4));
    const usageRun = await followUpByApi(designRun, "And one for Admin usage.");
    await waitCompleted(usageRun);
    await expect(designRow(table).getByRole("cell").nth(1)).toHaveText(String(before.runs + 5));
    await expect(region.getByRole("note", { name: "Coverage" })).toContainText("Over the last 16 runs since");
    const api = (await rollup()).groups.find((g) => g.label === DESIGN);
    await expect(designRow(table).getByRole("cell").nth(4)).toHaveText(`$${(api?.cost ?? 0).toFixed(2)}`);
    // Same document throughout: the updates came from run.completed, not a reload.
    expect(await page.evaluate(() => document.documentElement.dataset.liveMarker)).toBe("1");
    console.log(`[admin-usage] live, no reload: ${(await designRow(table).innerText()).replace(/\s+/g, " ")}`);
    expect(errors).toEqual([]);
  });
});
