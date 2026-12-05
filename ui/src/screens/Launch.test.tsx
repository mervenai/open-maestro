import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fixtureLiveRecord, fixtureModels, fixturePrompts, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

describe("Launch", () => {
  it("lists the milestone's prompts with history and unmet prerequisites", async () => {
    mockFetch(baseRoutes());
    renderApp("/launch");

    expect(await screen.findByText("Design Blueprint")).toBeInTheDocument();
    const locked = screen.getByRole("article", { name: "Diagram the blueprint — journey, repos, open questions" });
    expect(within(locked).getByRole("button", { name: /Requires design-001/ })).toBeDisabled();
    const jira = screen.getByRole("article", { name: "Generate Jira stories with BDD acceptance criteria" });
    expect(within(jira).getByText(/^Last run .* · completed · \$0\.34$/)).toBeInTheDocument();
    expect(within(screen.getByRole("article", { name: "Draft data and API contract" })).getByText("Never run")).toBeInTheDocument();
  });

  it("prefills remembered inputs and posts the launch body, then opens the run", async () => {
    const routes = baseRoutes();
    routes["POST /api/runs"] = { status: 202, body: { run_id: RUN_LIVE } };
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: fixtureLiveRecord };
    routes[`GET /api/runs/${RUN_LIVE}/events`] = { status: 200, body: { events: [] } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/launch");

    await user.click(await screen.findByRole("button", { name: /Select\s+design-001/ }));
    const epic = screen.getByLabelText(/Epic name/);
    expect(epic).toHaveValue("Claims intake modernisation");
    expect(screen.getByLabelText(/Target repo/)).toHaveValue("acme-claims-api");
    expect(screen.getByLabelText(/Contract style/)).toHaveValue("REST + OpenAPI 3.1");
    expect(screen.getAllByText("remembered answer")).toHaveLength(2);

    const sheet = screen.getByRole("region", { name: "Confirm launch" });
    expect(within(sheet).getByText("from agent_hint")).toBeInTheDocument();
    expect(within(sheet).getByLabelText("Model")).toHaveValue("");
    await user.selectOptions(within(sheet).getByLabelText("Model"), "deepseek-flash");
    expect(within(sheet).getByText("openai-sdk")).toBeInTheDocument();
    // MAE-191: the sheet names the pin every chain step is held to.
    expect(within(sheet).getByTestId("lc-runtime")).toHaveTextContent("enforced for every step: openai-sdk/deepseek-flash");
    expect(within(sheet).getByText("standard · cost_level low")).toBeInTheDocument();
    await user.clear(screen.getByLabelText(/Target repo/));
    await user.type(screen.getByLabelText(/Target repo/), "acme-claims-web");
    await user.click(within(sheet).getByRole("button", { name: "Launch" }));

    expect(await screen.findByRole("heading", { name: "Run detail", level: 1 })).toBeInTheDocument();
    expect(sentBodies(spy, "POST /api/runs")).toEqual([
      {
        prompt_id: "design-001",
        input_answers: { epic_name: "Claims intake modernisation", target_repo: "acme-claims-web", contract_style: "REST + OpenAPI 3.1" },
        model: "deepseek-flash",
        runtime: "openai-sdk",
        chain: true,
      },
    ]);
    expect(screen.getByRole("link", { name: /Running design-001 · \d\d:\d\d/ })).toHaveAttribute("href", `/runs/${RUN_LIVE}`);
  });

  it("defaults to the console's pinned runtime and leaves model/runtime to the server", async () => {
    const routes = baseRoutes();
    routes["GET /api/models"] = { status: 200, body: { ...fixtureModels, default: { runtime: "scripted", model: null } } };
    routes["POST /api/runs"] = { status: 202, body: { run_id: RUN_LIVE } };
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: fixtureLiveRecord };
    routes[`GET /api/runs/${RUN_LIVE}/events`] = { status: 200, body: { events: [] } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/launch");
    await user.click(await screen.findByRole("button", { name: /Select\s+design-001/ }));
    const sheet = screen.getByRole("region", { name: "Confirm launch" });
    await within(sheet).findByRole("option", { name: "console default (scripted)" });
    expect(within(sheet).getByLabelText("Model")).toHaveValue("");
    expect(within(sheet).getByText("scripted")).toBeInTheDocument();
    await user.click(within(sheet).getByRole("button", { name: "Launch" }));
    expect(await screen.findByRole("heading", { name: "Run detail", level: 1 })).toBeInTheDocument();
    const [body] = sentBodies(spy, "POST /api/runs") as Record<string, unknown>[];
    expect(body).not.toHaveProperty("model");
    expect(body).not.toHaveProperty("runtime");
    expect(body).toMatchObject({ prompt_id: "design-001" });
  });

  it("chain toggle: off for read-only prompts, follows the console default, remembered per prompt (MAE-201)", async () => {
    const routes = baseRoutes();
    const prompts = fixturePrompts.prompts.map((p) => (p.id === "design-004" ? { ...p, read_only: true } : p));
    routes["GET /api/prompts"] = { status: 200, body: { ...fixturePrompts, prompts } };
    routes["GET /api/models"] = { status: 200, body: { ...fixtureModels, default: { runtime: "claude-cli", model: "claude-haiku", chain: false } } };
    routes["POST /api/runs"] = { status: 202, body: { run_id: RUN_LIVE } };
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: fixtureLiveRecord };
    routes[`GET /api/runs/${RUN_LIVE}/events`] = { status: 200, body: { events: [] } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/launch");

    await user.click(await screen.findByRole("button", { name: /Select\s+design-004/ }));
    let sheet = screen.getByRole("region", { name: "Confirm launch" });
    await within(sheet).findByRole("option", { name: "console default (claude-cli/claude-haiku)" });
    expect(within(sheet).getByTestId("lc-runtime")).toHaveTextContent("enforced for every step: claude-cli/claude-haiku");
    expect(within(sheet).getByRole("checkbox", { name: "Chain" })).not.toBeChecked(); // read-only prompt
    await user.click(within(sheet).getByRole("checkbox", { name: "Chain" }));

    // Another prompt follows the console's --no-chain; coming back keeps the choice.
    await user.click(screen.getByRole("button", { name: /Select\s+design-001/ }));
    sheet = screen.getByRole("region", { name: "Confirm launch" });
    expect(within(sheet).getByRole("checkbox", { name: "Chain" })).not.toBeChecked();
    await user.click(screen.getByRole("button", { name: /Select\s+design-004/ }));
    sheet = screen.getByRole("region", { name: "Confirm launch" });
    expect(within(sheet).getByRole("checkbox", { name: "Chain" })).toBeChecked();

    await user.click(within(sheet).getByRole("button", { name: "Launch" }));
    expect(await screen.findByRole("heading", { name: "Run detail", level: 1 })).toBeInTheDocument();
    expect(sentBodies(spy, "POST /api/runs")).toEqual([{ prompt_id: "design-004", chain: true }]);
  });

  it("?prompt= preselects that prompt and opens its sheet (H-6), but never a locked one", async () => {
    mockFetch(baseRoutes());
    const { unmount } = renderApp("/launch?prompt=design-004");
    const sheet = await screen.findByRole("region", { name: "Confirm launch" });
    expect(within(sheet).getByText("design-004")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Selected\s+design-004/ })).toHaveAttribute("aria-pressed", "true");
    unmount();

    renderApp("/launch?prompt=design-002"); // after design-001, which has not run
    expect(await screen.findByRole("button", { name: /Requires design-001/ })).toBeDisabled();
    expect(screen.queryByRole("region", { name: "Confirm launch" })).not.toBeInTheDocument();
  });

  it("shows the artifact target with {date} resolved and groups unavailable models (MAE-214 AC2)", async () => {
    const routes = baseRoutes();
    const prompts = fixturePrompts.prompts.map((p) =>
      p.id === "design-004" ? { ...p, artifact_target: "docs/plan-{date}.md", text: "Plan it.\nWrite the output to docs/plan-2026-12-06.md.\n" } : p,
    );
    routes["GET /api/prompts"] = { status: 200, body: { ...fixturePrompts, prompts } };
    routes["GET /api/models"] = {
      status: 200,
      body: { ...fixtureModels, models: [...fixtureModels.models, { id: "kimi-k2", name: "Kimi K2", runtime: "kimi-cli", tier: "standard", cost_level: "low", available: false }] },
    };
    mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/launch");

    const card = await screen.findByRole("article", { name: "Generate Jira stories with BDD acceptance criteria" });
    expect(within(card).getByText("docs/plan-2026-12-06.md")).toBeInTheDocument();
    expect(within(card).queryByText(/\{date\}/)).not.toBeInTheDocument();

    await user.click(within(card).getByRole("button", { name: /Select\s+design-004/ }));
    const sheet = screen.getByRole("region", { name: "Confirm launch" });
    const group = await within(sheet).findByRole("group", { name: "unavailable on this console" });
    expect(within(group).getByRole("option", { name: "kimi-k2" })).toBeDisabled();
    expect(within(sheet).getByRole("option", { name: "deepseek-flash" })).toBeEnabled();
  });

  it("shows the lock holder inline on 409", async () => {
    const routes = baseRoutes();
    routes["POST /api/runs"] = {
      status: 409,
      body: { error: "run_in_progress", run_id: RUN_LIVE, holder: { pid: 4242, surface: "repl", started: "2026-11-30T09:41:00Z" } },
    };
    mockFetch(routes);
    const user = userEvent.setup();
    renderApp("/launch");

    await user.click(await screen.findByRole("button", { name: /Select\s+design-004/ }));
    await user.click(screen.getByRole("button", { name: "Launch" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Lock held by 01JE1C4M7P2Q… · repl · pid 4242 · since .* \(run_in_progress\)/);
    expect(within(alert).getByRole("link", { name: "01JE1C4M7P2Q…" })).toHaveAttribute("href", `/runs/${RUN_LIVE}`);
    expect(screen.getByRole("heading", { name: "Launch", level: 1 })).toBeInTheDocument();
  });
});
