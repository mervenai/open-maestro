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
  if (bp) bp.artifact_check = { required_missing: [], detected: ["docs/blueprint.md"] };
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
    if (bp) bp.artifact_check = { required_missing: ["docs/*spec*.md"], detected: [] };
    setup(plan);

    const current = await column("Design Blueprint");
    expect(within(current).getByRole("list", { name: "Missing required artifacts" })).toHaveTextContent("docs/*spec*.md");
  });

  it("marks complete with the etag, toasts the new overall and refetches", async () => {
    const summary = { ...fixtureMilestones.summary, overall_pct: 41 };
    const spy = setup(gateReady(), { [`PATCH ${BASE}/design-blueprint`]: ok(summary) });

    const current = await column("Design Blueprint");
    expect(within(current).getByText("All required artifacts detected.")).toBeInTheDocument();
    await userEvent.click(within(current).getByRole("button", { name: "Mark complete" }));

    expect(calls(spy, "PATCH", `${BASE}/design-blueprint`)).toEqual([{ status: "completed", force: false, etag: '"1.5"' }]);
    expect(await screen.findByText("Design Blueprint marked complete · overall 41%")).toBeInTheDocument();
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
    await userEvent.click(within(current).getByRole("button", { name: "Mark complete" }));

    const alert = await within(current).findByRole("alert");
    expect(alert).toHaveTextContent("Required artifacts are missing.");
    expect(alert).toHaveTextContent("docs/blueprint*.md");
    await userEvent.click(within(alert).getByRole("button", { name: "Force complete" }));
    await waitFor(() => {
      expect(calls(spy, "PATCH", `${BASE}/design-blueprint`)).toHaveLength(2);
    });
    expect(calls(spy, "PATCH", `${BASE}/design-blueprint`)[1]).toEqual({ status: "completed", force: true, etag: '"1.5"' });
  });

  it("shows the review-gate problems from a 409 review_gate_failed", async () => {
    const refusal = { status: 409, body: { error: "review_gate_failed", detail: "x", problems: ["docs/blueprint.md: no audit"] } };
    setup(gateReady(), { [`PATCH ${BASE}/design-blueprint`]: refusal });

    const current = await column("Design Blueprint");
    await userEvent.click(within(current).getByRole("button", { name: "Mark complete" }));
    const alert = await within(current).findByRole("alert");
    expect(alert).toHaveTextContent("The adversarial review gate has not passed.");
    expect(alert).toHaveTextContent("docs/blueprint.md: no audit");
    expect(within(alert).getByRole("button", { name: "Force complete" })).toBeInTheDocument();
  });

  it("on drift shows why, offers no Force, and reloads the plan", async () => {
    const spy = setup(gateReady(), { [`PATCH ${BASE}/design-blueprint`]: { status: 409, body: { error: "drift", detail: "changed" } } });

    const current = await column("Design Blueprint");
    await userEvent.click(within(current).getByRole("button", { name: "Mark complete" }));
    const alert = await within(current).findByRole("alert");
    expect(alert).toHaveTextContent("milestones.yaml changed on disk");
    expect(within(alert).queryByRole("button", { name: "Force complete" })).not.toBeInTheDocument();
    await waitFor(() => {
      expect(calls(spy, "GET", "/api/milestones").length).toBeGreaterThanOrEqual(2);
    });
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
