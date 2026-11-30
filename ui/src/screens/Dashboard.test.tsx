import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fixtureMilestones, fixtureProject } from "../test/fixtures";
import { mockFetch, renderApp } from "../test/render";

const ok = { "GET /api/project": { status: 200, body: fixtureProject }, "GET /api/milestones": { status: 200, body: fixtureMilestones } };

describe("Dashboard", () => {
  it("renders the KPI row from the /api/milestones summary", async () => {
    mockFetch(ok);
    renderApp("/");

    const kpis = await screen.findByRole("group", { name: "Key figures" });
    const text = kpis.textContent;
    expect(text).toContain("Overall");
    expect(text).toContain("26%");
    expect(text).toContain("20 of 100 weight done · Design Blueprint at 40%");
    expect(text).toContain("Design Blueprint");
    expect(text).toContain("Next: Build Planning");
    expect(within(kpis).getByRole("meter", { name: "Overall" })).toHaveAttribute("aria-valuenow", "26");
    expect(text).toMatch(/Active blockers\s*1\s*on build-planning/);
    expect(text).toContain("Client ready");
  });

  it("omits the progress note when the server sends progress: null for the current milestone", async () => {
    // The real server serialises an unset Milestone.progress as null, not as a missing key.
    const plan = structuredClone(fixtureMilestones);
    for (const epic of plan.epics) for (const m of epic.milestones) if (m.status === "in_progress") m.progress = null;
    mockFetch({ ...ok, "GET /api/milestones": { status: 200, body: plan } });
    renderApp("/");

    const kpis = await screen.findByRole("group", { name: "Key figures" });
    expect(kpis.textContent).toContain("20 of 100 weight done");
    expect(kpis.textContent).not.toContain("null");
    expect(kpis.textContent).not.toContain("Design Blueprint at");
  });

  it("lists active blockers and missing required artifacts under Awaiting action", async () => {
    mockFetch(ok);
    renderApp("/");

    const card = await screen.findByRole("region", { name: "Awaiting action" });
    expect(within(card).getByText("Client has not confirmed staging DB access")).toBeInTheDocument();
    expect(within(card).getByText("design-blueprint: 1 required artifact missing")).toBeInTheDocument();
    expect(within(card).getByText("docs/blueprint*.md")).toBeInTheDocument();
  });

  it("shows the live-run empty state and the milestone progress list", async () => {
    mockFetch(ok);
    renderApp("/");

    const live = await screen.findByRole("region", { name: "Live run" });
    expect(within(live).getByText("No run in progress")).toBeInTheDocument();
    const progress = screen.getByRole("region", { name: "Milestone progress" });
    expect(within(progress).getAllByRole("listitem")).toHaveLength(8);
    expect(within(progress).getByRole("link", { name: "Open board" })).toHaveAttribute("href", "/milestones");
  });

  it("shows the project header and marks Dashboard as the current page", async () => {
    mockFetch(ok);
    renderApp("/");

    expect(await screen.findByText("Epic: Claims intake modernisation")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Dashboard" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("Idle · lock free")).toHaveClass("lock-pill");
    expect(screen.getByText(/Nothing leaves this machine/)).toBeInTheDocument();
    expect(screen.queryByText("DEMO")).not.toBeInTheDocument();
  });

  it("shows the demo banner when /api/project reports demo", async () => {
    mockFetch({ ...ok, "GET /api/project": { status: 200, body: { ...fixtureProject, demo: true } } });
    renderApp("/");
    expect(await screen.findByText("DEMO")).toBeInTheDocument();
  });

  it("renders the NotInitialized screen on 404 not_initialized", async () => {
    mockFetch({
      "GET /api/project": { status: 200, body: { ...fixtureProject, initialized: false } },
      "GET /api/milestones": { status: 404, body: { code: "not_initialized", path: "/work/acme" } },
    });
    renderApp("/");

    expect(await screen.findByRole("heading", { name: "Initialize project", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("/work/acme")).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Initialize project" });
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription(/POST \/api\/project\/init/);
  });
});
