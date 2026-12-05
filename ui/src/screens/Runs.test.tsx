import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fixtureRuns, record, RUN_DONE, RUN_LIVE, RUN_OLD } from "../test/fixturesRuns";
import { mockFetch, renderApp } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

describe("Runs", () => {
  it("lists records newest first with status, prompt, model, tokens and cost", async () => {
    mockFetch(baseRoutes());
    renderApp("/runs");

    const table = await screen.findByRole("table", { name: "Run records, newest first" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("link")[0]?.getAttribute("href"))).toEqual([`/runs/${RUN_DONE}`, "/runs/01JDQ2H6T1R4NZ8VC5M0XKB3WG", `/runs/${RUN_OLD}`]);
    const first = rows[0] as HTMLElement;
    expect(first).toHaveTextContent("01JE1A9R6K2T…");
    expect(first).toHaveTextContent("completed");
    expect(first).toHaveTextContent("design-004");
    expect(first).toHaveTextContent("claude-opus-5-5");
    expect(first).toHaveTextContent("40,750");
    expect(first).toHaveTextContent("8,960");
    expect(first).toHaveTextContent("$0.34");
    expect(first).toHaveTextContent("3m 56s");
    expect(rows[1]).toHaveTextContent("free-form");
  });

  it("shows each run's runtime beside its model (MAE-220)", async () => {
    mockFetch(baseRoutes());
    renderApp("/runs");

    const table = await screen.findByRole("table", { name: "Run records, newest first" });
    const headers = within(table).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers.indexOf("Runtime")).toBe(headers.indexOf("Model") - 1);
    const first = within(table).getAllByRole("row")[1] as HTMLElement;
    expect(first).toHaveTextContent(/claude-cli\s*claude-opus-5-5/);
  });

  it("marks partial usage rows with ≥ and a reason, and leaves complete rows alone (MAE-236)", async () => {
    const routes = baseRoutes();
    routes["GET /api/runs"] = {
      status: 200,
      body: [
        record({ id: RUN_LIVE, status: "cancelled", tokens: { input: 25, output: 5 }, cost: null, usage_partial: true }),
        ...fixtureRuns,
      ],
    };
    mockFetch(routes);
    renderApp("/runs");

    const partial = (await screen.findByRole("link", { name: /01JE1C4M7P2Q…/ })).closest("tr") as HTMLElement;
    const marked = within(partial).getByText("≥ 25");
    expect(marked).toHaveAttribute("title", expect.stringMatching(/cancelled/));
    expect(within(partial).getByText("≥ 5")).toBeInTheDocument();
    expect(partial).toHaveTextContent("n/a");
    expect(partial).not.toHaveTextContent("≥ n/a");

    const complete = screen.getByRole("link", { name: /01JE1A9R6K2T…/ }).closest("tr") as HTMLElement;
    expect(complete).toHaveTextContent("40,750");
    expect(complete).not.toHaveTextContent("≥");
  });

  it("an answered source reads 'answered in <run>' beside its status (MAE-272)", async () => {
    const routes = baseRoutes();
    const answered = record({ id: RUN_DONE, prompt_id: "design-001", answered_by: RUN_LIVE, answered_at: "2026-11-30T09:50:00Z", answered_count: 2 });
    routes["GET /api/runs"] = { status: 200, body: { runs: [answered] } };
    mockFetch(routes);
    renderApp("/runs");
    const table = await screen.findByRole("table", { name: "Run records, newest first" });
    const row = within(table).getAllByRole("row")[1] as HTMLElement;
    expect(row).toHaveTextContent("completed answered in 01JE1C4M7P2Q…");
    expect(row).not.toHaveTextContent(/awaiting/i);
    expect(within(row).getByRole("link", { name: /01JE1C4M7P2Q/ })).toHaveAttribute("href", `/runs/${RUN_LIVE}`);
  });

  it("an answered source whose follow-up was cancelled says so, from the list (PM decision)", async () => {
    const routes = baseRoutes();
    const answered = record({ id: RUN_DONE, prompt_id: "design-001", answered_by: RUN_LIVE, answered_count: 2 });
    const follow = record({ id: RUN_LIVE, status: "cancelled" });
    routes["GET /api/runs"] = { status: 200, body: { runs: [follow, answered] } };
    const spy = mockFetch(routes);
    renderApp("/runs");
    const table = await screen.findByRole("table", { name: "Run records, newest first" });
    const row = within(table).getByRole("link", { name: /01JE1A9R6K2T/ }).closest("tr") as HTMLElement;
    expect(row).toHaveTextContent("completed answered in 01JE1C4M7P2Q… (cancelled)");
    // The list already knows the follow-up's status: no per-row detail fetch.
    expect(spy.mock.calls.some(([u]) => typeof u === "string" && u.startsWith(`/api/runs/${RUN_LIVE}`))).toBe(false);
  });

  it("highlights the running row", async () => {
    const routes = baseRoutes();
    routes["GET /api/runs"] = { status: 200, body: [...fixtureRuns, record({ id: RUN_LIVE, status: "running", started: new Date().toISOString(), ended: null })] };
    mockFetch(routes);
    renderApp("/runs");
    const link = await screen.findByRole("link", { name: /01JE1C4M7P2Q…/ });
    expect(link.closest("tr")).toHaveClass("is-current");
    expect(screen.getByRole("link", { name: /01JE1A9R6K2T…/ }).closest("tr")).not.toHaveClass("is-current");
  });
});
