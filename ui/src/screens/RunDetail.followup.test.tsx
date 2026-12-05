import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { record, RUN_DONE, RUN_FOLLOW } from "../test/fixturesRuns";
import { mockFetch, renderApp } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

/** e2.1 S3 (MAE-272/AC1, MAE-213): Run detail's awaiting block and the follow-up box mount. */
describe("RunDetail follow-up (e2.1 S3)", () => {
  function routesFor(over: Parameters<typeof record>[0]) {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: { ...record(over), result_text: null } };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: { events: [] } };
    return routes;
  }

  it("an answered source reads completed and 'answered in <run>', not awaiting input", async () => {
    mockFetch(
      routesFor({ id: RUN_DONE, prompt_id: "design-001", status: "completed", awaiting: 0, answered_by: RUN_FOLLOW, answered_at: "2026-11-30T09:50:00Z", answered_count: 2 }),
    );
    renderApp(`/runs/${RUN_DONE}`);
    expect(await screen.findByRole("status", { name: "Status: completed" })).toBeInTheDocument();
    const answered = screen.getByTestId("run-answered");
    expect(answered).toHaveTextContent("2 questions · answered in 01JE1D8F2K5M…");
    expect(within(answered).getByRole("link")).toHaveAttribute("href", `/runs/${RUN_FOLLOW}`);
    expect(screen.queryByText("Awaiting input")).not.toBeInTheDocument();
    expect(screen.queryByText(/awaiting input/i)).not.toBeInTheDocument();
  });

  it("a failed follow-up reads 'answered in <run> (failed)' (PM decision, DN-e2.1-5 kept)", async () => {
    const routes = routesFor({ id: RUN_DONE, prompt_id: "design-001", status: "completed", awaiting: 0, answered_by: RUN_FOLLOW, answered_count: 2 });
    routes[`GET /api/runs/${RUN_FOLLOW}`] = { status: 200, body: { ...record({ id: RUN_FOLLOW, status: "failed" }), result_text: null } };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);
    const answered = await screen.findByTestId("run-answered");
    await waitFor(() => {
      expect(answered).toHaveTextContent("2 questions · answered in 01JE1D8F2K5M… (failed)");
    });
    expect(await screen.findByRole("status", { name: "Status: completed" })).toBeInTheDocument();
  });

  it("an unanswered source still offers the Inbox", async () => {
    mockFetch(routesFor({ id: RUN_DONE, prompt_id: "design-001", status: "awaiting_input", awaiting: 2 }));
    renderApp(`/runs/${RUN_DONE}`);
    expect(await screen.findByText("Awaiting input")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Inbox" })).toHaveAttribute("href", "/inbox");
    expect(screen.queryByTestId("run-answered")).not.toBeInTheDocument();
  });

  it("mounts the follow-up box on an ended run", async () => {
    mockFetch(routesFor({ id: RUN_DONE }));
    renderApp(`/runs/${RUN_DONE}`);
    const box = await screen.findByRole("region", { name: "Follow up" });
    expect(within(box).getByRole("button", { name: "Send follow-up" })).toBeDisabled();
  });
});
