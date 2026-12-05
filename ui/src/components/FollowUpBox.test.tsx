import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fixtureLiveRecord, record, RUN_DONE, RUN_FOLLOW, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";
import { SEEDED_LABEL } from "./FollowUpBox";

function doneRoutes(followUp: { status: number; body: unknown }) {
  const routes = baseRoutes();
  routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: { ...record({ id: RUN_DONE }), result_text: "Wrote docs/jira-stories.csv." } };
  routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: { events: [] } };
  routes[`POST /api/runs/${RUN_DONE}/follow-up`] = followUp;
  return routes;
}

async function send(text: string) {
  const box = await screen.findByRole("region", { name: "Follow up" });
  await userEvent.type(within(box).getByRole("textbox"), text);
  await userEvent.click(within(box).getByRole("button", { name: "Send follow-up" }));
  return box;
}

describe("FollowUpBox (e2.1 S3, MAE-213)", () => {
  it("sends the text and links the run that continues this session", async () => {
    const spy = mockFetch(doneRoutes({ status: 202, body: { run_id: RUN_FOLLOW, seeded: false } }));
    renderApp(`/runs/${RUN_DONE}`);
    const box = await send("Save it to docs/summary.md");
    const started = await within(box).findByRole("status", { name: "Follow-up started" });
    expect(started).toHaveTextContent("continues this run's session");
    expect(started).not.toHaveTextContent(SEEDED_LABEL);
    expect(within(started).getByRole("link")).toHaveAttribute("href", `/runs/${RUN_FOLLOW}`);
    expect(sentBodies(spy, `POST /api/runs/${RUN_DONE}/follow-up`)).toEqual([{ text: "Save it to docs/summary.md" }]);
    expect(within(box).getByRole("textbox")).toHaveValue("");
  });

  it("labels a seeded fresh turn (OQ-e2.1-5)", async () => {
    mockFetch(doneRoutes({ status: 202, body: { run_id: RUN_FOLLOW, seeded: true } }));
    renderApp(`/runs/${RUN_DONE}`);
    const box = await send("Fix the header");
    expect(await within(box).findByRole("status", { name: "Follow-up started" })).toHaveTextContent(SEEDED_LABEL);
  });

  it("says who holds the run slot on 409", async () => {
    mockFetch(
      doneRoutes({
        status: 409,
        body: { error: "run_in_progress", detail: "busy", run_id: RUN_LIVE, holder: { pid: 4242, surface: "ui", started: "2026-11-30T10:00:00Z" } },
      }),
    );
    renderApp(`/runs/${RUN_DONE}`);
    const box = await send("Again");
    const alert = await within(box).findByRole("alert");
    expect(alert).toHaveTextContent("Lock held by");
    expect(alert).toHaveTextContent("run_in_progress");
  });

  it("points to the Inbox instead while the run's questions are open", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: { ...record({ id: RUN_DONE, status: "awaiting_input", awaiting: 2 }), result_text: null } };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: { events: [] } };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);
    const box = await screen.findByRole("region", { name: "Follow up" });
    expect(within(box).queryByRole("textbox")).not.toBeInTheDocument();
    expect(box).toHaveTextContent("Answer this run's questions in the Inbox first");
    expect(within(box).getByRole("link", { name: "Inbox" })).toHaveAttribute("href", "/inbox");
  });

  it("is not offered while the run is live", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: fixtureLiveRecord };
    routes[`GET /api/runs/${RUN_LIVE}/events`] = { status: 200, body: { events: [] } };
    mockFetch(routes);
    renderApp(`/runs/${RUN_LIVE}`);
    await screen.findByRole("status", { name: "Status: running" });
    expect(screen.queryByRole("region", { name: "Follow up" })).not.toBeInTheDocument();
  });
});
