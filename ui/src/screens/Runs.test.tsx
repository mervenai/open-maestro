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
