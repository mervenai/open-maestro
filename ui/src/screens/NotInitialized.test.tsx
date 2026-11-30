import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fixtureMilestones, fixtureProject } from "../test/fixtures";
import { mockFetch, renderApp } from "../test/render";

const notInit = { status: 404, body: { code: "not_initialized", path: "/work/new/.open-maestro/milestones.yaml" } };

describe("NotInitialized", () => {
  it("initializes, refetches the plan and lands on the Dashboard", async () => {
    let inited = false;
    // Getters flip server state when the route is hit, so the refetch sees the new plan.
    const routes = {
      "GET /api/project": { status: 200, body: fixtureProject },
      get "GET /api/milestones"() {
        return inited ? { status: 200, body: fixtureMilestones } : notInit;
      },
      get "POST /api/project/init"() {
        inited = true;
        return { status: 201, body: { initialized: true, already_initialized: false, epics: 1, milestones: 8 } };
      },
    };
    const spy = mockFetch(routes);
    window.history.replaceState(null, "", "/milestones");
    renderApp("/milestones");
    const user = userEvent.setup();

    const button = await screen.findByRole("button", { name: "Initialize project" });
    expect(button).toBeEnabled();
    const copy = screen.getByText(/No/, { selector: "p" });
    expect(copy.textContent).toContain("in /work/new.");
    expect(copy.textContent.match(/milestones\.yaml/g)).toHaveLength(1);
    await user.click(button);

    expect(await screen.findByRole("heading", { name: "Dashboard", level: 1 })).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
    const methods = spy.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${(url as string)}`);
    expect(methods).toContain("POST /api/project/init");
    expect(methods.filter((m) => m === "GET /api/milestones").length).toBeGreaterThanOrEqual(2);
  });

  it("shows the server's detail inline when initialization fails", async () => {
    mockFetch({
      "GET /api/project": { status: 200, body: fixtureProject },
      "GET /api/milestones": notInit,
      "POST /api/project/init": { status: 409, body: { error: "project_missing", detail: "/work/new no longer exists." } },
    });
    renderApp("/");
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Initialize project" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("/work/new no longer exists.");
    expect(screen.getByRole("heading", { name: "Initialize project", level: 1 })).toBeInTheDocument();
  });
});
