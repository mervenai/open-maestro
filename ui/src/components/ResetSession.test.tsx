import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { record, RUN_DONE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";
import { SESSION_RESET_PATH } from "./ResetSession";

const RUN_FAILED = "01M8Q0KCKAN40M4DMA6GWVCQ5J";

function failedRoutes(resetStatus: number, resetBody: unknown) {
  const routes = baseRoutes();
  routes[`GET /api/runs/${RUN_FAILED}`] = {
    status: 200,
    body: { ...record({ id: RUN_FAILED, status: "failed", error: "runtime reported an error", prompt_id: null, critic_verdict: null }), result_text: null },
  };
  routes[`GET /api/runs/${RUN_FAILED}/events`] = { status: 200, body: { events: [] } };
  routes[`POST ${SESSION_RESET_PATH}`] = { status: resetStatus, body: resetBody };
  return routes;
}

describe("Reset session (MAE-203)", () => {
  it("a failed run offers Reset session, which posts once and confirms", async () => {
    const spy = mockFetch(failedRoutes(200, { reset: true, session_id: "401e2bea" }));
    const user = userEvent.setup();
    renderApp(`/runs/${RUN_FAILED}`);

    await user.click(await screen.findByRole("button", { name: "Reset session" }));

    expect(sentBodies(spy, `POST ${SESSION_RESET_PATH}`)).toHaveLength(1);
    expect(await screen.findByText("Session reset. The next turn starts a new session.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reset session" })).not.toBeInTheDocument();
  });

  it("shows why a reset was refused", async () => {
    mockFetch(failedRoutes(409, { error: "run_in_progress", detail: "A Maestro run is active in this project." }));
    const user = userEvent.setup();
    renderApp(`/runs/${RUN_FAILED}`);

    await user.click(await screen.findByRole("button", { name: "Reset session" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("A Maestro run is active in this project.");
  });

  it("a completed run does not offer it", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: { ...record({ id: RUN_DONE }), result_text: "done" } };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: { events: [] } };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);
    await screen.findByText("Run record");
    expect(screen.queryByRole("button", { name: "Reset session" })).not.toBeInTheDocument();
  });
});
