import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { MilestonePlan } from "../api/types";
import { fixtureMilestones, fixtureProject } from "../test/fixtures";
import { mockFetch, renderApp, type MockRoutes } from "../test/render";

const EPIC = "claims-intake";
const BASE = `/api/milestones/${EPIC}`;
const BOARD = "Claims intake modernisation milestones";

type FetchSpy = ReturnType<typeof mockFetch>;

/** The fixture with the blueprint glob detected (gate open) and an etag. */
function gateReady(): MilestonePlan {
  const plan = structuredClone(fixtureMilestones);
  plan.etag = '"1.5"';
  const bp = plan.epics[0]?.milestones.find((m) => m.id === "design-blueprint");
  if (bp) bp.artifact_check = { required_missing: [], detected: ["docs/blueprint.md"], producers: {} };
  return plan;
}

function setup(plan: MilestonePlan, extra: MockRoutes = {}): FetchSpy {
  const spy = mockFetch({
    "GET /api/project": { status: 200, body: fixtureProject },
    "GET /api/milestones": { status: 200, body: plan },
    ...extra,
  });
  renderApp("/milestones");
  return spy;
}

function calls(spy: FetchSpy, method: string, url: string): unknown[] {
  return spy.mock.calls
    .filter(([u, init]) => u === url && (init?.method ?? "GET") === method)
    .map(([, init]) => (typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined));
}

async function column(name: string): Promise<HTMLElement> {
  const board = await screen.findByRole("list", { name: BOARD });
  return within(board).getByRole("listitem", { name });
}

const ok = (summary = fixtureMilestones.summary) => ({ status: 200, body: { milestone: {}, summary, etag: '"2"' } });

/** Opens the Mark complete sheet and confirms it (DN-e2.1-2). */
async function confirmComplete(current: HTMLElement): Promise<HTMLElement> {
  await userEvent.click(within(current).getByRole("button", { name: "Mark complete" }));
  const sheet = within(current).getByRole("region", { name: "Mark Design Blueprint complete" });
  await userEvent.click(within(sheet).getByRole("button", { name: "Confirm complete" }));
  return sheet;
}

describe("Milestones board", () => {
  it("renders one column per lifecycle milestone", async () => {
    setup(fixtureMilestones);

    const board = await screen.findByRole("list", { name: BOARD });
    const columns = within(board).getAllByRole("listitem", { name: /.+/ }).filter((el) => el.classList.contains("milestone-column"));
    expect(columns).toHaveLength(8);

    const current = within(board).getByRole("listitem", { name: "Design Blueprint" });
    expect(current).toHaveClass("is-current");
    expect(current).toHaveAttribute("aria-current", "step");
    expect(within(current).getByRole("meter", { name: "Design Blueprint progress" })).toHaveAttribute("aria-valuenow", "40");
    expect(within(current).getByText("(missing)", { exact: false })).toBeInTheDocument();

    const build = within(board).getByRole("listitem", { name: "Build Planning" });
    expect(within(build).getByText("Blocker RR-2")).toBeInTheDocument();
    expect(within(build).getByRole("button", { name: /Resolve blocker/ })).toBeInTheDocument();

    expect(screen.getByRole("link", { name: "Milestones" })).toHaveAttribute("aria-current", "page");
    // Only the current milestone carries the gate.
    expect(screen.getAllByRole("button", { name: "Mark complete" })).toHaveLength(1);
  });

  it("shows no progress bar or 'null%' when the server sends progress: null", async () => {
    const plan = structuredClone(fixtureMilestones);
    for (const epic of plan.epics) for (const m of epic.milestones) if (m.status === "in_progress") m.progress = null;
    setup(plan);

    const current = await column("Design Blueprint");
    expect(within(current).queryByRole("meter")).not.toBeInTheDocument();
    expect(current.textContent).not.toContain("null");
  });

  it("disables Mark complete with the missing glob as the reason", async () => {
    const spy = setup(fixtureMilestones);

    const current = await column("Design Blueprint");
    const button = within(current).getByRole("button", { name: "Mark complete" });
    expect(button).toBeDisabled();
    const reason = within(current).getByRole("list", { name: "Missing required artifacts" });
    expect(button).toHaveAttribute("aria-describedby", reason.id);
    expect(reason).toHaveTextContent("docs/blueprint*.md");
    expect(within(current).getByText("1 required artifact missing:")).toBeInTheDocument();
    await userEvent.click(button);
    expect(calls(spy, "PATCH", `${BASE}/design-blueprint`)).toHaveLength(0);
  });

  it("uses the server's live artifact check over stale detected flags", async () => {
    const plan = structuredClone(fixtureMilestones);
    const bp = plan.epics[0]?.milestones.find((m) => m.id === "design-blueprint");
    if (bp) bp.artifact_check = { required_missing: ["docs/*spec*.md"], detected: [], producers: {} };
    setup(plan);

    const current = await column("Design Blueprint");
    expect(within(current).getByRole("list", { name: "Missing required artifacts" })).toHaveTextContent("docs/*spec*.md");
  });

  it("marks complete with the etag, toasts the new overall and refetches", async () => {
    const summary = { ...fixtureMilestones.summary, overall_pct: 41 };
    const spy = setup(gateReady(), { [`PATCH ${BASE}/design-blueprint`]: ok(summary) });

    const current = await column("Design Blueprint");
    expect(within(current).getByText("All required artifacts detected.")).toBeInTheDocument();
    await confirmComplete(current);

    expect(calls(spy, "PATCH", `${BASE}/design-blueprint`)).toEqual([{ status: "completed", force: false, etag: '"1.5"', exit_criteria_met: [] }]);
    expect(await screen.findByText("Design Blueprint marked complete · overall 41% · 3 of 3 exit criteria unverified")).toBeInTheDocument();
    await waitFor(() => {
      expect(calls(spy, "GET", "/api/milestones").length).toBeGreaterThanOrEqual(2);
    });
  });

  it("renders a 409 gate refusal with the server's reason and a Force complete action", async () => {
    const refusal = {
      status: 409,
      body: { error: "artifact_check_failed", detail: "Required artifacts missing", required_missing: ["docs/blueprint*.md"] },
    };
    const spy = setup(gateReady(), { [`PATCH ${BASE}/design-blueprint`]: refusal });

    const current = await column("Design Blueprint");
    await confirmComplete(current);

    const alert = await within(current).findByRole("alert");
    expect(alert).toHaveTextContent("Required artifacts are missing.");
    expect(alert).toHaveTextContent("docs/blueprint*.md");
    // MAE-242/AC2: Force needs a reason, which travels with the request.
    const force = within(alert).getByRole("button", { name: "Force complete" });
    expect(force).toBeDisabled();
    await userEvent.type(within(alert).getByLabelText("Reason (recorded on the plan)"), "Client signed off on paper");
    await userEvent.click(force);
    await waitFor(() => {
      expect(calls(spy, "PATCH", `${BASE}/design-blueprint`)).toHaveLength(2);
    });
    expect(calls(spy, "PATCH", `${BASE}/design-blueprint`)[1]).toEqual({
      status: "completed",
      force: true,
      etag: '"1.5"',
      exit_criteria_met: [],
      reason: "Client signed off on paper",
    });
  });

  it("shows the review-gate problems from a 409 review_gate_failed", async () => {
    const refusal = { status: 409, body: { error: "review_gate_failed", detail: "x", problems: ["docs/blueprint.md: no audit"] } };
    setup(gateReady(), { [`PATCH ${BASE}/design-blueprint`]: refusal });

    const current = await column("Design Blueprint");
    await confirmComplete(current);
    const alert = await within(current).findByRole("alert");
    expect(alert).toHaveTextContent("The adversarial review gate has not passed.");
    expect(alert).toHaveTextContent("docs/blueprint.md: no audit");
    expect(within(alert).getByRole("button", { name: "Force complete" })).toBeInTheDocument();
  });

  it("on drift shows why, offers no Force, and reloads the plan", async () => {
    const spy = setup(gateReady(), { [`PATCH ${BASE}/design-blueprint`]: { status: 409, body: { error: "drift", detail: "changed" } } });

    const current = await column("Design Blueprint");
    await confirmComplete(current);
    const alert = await within(current).findByRole("alert");
    expect(alert).toHaveTextContent("milestones.yaml changed on disk");
    expect(within(alert).queryByRole("button", { name: "Force complete" })).not.toBeInTheDocument();
    await waitFor(() => {
      expect(calls(spy, "GET", "/api/milestones").length).toBeGreaterThanOrEqual(2);
    });
  });

  it("shows a criterion as met only when ticked, and 'not verified' on completed milestones (MAE-275/AC1, AC3)", async () => {
    setup(fixtureMilestones);

    // Execution Planning: completed with one of two ticked.
    const plan = await column("Execution Planning");
    expect(within(plan).getByRole("checkbox", { name: "Architecture verified against real repos" })).toBeChecked();
    const unticked = within(plan).getByRole("checkbox", { name: /^Design decisions ratified/ });
    expect(unticked).not.toBeChecked();
    expect(unticked).toHaveAccessibleName(/^Design decisions ratified\s?· not verified$/); // jsdom drops the space
    expect(within(plan).getByTestId("criteria-unverified")).toHaveTextContent("1 of 2 exit criteria not verified");

    // Intake: an older plan's completion, nothing ticked, so nothing reads as met.
    const intake = await column("Intake & Discovery");
    const boxes = within(intake).getAllByRole("checkbox");
    expect(boxes).toHaveLength(3);
    for (const box of boxes) expect(box).not.toBeChecked();
    expect(within(intake).getAllByText("· not verified")).toHaveLength(3);
    expect(within(intake).getByTestId("criteria-unverified")).toHaveTextContent("3 of 3 exit criteria not verified");

    // In progress: unticked, but no "not verified" verdict yet.
    const current = await column("Design Blueprint");
    expect(within(current).queryByText("· not verified")).not.toBeInTheDocument();
    expect(within(current).queryByTestId("criteria-unverified")).not.toBeInTheDocument();
  });

  it("ticks a criterion with the etag and holds every criterion checkbox until the write returns (M-5)", async () => {
    const url = `${BASE}/design-blueprint/criteria`;
    const done = { status: 200, body: { milestone: {}, etag: '"2"' } };
    const spy = setup(gateReady(), { [`PATCH ${url}`]: done });
    const real = spy.getMockImplementation();
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => {
      release = r;
    });
    spy.mockImplementation((input, init) =>
      input === url && init?.method === "PATCH" ? held.then(() => real?.(input, init) as Promise<Response>) : (real?.(input, init) as Promise<Response>),
    );

    const current = await column("Design Blueprint");
    const jira = within(current).getByRole("checkbox", { name: "Jira stories with BDD acceptance criteria created" });
    await userEvent.click(jira);
    expect(calls(spy, "PATCH", url)).toEqual([{ criterion: "Jira stories with BDD acceptance criteria created", met: true, etag: '"1.5"' }]);
    const ux = within(current).getByRole("checkbox", { name: "UX/template/spec artifacts approved" });
    await waitFor(() => {
      expect(ux).toHaveAttribute("aria-disabled", "true");
    });
    expect(jira).toHaveFocus(); // aria-disabled, not disabled: focus stays put (review #5)
    expect(within(await column("Build Planning")).getAllByRole("checkbox")[0]).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(ux); // ignored while the first write is in flight
    expect(calls(spy, "PATCH", url)).toHaveLength(1);
    expect(ux).not.toBeChecked();
    release();
    await waitFor(() => {
      expect(ux).toHaveAttribute("aria-disabled", "false");
    });
    await waitFor(() => {
      expect(calls(spy, "GET", "/api/milestones").length).toBeGreaterThanOrEqual(2);
    });
  });

  it("sends the sheet's ticks with Mark complete and toasts how many stay unverified (MAE-275/AC1)", async () => {
    const spy = setup(gateReady(), { [`PATCH ${BASE}/design-blueprint`]: ok() });
    const current = await column("Design Blueprint");
    await userEvent.click(within(current).getByRole("button", { name: "Mark complete" }));
    const sheet = within(current).getByRole("region", { name: "Mark Design Blueprint complete" });
    const checklist = within(sheet).getByRole("list", { name: "Exit criteria checklist for Design Blueprint" });
    for (const box of within(checklist).getAllByRole("checkbox")) expect(box).not.toBeChecked();
    expect(within(sheet).getByRole("status")).toHaveTextContent("3 of 3 exit criteria will be recorded as unverified.");
    await userEvent.click(within(checklist).getByRole("checkbox", { name: "Jira stories with BDD acceptance criteria created" }));
    expect(within(sheet).getByRole("status")).toHaveTextContent("2 of 3 exit criteria will be recorded as unverified.");
    await userEvent.click(within(sheet).getByRole("button", { name: "Confirm complete" }));

    expect(calls(spy, "PATCH", `${BASE}/design-blueprint`)).toEqual([
      { status: "completed", force: false, etag: '"1.5"', exit_criteria_met: ["Jira stories with BDD acceptance criteria created"] },
    ]);
    expect(await screen.findByText(/Design Blueprint marked complete · overall \d+% · 2 of 3 exit criteria unverified/)).toBeInTheDocument();
  });

  it("adds a blocker from the inline form", async () => {
    const spy = setup(gateReady(), { [`POST ${BASE}/implementation/blockers`]: { status: 201, body: { blocker: {}, summary: fixtureMilestones.summary, etag: '"2"' } } });

    const impl = await column("Implementation");
    await userEvent.click(within(impl).getByRole("button", { name: "Add blocker to Implementation" }));
    const form = within(impl).getByRole("form", { name: "New blocker for Implementation" });
    await userEvent.type(within(form).getByLabelText("Description"), "Waiting on staging creds");
    await userEvent.type(within(form).getByLabelText("Owner (optional)"), "Dana");
    await userEvent.click(within(form).getByRole("button", { name: "Add blocker" }));

    expect(calls(spy, "POST", `${BASE}/implementation/blockers`)).toEqual([
      { description: "Waiting on staging creds", etag: '"1.5"', owner: "Dana" },
    ]);
    expect(await screen.findByText("Blocker added · written to milestones.yaml")).toBeInTheDocument();
    await waitFor(() => {
      expect(within(impl).queryByRole("form")).not.toBeInTheDocument();
    });
  });

  it("Start waits while a blocker write is in flight", async () => {
    const spy = setup(gateReady(), { [`POST ${BASE}/implementation/blockers`]: { status: 201, body: { blocker: {}, summary: fixtureMilestones.summary, etag: '"2"' } } });
    const real = spy.getMockImplementation();
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => {
      release = r;
    });
    spy.mockImplementation((input, init) =>
      input === `${BASE}/implementation/blockers` ? held.then(() => real?.(input, init) as Promise<Response>) : (real?.(input, init) as Promise<Response>),
    );

    const impl = await column("Implementation");
    await userEvent.click(within(impl).getByRole("button", { name: "Add blocker to Implementation" }));
    await userEvent.type(within(impl).getByLabelText("Description"), "Waiting on staging creds");
    await userEvent.click(within(impl).getByRole("button", { name: "Add blocker" }));
    const start = within(await column("Build Planning")).getByRole("button", { name: "Start Build Planning" });
    await waitFor(() => {
      expect(start).toBeDisabled();
    });
    release();
    await waitFor(() => {
      expect(start).toBeEnabled();
    });
  });

  it("resolves a blocker", async () => {
    const url = `${BASE}/build-planning/blockers/RR-2`;
    const spy = setup(gateReady(), { [`DELETE ${url}`]: { status: 200, body: { blocker: {}, summary: fixtureMilestones.summary, etag: '"2"' } } });

    const build = await column("Build Planning");
    await userEvent.click(within(build).getByRole("button", { name: "Resolve blocker: Client has not confirmed staging DB access" }));

    expect(calls(spy, "DELETE", url)).toEqual([{ etag: '"1.5"' }]);
    expect(await screen.findByText("Blocker resolved · written to milestones.yaml")).toBeInTheDocument();
  });

  it("Start moves a not-started milestone and Reopen a completed one to in_progress", async () => {
    const spy = setup(gateReady(), {
      [`PATCH ${BASE}/build-planning`]: ok(),
      [`PATCH ${BASE}/intake-discovery`]: ok(),
    });

    const build = await column("Build Planning");
    await userEvent.click(within(build).getByRole("button", { name: "Start Build Planning" }));
    expect(calls(spy, "PATCH", `${BASE}/build-planning`)).toEqual([{ status: "in_progress", etag: '"1.5"' }]);
    expect(await screen.findByText("Build Planning started")).toBeInTheDocument();

    const intake = await column("Intake & Discovery");
    expect(within(intake).queryByRole("button", { name: /^Start/ })).not.toBeInTheDocument();
    await userEvent.click(within(intake).getByRole("button", { name: "Reopen Intake & Discovery" }));
    await waitFor(() => {
      expect(calls(spy, "PATCH", `${BASE}/intake-discovery`)).toHaveLength(1);
    });
    expect(calls(spy, "PATCH", `${BASE}/intake-discovery`)[0]).toMatchObject({ status: "in_progress" });
    expect(await screen.findByText("Intake & Discovery reopened")).toBeInTheDocument();

    const current = await column("Design Blueprint");
    expect(within(current).queryByRole("button", { name: /^(Start|Reopen)/ })).not.toBeInTheDocument();
  });

  it("links each milestone with artifacts to its diff on Gates & Review (e2 B1.6)", async () => {
    setup(gateReady());
    const current = await column("Design Blueprint");
    expect(within(current).getByRole("link", { name: "View diff of Design Blueprint" })).toHaveAttribute("href", "/gates?view=artifacts&milestone=claims-intake%2Fdesign-blueprint");
  });
});
