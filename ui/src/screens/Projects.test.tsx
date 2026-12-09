import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { RegistryProject } from "../api/types";
import { fixtureMilestones, fixtureProject } from "../test/fixtures";
import { mockFetch, renderApp } from "../test/render";

const project = (p: Partial<RegistryProject> & Pick<RegistryProject, "id" | "name">): RegistryProject => ({
  path: `/work/${p.id}`,
  last_opened: "2026-11-30T09:15:00Z",
  pinned: false,
  initialized: true,
  missing: false,
  summary: { overall_completion: 26, current_milestone: ["claims-intake/design-blueprint"] },
  live: null,
  ...p,
});

const acme = project({ id: "acme-1", name: "Acme Claims Portal", pinned: true, live: { port: 7341, pid: 111 } });
const beta = project({ id: "beta-2", name: "Beta Billing", summary: { overall_completion: 50, current_milestone: ["x/build-planning"] } });
const gone = project({ id: "gone-3", name: "Gone App", missing: true, summary: null, initialized: false });
const fresh = project({ id: "fresh-4", name: "Fresh Repo", initialized: false, summary: null });

const base = {
  "GET /api/project": { status: 200, body: { ...fixtureProject, registry_id: "acme-1" } },
  "GET /api/milestones": { status: 200, body: fixtureMilestones },
  "GET /api/projects": { status: 200, body: { projects: [acme, beta, gone, fresh] } },
};

const rowOf = async (name: string) => (await screen.findByRole("row", { name: new RegExp(name) }));

afterEach(() => vi.restoreAllMocks());

describe("Projects", () => {
  it("lists projects with percent, milestone, live and missing states and marks the current one", async () => {
    mockFetch(base);
    renderApp("/projects");

    const acmeRow = await rowOf("Acme Claims Portal");
    expect(acmeRow).toHaveClass("is-current");
    expect(within(acmeRow).getByText("26%")).toBeInTheDocument();
    expect(within(acmeRow).getByText("Design Blueprint")).toBeInTheDocument();
    expect(within(acmeRow).getByText("live :7341")).toBeInTheDocument();
    expect(within(acmeRow).getByText("2026-11-30 22:15")).toBeInTheDocument();
    expect(within(acmeRow).queryByText("demo")).not.toBeInTheDocument();

    const betaRow = await rowOf("Beta Billing");
    expect(betaRow).not.toHaveClass("is-current");
    expect(within(betaRow).getByText("50%")).toBeInTheDocument();
    expect(within(betaRow).getByText("Build Planning")).toBeInTheDocument();

    const goneRow = await rowOf("Gone App");
    expect(within(goneRow).getByText("Path not found")).toBeInTheDocument();
    expect(within(goneRow).getByRole("button", { name: "Open Gone App" })).toBeDisabled();

    const freshRow = await rowOf("Fresh Repo");
    expect(within(freshRow).getByText("Not initialised")).toBeInTheDocument();
    expect(within(freshRow).getByRole("button", { name: "Initialize Fresh Repo" })).toBeDisabled();
    expect(within(freshRow).getByTitle("Open this project's console, then initialize")).toBeInTheDocument();
  });

  it("tags the current project demo when /api/project reports demo", async () => {
    mockFetch({ ...base, "GET /api/project": { status: 200, body: { ...fixtureProject, registry_id: "acme-1", demo: true } } });
    renderApp("/projects");

    expect(within(await rowOf("Acme Claims Portal")).getByText("demo")).toBeInTheDocument();
  });

  it("shows no Open button on the demo, which refuses to open other consoles (MAE-309)", async () => {
    mockFetch({ ...base, "GET /api/project": { status: 200, body: { ...fixtureProject, registry_id: "acme-1", demo: true } } });
    renderApp("/projects");

    const acmeRow = await rowOf("Acme Claims Portal");
    expect(await within(acmeRow).findByText("demo")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Open / })).not.toBeInTheDocument();
    // Pinning stays: it writes the demo's temporary HOME.
    expect(within(acmeRow).getByRole("button", { name: "Unpin Acme Claims Portal" })).toBeInTheDocument();
  });

  it("offers no Open until /api/project has said whether this is the demo (no flash)", async () => {
    const spy = mockFetch(base);
    let release = () => {};
    const projectHeld = new Promise<void>((resolve) => {
      release = resolve;
    });
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.pathname : input.url;
      return url.split("?")[0] === "/api/project" ? projectHeld.then(() => spy(input, init)) : spy(input, init);
    });
    renderApp("/projects");
    expect(await rowOf("Beta Billing")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Open / })).not.toBeInTheDocument();
    release();
    expect(await within(await rowOf("Beta Billing")).findByRole("button", { name: "Open Beta Billing" })).toBeEnabled();
  });

  it("keeps Open on a non-demo console", async () => {
    mockFetch(base);
    renderApp("/projects");

    expect(within(await rowOf("Beta Billing")).getByRole("button", { name: "Open Beta Billing" })).toBeEnabled();
  });

  it("shows the empty state when nothing is registered", async () => {
    mockFetch({ ...base, "GET /api/projects": { status: 200, body: { projects: [] } } });
    renderApp("/projects");

    expect(await screen.findByText(/No projects yet/)).toBeInTheDocument();
  });

  it("pin toggles call the API with the new state", async () => {
    const spy = mockFetch({ ...base, "POST /api/projects/beta-2/pin": { status: 200, body: { ...beta, pinned: true } } });
    renderApp("/projects");
    const user = userEvent.setup();

    const star = within(await rowOf("Beta Billing")).getByRole("button", { name: "Pin Beta Billing" });
    expect(star).toHaveAttribute("aria-pressed", "false");
    await user.click(star);

    const call = spy.mock.calls.find(([url]) => url === "/api/projects/beta-2/pin");
    expect(call?.[1]?.method).toBe("POST");
    expect(JSON.parse(call?.[1]?.body as string)).toEqual({ pinned: true });
    expect(within(await rowOf("Acme Claims Portal")).getByRole("button", { name: "Unpin Acme Claims Portal" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("opens a spawned console in a new tab and shows the port toast", async () => {
    const url = "http://127.0.0.1:50123/#t=secret-token";
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    mockFetch({
      ...base,
      "POST /api/projects/beta-2/open": { status: 200, body: { url, mode: "spawned", port: 50123, pid: 222 } },
    });
    renderApp("/projects");
    const user = userEvent.setup();

    await user.click(within(await rowOf("Beta Billing")).getByRole("button", { name: "Open Beta Billing" }));

    expect(await screen.findByText(/Console started on port 50123/)).toBeInTheDocument();
    expect(open).toHaveBeenCalledWith(url, "_blank", "noopener");
  });

  it("opens an existing console without a token and says the launch link may be needed", async () => {
    const url = "http://127.0.0.1:7341/";
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    mockFetch({ ...base, "POST /api/projects/acme-1/open": { status: 200, body: { url, mode: "existing", port: 7341, pid: 111 } } });
    renderApp("/projects");
    const user = userEvent.setup();

    await user.click(within(await rowOf("Acme Claims Portal")).getByRole("button", { name: "Open Acme Claims Portal" }));

    expect(await screen.findByText("Opened existing console (you may need its original launch link)")).toBeInTheDocument();
    expect(open).toHaveBeenCalledWith(url, "_blank", "noopener");
  });

  it("shows the server's detail inline when open fails with 504, and opens nothing", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    mockFetch({
      ...base,
      "POST /api/projects/beta-2/open": {
        status: 504,
        body: { error: "spawn_timeout", detail: "Console did not start within 10 s.", log_tail: "..." },
      },
    });
    renderApp("/projects");
    const user = userEvent.setup();

    await user.click(within(await rowOf("Beta Billing")).getByRole("button", { name: "Open Beta Billing" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Console did not start within 10 s.");
    expect(open).not.toHaveBeenCalled();
  });

  it("links the header project name to /projects", async () => {
    mockFetch(base);
    renderApp("/");

    const link = await screen.findByRole("link", { name: /Acme Claims Portal/ });
    expect(link).toHaveAttribute("href", "/projects");
  });
});
