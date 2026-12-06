import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { originLabel } from "../../api/adminRegistryQueries";
import { mockFetch, renderApp } from "../../test/render";
import { adminRegistryRoutes, bodyRow } from "../../test/routesAdminRegistry";

describe("Admin › Agents (e3 S3, MAE-293 AC1)", () => {
  it("lists each agent with origin, path, declared model under the fallback note, skills and access", async () => {
    mockFetch(adminRegistryRoutes());
    renderApp("/admin/agents");

    const table = await screen.findByRole("table", { name: "Agents" });
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    const analyst = bodyRow(table, 0);
    expect(analyst.getAllByText("analyst")).toHaveLength(2); // the id chip and the role
    expect(analyst.getByText("bundled")).toBeInTheDocument();
    expect(analyst.getByText("analyst.md")).toBeInTheDocument();
    expect(analyst.getByText("smart")).toBeInTheDocument();
    expect(analyst.getByText("read-only")).toBeInTheDocument();
    const frontend = bodyRow(table, 1);
    expect(frontend.getByText("source team")).toBeInTheDocument();
    expect(frontend.getByText("react")).toBeInTheDocument();
    expect(frontend.getByText("can write")).toBeInTheDocument();
    expect(screen.getByText("Declared model: Fallback only: the router picks first; used when it finds no model.")).toBeInTheDocument();
  });

  it("says why when the read fails", async () => {
    mockFetch({ ...adminRegistryRoutes(), "GET /api/admin/agents": { status: 500, body: { error: "internal", detail: "Agent registry unreadable." } } });
    renderApp("/admin/agents");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load agents: Agent registry unreadable.");
  });

  it("names origins in words", () => {
    expect(originLabel("source:team")).toBe("source team");
    expect(originLabel("project")).toBe("project");
    expect(originLabel(null)).toBe("unknown");
  });
});
