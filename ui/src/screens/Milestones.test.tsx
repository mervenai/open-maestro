import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fixtureMilestones, fixtureProject } from "../test/fixtures";
import { mockFetch, renderApp } from "../test/render";

describe("Milestones board", () => {
  it("renders one read-only column per lifecycle milestone", async () => {
    mockFetch({
      "GET /api/project": { status: 200, body: fixtureProject },
      "GET /api/milestones": { status: 200, body: fixtureMilestones },
    });
    renderApp("/milestones");

    const board = await screen.findByRole("list", { name: "Claims intake modernisation milestones" });
    const columns = within(board).getAllByRole("listitem", { name: /.+/ }).filter((el) => el.classList.contains("milestone-column"));
    expect(columns).toHaveLength(8);

    const current = within(board).getByRole("listitem", { name: "Design Blueprint" });
    expect(current).toHaveClass("is-current");
    expect(current).toHaveAttribute("aria-current", "step");
    expect(within(current).getByRole("meter", { name: "Design Blueprint progress" })).toHaveAttribute("aria-valuenow", "40");
    expect(within(current).getByText("(missing)", { exact: false })).toBeInTheDocument();

    const build = within(board).getByRole("listitem", { name: "Build Planning" });
    expect(within(build).getByText("Blocker RR-2")).toBeInTheDocument();

    expect(screen.getByRole("link", { name: "Milestones" })).toHaveAttribute("aria-current", "page");
    expect(screen.queryByRole("button", { name: /mark complete|resolve/i })).not.toBeInTheDocument();
  });

  it("shows no progress bar or 'null%' when the server sends progress: null", async () => {
    const plan = structuredClone(fixtureMilestones);
    for (const epic of plan.epics) for (const m of epic.milestones) if (m.status === "in_progress") m.progress = null;
    mockFetch({
      "GET /api/project": { status: 200, body: fixtureProject },
      "GET /api/milestones": { status: 200, body: plan },
    });
    renderApp("/milestones");

    const board = await screen.findByRole("list", { name: "Claims intake modernisation milestones" });
    const current = within(board).getByRole("listitem", { name: "Design Blueprint" });
    expect(within(current).queryByRole("meter")).not.toBeInTheDocument();
    expect(current.textContent).not.toContain("null");
  });
});
