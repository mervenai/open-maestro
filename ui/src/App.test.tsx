import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fixtureMilestones, fixtureProject } from "./test/fixtures";
import { mockFetch, renderApp } from "./test/render";

const ok = { "GET /api/project": { status: 200, body: fixtureProject }, "GET /api/milestones": { status: 200, body: fixtureMilestones } };

describe("App", () => {
  it("shows the session-expired screen when any API call answers 401", async () => {
    mockFetch({
      "GET /api/project": { status: 401, body: { error: "unauthorized" } },
      "GET /api/milestones": { status: 401, body: { error: "unauthorized" } },
    });
    renderApp("/");

    expect(await screen.findByRole("heading", { name: "Session expired" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Relaunch maestro --ui");
    expect(screen.queryByRole("navigation", { name: "Console" })).not.toBeInTheDocument();
  });

  it("renders a Slice placeholder for routes not built yet", async () => {
    mockFetch(ok);
    renderApp("/runs/01JE1ABC");

    expect(await screen.findByRole("heading", { name: "Run detail", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Planned in Slice B" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Runs" })).toHaveAttribute("aria-current", "page");
  });

  it("navigates via the sidebar and moves focus to main", async () => {
    mockFetch(ok);
    renderApp("/");
    const user = userEvent.setup();

    await screen.findByRole("group", { name: "Key figures" });
    await user.click(screen.getByRole("link", { name: "Inbox, 0 pending" }));
    expect(await screen.findByRole("heading", { name: "Inbox", level: 1 })).toBeInTheDocument();
    expect(document.activeElement).toBe(screen.getByRole("main"));
  });

  it("toggles the colour theme on the root element", async () => {
    mockFetch(ok);
    renderApp("/");
    const user = userEvent.setup();

    const toggle = await screen.findByRole("button", { name: /^Theme, switch to/ });
    await user.click(toggle);
    const first = document.documentElement.getAttribute("data-theme");
    expect(first === "dark" || first === "light").toBe(true);
    await user.click(toggle);
    expect(document.documentElement.getAttribute("data-theme")).toBe(first === "dark" ? "light" : "dark");
  });
});
