import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { UsageRollup } from "../../api/usageQueries";
import { mockFetch, renderApp } from "../../test/render";
import { baseRoutes } from "../../test/routesRuns";

/** A by-agent rollup with a notional (login) claude-cli step and an estimated openai-sdk one. */
const BY_AGENT: UsageRollup = {
  group_by: "agent",
  groups: [
    {
      key: "agent:research",
      label: "research",
      runs: 2,
      tokens_in: 1200,
      tokens_out: 300,
      cost: 0.25,
      priced: 2,
      unpriced: 1,
      by_basis: { reported: 0, estimated: 0.05, notional: 0.2, scripted: 0, unknown: 0 },
    },
  ],
  totals: {
    runs: 2,
    tokens_in: 1200,
    tokens_out: 300,
    cost: 0.25,
    priced: 2,
    unpriced: 1,
    by_basis: { reported: 0, estimated: 0.05, notional: 0.2, scripted: 0, unknown: 0 },
  },
  coverage: { runs: 200, oldest: "2026-11-01T09:00:00Z", newest: "2026-12-01T09:00:00Z", since: null, keep: 200, truncated: true, unattributed_runs: 0 },
  invalid_records: 1,
};

describe("Admin › Usage (e3 S4, MAE-296/AC3)", () => {
  it("lists the demo's milestone groups with coverage and labelled scripted spend", async () => {
    const spy = mockFetch(baseRoutes());
    renderApp("/admin/usage");

    const region = await screen.findByRole("region", { name: "Usage" });
    const table = await within(region).findByRole("table", { name: "Spend by milestone" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[0]?.textContent)).toEqual([
      "default/intake-discovery",
      "default/design-blueprint",
      "default/execution-planning",
      "Unattributed",
    ]);
    const design = rows[1] as HTMLElement;
    expect(design).toHaveTextContent("default/design-blueprint4");
    expect(design).toHaveTextContent("$0.73");
    expect(design).toHaveTextContent("5 of 5");
    expect(within(design).getByTitle(/^scripted: demo fixture numbers/)).toHaveTextContent("$0.73 scripted");
    expect(within(region).getByRole("note", { name: "Coverage" })).toHaveTextContent(/^Over the last 11 runs since \d{4}-\d{2}-\d{2}; 1 unattributed to a milestone\.$/);
    const legend = within(region).getByRole("list", { name: "Cost basis legend" });
    expect(legend).toHaveTextContent("notional (login): a subscription login's list-price figure, not billed per call");
    expect(spy.mock.calls.some(([u]) => u === "/api/usage?group_by=milestone")).toBe(true);
    // Not a demo console (fixtureProject.demo is false): no fixture-data hint.
    expect(legend).not.toHaveTextContent("demo fixture data");
    // QA note c: the coverage line says how an in-flight run counts.
    expect(within(region).getByRole("note", { name: "Coverage" })).toHaveAttribute("title", expect.stringContaining("in progress counts as a run with an unpriced step"));
  });

  it("on a demo console the legend says the rows are fixture data (QA note b)", async () => {
    const routes = baseRoutes();
    routes["GET /api/project"] = { status: 200, body: { ...(routes["GET /api/project"]?.body as object), demo: true } };
    mockFetch(routes);
    renderApp("/admin/usage");
    const legend = await screen.findByRole("list", { name: "Cost basis legend" });
    expect(await within(legend).findByText(/^demo fixture data: /)).toBeInTheDocument();
  });

  it("re-queries by the selected grouping and marks notional spend", async () => {
    const routes = baseRoutes();
    routes["GET /api/usage?group_by=agent"] = { status: 200, body: BY_AGENT };
    mockFetch(routes);
    renderApp("/admin/usage");
    const user = userEvent.setup();

    const region = await screen.findByRole("region", { name: "Usage" });
    await within(region).findByRole("table", { name: "Spend by milestone" });
    await user.selectOptions(within(region).getByRole("combobox", { name: "Group by" }), "agent");

    const table = await within(region).findByRole("table", { name: "Spend by agent" });
    const [row] = within(table).getAllByRole("row").slice(1);
    expect(row).toHaveTextContent("research");
    expect(row).toHaveTextContent("2 of 3");
    expect(row).toHaveTextContent("$0.05 estimated · $0.20 notional (login)");
    const coverage = within(region).getByRole("note", { name: "Coverage" });
    expect(coverage).toHaveTextContent("Over the last 200 runs since");
    expect(coverage).toHaveTextContent("Only the newest 200 run records are kept; older runs may not be counted.");
    expect(coverage).toHaveTextContent("1 unreadable record skipped.");
  });

  it("shows an error state when the rollup fails", async () => {
    const routes = baseRoutes();
    routes["GET /api/usage"] = { status: 500, body: { error: "boom", detail: "x" } };
    mockFetch(routes);
    renderApp("/admin/usage");
    expect(await screen.findByText("Usage could not be loaded.")).toBeInTheDocument();
  });
});
