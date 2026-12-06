/**
 * Demo walkthrough, design §9 steps 1-10 (Phase 1 exit criterion X-2;
 * step 8, Gates, from e2 B2; step 9, Artifact diff, from e2 B4.1).
 *
 * One test per step, run in order on one page against a console this spec
 * starts itself: the walkthrough launches runs, answers the Inbox and
 * completes a milestone, so it needs pristine demo state (and a CI retry gets
 * a fresh console). Step 9 needs `git` (the demo's baseline commit, DN-e2-11).
 *
 * Fixture numbers asserted here come from src/open_maestro/ui/demo/
 * fixture-project: overall 26% (20 of 100 weight done + Design Blueprint 40%
 * of 15), 8 milestones with 2 completed, blocker on build-planning.
 */
import { execFileSync } from "node:child_process";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { collectErrors, OwnConsole, RUN_URL, sessionCookie } from "./fixtures";

/** Without `git` the demo has no baseline commit and step 9 shows the non-git notice (DN-e2-11). */
const HAS_GIT = (() => {
  try {
    execFileSync("git", ["--version"], { stdio: "ignore" });
    return true;
  } catch {
    return false;
  }
})();
const ACME = "Acme Claims Portal (demo)";
const BLUEPRINT = "docs/blueprint-claims-intake.md";
const TEMPLATE_SPEC = "docs/template-spec.md";

test.describe.configure({ mode: "serial" });

test.describe("demo walkthrough (design §9)", () => {
  const demo = new OwnConsole("walkthrough");
  let context: BrowserContext;
  let page: Page;
  let errors: string[];
  let origin = "";
  let designRun = "";
  let designSession = "";

  test.beforeAll(async ({ browser }) => {
    const handle = await demo.start();
    origin = handle.origin;
    context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    page = await context.newPage();
    errors = collectErrors(page);
    // The real handoff: open the printed URL; the SPA spends the #t= token.
    await page.goto(handle.launchUrl);
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
    await demo.recordTempDir(await sessionCookie(page, origin));
  });

  test.afterAll(async () => {
    try {
      await (context as BrowserContext | undefined)?.close();
    } finally {
      await demo.stop();
    }
  });

  test("step 01 open the Projects picker and open Acme", async () => {
    await expect(page.getByText("Scripted runtime · no tokens used")).toBeVisible(); // demo banner
    await page.getByRole("link", { name: "Projects", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Projects", level: 1 })).toBeVisible();
    const row = page.getByRole("row").filter({ hasText: ACME });
    await expect(row).toContainText("Design Blueprint");
    await expect(row).toContainText("26%");
    const popupPromise = page.waitForEvent("popup");
    await row.getByRole("button", { name: `Open ${ACME}` }).click();
    const popup = await popupPromise;
    // The project is already served here, so Open points at this console.
    expect(new URL(popup.url()).origin).toBe(origin);
    await expect(popup.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
    await expect(popup.getByRole("banner")).toContainText(ACME);
    await popup.close();
  });

  test("step 02 Dashboard KPIs: 26%, current and next milestone, blockers, Inbox", async () => {
    await page.getByRole("link", { name: "Dashboard", exact: true }).click();
    await expect(page.getByTestId("kpi-overall")).toContainText("26%");
    await expect(page.getByRole("meter", { name: "Overall" })).toHaveAttribute("aria-valuenow", "26");
    await expect(page.getByTestId("kpi-current-next")).toContainText("Design Blueprint");
    await expect(page.getByTestId("kpi-current-next")).toContainText("Next: Build Planning");
    await expect(page.getByTestId("kpi-active-blockers")).toContainText("1");
    await expect(page.getByTestId("kpi-active-blockers")).toContainText("build-planning");
    await expect(page.getByTestId("kpi-inbox-pending")).toContainText("0");
  });

  test("step 03 Milestones board: 8 columns, two complete, one blocker", async () => {
    await page.getByRole("link", { name: "Milestones", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Milestones", level: 1 })).toBeVisible();
    const columns = page.getByTestId("milestone-column");
    await expect(columns).toHaveCount(8);
    await expect(page.locator('[data-testid="milestone-column"][data-status="completed"]')).toHaveCount(2);
    await expect(page.getByRole("listitem", { name: "Design Blueprint" })).toHaveAttribute("aria-current", "step");
    const blockers = page.getByTestId("blocker");
    await expect(blockers).toHaveCount(1);
    await expect(page.getByRole("listitem", { name: "Build Planning" }).getByTestId("blocker")).toContainText(
      "staging DB access",
    );
    // e2.1 S5 (MAE-242/AC1): the missing blueprint names the prompt that writes it.
    const missing = page.getByRole("listitem", { name: "Design Blueprint" }).getByRole("list", { name: "Missing required artifacts" });
    await expect(missing).toContainText("docs/blueprint*.md");
    await expect(missing).toContainText("Produced by design-001 · Launch");
    await expect(missing.getByRole("link", { name: "Launch design-001 to produce docs/blueprint*.md" })).toHaveAttribute(
      "href",
      "/launch?milestone=default%2Fdesign-blueprint&prompt=design-001",
    );
  });

  test("step 04 Launch design-001 with remembered inputs and the confirm sheet", async () => {
    await page.getByRole("link", { name: "Launch", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Launch", level: 1 })).toBeVisible();
    await page.getByRole("button", { name: "Select design-001" }).click();
    // Inputs are prefilled from the fixture's .open-maestro/prompt_inputs.yaml.
    const inputs = page.getByRole("region", { name: "Inputs" });
    await expect(inputs).toContainText("remembered in .open-maestro/prompt_inputs.yaml");
    await expect(inputs.getByRole("textbox")).toHaveCount(2);
    await expect(inputs.getByRole("textbox").nth(0)).toHaveValue("Claims intake modernisation");
    await expect(inputs.getByRole("textbox").nth(1)).toHaveValue("acme-claims-api");
    await expect(inputs.getByText("remembered answer")).toHaveCount(2);
    // The confirm sheet is the "left-hand side" approval before any code (§9 step 4).
    const confirm = page.getByRole("region", { name: "Confirm launch" });
    await expect(confirm).toBeVisible();
    await expect(confirm).toContainText("Your approval before any code is written.");
    await expect(confirm).toContainText("design-001");
    // MAE-191/201: the runtime row also states the pin every step is held to.
    await expect(confirm.getByTestId("lc-runtime")).toHaveText(/^scripted\b/);
    await confirm.getByRole("button", { name: "Launch", exact: true }).click();
    await page.waitForURL(RUN_URL);
    designRun = page.url().split("/").pop() ?? "";
    expect(designRun).toHaveLength(26);
  });

  test("step 05 Run detail streams the live tool log and completes with a critic WARN", async () => {
    const log = page.getByRole("log", { name: "Run event log" });
    await expect(log.locator(".log-line")).not.toHaveCount(0);
    await expect(page.getByRole("status", { name: "Status: awaiting input" })).toBeVisible({ timeout: 30_000 });
    expect(await log.locator(".log-line").count()).toBeGreaterThanOrEqual(20);
    await expect(log.locator(".log-line--tool").first()).toBeVisible();
    await expect(log.locator(".log-line--warn").filter({ hasText: /WARN/ }).first()).toBeVisible();
    await expect(page.getByTestId("run-critic-verdict")).toContainText("WARN");
    await expect(page.getByRole("region", { name: "Result" })).toContainText("blueprint");
    designSession = (await page.getByTestId("run-session").innerText()).trim();
    expect(designSession).not.toBe("—");
    // MAE-244 (D-34): at 1280 px the steps table stays inside its card and its
    // Cost column is reachable by scrolling the table's own container.
    const scroller = page.locator(".steps-scroll").first();
    await expect(scroller).toBeVisible();
    const fit = await scroller.evaluate((el) => {
      el.scrollLeft = el.scrollWidth;
      const box = el.getBoundingClientRect();
      const card = el.closest(".card")?.getBoundingClientRect();
      const cost = [...el.querySelectorAll("th")].find((th) => th.textContent === "Cost");
      return {
        inCard: card !== undefined && box.right <= card.right + 0.5,
        costRight: cost?.getBoundingClientRect().right ?? Number.POSITIVE_INFINITY,
        right: box.right,
      };
    });
    expect(fit.inCard).toBe(true);
    expect(fit.costRight).toBeLessThanOrEqual(fit.right + 0.5);
  });

  test("step 06 the agent asks two kickoff questions and the Inbox badge lights", async () => {
    // Chromium names the link "Inbox , 2 pending" (badge text + hidden suffix).
    await expect(page.getByRole("link", { name: /^Inbox\s*,\s*2 pending$/ })).toBeVisible();
    await page.getByRole("link", { name: "Dashboard", exact: true }).click();
    await expect(page.getByTestId("kpi-inbox-pending")).toContainText("2");
  });

  test("step 07 rule one question, defer the other; the follow-up continues the same session", async () => {
    await page.getByRole("link", { name: /^Inbox\s*,\s*2 pending$/ }).click();
    await expect(page.getByRole("heading", { name: "Inbox", level: 1 })).toBeVisible();
    const send = page.getByRole("button", { name: "Send as next turn" });
    await expect(send).toBeDisabled();
    await page.getByRole("group", { name: "Decision for question 1" }).getByRole("button", { name: "Rule" }).click();
    await page.getByLabel("Your ruling").fill("REST with OpenAPI 3.1; GraphQL is out of scope for v1.");
    await page.getByRole("group", { name: "Decision for question 2" }).getByRole("button", { name: "Defer" }).click();
    await expect(send).toBeEnabled();
    const posted = page.waitForRequest((r) => r.url().endsWith("/api/awaiting-input") && r.method() === "POST");
    await send.click();
    const body = (await posted).postDataJSON() as { answers: Record<string, string> };
    expect(body.answers["2"]).toBe("DEFER");
    expect(body.answers["1"]).toMatch(/^REST with OpenAPI 3\.1/);
    await page.waitForURL((u) => RUN_URL.test(u.pathname) && !u.pathname.endsWith(designRun));
    await expect(page.getByRole("status", { name: "Status: completed" })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("run-session")).toHaveText(designSession);
    await expect(page.getByRole("link", { name: /^Inbox\s*,\s*0 pending$/ })).toBeVisible();
  });

  test("step 08 Gates: critic verdict and persona reviews", async () => {
    // e2 B2 (MAE-132, MAE-133): Run detail's verdict badge opens the run's
    // gates on the blueprint it judged (B2.1 deep link).
    await page.getByRole("link", { name: "Runs", exact: true }).click();
    await page.locator(`a[href="/runs/${designRun}"]`).first().click();
    await page.waitForURL((u) => u.pathname.endsWith(designRun));
    await page.getByTestId("run-critic-verdict").getByRole("link", { name: "WARN" }).click();
    await expect(page.getByRole("heading", { name: "Gates & Review", level: 1 })).toBeVisible();
    const url = new URL(page.url());
    expect(url.searchParams.get("doc")).toBe(BLUEPRINT);
    expect(url.searchParams.get("run")).toBe(designRun);
    await expect(page.getByRole("combobox", { name: "Document" })).toHaveValue(BLUEPRINT);

    // Persona reviews: the fixture's ledger for the rulings turn's final bytes
    // (b66aac51…) passes; the seeded report backs the RESULT line (DN-e2-11).
    await expect(page.getByText("Gate passed", { exact: true })).toBeVisible();
    const personas = page.getByRole("list", { name: "Persona reviews" });
    await expect(personas.getByRole("listitem", { name: "Persona blind-reader" })).toContainText("pass");
    await expect(personas.getByRole("listitem", { name: "Persona fidelity" })).toContainText("pass");
    await expect(personas.getByRole("listitem", { name: "Persona quote-context" })).toContainText("skipped");
    const blind = personas.getByRole("listitem", { name: "Persona blind-reader" });
    await blind.getByRole("button", { name: "Report" }).click();
    await expect(blind.getByLabel("blind-reader report")).toContainText("RESULT correct=10 reconciles=0 blocking=0 confusions=1");

    // The design run's live critic WARN on the blueprint: findings, current, acknowledge with a note.
    const run = page.getByRole("region", { name: `Critic gates of run ${designRun}` });
    await expect(run).toHaveAttribute("aria-current", "true");
    const gate = run.getByRole("listitem", { name: "Critic gate 1" });
    await expect(gate).toContainText("WARN");
    await expect(gate).toContainText("artifact-critic");
    await expect(gate).toContainText("current");
    await expect(gate.getByRole("list", { name: "Findings of critic gate 1" })).toContainText(`${BLUEPRINT}:12`);
    await gate.getByRole("textbox", { name: "Note for critic gate 1" }).fill("Mechanism mismatch tracked for design-005.");
    const decided = page.waitForResponse((r) => r.url().includes(`/api/runs/${designRun}/critic-gates/1/decision`));
    await gate.getByRole("button", { name: "Acknowledge" }).click();
    expect((await decided).status()).toBe(200);
    await expect(gate.getByRole("list", { name: "Decisions on critic gate 1" })).toContainText("acknowledged · operator · ui");
    await expect(gate.getByRole("list", { name: "Decisions on critic gate 1" })).toContainText("Mechanism mismatch tracked");

    // The past design-003 run's WARN on the template spec, acknowledged in B1.3, judged older bytes.
    await page.getByRole("combobox", { name: "Document" }).selectOption(TEMPLATE_SPEC);
    const past = page.getByRole("region", { name: "Critic gates", exact: true }).getByRole("region", { name: /^Critic gates of run / });
    await expect(past).toHaveCount(1);
    await expect(past).toContainText("older bytes");
    await expect(past.getByRole("list", { name: "Decisions on critic gate 1" })).toContainText("acknowledged · operator · ui");
    await expect(page.getByRole("region", { name: "Run review" }).getByLabel("Review command")).toContainText(`maestro --review ${TEMPLATE_SPEC}`);
  });

  test("step 09 Artifact diff: what the run wrote to the blueprint", async () => {
    // e2 B4.1 (DN-e2-11, MAE-134/AC1): the demo copy has a git baseline commit
    // and the seeded runs carry it as git_head, so the diff is real.
    test.skip(!HAS_GIT, "git is not installed: the demo has no baseline, so step 9 shows the non-git notice");
    await page.getByRole("link", { name: "Milestones", exact: true }).click();
    await page.getByRole("link", { name: "View diff of Design Blueprint" }).click();
    await expect(page.getByRole("heading", { name: "Artifact diff", level: 2 })).toBeVisible();
    // A failed baseline (git present but erroring) degrades to the non-git notice: skip, do not fail.
    const base = page.getByTestId("artifact-base");
    const notGit = page.getByRole("status").filter({ hasText: "not a git repository" });
    await expect(base.or(notGit)).toBeVisible();
    test.skip((await notGit.count()) > 0, "the demo baseline commit failed: step 9 shows the non-git notice");
    await expect(base).toContainText("Changes since run");
    const changed = page.getByRole("list", { name: "Changed artifacts" });
    const file = changed.getByRole("listitem", { name: `Artifact ${BLUEPRINT}` });
    await expect(file).toContainText("new");
    await expect(file.getByLabel("40 added, 0 removed")).toHaveText("+40 −0");
    const diff = file.getByRole("region", { name: `Unified diff of ${BLUEPRINT}` });
    await expect(diff.locator("tr.add").filter({ hasText: "# Claims Intake Blueprint" })).toBeVisible();
    await expect(page.getByRole("list", { name: "Unchanged artifacts" })).toContainText("docs/intake-api-contract-v0.md");
  });

  test("step 10 mark the milestone complete and the Dashboard % moves", async () => {
    await page.getByRole("link", { name: "Milestones", exact: true }).click();
    const blueprint = page.getByRole("listitem", { name: "Design Blueprint" });
    await expect(blueprint.getByText("All required artifacts detected.")).toBeVisible();
    // The design run wrote the blueprint and its review, so the gate passes
    // without Force complete (design §9 step 10).
    await blueprint.getByRole("button", { name: "Mark complete" }).click();
    // e2.1 S5 (DN-e2.1-2, MAE-275/AC1): the sheet lists the criteria unticked;
    // the presenter ticks the one the demo can show (docs/jira-stories.csv).
    const sheet = blueprint.getByRole("region", { name: "Mark Design Blueprint complete" });
    const jira = "Jira stories with BDD acceptance criteria created";
    await expect(sheet.getByRole("checkbox")).toHaveCount(3);
    await sheet.getByRole("checkbox", { name: jira }).check();
    await expect(sheet.getByRole("status")).toHaveText("2 of 3 exit criteria will be recorded as unverified.");
    const patched = page.waitForResponse((r) => r.url().includes("/api/milestones/") && r.request().method() === "PATCH");
    await sheet.getByRole("button", { name: "Confirm complete" }).click();
    expect((await patched).status()).toBe(200);
    await expect(page.getByText(/Design Blueprint marked complete · overall \d+% · 2 of 3 exit criteria unverified/)).toBeVisible();
    await expect(blueprint.getByRole("button", { name: "Force complete" })).toHaveCount(0);
    await expect(page.locator('[data-testid="milestone-column"][data-status="completed"]')).toHaveCount(3);
    // X-6: ✓ only for the ticked criterion; the other two read "not verified",
    // and the board and the plan's note agree.
    await expect(blueprint.getByRole("checkbox", { name: jira })).toBeChecked();
    await expect(blueprint.getByRole("checkbox", { name: /^Data\/API contracts frozen and signed off/ })).not.toBeChecked();
    await expect(blueprint.getByText("· not verified")).toHaveCount(2);
    await expect(blueprint.getByTestId("criteria-unverified")).toHaveText("2 of 3 exit criteria not verified");
    const notes = await page.evaluate(async () => {
      // MAE-179: the SPA's own secret (ui/src/api/client.ts SESSION_SECRET_KEY).
      const secret = window.sessionStorage.getItem("maestro.sessionSecret") ?? "";
      const plan = (await (await fetch("/api/milestones", { headers: { "X-Maestro-Session": secret } })).json()) as { epics: { milestones: { id: string; notes: string }[] }[] };
      return plan.epics[0]?.milestones.find((m) => m.id === "design-blueprint")?.notes ?? "";
    });
    expect(notes).toContain("completed with 2 of 3 exit criteria unverified");
    await page.getByRole("link", { name: "Dashboard", exact: true }).click();
    // 20 + 15 of 100 weight done → 35%, up from 26%.
    await expect(page.getByTestId("kpi-overall")).toContainText("35%");
    await expect(page.getByTestId("kpi-current-next")).toContainText("Build Planning");
    expect(errors, "browser console errors during the walkthrough").toEqual([]);
  });
});
