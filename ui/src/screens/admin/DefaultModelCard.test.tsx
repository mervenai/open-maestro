import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { baseRoutes } from "../../test/routesRuns";
import { fixtureModels } from "../../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies, type MockRoutes } from "../../test/render";
import { PIN_TEXT } from "./DefaultModelCard";

const FILE = ".open-maestro/console.yaml";
const SAVED = { default_model: "deepseek-flash", derived_runtime: "openai-sdk", source: "file", file: FILE, etag: "etag-1" };

function routes(extra: MockRoutes = {}): MockRoutes {
  return { ...baseRoutes(), "PATCH /api/console/settings": { status: 200, body: SAVED }, ...extra };
}

function calls(spy: ReturnType<typeof mockFetch>, key: string) {
  const [method, path] = key.split(" ");
  return spy.mock.calls.filter(([input, init]) => (init?.method ?? "GET").toUpperCase() === method && input === path);
}

async function card() {
  return within(await screen.findByRole("region", { name: "Default model" }));
}

describe("DefaultModelCard (e3 S1, MAE-290)", () => {
  it("states that the default pins every step and what it bypasses (AC7)", async () => {
    mockFetch(routes());
    renderApp("/admin/models");
    const c = await card();
    expect(c.getByText(PIN_TEXT)).toBeInTheDocument();
    expect(PIN_TEXT).toBe(
      "Pins every step: chain, critic and swarm, and bypasses the cost ceiling, prefer-local and quota skipping. Clear it to let the router choose.",
    );
    expect(c.getByTestId("default-model-current")).toHaveTextContent("none");
    expect(c.getByTestId("default-model-source")).toHaveTextContent("No default: the router chooses");
  });

  it("saves the chosen id with If-Match, then refreshes the Launch/Ask catalogue (AC1, AC5)", async () => {
    const r = routes();
    const spy = mockFetch(r);
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    const save = c.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled(); // unchanged
    await waitFor(() => {
      expect(c.getByRole("option", { name: /deepseek-flash/ })).toBeInTheDocument();
    });
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    const modelsBefore = calls(spy, "GET /api/models").length;
    r["GET /api/models"] = { status: 200, body: { ...fixtureModels, default: { runtime: null, model: "deepseek-flash" } } };
    await user.click(save);

    await waitFor(() => {
      expect(c.getByTestId("default-model-source")).toHaveTextContent(`Saved in ${FILE}.`);
    });
    expect(c.getByTestId("default-model-current")).toHaveTextContent("deepseek-flash · runtime openai-sdk");
    expect(sentBodies(spy, "PATCH /api/console/settings")).toEqual([{ default_model: "deepseek-flash" }]);
    const [, init] = calls(spy, "PATCH /api/console/settings")[0] ?? [];
    expect((init?.headers as Record<string, string>)["If-Match"]).toBe('"etag-0"');
    await waitFor(() => {
      expect(calls(spy, "GET /api/models").length).toBeGreaterThan(modelsBefore);
    });

    // The Ask select shows the new console default without a reload.
    await user.click(within(screen.getByRole("navigation", { name: "Console" })).getByRole("link", { name: "Ask" }));
    expect(await screen.findByRole("option", { name: "console default (deepseek-flash)" })).toBeInTheDocument();
  });

  it("clears the default with null", async () => {
    const spy = mockFetch(routes({ "GET /api/console/settings": { status: 200, body: SAVED } }));
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    await user.selectOptions(c.getByLabelText("Model"), "");
    await user.click(c.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(sentBodies(spy, "PATCH /api/console/settings")).toEqual([{ default_model: null }]);
    });
  });

  it("disables the select and Save when --model set the default (AC3)", async () => {
    const cli = { default_model: "claude-opus-5-5", derived_runtime: "claude-cli", source: "cli", file: FILE, etag: "e" };
    mockFetch(routes({ "GET /api/console/settings": { status: 200, body: cli } }));
    renderApp("/admin/models");
    const c = await card();
    expect(c.getByLabelText("Model")).toBeDisabled();
    expect(c.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(c.getByTestId("default-model-source")).toHaveTextContent("Set by --model");
    expect(c.getByText(/Set by --model: restart the console without --model/)).toBeInTheDocument();
  });

  it.each([
    ["run_in_progress", 409, "A run is active in this project"],
    ["drift", 409, "changed since this page read it"],
    ["precondition_required", 428, "changed since this page read it"],
    ["use_model_id", 422, "Choose a model id from the catalogue"],
    ["unknown_pin", 422, "not in the catalogue"],
    ["model_not_on_runtime", 422, "cannot serve deepseek-flash"],
    ["pinned_by_flag", 409, "started with --model"],
  ])("explains %s inline", async (code, status, text) => {
    const detail = "This console was started with --runtime claude-cli, which cannot serve deepseek-flash.";
    const spy = mockFetch(routes({ "PATCH /api/console/settings": { status, body: { error: code, detail } } }));
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    await waitFor(() => {
      expect(c.getByRole("option", { name: /deepseek-flash/ })).toBeInTheDocument();
    });
    const gets = calls(spy, "GET /api/console/settings").length;
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    await user.click(c.getByRole("button", { name: "Save" }));
    expect(await c.findByRole("alert")).toHaveTextContent(text);
    if (code === "drift" || code === "precondition_required") {
      await waitFor(() => {
        expect(calls(spy, "GET /api/console/settings").length).toBeGreaterThan(gets);
      });
    }
  });

  it("offers an explicit overwrite for a committed console.yaml", async () => {
    const r = routes({ "PATCH /api/console/settings": { status: 409, body: { error: "tracked_by_git", detail: "x" } } });
    const spy = mockFetch(r);
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    await waitFor(() => {
      expect(c.getByRole("option", { name: /deepseek-flash/ })).toBeInTheDocument();
    });
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    await user.click(c.getByRole("button", { name: "Save" }));
    const alert = await c.findByRole("alert");
    expect(alert).toHaveTextContent("committed to git");
    r["PATCH /api/console/settings"] = { status: 200, body: SAVED };
    await user.click(within(alert).getByRole("button", { name: "Overwrite the committed file" }));
    await waitFor(() => {
      expect(sentBodies(spy, "PATCH /api/console/settings")).toEqual([
        { default_model: "deepseek-flash" },
        { default_model: "deepseek-flash", confirm_tracked: true },
      ]);
    });
  });
});
