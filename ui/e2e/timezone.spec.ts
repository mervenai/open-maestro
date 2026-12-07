/**
 * Times are local (e2.1 S4, MAE-273/AC3, MAE-253, exit criterion X-5).
 *
 * The browser runs in Australia/Brisbane (UTC+10, no DST) while the console
 * runs in whatever zone the machine has (UTC on CI). Projects "Last opened",
 * the Launch card's "Last run", the Runs list and the persona review rows must
 * each show the event's Brisbane wall time; on 2026-12-03 they showed the UTC
 * digits or a naive value read in the wrong zone, hours off. Expected strings
 * are computed here with Intl from the API's values, not with the app's code.
 */
import { expect, sharedSessionHeaders, test } from "./fixtures";

const ZONE = "Australia/Brisbane";
const TEMPLATE_SPEC = "docs/template-spec.md";

test.use({ timezoneId: ZONE });

interface Wall {
  y: string;
  mo: string;
  mon: string;
  d: string;
  hm: string;
}

/** Why/What: an instant's wall-clock parts in ZONE. Test: used by the cases below. */
function wall(iso: string): Wall {
  const at = new Date(iso);
  const get = (opts: Intl.DateTimeFormatOptions, type: Intl.DateTimeFormatPartTypes): string =>
    new Intl.DateTimeFormat("en-US", { timeZone: ZONE, hourCycle: "h23", ...opts }).formatToParts(at).find((p) => p.type === type)?.value ?? "";
  const num = { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" } as const;
  return {
    y: get(num, "year"),
    mo: get(num, "month"),
    mon: get({ month: "short" }, "month"),
    d: get(num, "day"),
    hm: `${get(num, "hour")}:${get(num, "minute")}`,
  };
}

/** Why/What: what `fmtStamp` must show in ZONE ("YYYY-MM-DD HH:MM"). Test: below. */
function stamp(iso: string): string {
  const w = wall(iso);
  return `${w.y}-${w.mo}-${w.d} ${w.hm}`;
}

/** Why/What: what `fmtWhen` must show in ZONE ("Today HH:MM" or "Mon D HH:MM"). Test: below. */
function when(iso: string): string {
  const w = wall(iso);
  const today = wall(new Date().toISOString());
  if (`${w.y}${w.mo}${w.d}` === `${today.y}${today.mo}${today.d}`) return `Today ${w.hm}`;
  return `${w.mon} ${String(Number(w.d))} ${w.hm}`;
}

interface RunRow {
  id: string;
  prompt_id: string | null;
  started: string;
}

test("the browser zone is not UTC", async ({ page }) => {
  await page.goto("/");
  expect(await page.evaluate(() => new Date("2026-12-03T00:00:00Z").getTimezoneOffset())).toBe(-600);
});

test("Projects, Launch, Runs and the persona review rows show local wall time", async ({ page }) => {
  const api = page.request;
  const headers = sharedSessionHeaders(); // MAE-179
  const { projects } = (await (await api.get("/api/projects", { headers })).json()) as { projects: { name: string; last_opened: string }[] };
  const [project] = projects;
  expect(project?.last_opened).toMatch(/Z$/);
  const { runs } = (await (await api.get("/api/runs?limit=50", { headers })).json()) as { runs: RunRow[] };
  const design004 = runs.find((r) => r.prompt_id === "design-004");
  expect(design004).toBeDefined();
  const run = design004 as RunRow;
  const { prompts } = (await (await api.get("/api/prompts", { headers })).json()) as { prompts: { id: string; history: { last_run_at: string } | null }[] };
  const lastRun = prompts.find((p) => p.id === "design-004")?.history?.last_run_at ?? "";
  const gates = (await (await api.get(`/api/gates?doc=${encodeURIComponent(TEMPLATE_SPEC)}`, { headers })).json()) as { rows: { gate: string; at: string | null }[] };
  const reviewedAt = gates.rows.find((r) => r.gate === "persona:blind-reader")?.at ?? "";

  // The server sends UTC Z, and the seeded history names the run's own instants.
  for (const iso of [lastRun, reviewedAt, run.started]) expect(iso).toMatch(/Z$/);
  const seconds = (iso: string): number => Math.floor(Date.parse(iso) / 1000);
  expect(seconds(lastRun)).toBe(seconds(run.started));
  expect(seconds(reviewedAt) - seconds(run.started)).toBe(3 * 60);

  await page.goto("/projects");
  const table = page.getByRole("table", { name: "Registered projects" });
  await expect(table).toContainText(stamp(project?.last_opened ?? ""));

  await page.goto("/launch");
  const card = page.getByRole("article", { name: "Generate Jira stories with BDD acceptance criteria" });
  await expect(card).toContainText(`Last run ${when(lastRun)}`);

  await page.goto("/runs");
  const row = page.getByRole("row").filter({ has: page.locator(`a[href="/runs/${run.id}"]`) });
  await expect(row).toContainText(when(run.started));

  await page.goto(`/gates?doc=${encodeURIComponent(TEMPLATE_SPEC)}`);
  const persona = page.getByRole("list", { name: "Persona reviews" }).getByRole("listitem", { name: "Persona blind-reader" });
  await expect(persona).toContainText(when(reviewedAt));
});
