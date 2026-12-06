import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { baseRoutes } from "../../test/routesRuns";
import { mockFetch, renderApp } from "../../test/render";

/** Tab path -> label, in tab order (mirrors AdminLayout's tab list). */
const TITLES: Record<string, string> = { models: "Models", agents: "Agents", sources: "Sources & skills", mcp: "MCP", usage: "Usage" };
const PATHS = Object.keys(TITLES);

describe("Admin shell (e3 S0, MAE-288)", () => {
  it("opens Models from the sidebar; the P3 placeholder is gone", async () => {
    mockFetch(baseRoutes());
    renderApp("/");
    const user = userEvent.setup();

    const nav = await screen.findByRole("navigation", { name: "Console" });
    expect(within(nav).queryByText("P3")).not.toBeInTheDocument();
    await user.click(within(nav).getByRole("link", { name: "Admin" }));

    expect(await screen.findByRole("heading", { name: "Admin", level: 1 })).toBeInTheDocument();
    expect(window.location.pathname).toBe("/admin/models");
    expect(screen.getByRole("heading", { name: "Models", level: 2 })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Admin" })).toHaveAttribute("aria-current", "page");
    const tabs = screen.getByRole("navigation", { name: "Admin sections" });
    expect(within(tabs).getByRole("link", { name: "Models" })).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getAllByRole("link").map((a) => a.textContent)).toEqual(Object.values(TITLES));
  });

  it.each(PATHS)("/admin/%s opens its titled tab with an empty state", async (path) => {
    mockFetch(baseRoutes());
    renderApp(`/admin/${path}`);

    expect(await screen.findByRole("heading", { name: TITLES[path], level: 2 })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: TITLES[path] })).toBeInTheDocument();
    expect(screen.getAllByRole("status").some((el) => /not (built|shown) yet/.test(el.textContent))).toBe(true);
    const tabs = screen.getByRole("navigation", { name: "Admin sections" });
    expect(within(tabs).getByRole("link", { name: TITLES[path] })).toHaveAttribute("aria-current", "page");
  });

  it("moves between tabs by link", async () => {
    mockFetch(baseRoutes());
    renderApp("/admin/models");
    const user = userEvent.setup();

    const tabs = await screen.findByRole("navigation", { name: "Admin sections" });
    await user.click(within(tabs).getByRole("link", { name: "Usage" }));
    expect(await screen.findByRole("heading", { name: "Usage", level: 2 })).toBeInTheDocument();
    expect(window.location.pathname).toBe("/admin/usage");
  });

  it("Models composes the default-model card and the catalogue table", async () => {
    mockFetch(baseRoutes());
    renderApp("/admin/models");

    expect(await screen.findByText(/default model card/)).toBeInTheDocument();
    expect(screen.getByText(/model catalogue/)).toBeInTheDocument();
  });
});
