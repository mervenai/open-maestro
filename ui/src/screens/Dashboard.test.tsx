import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { UsageRollup } from "../api/usageQueries";
import { FakeEventSource } from "../test/fakeEventSource";
import { fixtureMilestones, fixtureProject } from "../test/fixtures";
import { fixtureAwaiting, fixtureRuns, record, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

const ok = { "GET /api/project": { status: 200, body: fixtureProject }, "GET /api/milestones": { status: 200, body: fixtureMilestones } };

describe("Dashboard", () => {
  it("renders the KPI row from the /api/milestones summary", async () => {
    mockFetch(ok);
    renderApp("/");

    const kpis = await screen.findByRole("group", { name: "Key figures" });
    const text = kpis.textContent;
    expect(text).toContain("Overall");
    expect(text).toContain("26%");
    expect(text).toContain("20 of 100 weight done · Design Blueprint at 40%");
    expect(text).toContain("Design Blueprint");
    expect(text).toContain("Next: Build Planning");
    expect(within(kpis).getByRole("meter", { name: "Overall" })).toHaveAttribute("aria-valuenow", "26");
    expect(text).toMatch(/Active blockers\s*1\s*on build-planning/);
    expect(text).toContain("Client ready");
  });

  it("a blocker added on the board raises the Active blockers count (MAE-135/AC1, e2 B3.3)", async () => {
    const routes = baseRoutes();
    const url = "/api/milestones/claims-intake/implementation/blockers";
    const added = {
      id: "2026-12-03T09:00:00",
      description: "Waiting on staging creds",
      epic_id: "claims-intake",
      milestone_id: "implementation",
      created_at: "2026-12-03T09:00:00",
      resolved_at: null,
    };
    const after = structuredClone(fixtureMilestones);
    after.summary.active_blockers = [...after.summary.active_blockers, added];
    routes[`POST ${url}`] = { status: 201, body: { blocker: added, milestone_status: "pending", summary: after.summary, etag: '"2"' } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/milestones");

    await user.click(await screen.findByRole("button", { name: "Add blocker to Implementation" }));
    const form = screen.getByRole("form", { name: "New blocker for Implementation" });
    await user.type(within(form).getByLabelText("Description"), "Waiting on staging creds");
    routes["GET /api/milestones"] = { status: 200, body: after }; // what the server answers once written
    await user.click(within(form).getByRole("button", { name: "Add blocker" }));
    await waitFor(() => {
      expect(sentBodies(spy, `POST ${url}`)).toHaveLength(1);
    });
    expect(await screen.findByText("Blocker added · written to milestones.yaml")).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "Dashboard" }));
    const kpis = await screen.findByRole("group", { name: "Key figures" });
    await waitFor(() => {
      expect(kpis.textContent).toMatch(/Active blockers\s*2\s*on build-planning/);
    });
  });

  it("omits the progress note when the server sends progress: null for the current milestone", async () => {
    // The real server serialises an unset Milestone.progress as null, not as a missing key.
    const plan = structuredClone(fixtureMilestones);
    for (const epic of plan.epics) for (const m of epic.milestones) if (m.status === "in_progress") m.progress = null;
    mockFetch({ ...ok, "GET /api/milestones": { status: 200, body: plan } });
    renderApp("/");

    const kpis = await screen.findByRole("group", { name: "Key figures" });
    expect(kpis.textContent).toContain("20 of 100 weight done");
    expect(kpis.textContent).not.toContain("null");
    expect(kpis.textContent).not.toContain("Design Blueprint at");
  });

  it("Overall % and 'N of M weight done' come from the same summary numbers (MAE-205)", async () => {
    // UAT qa-003 D-5: with work epics added, the tile read "3%" beside "10 of 100
    // weight done" (the % spanned every epic, the weight only the focus epic).
    const plan = structuredClone(fixtureMilestones);
    plan.summary = { ...plan.summary, overall_pct: 3, completed_weight: 10, total_weight: 340 };
    mockFetch({ ...ok, "GET /api/milestones": { status: 200, body: plan } });
    renderApp("/");

    const kpis = await screen.findByRole("group", { name: "Key figures" });
    expect(kpis.textContent).toContain("3%");
    expect(kpis.textContent).toContain("10 of 340 weight done");
  });

  it("without summary weights, counts every epic as the % does", async () => {
    const plan = structuredClone(fixtureMilestones);
    const [first] = plan.epics;
    if (!first) throw new Error("fixture has no epic");
    const extra = { ...structuredClone(first), id: "e1-export", order: 99 };
    for (const m of extra.milestones) m.status = "not_started";
    plan.epics.push(extra);
    // A server from before MAE-205 sends no summary weights (undefined is dropped from the JSON).
    const older = { ...plan, summary: { ...plan.summary, completed_weight: undefined, total_weight: undefined } };
    mockFetch({ ...ok, "GET /api/milestones": { status: 200, body: older } });
    renderApp("/");

    const kpis = await screen.findByRole("group", { name: "Key figures" });
    expect(kpis.textContent).toMatch(/\d+ of 200 weight done/);
  });

  it("lists active blockers and missing required artifacts under Awaiting action", async () => {
    mockFetch(ok);
    renderApp("/");

    const card = await screen.findByRole("region", { name: "Awaiting action" });
    expect(within(card).getByText("Client has not confirmed staging DB access")).toBeInTheDocument();
    expect(within(card).getByText("design-blueprint: 1 required artifact missing")).toBeInTheDocument();
    expect(within(card).getByText("docs/blueprint*.md")).toBeInTheDocument();
  });

  it("shows the live-run empty state and the milestone progress list", async () => {
    mockFetch(ok);
    renderApp("/");

    const live = await screen.findByRole("region", { name: "Live run" });
    expect(within(live).getByText("No run in progress")).toBeInTheDocument();
    const progress = screen.getByRole("region", { name: "Milestone progress" });
    expect(within(progress).getAllByRole("listitem")).toHaveLength(8);
    expect(within(progress).getByRole("link", { name: "Open board" })).toHaveAttribute("href", "/milestones");
  });

  it("flags the last run when its critic said BLOCK (MAE-204)", async () => {
    const blocked = record({ id: RUN_LIVE, status: "completed", critic_verdict: "BLOCK", prompt_id: "intake-001" });
    mockFetch({ ...ok, "GET /api/runs": { status: 200, body: { runs: [blocked] } } });
    renderApp("/");

    const live = await screen.findByRole("region", { name: "Live run" });
    const flag = await within(live).findByRole("link", { name: "Last run critic BLOCK" });
    expect(flag).toHaveAttribute("href", `/runs/${RUN_LIVE}`);
    expect(within(flag).getByText("critic BLOCK")).toHaveClass("status-badge--block");
  });

  it("does not flag a last run whose critic passed", async () => {
    mockFetch({ ...ok, "GET /api/runs": { status: 200, body: { runs: [record({ id: RUN_LIVE, critic_verdict: "PASS" })] } } });
    renderApp("/");

    const live = await screen.findByRole("region", { name: "Live run" });
    await within(live).findByText(/^Last: design-004/);
    expect(within(live).queryByRole("link", { name: /Last run critic/ })).not.toBeInTheDocument();
  });

  it("shows the project header and marks Dashboard as the current page", async () => {
    mockFetch(ok);
    renderApp("/");

    expect(await screen.findByText("Epic: Claims intake modernisation")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Dashboard" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("Idle · lock free")).toHaveClass("lock-pill");
    expect(screen.getByText(/Nothing leaves this machine/)).toBeInTheDocument();
    expect(screen.queryByText("DEMO")).not.toBeInTheDocument();
  });

  it("shows the demo banner when /api/project reports demo", async () => {
    mockFetch({ ...ok, "GET /api/project": { status: 200, body: { ...fixtureProject, demo: true } } });
    renderApp("/");
    expect(await screen.findByText("DEMO")).toBeInTheDocument();
  });

  it("renders the NotInitialized screen on 404 not_initialized", async () => {
    mockFetch({
      "GET /api/project": { status: 200, body: { ...fixtureProject, initialized: false } },
      "GET /api/milestones": { status: 404, body: { code: "not_initialized", path: "/work/acme" } },
    });
    renderApp("/");

    expect(await screen.findByRole("heading", { name: "Initialize project", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("/work/acme")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Initialize project" })).toBeEnabled();
  });

  it("shows the active run: last 4 log lines, tokens and cost, Open run, and the header pill", async () => {
    FakeEventSource.install();
    const routes = baseRoutes();
    const started = new Date(Date.now() - 65_000).toISOString();
    routes["GET /api/runs"] = { status: 200, body: { runs: [record({ id: RUN_LIVE, status: "running", started, ended: null, prompt_id: "design-001", prompt: "Draft the data and API contract", tokens: null, cost: null }), ...fixtureRuns] } };
    mockFetch(routes);
    renderApp("/");

    const live = await screen.findByRole("region", { name: "Live run" });
    expect(await within(live).findByRole("link", { name: "Open run" })).toHaveAttribute("href", `/runs/${RUN_LIVE}`);
    act(() => {
      const es = FakeEventSource.latest();
      for (let seq = 1; seq <= 6; seq++) es.emit("tool.call", { seq, run_id: RUN_LIVE, event: "tool.call", tool_name: "Read", input_summary: `file-${seq}.md` });
      // e2.1 S2: the meter's running total; "≥" on output and cost until the call's result.
      es.emit("run.usage", { seq: 7, run_id: RUN_LIVE, event: "run.usage", tokens_in: 6000, tokens_out: 60, cost: 0.06, cost_partial: true });
    });
    const lines = within(live).getByRole("log").querySelectorAll(".log-line");
    expect([...lines].map((l) => l.querySelector(".msg")?.textContent)).toEqual(["Read · file-3.md", "Read · file-4.md", "Read · file-5.md", "Read · file-6.md"]);
    expect(live).toHaveTextContent("6,000 in · ≥ 60 out · ≥ $0.06");
    expect(within(live).getByText("design-001")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Running design-001 · 01:0\d$/ })).toHaveClass("lock-pill", "is-running");
  });

  it("lists Inbox questions under Awaiting action", async () => {
    const routes = baseRoutes();
    routes["GET /api/awaiting-input"] = { status: 200, body: fixtureAwaiting };
    mockFetch(routes);
    renderApp("/");

    const card = await screen.findByRole("region", { name: "Awaiting action" });
    expect(await within(card).findByText(/^OQ-3 · Should the claims intake API be REST/)).toBeInTheDocument();
    expect(within(card).getAllByRole("link", { name: "Rule" })[0]).toHaveAttribute("href", "/inbox");
    expect(screen.getByRole("group", { name: "Key figures" })).toHaveTextContent(/Inbox pending\s*2/);
    expect(within(screen.getByRole("region", { name: "Live run" })).getByText(/^Last: design-004 · completed · /)).toBeInTheDocument();
  });

  // e3 S4 (MAE-296/AC4): per-milestone spend of the epic in focus, from GET /api/usage.
  it("shows spend per milestone of the focus epic from /api/usage, with coverage", async () => {
    const routes = baseRoutes();
    // The shared example is the demo's epic "default"; the SPA fixture's epic is "claims-intake".
    routes["GET /api/usage"] = { status: 200, body: onEpic(routes["GET /api/usage"]?.body as UsageRollup, "claims-intake") };
    const spy = mockFetch(routes);
    renderApp("/");

    const usage = await screen.findByRole("region", { name: "Usage" });
    const list = await within(usage).findByRole("list", { name: "Spend per milestone" });
    const items = within(list).getAllByRole("listitem").map((li) => li.textContent);
    // Milestone names from the plan, newest spend first; Unattributed is not an epic milestone.
    expect(items).toEqual(["Intake & Discovery4 runs$0.80 scripted", "Design Blueprint4 runs$0.73 scripted", "Execution Planning2 runs$0.59 scripted"]);
    // OQ-e3-6 (critique M4): the headline total says its basis too.
    expect(usage).toHaveTextContent("All runs$2.13 scripted · 419,240 tokens");
    expect(within(usage).getByText("All runs").nextElementSibling?.querySelector('[title^="scripted: demo fixture numbers"]')).toHaveTextContent("$2.13 scripted");
    expect(within(usage).getByLabelText("Usage coverage")).toHaveTextContent(/^Over the last 11 runs since \d{4}-\d{2}-\d{2}; 1 unattributed to a milestone\.$/);
    expect(within(usage).getByRole("link", { name: "All usage" })).toHaveAttribute("href", "/admin/usage");
    // Server-side rollup: the panel no longer sums GET /api/runs.
    expect(spy.mock.calls.some(([u]) => typeof u === "string" && u.startsWith("/api/usage?group_by=milestone"))).toBe(true);
  });

  it("lists spend on the epic with no milestone as its own row", async () => {
    const routes = baseRoutes();
    const body = onEpic(routes["GET /api/usage"]?.body as UsageRollup, "claims-intake");
    const [first] = body.groups;
    if (!first) throw new Error("usage example has no groups");
    body.groups = [{ ...first, key: "epic:claims-intake", label: "claims-intake", runs: 1 }, ...body.groups.slice(1)];
    routes["GET /api/usage"] = { status: 200, body };
    mockFetch(routes);
    renderApp("/");

    const list = await screen.findByRole("list", { name: "Spend per milestone" });
    expect(within(list).getAllByRole("listitem")[0]).toHaveTextContent(/^No milestone1 run\$/);
  });

  it("says so when there is no spend on the focus epic yet", async () => {
    mockFetch(baseRoutes());
    renderApp("/");
    const usage = await screen.findByRole("region", { name: "Usage" });
    expect(await within(usage).findByText("No spend recorded on epic Claims intake modernisation yet.")).toBeInTheDocument();
  });
});

describe("Dashboard usage card states and live refresh (e3 S4 critique M4, M5, LOW 8)", () => {
  it("a mixed-basis total leads with the sum, then each basis", async () => {
    const routes = baseRoutes();
    const body = onEpic(routes["GET /api/usage"]?.body as UsageRollup, "claims-intake");
    body.totals = { ...body.totals, cost: 2.13, by_basis: { reported: 0, estimated: 1.13, notional: 1, scripted: 0, unknown: 0 } };
    routes["GET /api/usage"] = { status: 200, body };
    mockFetch(routes);
    renderApp("/");
    const usage = await screen.findByRole("region", { name: "Usage" });
    expect(await within(usage).findByText("All runs")).toBeInTheDocument();
    expect(usage).toHaveTextContent("All runs$2.13: $1.13 estimated · $1.00 notional (login) · 419,240 tokens");
  });

  it("an error is not an empty store", async () => {
    const routes = baseRoutes();
    routes["GET /api/usage"] = { status: 500, body: { error: "boom", detail: "x" } };
    mockFetch(routes);
    renderApp("/");
    const usage = await screen.findByRole("region", { name: "Usage" });
    expect(await within(usage).findByText("Usage could not be loaded.")).toBeInTheDocument();
    expect(within(usage).queryByText(/^No run records yet/)).not.toBeInTheDocument();
  });

  it("loading is not an empty store", async () => {
    const routes = baseRoutes();
    const spy = mockFetch(routes);
    const real = spy.getMockImplementation();
    if (!real) throw new Error("mockFetch has no implementation");
    // Hold GET /api/usage open; every other route answers as usual.
    spy.mockImplementation((input, init) => (typeof input === "string" && input.startsWith("/api/usage") ? new Promise<Response>(() => undefined) : real(input, init)));
    renderApp("/");
    const usage = await screen.findByRole("region", { name: "Usage" });
    expect(within(usage).getByText("Loading usage…")).toBeInTheDocument();
    expect(within(usage).queryByText(/^No run records yet/)).not.toBeInTheDocument();
  });

  it("run.completed refreshes the card in place, without a reload (MAE-296/AC5)", async () => {
    FakeEventSource.install();
    const routes = baseRoutes();
    const before = onEpic(routes["GET /api/usage"]?.body as UsageRollup, "claims-intake");
    routes["GET /api/usage"] = { status: 200, body: before };
    mockFetch(routes);
    renderApp("/");
    const usage = await screen.findByRole("region", { name: "Usage" });
    const list = await within(usage).findByRole("list", { name: "Spend per milestone" });
    expect(within(list).getAllByRole("listitem")[1]).toHaveTextContent("Design Blueprint4 runs$0.73 scripted");

    // The follow-up finished: the server's next rollup has one more design-blueprint run.
    const after = structuredClone(before);
    const design = after.groups.find((g) => g.key === "ms:claims-intake/design-blueprint");
    if (!design) throw new Error("no design-blueprint group");
    Object.assign(design, { runs: 5, cost: 0.75, by_basis: { ...design.by_basis, scripted: 0.75 } });
    routes["GET /api/usage"] = { status: 200, body: after };
    act(() => {
      FakeEventSource.latest().emit("run.completed", { seq: 1, run_id: "01FOLLOWUP", event: "run.completed", status: "completed" });
    });
    await waitFor(() => {
      expect(within(list).getAllByRole("listitem")[1]).toHaveTextContent("Design Blueprint5 runs$0.75 scripted");
    });
  });
});

/** Why/What: the shared usage example with its `default` epic keys and labels moved to `epic`. Test: helper. */
function onEpic(body: UsageRollup, epic: string): UsageRollup {
  return {
    ...body,
    groups: body.groups.map((g) => ({ ...g, key: g.key.replace("ms:default/", `ms:${epic}/`), label: g.label.replace("default/", `${epic}/`) })),
  };
}
