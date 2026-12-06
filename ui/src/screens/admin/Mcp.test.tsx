import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { AdminMcp } from "../../api/adminRegistryQueries";
import { mockFetch, renderApp } from "../../test/render";
import { adminExample, adminRegistryRoutes, bodyRow } from "../../test/routesAdminRegistry";

describe("Admin › MCP (e3 S3, MAE-293 AC3)", () => {
  it("names the file and shows names with values hidden, never a value", async () => {
    mockFetch(adminRegistryRoutes());
    const { container } = renderApp("/admin/mcp");

    const table = await screen.findByRole("table", { name: "MCP servers" });
    expect(screen.getByText("~/demo/.open-maestro/mcp.json")).toBeInTheDocument();
    const http = bodyRow(table, 0);
    const tracker = bodyRow(table, 1);
    expect(tracker.getByText("demo-tracker-mcp")).toBeInTheDocument();
    expect(tracker.getByText("flags --api-key; 1 value hidden")).toBeInTheDocument();
    expect(tracker.getByText("TRACKER_TOKEN (value hidden)")).toBeInTheDocument();
    expect(http.getByText("Authorization (value hidden)")).toBeInTheDocument();
    expect(http.getByText("https://example.invalid/…")).toBeInTheDocument();
    expect(container.textContent).not.toContain("demo-secret-not-real");
    expect(screen.queryByText(/differs from what the console loaded/)).not.toBeInTheDocument();
  });

  it("flags a file changed since start and an invalid entry", async () => {
    const mcp = adminExample("mcp") as AdminMcp;
    mcp.differs_from_running = true;
    mcp.servers.push({ name: "broken", invalid: true, type: null, command: null, args_count: 0, flags: [], values_hidden: 0, env_keys: [], header_names: [], url: null });
    // Masking can give two servers the same name; a typeless server with a url is not stdio (critique #12).
    const typeless = { name: "[REDACTED]", invalid: false, type: null, command: null, args_count: 0, flags: [], values_hidden: 0, env_keys: [], header_names: [], url: "https://h.example" };
    mcp.servers.push(typeless, { ...typeless });
    mockFetch({ ...adminRegistryRoutes(), "GET /api/admin/mcp": { status: 200, body: mcp } });
    renderApp("/admin/mcp");

    expect(await screen.findByText("This file differs from what the console loaded at start; restart the console to use it.")).toBeInTheDocument();
    expect(screen.getByText("not a valid server entry")).toBeInTheDocument();
    expect(screen.getAllByText("unspecified")).toHaveLength(2);
  });

  it("says when there is no MCP file", async () => {
    mockFetch({ ...adminRegistryRoutes(), "GET /api/admin/mcp": { status: 200, body: { file: null, servers: [], differs_from_running: false } } });
    renderApp("/admin/mcp");
    expect(await screen.findByText("No MCP config file was found; turns run without MCP servers.")).toBeInTheDocument();
    expect(screen.getByText("No MCP servers.")).toBeInTheDocument();
  });
});
