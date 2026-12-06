import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { shouldRetry } from "../api/queries";
import type { MilestonePlan } from "../api/types";
import { fixtureMilestones, fixtureProject } from "../test/fixtures";
import { mockFetch, renderApp, sentBodies, type MockRoutes } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

/*
 * MAE-228 (qa-003 D-22): an agent wrote an invalid milestones.yaml; GET
 * /api/milestones answered 500 plan_unreadable and the Dashboard, Milestones
 * and Launch pages stayed on "Loading…". Now the server serves the last good
 * plan with a `plan_unreadable` warning, every page shows it with a Restore
 * button, and a 500 renders an error state at once instead of spinning.
 */

const DETAIL = "6 validation errors for MilestonePlan epics.0.milestones.2.blockers.0.description Field required";
const WARNING = `plan_unreadable: ${DETAIL}`;

function withWarning(): MilestonePlan {
  return { ...structuredClone(fixtureMilestones), warnings: [WARNING] };
}

describe("unreadable milestone plan", () => {
  it.each(["/", "/milestones", "/launch"])("%s shows the plan_unreadable warning and still loads", async (path) => {
    mockFetch({ ...baseRoutes(), "GET /api/milestones": { status: 200, body: withWarning() } });
    renderApp(path);

    const banner = await screen.findByRole("alert", { name: "Milestone plan unreadable" });
    expect(within(banner).getByText(DETAIL, { exact: false })).toBeInTheDocument();
    expect(within(banner).getByRole("button", { name: "Restore last good plan" })).toBeEnabled();
    // Not stuck: every loading state (the plan, and the Dashboard's usage card) clears.
    await waitFor(() => {
      expect(screen.queryByText(/^Loading/)).not.toBeInTheDocument();
    });
  });

  it("Restore posts /api/milestones/restore and the banner goes away", async () => {
    const routes: MockRoutes = { ...baseRoutes(), "GET /api/milestones": { status: 200, body: withWarning() } };
    routes["POST /api/milestones/restore"] = { status: 200, body: { ...structuredClone(fixtureMilestones), warnings: [] } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/milestones");

    const banner = await screen.findByRole("alert", { name: "Milestone plan unreadable" });
    routes["GET /api/milestones"] = { status: 200, body: { ...structuredClone(fixtureMilestones), warnings: [] } };
    await user.click(within(banner).getByRole("button", { name: "Restore last good plan" }));

    expect(sentBodies(spy, "POST /api/milestones/restore")).toHaveLength(1);
    await waitFor(() => {
      expect(screen.queryByRole("alert", { name: "Milestone plan unreadable" })).not.toBeInTheDocument();
    });
  });

  it("a failed restore is shown in the banner", async () => {
    mockFetch({
      ...baseRoutes(),
      "GET /api/milestones": { status: 200, body: withWarning() },
      "POST /api/milestones/restore": { status: 404, body: { error: "no_backup", detail: "No milestone plan backup" } },
    });
    const user = userEvent.setup();
    renderApp("/");

    const banner = await screen.findByRole("alert", { name: "Milestone plan unreadable" });
    await user.click(within(banner).getByRole("button", { name: "Restore last good plan" }));
    expect(await within(banner).findByText("No milestone plan backup")).toBeInTheDocument();
  });

  it("a 500 from /api/milestones renders an error state at once, not Loading", async () => {
    mockFetch({
      "GET /api/project": { status: 200, body: fixtureProject },
      "GET /api/milestones": { status: 500, body: { error: "plan_unreadable", detail: DETAIL } },
    });
    renderApp("/");

    // Default findBy timeout (1 s): retrying the 500 (1 s + 2 s backoff) kept the page on "Loading…".
    const alert = await screen.findByText(/Could not load the milestone plan/);
    expect(alert).toHaveTextContent(DETAIL);
    expect(screen.queryByText("Loading milestones…")).not.toBeInTheDocument();
  });

  it("a 500 from /api/prompts renders Launch's error state at once", async () => {
    mockFetch({ ...baseRoutes(), "GET /api/prompts": { status: 500, body: { error: "plan_unreadable", detail: DETAIL } } });
    renderApp("/launch");

    expect(await screen.findByText(/Could not load the playbook prompts/)).toHaveTextContent(DETAIL);
    expect(screen.queryByText("Loading prompts…")).not.toBeInTheDocument();
  });
});

describe("shouldRetry", () => {
  it("does not retry an error the server answered", () => {
    expect(shouldRetry(0, new ApiError(500, { error: "plan_unreadable" }))).toBe(false);
    expect(shouldRetry(0, new ApiError(404, { code: "not_initialized" }))).toBe(false);
  });

  it("retries network failures and gateway errors, at most twice", () => {
    expect(shouldRetry(0, new TypeError("Failed to fetch"))).toBe(true);
    expect(shouldRetry(0, new ApiError(503, null))).toBe(true);
    expect(shouldRetry(1, new ApiError(502, null))).toBe(true);
    expect(shouldRetry(2, new TypeError("Failed to fetch"))).toBe(false);
  });
});

/* MAE-234 (qa-003 D-25): a valid plan changed outside Maestro (an agent's Edit). */
describe("externally modified milestone plan", () => {
  it("gets its own wording and keeps Restore", async () => {
    const external = "plan_externally_modified: milestones.yaml was changed outside Maestro";
    mockFetch({
      ...baseRoutes(),
      "GET /api/milestones": { status: 200, body: { ...structuredClone(fixtureMilestones), warnings: [external] } },
    });
    renderApp("/milestones");

    const banner = await screen.findByRole("alert", { name: "Milestone plan changed outside Maestro" });
    expect(within(banner).getByText(/was changed outside Maestro, not through the milestone commands/)).toBeInTheDocument();
    expect(within(banner).queryByText(/could not be read/)).not.toBeInTheDocument();
    expect(within(banner).getByRole("button", { name: "Restore last good plan" })).toBeEnabled();
  });

  it("offers Keep current plan only for an outside change", async () => {
    mockFetch({ ...baseRoutes(), "GET /api/milestones": { status: 200, body: withWarning() } });
    renderApp("/milestones");
    const banner = await screen.findByRole("alert", { name: "Milestone plan unreadable" });
    expect(within(banner).queryByRole("button", { name: "Keep current plan" })).not.toBeInTheDocument();
  });

  it("Keep current plan posts acknowledge-external and the banner goes away", async () => {
    const external = "plan_externally_modified: milestones.yaml was changed outside Maestro";
    const clean = { ...structuredClone(fixtureMilestones), warnings: [] };
    const routes: MockRoutes = {
      ...baseRoutes(),
      "GET /api/milestones": { status: 200, body: { ...structuredClone(fixtureMilestones), warnings: [external] } },
      "POST /api/milestones/acknowledge-external": { status: 200, body: clean },
    };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/milestones");

    const banner = await screen.findByRole("alert", { name: "Milestone plan changed outside Maestro" });
    expect(within(banner).getByRole("button", { name: "Restore last good plan" })).toBeEnabled();
    routes["GET /api/milestones"] = { status: 200, body: clean };
    await user.click(within(banner).getByRole("button", { name: "Keep current plan" }));

    expect(sentBodies(spy, "POST /api/milestones/acknowledge-external")).toHaveLength(1);
    expect(sentBodies(spy, "POST /api/milestones/restore")).toHaveLength(0);
    await waitFor(() => {
      expect(screen.queryByRole("alert", { name: "Milestone plan changed outside Maestro" })).not.toBeInTheDocument();
    });
  });

  it("a refused Keep is shown in the banner", async () => {
    const external = "plan_externally_modified: milestones.yaml was changed outside Maestro";
    mockFetch({
      ...baseRoutes(),
      "GET /api/milestones": { status: 200, body: { ...structuredClone(fixtureMilestones), warnings: [external] } },
      "POST /api/milestones/acknowledge-external": {
        status: 409,
        body: { error: "nothing_to_acknowledge", detail: "nothing to acknowledge" },
      },
    });
    const user = userEvent.setup();
    renderApp("/milestones");
    const banner = await screen.findByRole("alert", { name: "Milestone plan changed outside Maestro" });
    await user.click(within(banner).getByRole("button", { name: "Keep current plan" }));
    expect(await within(banner).findByText("nothing to acknowledge")).toBeInTheDocument();
  });
});
