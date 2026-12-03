import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fixtureAwaiting, fixtureLiveRecord, RUN_FOLLOW, RUN_LIVE } from "../test/fixturesRuns";
import { clearToast } from "../ds/toastStore";
import { CRITIC_GATE_TOAST } from "../lib/criticGate";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

function inboxRoutes() {
  const routes = baseRoutes();
  routes["GET /api/awaiting-input"] = { status: 200, body: fixtureAwaiting };
  routes["POST /api/awaiting-input"] = { status: 202, body: { run_id: RUN_FOLLOW } };
  routes[`GET /api/runs/${RUN_FOLLOW}`] = { status: 200, body: { ...fixtureLiveRecord, id: RUN_FOLLOW } };
  routes[`GET /api/runs/${RUN_FOLLOW}/events`] = { status: 200, body: { events: [] } };
  return routes;
}

describe("Inbox", () => {
  it("shows the question count on the nav badge", async () => {
    mockFetch(inboxRoutes());
    renderApp("/inbox");
    expect(await screen.findByRole("link", { name: "Inbox, 2 pending" })).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(2);
    expect(screen.getByText("Should the claims intake API be REST with OpenAPI 3.1, or is the GraphQL gateway in scope for v1?")).toBeInTheDocument();
  });

  it("enables Send only once every question is ruled or deferred, posts DEFER, and opens the follow-up run", async () => {
    const spy = mockFetch(inboxRoutes());
    const user = userEvent.setup();
    renderApp("/inbox");

    const send = await screen.findByRole("button", { name: "Send as next turn" });
    expect(send).toBeDisabled();
    const q1 = screen.getByRole("group", { name: "Decision for question 1" });
    const q2 = screen.getByRole("group", { name: "Decision for question 2" });

    await user.click(within(q1).getByRole("button", { name: "Rule" }));
    expect(within(q1).getByRole("button", { name: "Rule" })).toHaveAttribute("aria-pressed", "true");
    const ruling = screen.getByLabelText("Your ruling");
    expect(ruling).toHaveValue("REST with OpenAPI 3.1.");
    expect(send).toBeDisabled();
    await user.type(ruling, " GraphQL is out of scope for v1.");

    await user.click(within(q2).getByRole("button", { name: "Defer" }));
    expect(screen.getByText("Sent as DEFER; the item stays open in the blueprint.")).toBeInTheDocument();
    expect(send).toBeEnabled();
    await user.click(send);

    expect(await screen.findByRole("heading", { name: "Run detail", level: 1 })).toBeInTheDocument();
    expect(window.location.pathname).toBe(`/runs/${RUN_FOLLOW}`);
    expect(sentBodies(spy, "POST /api/awaiting-input")).toEqual([
      { batch_id: "2026-11-30T10:02:11Z", answers: { "1": "REST with OpenAPI 3.1. GraphQL is out of scope for v1.", "2": "DEFER" } },
    ]);
  });

  it("after sending, shows the batch notice, the payload and the Deferred list", async () => {
    const routes = inboxRoutes();
    mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/inbox");
    await user.click(within(await screen.findByRole("group", { name: "Decision for question 1" })).getByRole("button", { name: "Defer" }));
    await user.click(within(screen.getByRole("group", { name: "Decision for question 2" })).getByRole("button", { name: "Defer" }));
    routes["GET /api/awaiting-input"] = { status: 200, body: { batch: null } };
    await user.click(screen.getByRole("button", { name: "Send as next turn" }));
    await screen.findByRole("heading", { name: "Run detail", level: 1 });

    await user.click(screen.getByRole("link", { name: /^Inbox/ }));
    const notice = await screen.findByText(/Rulings sent as batch/);
    expect(notice).toHaveTextContent("Rulings sent as batch 2026-11-30T10:02:11Z. Follow-up 01JE1D8F2K5M… runs in the same session.");
    expect(screen.getByText("POST /api/awaiting-input payload")).toBeInTheDocument();
    const deferred = screen.getByRole("region", { name: "Deferred" });
    expect(within(deferred).getByText("OQ-3")).toBeInTheDocument();
    expect(within(deferred).getByText("OQ-4")).toBeInTheDocument();
  });

  it("answers a mid-turn escalation confirm with No", async () => {
    const routes = baseRoutes();
    routes["GET /api/interactions"] = {
      status: 200,
      body: { pending: [{ id: "ia-1", run_id: RUN_LIVE, key: "escalation", kind: "confirm", message: "Escalate to claude-opus-5-5?", default: false }] },
    };
    routes["POST /api/interactions/ia-1"] = { status: 204 };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/inbox");

    const card = await screen.findByRole("article", { name: "Escalate to claude-opus-5-5?" });
    expect(screen.getByRole("link", { name: "Inbox, 1 pending" })).toBeInTheDocument();
    routes["GET /api/interactions"] = { status: 200, body: { pending: [] } };
    await user.click(within(card).getByRole("button", { name: "No" }));
    expect(sentBodies(spy, "POST /api/interactions/ia-1")).toEqual([{ value: false }]);
    expect(await screen.findByText("Nothing awaiting action")).toBeInTheDocument();
  });

  it("shows a select interaction's question once, raw kind/key secondary (MAE-212)", async () => {
    const routes = baseRoutes();
    const pending = {
      id: "ia-2",
      run_id: RUN_LIVE,
      key: "escalation.pick",
      kind: "select",
      message: "Which model should take over?",
      choices: [
        { value: "a", label: "Model A" },
        { value: "b", label: "Model B" },
      ],
      default: "a",
    };
    // Listed by /api/interactions and replayed on the stream: still one card.
    routes["GET /api/interactions"] = { status: 200, body: { pending: [pending, pending] } };
    mockFetch(routes);
    renderApp("/inbox");

    const card = await screen.findByRole("article", { name: "Which model should take over?" });
    expect(screen.getAllByRole("article", { name: "Which model should take over?" })).toHaveLength(1);
    expect(within(card).getAllByText("Which model should take over?")).toHaveLength(1);
    expect(within(card).getByRole("group", { name: "Which model should take over?" })).toBeInTheDocument();
    expect(within(card).queryByText("select")).not.toBeInTheDocument();
    expect(within(card).getByText("escalation.pick")).toHaveClass("muted");
  });

  it("does not count Rule with an emptied ruling as a decision", async () => {
    mockFetch(inboxRoutes());
    const user = userEvent.setup();
    renderApp("/inbox");
    await user.click(within(await screen.findByRole("group", { name: "Decision for question 1" })).getByRole("button", { name: "Rule" }));
    await user.click(within(screen.getByRole("group", { name: "Decision for question 2" })).getByRole("button", { name: "Defer" }));
    const send = screen.getByRole("button", { name: "Send as next turn" });
    expect(send).toBeEnabled();
    await user.clear(screen.getByLabelText("Your ruling"));
    expect(send).toBeDisabled();
    await user.type(screen.getByLabelText("Your ruling"), "GraphQL is out of scope.");
    expect(send).toBeEnabled();
  });

  it("counts a pending critic gate in the badge and the title and toasts once (DN-e2-14)", async () => {
    clearToast();
    document.title = "Maestro Operator Console";
    const routes = baseRoutes();
    const gate = {
      id: "ia-gate",
      run_id: RUN_LIVE,
      key: "critic.gate",
      kind: "confirm",
      message: "Critic BLOCK at step 1/2 (gate 1): 2 findings in src/intake.ts. Continue the chain? Times out in 30 min.",
      default: false,
    };
    routes["GET /api/interactions"] = { status: 200, body: { pending: [gate] } };
    routes["POST /api/interactions/ia-gate"] = { status: 204 };
    mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/inbox");

    const card = await screen.findByRole("article", { name: gate.message });
    expect(screen.getByRole("link", { name: "Inbox, 1 pending" })).toBeInTheDocument();
    await waitFor(() => {
      expect(document.title).toBe("(1) Maestro Operator Console");
    });
    // One toast host renders app-wide, so the message is announced once.
    expect(screen.getAllByText(CRITIC_GATE_TOAST)).toHaveLength(1);

    routes["GET /api/interactions"] = { status: 200, body: { pending: [] } };
    await user.click(within(card).getByRole("button", { name: "Yes" }));
    await waitFor(() => {
      expect(document.title).toBe("Maestro Operator Console");
    });
    expect(screen.getByRole("link", { name: "Inbox, 0 pending" })).toBeInTheDocument();
  });
});
