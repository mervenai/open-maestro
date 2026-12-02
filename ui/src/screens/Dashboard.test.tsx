import { act, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FakeEventSource } from "../test/fakeEventSource";
import { fixtureMilestones, fixtureProject } from "../test/fixtures";
import { fixtureAwaiting, fixtureRuns, record, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp } from "../test/render";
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
      for (let seq = 1; seq <= 6; seq++) es.emit("tool.call", { seq, run_id: RUN_LIVE, event: "tool.call", tool_name: "Read", input_summary: `file-${seq}.md`, tokens: { input: 1000 * seq, output: 10 * seq }, cost: 0.01 * seq });
    });
    const lines = within(live).getByRole("log").querySelectorAll(".log-line");
    expect([...lines].map((l) => l.querySelector(".msg")?.textContent)).toEqual(["Read · file-3.md", "Read · file-4.md", "Read · file-5.md", "Read · file-6.md"]);
    expect(live).toHaveTextContent("6,000 in · 60 out · $0.06");
    expect(within(live).getByText("design-001")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Running design-001 · 01:0\d$/ })).toHaveClass("lock-pill", "is-running");
  });

  it("lists Inbox questions under Awaiting action and sums run usage", async () => {
    const routes = baseRoutes();
    routes["GET /api/awaiting-input"] = { status: 200, body: fixtureAwaiting };
    mockFetch(routes);
    renderApp("/");

    const card = await screen.findByRole("region", { name: "Awaiting action" });
    expect(await within(card).findByText(/^OQ-3 · Should the claims intake API be REST/)).toBeInTheDocument();
    expect(within(card).getAllByRole("link", { name: "Rule" })[0]).toHaveAttribute("href", "/inbox");
    expect(screen.getByRole("group", { name: "Key figures" })).toHaveTextContent(/Inbox pending\s*2/);
    const usage = screen.getByRole("region", { name: "Usage" });
    expect(usage).toHaveTextContent("Runs3");
    expect(usage).toHaveTextContent("Tokens113,720");
    expect(usage).toHaveTextContent("Cost$0.69");
    expect(within(screen.getByRole("region", { name: "Live run" })).getByText(/^Last: design-004 · completed · /)).toBeInTheDocument();
  });
});
