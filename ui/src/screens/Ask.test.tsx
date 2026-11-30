import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fixtureLiveRecord, fixtureModels, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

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
