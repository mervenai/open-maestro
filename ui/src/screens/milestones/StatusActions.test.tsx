import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { MilestonePlan } from "../../api/types";
import { fixtureMilestones, fixtureProject } from "../../test/fixtures";
import { mockFetch, renderApp, sentBodies, type MockRoutes } from "../../test/render";

const PATCH = "PATCH /api/milestones/claims-intake/design-blueprint";
const BOARD = "Claims intake modernisation milestones";

/** The gate open, one criterion already ticked on the board, and an etag. */
function ready(ticked: string[] = ["UX/template/spec artifacts approved"]): MilestonePlan {
  const plan = structuredClone(fixtureMilestones);
  plan.etag = '"1.5"';
  const bp = plan.epics[0]?.milestones.find((m) => m.id === "design-blueprint");
  if (bp) {
    bp.artifact_check = { required_missing: [], detected: ["docs/blueprint.md"], producers: {} };
    bp.exit_criteria_met = ticked;
  }
  return plan;
}

async function openSheet(plan: MilestonePlan, extra: MockRoutes = {}) {
  const routes: MockRoutes = {
    "GET /api/project": { status: 200, body: fixtureProject },
    "GET /api/milestones": { status: 200, body: plan },
    ...extra,
  };
  const spy = mockFetch(routes);
  renderApp("/milestones");
  const board = await screen.findByRole("list", { name: BOARD });
  const current = within(board).getByRole("listitem", { name: "Design Blueprint" });
  await userEvent.click(within(current).getByRole("button", { name: "Mark complete" }));
  return { spy, routes, current, sheet: within(current).getByRole("region", { name: "Mark Design Blueprint complete" }) };
}

describe("MarkComplete sheet (DN-e2.1-2, MAE-242/AC2)", () => {
  it("starts from the board's ticks, not from 'all met'", async () => {
    const { sheet } = await openSheet(ready());
    expect(within(sheet).getByRole("checkbox", { name: "UX/template/spec artifacts approved" })).toBeChecked();
    expect(within(sheet).getByRole("checkbox", { name: "Data/API contracts frozen and signed off" })).not.toBeChecked();
    expect(within(sheet).getByRole("status")).toHaveTextContent("2 of 3 exit criteria will be recorded as unverified.");
  });

  it("says when every criterion is ticked", async () => {
    const all = fixtureMilestones.epics[0]?.milestones.find((m) => m.id === "design-blueprint")?.exit_criteria ?? [];
    const { sheet } = await openSheet(ready(all));
    expect(within(sheet).getByRole("status")).toHaveTextContent("Every exit criterion is ticked.");
  });

  it("Cancel closes the sheet without writing", async () => {
    const { spy, current, sheet } = await openSheet(ready());
    await userEvent.click(within(sheet).getByRole("button", { name: "Cancel" }));
    expect(within(current).queryByRole("region", { name: "Mark Design Blueprint complete" })).not.toBeInTheDocument();
    expect(sentBodies(spy, PATCH)).toHaveLength(0);
  });

  it("Force complete stays disabled until a reason is typed, then sends it trimmed", async () => {
    const refusal = { status: 409, body: { error: "review_gate_failed", detail: "x", problems: ["docs/blueprint.md: no audit"] } };
    const { spy, sheet } = await openSheet(ready([]), { [PATCH]: refusal });
    await userEvent.click(within(sheet).getByRole("button", { name: "Confirm complete" }));
    const alert = await within(sheet).findByRole("alert");
    const force = within(alert).getByRole("button", { name: "Force complete" });
    const reason = within(alert).getByLabelText("Reason (recorded on the plan)");
    await userEvent.type(reason, "   ");
    expect(force).toBeDisabled();
    await userEvent.type(reason, "OQ-4 deferred to design-005 ");
    expect(force).toBeEnabled();
    await userEvent.click(force);
    await waitFor(() => {
      expect(sentBodies(spy, PATCH)).toHaveLength(2);
    });
    expect(sentBodies(spy, PATCH)[1]).toMatchObject({ force: true, reason: "OQ-4 deferred to design-005" });
  });

  it("shows the server's reason_required refusal", async () => {
    const refusal = { status: 422, body: { error: "reason_required", detail: "Force complete needs a reason; it is recorded on the plan." } };
    const { sheet } = await openSheet(ready(), { [PATCH]: refusal });
    await userEvent.click(within(sheet).getByRole("button", { name: "Confirm complete" }));
    const alert = await within(sheet).findByRole("alert");
    expect(alert).toHaveTextContent("Force complete needs a reason");
    expect(within(alert).queryByRole("button", { name: "Force complete" })).not.toBeInTheDocument();
  });

  it("a tick saved on the board while the sheet is open shows through and is sent (review #1)", async () => {
    const data = "Data/API contracts frozen and signed off";
    const { spy, routes, current, sheet } = await openSheet(ready([]), {
      [`${PATCH}/criteria`]: { status: 200, body: { milestone: {}, etag: '"2"' } },
      [PATCH]: { status: 200, body: { milestone: {}, summary: fixtureMilestones.summary, etag: '"3"' } },
    });
    routes["GET /api/milestones"] = { status: 200, body: { ...ready([data]), etag: '"2"' } }; // the server's refetch after the tick
    const board = within(current).getByRole("list", { name: "Exit criteria of Design Blueprint" });
    await userEvent.click(within(board).getByRole("checkbox", { name: data }));
    await waitFor(() => {
      expect(within(sheet).getByRole("checkbox", { name: data })).toBeChecked();
    });
    await userEvent.click(within(sheet).getByRole("button", { name: "Confirm complete" }));
    await waitFor(() => {
      expect(sentBodies(spy, PATCH)).toHaveLength(1);
    });
    expect(sentBodies(spy, PATCH)[0]).toMatchObject({ exit_criteria_met: [data], etag: '"2"' });
  });

  it("Confirm waits while a criterion write is in flight (review #2)", async () => {
    const { spy, current, sheet } = await openSheet(ready([]), {
      [`${PATCH}/criteria`]: { status: 200, body: { milestone: {}, etag: '"2"' } },
    });
    const real = spy.getMockImplementation();
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => {
      release = r;
    });
    spy.mockImplementation((input, init) =>
      input === "/api/milestones/claims-intake/design-blueprint/criteria" ? held.then(() => real?.(input, init) as Promise<Response>) : (real?.(input, init) as Promise<Response>),
    );
    const board = within(current).getByRole("list", { name: "Exit criteria of Design Blueprint" });
    await userEvent.click(within(board).getByRole("checkbox", { name: "UX/template/spec artifacts approved" }));
    const confirm = within(sheet).getByRole("button", { name: "Confirm complete" });
    await waitFor(() => {
      expect(confirm).toBeDisabled();
    });
    release();
    await waitFor(() => {
      expect(confirm).toBeEnabled();
    });
  });
});
