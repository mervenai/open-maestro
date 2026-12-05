import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fixtureLiveRecord, fixtureModels, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";
import { SWARM_OFF_REASON } from "./Ask";

describe("Ask", () => {
  it("posts the request with agent, model and toggles, then opens the run", async () => {
    const routes = baseRoutes();
    routes["POST /api/runs"] = { status: 202, body: { run_id: RUN_LIVE } };
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: fixtureLiveRecord };
    routes[`GET /api/runs/${RUN_LIVE}/events`] = { status: 200, body: { events: [] } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/ask");

    const send = await screen.findByRole("button", { name: "Preview routing" });
    expect(send).toBeDisabled();
    await user.type(screen.getByLabelText("Request"), "Which endpoints touch claim attachments?");
    await screen.findByRole("option", { name: "engineer" });
    await user.selectOptions(screen.getByLabelText("Agent"), "engineer");
    await user.selectOptions(screen.getByLabelText("Model"), "deepseek-flash");
    await user.click(screen.getByLabelText("swarm"));
    await user.click(screen.getByLabelText("dry-run"));
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(await screen.findByRole("heading", { name: "Run detail", level: 1 })).toBeInTheDocument();
    expect(sentBodies(spy, "POST /api/runs")).toEqual([
      { text: "Which endpoints touch claim attachments?", chain: true, swarm: true, dry_run: false, agent_id: "engineer", model: "deepseek-flash", runtime: "openai-sdk" },
    ]);
  });

  it("dry run is the default and routes via auto", async () => {
    const routes = baseRoutes();
    routes["POST /api/runs"] = { status: 409, body: { error: "run_in_progress", run_id: RUN_LIVE, holder: { pid: 7, surface: "ui", started: null } } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/ask");
    await user.type(await screen.findByLabelText("Request"), "hello");
    await screen.findByRole("option", { name: "claude-opus-5-5" });
    await user.click(screen.getByRole("button", { name: "Preview routing" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Lock held by 01JE1C4M7P2Q… · ui · pid 7 (run_in_progress)");
    // The model select starts on the console default, so no model/runtime is sent.
    expect(sentBodies(spy, "POST /api/runs")).toEqual([{ text: "hello", chain: true, swarm: false, dry_run: true }]);
  });

  it("disables chain and swarm with the reason on a scripted console (MAE-198)", async () => {
    const reason = "This console replays a recorded script, which cannot plan a chain.";
    const routes = baseRoutes();
    routes["GET /api/models"] = {
      status: 200,
      body: { ...fixtureModels, default: { runtime: "scripted", model: null, chain: false, chain_supported: false, swarm_supported: false, chain_forced_reason: reason, cost_tier: null } },
    };
    routes["POST /api/runs"] = { status: 409, body: { error: "run_in_progress", run_id: RUN_LIVE, holder: { pid: 7, surface: "ui", started: null } } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/ask");
    await screen.findByRole("option", { name: "console default (scripted)" });
    const chain = screen.getByRole("checkbox", { name: "chain" });
    const swarm = screen.getByRole("checkbox", { name: "swarm" });
    expect(chain).toBeDisabled();
    expect(chain).not.toBeChecked();
    expect(swarm).toBeDisabled();
    expect(chain.closest("label")).toHaveAttribute("title", reason);
    expect(swarm.closest("label")).toHaveAttribute("title", SWARM_OFF_REASON);
    // The reason is visible under the toggles, and each input names its line.
    expect(chain).toHaveAccessibleDescription(`chain off: ${reason}`);
    expect(swarm).toHaveAccessibleDescription(`swarm off: ${SWARM_OFF_REASON}`);
    expect(screen.getByTestId("ask-toggle-help")).toHaveTextContent(reason);
    expect(screen.getByRole("checkbox", { name: "dry-run" })).not.toHaveAttribute("aria-describedby");
    expect(screen.getByRole("checkbox", { name: "dry-run" })).toBeEnabled();
    await user.type(screen.getByLabelText("Request"), "hello");
    await user.click(screen.getByRole("button", { name: "Preview routing" }));
    await screen.findByRole("alert");
    expect(sentBodies(spy, "POST /api/runs")).toEqual([{ text: "hello", chain: false, swarm: false, dry_run: true }]);
  });

  it("previews the turn, labelled expected when the router picks the agent (M-8)", async () => {
    const routes = baseRoutes();
    routes["POST /api/runs/preview"] = {
      status: 200,
      body: { mode: "single", chain: false, chain_forced_off: false, chain_forced_reason: null, steps: [{ agent: "research", role: "single", runtime: null, model: null }], planner_estimate: null, expected: true },
    };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/ask");
    expect(screen.queryByTestId("ask-preview")).not.toBeInTheDocument();
    await user.type(await screen.findByLabelText("Request"), "What does the claims service do?");
    const preview = await screen.findByTestId("turn-preview");
    expect(preview).toHaveTextContent("one agent: research · expected: the router may pick another agent");
    expect(sentBodies(spy, "POST /api/runs/preview").at(-1)).toEqual({ text: "What does the claims service do?", chain: true, swarm: false, dry_run: true });
  });

  it("chain follows the console default instead of a hard-coded on (MAE-201)", async () => {
    const routes = baseRoutes();
    routes["GET /api/models"] = { status: 200, body: { ...fixtureModels, default: { runtime: "claude-cli", model: "claude-haiku", chain: false } } };
    routes["POST /api/runs"] = { status: 409, body: { error: "run_in_progress", run_id: RUN_LIVE, holder: { pid: 7, surface: "ui", started: null } } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/ask");
    await user.type(await screen.findByLabelText("Request"), "hello");
    await screen.findByRole("option", { name: "console default (claude-cli/claude-haiku)" });
    expect(screen.getByRole("checkbox", { name: "chain" })).not.toBeChecked();
    await user.click(screen.getByRole("button", { name: "Preview routing" }));
    await screen.findByRole("alert");
    expect(sentBodies(spy, "POST /api/runs")).toEqual([{ text: "hello", chain: false, swarm: false, dry_run: true }]);
  });
});
