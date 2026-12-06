import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { usePatchCapability } from "../../api/adminModelsQueries";
import { runKeys } from "../../api/runQueries";
import { mockFetch, renderApp, sentBodies } from "../../test/render";
import { baseRoutes } from "../../test/routesRuns";

const EXAMPLES = import.meta.glob<unknown>(
  ["../../../../tests/fixtures/api/admin-models.json", "../../../../tests/fixtures/api/admin-capability-result.json", "../../../../tests/fixtures/api/models-config-error.json"],
  { eager: true, import: "default" },
);
/** Why/What: a fresh copy of a shared example (`tests/fixtures/api/<stem>.json`). Test: helper. */
function example(stem: string): unknown {
  const body = EXAMPLES[`../../../../tests/fixtures/api/${stem}.json`];
  if (body === undefined) throw new Error(`tests/fixtures/api/${stem}.json not found`);
  return structuredClone(body);
}

type Row = { id: string; quota: { exhausted: boolean } };
const ADMIN = "GET /api/admin/models";
const PATCH_HAIKU = "PATCH /api/admin/capabilities/claude-haiku";

function gets(spy: ReturnType<typeof mockFetch>, key: string): number {
  return sentBodies(spy, key).length;
}

async function table() {
  return within(await screen.findByRole("table", { name: "Model catalogue" }));
}

describe("Admin › Models table (e3 S2, MAE-291/292)", () => {
  // jsdom has no layout: the sheet's scrollIntoView (critique M4) is a spy here.
  const scrolled = vi.fn();
  beforeEach(() => {
    scrolled.mockClear();
    Element.prototype.scrollIntoView = scrolled;
  });

  it("collapses runtimes into the Model cell and tier with cost level (QA F-3)", async () => {
    mockFetch(baseRoutes());
    renderApp("/admin/models");
    const t = await table();
    expect(t.getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Model",
      "Tier / cost",
      "Routing order",
      "Price in / out per M",
      "Availability",
      "Quota",
      "Speed",
      "API key",
      "",
    ]);
    const haiku = t.getByText("claude-haiku").closest("tr") as HTMLElement;
    const [model, tierCost] = within(haiku).getAllByRole("cell");
    expect(model).toHaveTextContent(/claude-cli: claude-haiku-4-5/);
    expect(tierCost).toHaveTextContent("fastlow");
    const deepseek = t.getByText("deepseek-flash").closest("tr") as HTMLElement;
    expect(deepseek.querySelector(".is-unavailable")).not.toBeNull();
    expect(haiku.querySelector(".is-unavailable")).toBeNull();
  });

  it("Edit scrolls the sheet into view and focuses its heading (critique M4)", async () => {
    mockFetch(baseRoutes());
    const user = userEvent.setup();
    renderApp("/admin/models");
    await table();

    await user.click(screen.getByRole("button", { name: "Edit claude-haiku" }));
    const sheet = screen.getByRole("region", { name: "Edit claude-haiku" });
    const heading = within(sheet).getByRole("heading", { name: /Edit/ });
    expect(scrolled).toHaveBeenCalledWith({ block: "nearest" });
    expect(document.activeElement).toBe(heading);

    await user.click(screen.getByRole("button", { name: "Edit deepseek-flash" }));
    const next = screen.getByRole("region", { name: "Edit deepseek-flash" });
    expect(document.activeElement).toBe(within(next).getByRole("heading", { name: /Edit/ }));
    expect(scrolled).toHaveBeenCalledTimes(2);
  });

  it("a file the payload marks tracked asks to confirm before the first Save (critique L9)", async () => {
    const routes = baseRoutes();
    const trackedFile = example("admin-models") as { project_file: { tracked: boolean } };
    trackedFile.project_file.tracked = true;
    routes[ADMIN] = { status: 200, body: trackedFile };
    routes[PATCH_HAIKU] = { status: 200, body: example("admin-capability-result") };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/admin/models");
    await table();

    await user.click(screen.getByRole("button", { name: "Edit claude-haiku" }));
    const sheet = screen.getByRole("region", { name: "Edit claude-haiku" });
    await user.selectOptions(within(sheet).getByLabelText("Tier"), "premium");
    const save = within(sheet).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await user.click(within(sheet).getByLabelText(/Overwrite the committed file/));
    await user.click(save);
    await waitFor(() => {
      expect(sentBodies(spy, PATCH_HAIKU)).toEqual([{ tier: "premium", confirm_tracked: true }]);
    });
  });

  it("shows availability, quota, speed and the API key pill, fetched once", async () => {
    const spy = mockFetch(baseRoutes());
    renderApp("/admin/models");
    const t = await table();

    const deepseek = t.getByText("deepseek-flash").closest("tr") as HTMLElement;
    expect(within(deepseek).getByText("unavailable")).toBeInTheDocument();
    expect(within(deepseek).getByText(/no OpenAI credentials/)).toBeInTheDocument();
    expect(within(deepseek).getByText("exhausted")).toBeInTheDocument();
    expect(within(deepseek).getByText("DEEPSEEK_API_KEY")).toBeInTheDocument();
    expect(within(deepseek).getByText("unset")).toBeInTheDocument();
    // QA F-7: an openai row without an endpoint names OPENAI_API_KEY, not "—".
    const gpt = t.getByText("openai-gpt4o-mini").closest("tr") as HTMLElement;
    expect(within(gpt).getByText("OPENAI_API_KEY")).toBeInTheDocument();
    expect(within(gpt).getByText("unset")).toBeInTheDocument();
    const haiku = t.getByText("claude-haiku").closest("tr") as HTMLElement;
    expect(within(haiku).getByText("82.4 tok/s")).toBeInTheDocument();
    expect(within(haiku).getByText("runtime-reported")).toBeInTheDocument();
    expect(within(haiku).getByText("(project)")).toBeInTheDocument();
    const sonnet = t.getByText("claude-sonnet").closest("tr") as HTMLElement;
    expect(within(sonnet).getByText("as claude-sonnet-5-5")).toBeInTheDocument();
    expect(within(t.getByText("claude-opus-5-5").closest("tr") as HTMLElement).getByText("not measured")).toBeInTheDocument();

    const other = screen.getByRole("region", { name: "Other measurements" });
    expect(within(other).getByText("unknown")).toBeInTheDocument();
    expect(within(other).getByText(/router reads the model id key/)).toBeInTheDocument();
    expect(screen.getByText(/Clears this console only/)).toHaveTextContent("1 model is marked exhausted");
    expect(screen.queryByRole("alert", { name: "Capability file invalid" })).not.toBeInTheDocument();
    expect(gets(spy, ADMIN)).toBe(1); // no polling (AC4)
  });

  it("Clear quota posts and the row reads ok", async () => {
    const routes = baseRoutes();
    routes["POST /api/admin/quota/clear"] = { status: 200, body: { cleared: ["deepseek-flash"] } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/admin/models");
    await table();

    const cleared = example("admin-models") as { rows: Row[] };
    for (const r of cleared.rows) r.quota.exhausted = false;
    routes[ADMIN] = { status: 200, body: cleared };
    await user.click(screen.getByRole("button", { name: "Clear quota" }));

    expect(await screen.findByText("Cleared 1.")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(/Clears this console only/)).toHaveTextContent("0 models are marked exhausted");
    });
    expect(gets(spy, "POST /api/admin/quota/clear")).toBe(1);
  });

  it("edits a row: only changed fields, If-Match, read-only prices, comments warning", async () => {
    const routes = baseRoutes();
    routes[PATCH_HAIKU] = { status: 200, body: example("admin-capability-result") };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/admin/models");
    await table();

    await user.click(screen.getByRole("button", { name: "Edit claude-haiku" }));
    const sheet = screen.getByRole("region", { name: "Edit claude-haiku" });
    expect(within(sheet).getByLabelText(/Input price/)).toBeDisabled();
    expect(within(sheet).getByTestId("prices-read-only")).toBeInTheDocument();
    expect(within(sheet).getByRole("note")).toHaveTextContent(/This file has comments/);
    const save = within(sheet).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();

    const order = within(sheet).getByLabelText(/Routing order/);
    await user.clear(order);
    await user.type(order, "0.9");
    await user.click(save);

    expect(await within(sheet).findByRole("status")).toHaveTextContent("Saved. Comments kept.");
    expect(sentBodies(spy, PATCH_HAIKU)).toEqual([{ relative_cost: 0.9 }]);
    const call = spy.mock.calls.find(([, init]) => init?.method === "PATCH");
    const etag = (example("admin-models") as { project_file: { etag: string } }).project_file.etag;
    expect((call?.[1]?.headers as Record<string, string>)["If-Match"]).toBe(`"${etag}"`);
    await waitFor(() => {
      expect(gets(spy, ADMIN)).toBe(2); // the table re-reads after the edit
    });
  });

  it("a tracked file asks to overwrite the committed file, then confirms", async () => {
    const routes = baseRoutes();
    routes[PATCH_HAIKU] = { status: 409, body: { error: "tracked_by_git", detail: "capabilities.yaml is tracked by git; confirm to overwrite the committed file." } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/admin/models");
    await table();

    await user.click(screen.getByRole("button", { name: "Edit claude-haiku" }));
    const sheet = screen.getByRole("region", { name: "Edit claude-haiku" });
    await user.selectOptions(within(sheet).getByLabelText("Tier"), "premium");
    await user.click(within(sheet).getByRole("button", { name: "Save" }));
    expect(await within(sheet).findByRole("alert")).toHaveTextContent(/tracked by git/);
    const save = within(sheet).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();

    routes[PATCH_HAIKU] = { status: 200, body: example("admin-capability-result") };
    await user.click(within(sheet).getByLabelText(/Overwrite the committed file/));
    await user.click(save);
    await waitFor(() => {
      expect(sentBodies(spy, PATCH_HAIKU)).toEqual([{ tier: "premium" }, { tier: "premium", confirm_tracked: true }]);
    });
  });

  it("a blank routing order is not sent as 0", async () => {
    const spy = mockFetch(baseRoutes());
    const user = userEvent.setup();
    renderApp("/admin/models");
    await table();

    await user.click(screen.getByRole("button", { name: "Edit claude-haiku" }));
    const sheet = screen.getByRole("region", { name: "Edit claude-haiku" });
    await user.clear(within(sheet).getByLabelText(/Routing order/));
    expect(within(sheet).getByTestId("cap-invalid")).toHaveTextContent("Routing order must be a number of 0 or more.");
    expect(within(sheet).getByRole("button", { name: "Save" })).toBeDisabled();
    expect(sentBodies(spy, PATCH_HAIKU)).toEqual([]);
  });

  it("after a drift the reloaded values are not sent back over another writer's change", async () => {
    const routes = baseRoutes();
    routes[PATCH_HAIKU] = { status: 409, body: { error: "drift", detail: "capabilities.yaml changed since it was read; reload and try again." } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/admin/models");
    await table();

    const moved = example("admin-models") as { rows: (Row & { relative_cost: number })[]; project_file: { etag: string } };
    const haikuRow = moved.rows.find((r) => r.id === "claude-haiku");
    if (!haikuRow) throw new Error("fixture has no claude-haiku row");
    haikuRow.relative_cost = 5;
    moved.project_file.etag = "f".repeat(64);
    routes[ADMIN] = { status: 200, body: moved };

    await user.click(screen.getByRole("button", { name: "Edit claude-haiku" }));
    const sheet = screen.getByRole("region", { name: "Edit claude-haiku" });
    await user.selectOptions(within(sheet).getByLabelText("Tier"), "premium");
    await user.click(within(sheet).getByRole("button", { name: "Save" }));
    expect(await within(sheet).findByRole("alert")).toHaveTextContent("The file changed; the table was reloaded. Your edits are kept: Save again.");
    await waitFor(() => {
      expect(gets(spy, ADMIN)).toBe(2);
    });

    routes[PATCH_HAIKU] = { status: 200, body: example("admin-capability-result") };
    await user.click(within(sheet).getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(sentBodies(spy, PATCH_HAIKU)).toEqual([{ tier: "premium" }, { tier: "premium" }]);
    });
    const last = spy.mock.calls.filter(([, init]) => init?.method === "PATCH").at(-1);
    expect((last?.[1]?.headers as Record<string, string>)["If-Match"]).toBe(`"${"f".repeat(64)}"`);
  });

  it("shows the config_error banner naming the file", async () => {
    const routes = baseRoutes();
    const broken = example("admin-models") as Record<string, unknown>;
    broken.config_error = { file: "/p/.open-maestro/capabilities.yaml", line: 3, message: "expected ',' or ']'" };
    routes[ADMIN] = { status: 200, body: broken };
    mockFetch(routes);
    renderApp("/admin/models");

    const banner = await screen.findByRole("alert", { name: "Capability file invalid" });
    expect(banner).toHaveTextContent("/p/.open-maestro/capabilities.yaml (line 3) is invalid");
    expect(banner).toHaveTextContent("expected ',' or ']'");
    expect(within(banner).queryByRole("link")).not.toBeInTheDocument();
  });

  it.each(["/launch", "/ask"])("%s shows the banner with a link to Admin › Models", async (path) => {
    const routes = baseRoutes();
    routes["GET /api/models"] = { status: 200, body: example("models-config-error") };
    mockFetch(routes);
    renderApp(path);
    const banner = await screen.findByRole("alert", { name: "Capability file invalid" });
    expect(within(banner).getByRole("link", { name: "Admin › Models" })).toHaveAttribute("href", "/admin/models");
  });
});

describe("usePatchCapability", () => {
  it("invalidates the Launch/Ask catalogue after an edit", async () => {
    const routes = baseRoutes();
    routes[PATCH_HAIKU] = { status: 200, body: example("admin-capability-result") };
    mockFetch(routes);
    const qc = new QueryClient();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => usePatchCapability(), { wrapper });

    await act(async () => {
      await result.current.mutateAsync({ id: "claude-haiku", etag: "abc", patch: { relative_cost: 0.9 } });
    });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: runKeys.models });
  });
});
