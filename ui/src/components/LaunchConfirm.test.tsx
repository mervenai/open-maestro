import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { TurnPreview } from "../api/runTypes";
import { fixtureModels } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

const SCRIPTED_REASON = "scripted runtime: a replayed turn would be consumed as the chain plan (#53); the script does not declare supports_chain";

/** design-001 on the demo console: what `POST /api/runs/preview` answers (tests/fixtures/api/run-preview.json). */
const HANDOFF: TurnPreview = {
  mode: "handoff",
  chain: false,
  chain_forced_off: true,
  chain_forced_reason: SCRIPTED_REASON,
  steps: [
    { agent: "research", role: "research", runtime: "scripted", model: null },
    { agent: "data-engineer", role: "writer", runtime: "scripted", model: null },
  ],
  planner_estimate: null,
  expected: false,
};

const SCRIPTED_DEFAULT = {
  runtime: "scripted",
  model: null,
  chain: false,
  chain_supported: false,
  swarm_supported: false,
  chain_forced_reason: SCRIPTED_REASON,
  cost_tier: { tier: "scripted", cost_level: "none" },
};

async function openSheet(routes: ReturnType<typeof baseRoutes>) {
  const spy = mockFetch(routes);
  const user = userEvent.setup();
  renderApp("/launch");
  await user.click(await screen.findByRole("button", { name: /Select\s+design-001/ }));
  return { spy, user, sheet: screen.getByRole("region", { name: "Confirm launch" }) };
}

describe("LaunchConfirm preview (e2.1 S1)", () => {
  it("shows the research → writer hand-off, each step's runtime and why chain is off (MAE-199, MAE-201)", async () => {
    const routes = baseRoutes();
    routes["GET /api/models"] = { status: 200, body: { ...fixtureModels, default: SCRIPTED_DEFAULT } };
    routes["POST /api/runs/preview"] = { status: 200, body: HANDOFF };
    const { spy, sheet } = await openSheet(routes);

    const preview = await within(sheet).findByTestId("turn-preview");
    expect(preview).toHaveTextContent("research → writer hand-off (data-engineer)");
    expect(within(preview).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "research research on scripted/model per step",
      "data-engineer writer on scripted/model per step",
    ]);
    expect(within(preview).getByTestId("chain-forced-reason")).toHaveTextContent(`Chain forced off: ${SCRIPTED_REASON}`);
    expect(preview).not.toHaveTextContent("expected");
    // Chain is off by default here because the console cannot chain: the row says why.
    expect(within(sheet).getByTestId("lc-chain-reason")).toHaveTextContent(`Chain forced off on this console: ${SCRIPTED_REASON}`);
    // The preview is asked for the exact body Launch would post.
    expect(sentBodies(spy, "POST /api/runs/preview").at(-1)).toMatchObject({ prompt_id: "design-001", chain: false });
  });

  it("quotes the planner's last cost when the turn will chain (DN-e2.1-4)", async () => {
    const routes = baseRoutes();
    routes["POST /api/runs/preview"] = {
      status: 200,
      body: { ...HANDOFF, mode: "chain", chain: true, chain_forced_off: false, chain_forced_reason: null, steps: [{ agent: "research", role: "planned", runtime: null, model: null }], planner_estimate: 0.0123 },
    };
    const { sheet } = await openSheet(routes);
    expect(await within(sheet).findByTestId("turn-preview")).toHaveTextContent(
      "chain: steps chosen by the planner when the run starts; the planner costs ≈ $0.01 (last run)",
    );
  });

  it("rates the console default's cost tier, then the picked model's (MAE-214 AC1)", async () => {
    const routes = baseRoutes();
    routes["GET /api/models"] = { status: 200, body: { ...fixtureModels, default: SCRIPTED_DEFAULT } };
    routes["POST /api/runs/preview"] = { status: 200, body: HANDOFF };
    const { user, sheet } = await openSheet(routes);
    await within(sheet).findByRole("option", { name: "console default (scripted)" });
    expect(within(sheet).getByTestId("lc-cost-tier")).toHaveTextContent("scripted · cost_level none");
    await user.selectOptions(within(sheet).getByLabelText("Model"), "deepseek-flash");
    expect(within(sheet).getByTestId("lc-cost-tier")).toHaveTextContent("standard · cost_level low");
  });

  it("never shows an earlier choice's preview as the current one; a forced-off chain says so", async () => {
    const routes = baseRoutes();
    routes["GET /api/models"] = { status: 200, body: { ...fixtureModels, default: SCRIPTED_DEFAULT } };
    routes["POST /api/runs/preview"] = { status: 200, body: HANDOFF };
    const { user, sheet } = await openSheet(routes);
    await within(sheet).findByTestId("turn-preview");

    await user.click(within(sheet).getByRole("checkbox", { name: "Chain" }));
    // The body changed: the old answer is not presented as this one's.
    expect(within(sheet).getByTestId("lc-preview")).toHaveTextContent("updating…");
    expect(await within(sheet).findByTestId("turn-preview")).toHaveTextContent("Chain forced off");
    expect(within(sheet).getByText("on, but this launch cannot chain (reason below)")).toBeInTheDocument();
  });

  it("says the preview is unavailable when the server cannot answer", async () => {
    const { sheet } = await openSheet(baseRoutes()); // no preview route: 404
    expect(await within(sheet).findByText("preview unavailable")).toBeInTheDocument();
  });
});
