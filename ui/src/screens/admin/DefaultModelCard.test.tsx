import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { baseRoutes } from "../../test/routesRuns";
import { fixtureModels } from "../../test/fixturesRuns";
import {
  mockFetch,
  renderApp,
  sentBodies,
  type MockRoutes,
} from "../../test/render";
import { FOLLOW_UP_TEXT, PIN_TEXT } from "./DefaultModelCard";

const FILE = ".open-maestro/console.yaml";
const SAVED = {
  default_model: "deepseek-flash",
  derived_runtime: "openai-sdk",
  source: "file",
  file: FILE,
  etag: "etag-1",
  file_default: "deepseek-flash",
  file_state: "ok",
  stale: false,
};

function routes(extra: MockRoutes = {}): MockRoutes {
  return {
    ...baseRoutes(),
    "PATCH /api/console/settings": { status: 200, body: SAVED },
    ...extra,
  };
}

function calls(spy: ReturnType<typeof mockFetch>, key: string) {
  const [method, path] = key.split(" ");
  return spy.mock.calls.filter(
    ([input, init]) =>
      (init?.method ?? "GET").toUpperCase() === method && input === path,
  );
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
    expect(c.getByTestId("default-model-source")).toHaveTextContent(
      "No default: the router chooses",
    );
    expect(c.getByText(FOLLOW_UP_TEXT)).toBeInTheDocument();
  });

  it("saves the chosen id with If-Match, then refreshes the Launch/Ask catalogue (AC1, AC5)", async () => {
    const r = routes();
    const spy = mockFetch(r);
    const invalidate = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    const save = c.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled(); // unchanged
    await waitFor(() => {
      expect(
        c.getByRole("option", { name: /deepseek-flash/ }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    const modelsBefore = calls(spy, "GET /api/models").length;
    r["GET /api/models"] = {
      status: 200,
      body: {
        ...fixtureModels,
        default: { runtime: null, model: "deepseek-flash" },
      },
    };
    await user.click(save);

    await waitFor(() => {
      expect(c.getByTestId("default-model-source")).toHaveTextContent(
        `Saved in ${FILE}.`,
      );
    });
    expect(c.getByTestId("default-model-current")).toHaveTextContent(
      "deepseek-flash · runtime openai-sdk",
    );
    expect(sentBodies(spy, "PATCH /api/console/settings")).toEqual([
      { default_model: "deepseek-flash" },
    ]);
    const [, init] = calls(spy, "PATCH /api/console/settings")[0] ?? [];
    expect((init?.headers as Record<string, string>)["If-Match"]).toBe(
      '"etag-0"',
    );
    await waitFor(() => {
      expect(calls(spy, "GET /api/models").length).toBeGreaterThan(
        modelsBefore,
      );
    });
    // Critique #7: the cached Launch/Ask previews are invalidated too.
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["runs", "preview"] });
    invalidate.mockRestore();

    // The Ask select shows the new console default without a reload.
    await user.click(
      within(screen.getByRole("navigation", { name: "Console" })).getByRole(
        "link",
        { name: "Ask" },
      ),
    );
    expect(
      await screen.findByRole("option", {
        name: "console default (deepseek-flash)",
      }),
    ).toBeInTheDocument();
  });

  it("clears the default with null", async () => {
    const spy = mockFetch(
      routes({ "GET /api/console/settings": { status: 200, body: SAVED } }),
    );
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    await user.selectOptions(c.getByLabelText("Model"), "");
    await user.click(c.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(sentBodies(spy, "PATCH /api/console/settings")).toEqual([
        { default_model: null },
      ]);
    });
  });

  it("disables the select and Save when --model set the default (AC3)", async () => {
    const cli = {
      ...SAVED,
      default_model: "claude-opus-5-5",
      derived_runtime: "claude-cli",
      source: "cli",
      etag: "e",
    };
    mockFetch(
      routes({ "GET /api/console/settings": { status: 200, body: cli } }),
    );
    renderApp("/admin/models");
    const c = await card();
    expect(c.getByLabelText("Model")).toBeDisabled();
    expect(c.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(c.getByTestId("default-model-source")).toHaveTextContent(
      "Set by --model",
    );
    expect(
      c.getByText(/Set by --model: restart the console without --model/),
    ).toBeInTheDocument();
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
    const detail =
      "This console was started with --runtime claude-cli, which cannot serve deepseek-flash.";
    const spy = mockFetch(
      routes({
        "PATCH /api/console/settings": {
          status,
          body: { error: code, detail },
        },
      }),
    );
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    await waitFor(() => {
      expect(
        c.getByRole("option", { name: /deepseek-flash/ }),
      ).toBeInTheDocument();
    });
    const gets = calls(spy, "GET /api/console/settings").length;
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    await user.click(c.getByRole("button", { name: "Save" }));
    expect(await c.findByRole("alert")).toHaveTextContent(text);
    if (code === "drift" || code === "precondition_required") {
      await waitFor(() => {
        expect(calls(spy, "GET /api/console/settings").length).toBeGreaterThan(
          gets,
        );
      });
    }
  });

  it("offers an explicit overwrite for a committed console.yaml", async () => {
    const r = routes({
      "PATCH /api/console/settings": {
        status: 409,
        body: { error: "tracked_by_git", detail: "x" },
      },
    });
    const spy = mockFetch(r);
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    await waitFor(() => {
      expect(
        c.getByRole("option", { name: /deepseek-flash/ }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    await user.click(c.getByRole("button", { name: "Save" }));
    const alert = await c.findByRole("alert");
    expect(alert).toHaveTextContent("committed to git");
    r["PATCH /api/console/settings"] = { status: 200, body: SAVED };
    await user.click(
      within(alert).getByRole("button", {
        name: "Overwrite the committed file",
      }),
    );
    await waitFor(() => {
      expect(sentBodies(spy, "PATCH /api/console/settings")).toEqual([
        { default_model: "deepseek-flash" },
        { default_model: "deepseek-flash", confirm_tracked: true },
      ]);
    });
  });
});

describe("DefaultModelCard: the file on disk (e3 S1 critique HIGH-2, #4, #5)", () => {
  const STALE = { ...SAVED, file_default: "claude-opus-5-5", stale: true };

  it("shows a hand edit and asks before overwriting it", async () => {
    const spy = mockFetch(
      routes({ "GET /api/console/settings": { status: 200, body: STALE } }),
    );
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    expect(c.getByTestId("default-model-stale")).toHaveTextContent(
      `${FILE} changed on disk: claude-opus-5-5. Restart to apply, or Save to overwrite.`,
    );
    await user.click(c.getByRole("button", { name: "Save" }));
    expect(calls(spy, "PATCH /api/console/settings")).toHaveLength(0); // the first click only asks
    const confirm = c.getByRole("group", { name: "Confirm overwrite" });
    expect(confirm).toHaveTextContent("now says claude-opus-5-5");
    await user.click(
      within(confirm).getByRole("button", {
        name: "Overwrite the file on disk",
      }),
    );
    await waitFor(() => {
      expect(sentBodies(spy, "PATCH /api/console/settings")).toEqual([
        { default_model: "deepseek-flash", confirm_overwrite: true },
      ]);
    });
  });

  it("explains stale_file and refetches the settings", async () => {
    const spy = mockFetch(
      routes({
        "PATCH /api/console/settings": {
          status: 409,
          body: { error: "stale_file", detail: "x" },
        },
      }),
    );
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    await waitFor(() => {
      expect(
        c.getByRole("option", { name: /deepseek-flash/ }),
      ).toBeInTheDocument();
    });
    const gets = calls(spy, "GET /api/console/settings").length;
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    await user.click(c.getByRole("button", { name: "Save" }));
    expect(await c.findByRole("alert")).toHaveTextContent("changed on disk");
    await waitFor(() => {
      expect(calls(spy, "GET /api/console/settings").length).toBeGreaterThan(
        gets,
      );
    });
  });

  it("asks before replacing an invalid console.yaml", async () => {
    const invalid = {
      ...SAVED,
      default_model: null,
      derived_runtime: null,
      source: "none",
      file_default: null,
      file_state: "invalid",
    };
    const spy = mockFetch(
      routes({ "GET /api/console/settings": { status: 200, body: invalid } }),
    );
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    expect(c.getByTestId("default-model-invalid")).toHaveTextContent(
      "is not valid YAML; saving replaces it (a .bak is kept)",
    );
    await waitFor(() => {
      expect(
        c.getByRole("option", { name: /deepseek-flash/ }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    await user.click(c.getByRole("button", { name: "Save" }));
    await user.click(
      within(c.getByRole("group", { name: "Confirm overwrite" })).getByRole(
        "button",
        { name: "Replace the file" },
      ),
    );
    await waitFor(() => {
      expect(sentBodies(spy, "PATCH /api/console/settings")).toEqual([
        { default_model: "deepseek-flash", confirm_replace: true },
      ]);
    });
  });

  it("disables a model whose runtime is not installed, with the reason", async () => {
    const models = {
      ...fixtureModels,
      models: fixtureModels.models.map((m) =>
        m.id === "deepseek-flash" ? { ...m, available: false } : m,
      ),
    };
    mockFetch(routes({ "GET /api/models": { status: 200, body: models } }));
    renderApp("/admin/models");
    const c = await card();
    const option = await c.findByRole("option", { name: /deepseek-flash/ });
    expect(option).toBeDisabled();
    expect(option).toHaveTextContent(
      "(unavailable: its runtime is not installed)",
    );
  });

  it("shows a refusal inline only, not again as a toast (critique #14)", async () => {
    mockFetch(
      routes({
        "PATCH /api/console/settings": {
          status: 422,
          body: { error: "unknown_pin", detail: "x" },
        },
      }),
    );
    renderApp("/admin/models");
    const user = userEvent.setup();
    const c = await card();
    await waitFor(() => {
      expect(
        c.getByRole("option", { name: /deepseek-flash/ }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(c.getByLabelText("Model"), "deepseek-flash");
    await user.click(c.getByRole("button", { name: "Save" }));
    expect(await c.findByRole("alert")).toHaveTextContent(
      "not in the catalogue",
    );
    expect(
      screen.queryAllByText("That model is not in the catalogue."),
    ).toHaveLength(1);
  });
});
