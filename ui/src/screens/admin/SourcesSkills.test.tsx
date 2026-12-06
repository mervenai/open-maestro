import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { adminRegistryKeys, type AdminSources } from "../../api/adminRegistryQueries";
import { runKeys } from "../../api/runQueries";
import { ADMIN_SOURCES_SYNCED, invalidationsFor, SUBSCRIBED_EVENTS } from "../../events";
import { mockFetch, renderApp, sentBodies } from "../../test/render";
import { adminExample, adminRegistryRoutes, bodyRow } from "../../test/routesAdminRegistry";

const SYNC_TEAM = "POST /api/admin/sources/agents/team/sync";

function sourcesWith(change: (body: AdminSources) => void): AdminSources {
  const body = adminExample("sources") as AdminSources;
  change(body);
  return body;
}

describe("Admin › Sources & skills (e3 S3, MAE-293 AC2, MAE-294)", () => {
  it("lists sources (masked URL, ref, last sync, last result) and skills with origin", async () => {
    mockFetch(adminRegistryRoutes());
    renderApp("/admin/sources");

    const sources = await screen.findByRole("table", { name: "Sources" });
    const team = bodyRow(sources, 0);
    expect(team.getByText("https://git.example.com/org/agents.git")).toBeInTheDocument();
    expect(team.getByText("4f2c9e1d0b7a")).toBeInTheDocument();
    expect(team.getByRole("status")).toHaveTextContent("ok Synced; agents reloaded.");
    const kit = bodyRow(sources, 1);
    expect(kit.getByText("never")).toBeInTheDocument();
    expect(kit.getByText("remote default")).toBeInTheDocument();
    expect(kit.getByText("yes")).toBeInTheDocument();

    const skills = await screen.findByRole("table", { name: "Skills" });
    expect(within(skills).getByText("source kit")).toBeInTheDocument();
    expect(within(skills).getByText("frontend")).toBeInTheDocument();
  });

  it("Sync now posts once for that source and shows a refusal inline", async () => {
    const spy = mockFetch({ ...adminRegistryRoutes(), [SYNC_TEAM]: { status: 409, body: { error: "run_in_progress", detail: "Another Maestro run is active in this project." } } });
    renderApp("/admin/sources");
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Sync now agents source team" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Another Maestro run is active in this project.");
    expect(sentBodies(spy, SYNC_TEAM)).toHaveLength(1);
  });

  it("a running sync disables every button and reads Syncing…", async () => {
    const body = sourcesWith((b) => {
      const [team] = b.sources;
      if (team) team.sync = { ...team.sync, state: "running", message: "Syncing.", finished_at: null };
    });
    mockFetch({ ...adminRegistryRoutes(), "GET /api/admin/sources": { status: 200, body } });
    renderApp("/admin/sources");

    const running = await screen.findByRole("button", { name: "Sync now agents source team" });
    expect(running).toHaveTextContent("Syncing…");
    expect(running).toBeDisabled();
    expect(screen.getByRole("button", { name: "Sync now skills source claude-mpm-skills" })).toBeDisabled();
  });

  it("on the demo the button is disabled and says why", async () => {
    const body = sourcesWith((b) => {
      b.sync_enabled = false;
      b.sync_disabled_reason = "disabled in demo";
    });
    mockFetch({ ...adminRegistryRoutes(), "GET /api/admin/sources": { status: 200, body } });
    renderApp("/admin/sources");

    const button = await screen.findByRole("button", { name: "Sync now agents source team (disabled in demo)" });
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("Sync now: disabled in demo");
  });

  it("admin.sources.synced is subscribed and refetches Ask's agents and every registry view", () => {
    expect(SUBSCRIBED_EVENTS).toContain(ADMIN_SOURCES_SYNCED);
    expect(invalidationsFor(ADMIN_SOURCES_SYNCED)).toEqual([runKeys.agents, adminRegistryKeys.all]);
  });
});
