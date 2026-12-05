import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { FakeEventSource } from "../test/fakeEventSource";
import { useConsoleStore } from "../state/store";
import { fixtureLiveRecord, record, RUN_DONE, RUN_FOLLOW, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

function liveRoutes() {
  const routes = baseRoutes();
  routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: fixtureLiveRecord };
  routes[`GET /api/runs/${RUN_LIVE}/events`] = {
    status: 200,
    body: { events: [{ seq: 1, run_id: RUN_LIVE, ts: "2026-11-30T10:00:00Z", event: "task.received", msg: "prompt_id=design-blueprint/design-001 surface=ui" }] },
  };
  routes[`POST /api/runs/${RUN_LIVE}/cancel`] = { status: 202, body: { status: "cancelling" } };
  return routes;
}

describe("RunDetail", () => {
  it("merges the persisted log with live SSE lines and ticks the metric strip", async () => {
    FakeEventSource.install();
    mockFetch(liveRoutes());
    renderApp(`/runs/${RUN_LIVE}`);

    const log = await screen.findByRole("log", { name: "Run event log" });
    await within(log).findByText("prompt_id=design-blueprint/design-001 surface=ui");
    const es = FakeEventSource.latest();
    act(() => {
      // Live frames: console-wide feed seq (41, 42) plus the per-run run_seq the persisted log uses.
      es.emit("tool.call", { seq: 41, run_seq: 1, run_id: RUN_LIVE, event: "task.received", msg: "duplicate of persisted seq 1" });
      es.emit("tool.call", { seq: 42, run_seq: 2, run_id: RUN_LIVE, ts: "2026-11-30T10:00:02Z", event: "tool.call", tool_name: "Read", input_summary: "docs/plan.md" });
      es.emit("run.usage", { seq: 43, run_seq: 3, run_id: RUN_LIVE, ts: "2026-11-30T10:00:03Z", event: "run.usage", tokens_in: 14600, tokens_out: 0, cost: 0.06, cost_partial: false });
    });
    // The run.usage tick updates the strip and adds no log line.
    expect(log.querySelectorAll(".log-line")).toHaveLength(2);
    expect(within(log).getByText("Read · docs/plan.md")).toBeInTheDocument();
    const strip = screen.getByRole("group", { name: "Run metrics" });
    expect(strip).toHaveTextContent("Tokens in14,600");
    expect(strip).toHaveTextContent("Cost$0.06");
    expect(strip).toHaveTextContent(/Elapsed\d\d:\d\d/);
    expect(screen.getByRole("status", { name: "Status: running" })).toBeInTheDocument();
  });

  it("ticks the strip with ≥ on output and cost while a call runs, then shows the record (MAE-195, X-3)", async () => {
    FakeEventSource.install();
    const routes = liveRoutes();
    // A running record has no usage of its own yet.
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: { ...fixtureLiveRecord, tokens: null, cost: null } };
    mockFetch(routes);
    renderApp(`/runs/${RUN_LIVE}`);
    await screen.findByRole("status", { name: "Status: running" });
    const strip = screen.getByRole("group", { name: "Run metrics" });
    const es = FakeEventSource.latest();
    const usage = (runSeq: number, tokensIn: number, tokensOut: number, cost: number | null, partial: boolean) => {
      es.emit("run.usage", { seq: 50 + runSeq, run_seq: runSeq, run_id: RUN_LIVE, event: "run.usage", tokens_in: tokensIn, tokens_out: tokensOut, cost, cost_partial: partial });
    };

    act(() => {
      usage(2, 8420, 310, null, true);
    });
    expect(strip).toHaveTextContent("Tokens in8,420");
    expect(strip).toHaveTextContent("Tokens out≥ 310");
    expect(strip).toHaveTextContent("Cost≥ $0.00");
    act(() => {
      usage(3, 15960, 880, null, true);
    });
    expect(strip).toHaveTextContent("Tokens in15,960");
    expect(strip).toHaveTextContent("Tokens out≥ 880");
    // The call's result replaces its estimate: exact figures, no "≥".
    act(() => {
      usage(4, 41210, 6893, 0.3, false);
    });
    expect(strip).toHaveTextContent("Tokens out6,893");
    expect(strip).toHaveTextContent("Cost$0.30");
    expect(strip).not.toHaveTextContent("≥");

    routes[`GET /api/runs/${RUN_LIVE}`] = {
      status: 200,
      body: { ...fixtureLiveRecord, status: "completed", ended: new Date().toISOString(), tokens: { input: 41210, output: 6893 }, cost: 0.3 },
    };
    act(() => {
      es.emit("run.completed", { seq: 60, run_seq: 5, run_id: RUN_LIVE, event: "run.completed", status: "completed", tokens: { input: 41210, output: 6893 }, cost: 0.3 });
    });
    expect(await screen.findByRole("status", { name: "Status: completed" })).toBeInTheDocument();
    expect(strip).toHaveTextContent("Tokens in41,210");
    expect(strip).toHaveTextContent("Cost$0.30");
  });

  it("Cancel posts to the run and flips the status pill", async () => {
    const routes = liveRoutes();
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/runs/${RUN_LIVE}`);

    await user.click(await screen.findByRole("button", { name: "Cancel run" }));
    expect(sentBodies(spy, `POST /api/runs/${RUN_LIVE}/cancel`)).toHaveLength(1);
    expect(await screen.findByRole("status", { name: "Status: cancelling" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel run" })).not.toBeInTheDocument();
  });

  it("flips to cancelled when run.completed arrives over SSE", async () => {
    FakeEventSource.install();
    const routes = liveRoutes();
    mockFetch(routes);
    renderApp(`/runs/${RUN_LIVE}`);
    await screen.findByRole("status", { name: "Status: running" });
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: { ...fixtureLiveRecord, status: "cancelled", ended: new Date().toISOString() } };
    act(() => {
      FakeEventSource.latest().emit("run.completed", { seq: 9, run_id: RUN_LIVE, event: "run.completed", status: "cancelled" });
    });
    expect(await screen.findByRole("status", { name: "Status: cancelled" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Run metrics" })).toHaveTextContent("Duration");
  });

  it("shows the prompt, result, critic verdict and permission denials of a finished run", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: {
        ...record({ id: RUN_DONE, critic_verdict: "WARN", awaiting: 2, status: "awaiting_input" }),
        permission_denials: [{ tool: "Bash", input_summary: "command=git push origin main" }],
        result_text: "Wrote docs/blueprint-claims-intake.md (44 lines, v1.0-draft).",
      },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    expect(await screen.findByText("Wrote docs/blueprint-claims-intake.md (44 lines, v1.0-draft).")).toBeInTheDocument();
    const denials = screen.getByRole("list", { name: "Permission denials" });
    expect(within(denials).getByText("Bash")).toBeInTheDocument();
    expect(within(denials).getByText("command=git push origin main")).toBeInTheDocument();
    expect(screen.getByText("WARN")).toHaveClass("status-badge--warn");
    expect(screen.getByRole("link", { name: "Open Inbox" })).toHaveAttribute("href", "/inbox");
    expect(screen.queryByRole("button", { name: "Cancel run" })).not.toBeInTheDocument();
    expect(screen.getByText("No events were recorded for this run.")).toBeInTheDocument();
    expect(screen.getByText("Prompt")).toBeInTheDocument();
  });

  it("chained run lists its steps with runtime, model, usage and the mismatch (MAE-200)", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: {
        ...record({ id: RUN_DONE, status: "completed", runtime: "claude-cli", model: "claude-haiku" }),
        runtime_mismatch: true,
        chained: true,
        steps: [
          { index: 1, agent: "research", runtime: "claude-cli", model: "claude-haiku", tokens: { input: 1200, output: 340 }, cost: 0.0116 },
          { index: 2, agent: "code-critic", runtime: "kimi-cli", model: "kimi-for-coding", tokens: null, cost: null, verdict: "BLOCK" },
        ],
        result_text: "done",
      },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    const table = await screen.findByRole("table", { name: "Chain steps" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent(/research.*claude-cli\/claude-haiku.*1,200 \/ 340/);
    expect(rows[2]).toHaveTextContent(/code-critic.*kimi-cli\/kimi-for-coding.*BLOCK/);
    expect(screen.getByText(/Some steps ran off the pinned runtime or model/)).toBeInTheDocument();
  });

  it("lists each critic gate with its findings and files under the steps (B1.2, MAE-132/AC1)", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: {
        ...record({ id: RUN_DONE, status: "completed", critic_verdict: "BLOCK" }),
        chained: true,
        steps: [
          { index: 1, agent: "engineer", runtime: "claude-cli", model: "claude-haiku", tokens: null, cost: null, verdict: "WARN" },
          { index: 2, agent: "code-critic", runtime: "claude-cli", model: "claude-haiku", tokens: null, cost: null, verdict: "BLOCK" },
        ],
        critic_gates: [
          {
            n: 1, verdict: "WARN", critic: "code-critic", scope: "chain", mode: "advisory", step: 1, total: 2, step_agent: "engineer",
            files: ["src/app.py"], findings: [{ loc: "src/app.py:12", text: "HIGH — hardcoded secret" }], review_path: null,
          },
          {
            n: 2, verdict: "BLOCK", critic: "code-critic", scope: "chain", mode: "advisory", step: 2, total: 2, step_agent: "code-critic",
            files: [], findings: [], review_path: null,
          },
        ],
        result_text: "done",
      },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    const list = await screen.findByRole("list", { name: "Critic gates" });
    const [first, second] = within(list).getAllByRole("listitem", { name: /^Critic gate \d$/ });
    expect(first).toHaveTextContent(/WARN.*code-critic.*step 1\/2 · engineer.*advisory/);
    expect(within(first as HTMLElement).getByText("src/app.py")).toBeInTheDocument();
    const findings = screen.getByRole("list", { name: "Findings of critic gate 1" });
    expect(findings).toHaveTextContent("src/app.py:12 HIGH — hardcoded secret");
    expect(within(second as HTMLElement).getByText("BLOCK")).toHaveClass("status-badge--block");
    expect(second).toHaveTextContent("No findings.");
    // Steps table first, then the gates (one record panel).
    const table = screen.getByRole("table", { name: "Chain steps" });
    expect(table.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // B2.1: the verdict badge opens the run's gates on Gates & Review (no .md gate file: run only).
    expect(within(screen.getByTestId("run-critic-verdict")).getByRole("link", { name: "BLOCK" })).toHaveAttribute("href", `/gates?run=${RUN_DONE}`);
  });

  it("records an acknowledge with a note on an ended run's gate (B1.3, MAE-132/AC3)", async () => {
    const gate = {
      n: 1, verdict: "WARN" as const, critic: "artifact-critic" as const, scope: "turn" as const, mode: "advisory" as const, step: null, total: null,
      step_agent: "research", files: ["docs/spec.md"], findings: [{ loc: null, text: "no error state" }], review_path: null,
    };
    const decision = { decision: "acknowledged" as const, decided_by: "operator" as const, note: "tracked as OQ-7", at: "2026-11-30T10:00:00Z", surface: "ui" as const };
    const routes = baseRoutes();
    const detail = { ...record({ id: RUN_DONE, status: "completed", critic_verdict: "WARN" }), critic_gates: [{ ...gate, decisions: [] }], result_text: "done" };
    routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: detail };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    const decided = { ...gate, decisions: [decision] };
    routes[`POST /api/runs/${RUN_DONE}/critic-gates/1/decision`] = { status: 200, body: { gate: decided } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/runs/${RUN_DONE}`);

    await user.type(await screen.findByRole("textbox", { name: "Note for critic gate 1" }), "  tracked as OQ-7 ");
    routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: { ...detail, critic_gates: [decided] } };
    await user.click(screen.getByRole("button", { name: "Acknowledge" }));

    expect(sentBodies(spy, `POST /api/runs/${RUN_DONE}/critic-gates/1/decision`)).toEqual([{ decision: "acknowledged", note: "tracked as OQ-7" }]);
    const decisions = await screen.findByRole("list", { name: "Decisions on critic gate 1" });
    expect(decisions).toHaveTextContent(/acknowledged · operator · ui · .* — tracked as OQ-7/);
    expect(screen.getByRole("textbox", { name: "Note for critic gate 1" })).toHaveValue("");
  });

  it("override without a note sends null, and a refusal shows its code (B1.3)", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: {
        ...record({ id: RUN_DONE, status: "failed", critic_verdict: "BLOCK" }),
        critic_gates: [{ n: 1, verdict: "BLOCK", critic: "code-critic", scope: "chain", mode: "advisory", step: 1, total: 2, step_agent: "engineer", files: [], findings: [], review_path: null }],
        result_text: "done",
      },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    routes[`POST /api/runs/${RUN_DONE}/critic-gates/1/decision`] = { status: 409, body: { error: "run_in_progress", detail: "Run is running." } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/runs/${RUN_DONE}`);

    await user.click(await screen.findByRole("button", { name: "Override" }));
    expect(sentBodies(spy, `POST /api/runs/${RUN_DONE}/critic-gates/1/decision`)).toEqual([{ decision: "overridden", note: null }]);
    expect(await screen.findByRole("alert")).toHaveTextContent("Decision refused: run_in_progress");
  });

  it("a running run lists its gates' decisions but offers no decision form (B1.3)", async () => {
    const routes = liveRoutes();
    routes[`GET /api/runs/${RUN_LIVE}`] = {
      status: 200,
      body: {
        ...fixtureLiveRecord,
        critic_gates: [
          {
            n: 1, verdict: "BLOCK", critic: "code-critic", scope: "chain", mode: "blocking", step: 1, total: 2, step_agent: "engineer", files: [], findings: [], review_path: null,
            decisions: [{ decision: "approved", decided_by: "operator", note: null, at: "2026-11-30T10:00:00Z", surface: "ui" }],
          },
        ],
      },
    };
    mockFetch(routes);
    renderApp(`/runs/${RUN_LIVE}`);

    expect(await screen.findByRole("list", { name: "Decisions on critic gate 1" })).toHaveTextContent("approved · operator · ui");
    expect(screen.queryByRole("form", { name: "Decide on critic gate 1" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
  });

  it("shows no critic gates section for a run without gates", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: { ...record({ id: RUN_DONE }), result_text: "done" } };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    await screen.findByText("done");
    expect(screen.queryByRole("list", { name: "Critic gates" })).not.toBeInTheDocument();
  });

  it("the steps table scrolls sideways in its own full-width row (MAE-244)", async () => {
    // D-34: at 1280 px the Calls table's Tokens and Cost columns were clipped.
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: {
        ...record({ id: RUN_DONE, status: "completed", runtime: "claude-cli", model: "claude-haiku" }),
        chained: false,
        steps: [{ index: 1, agent: "engineer", runtime: "claude-cli", model: "claude-haiku", tokens: { input: 41210, output: 6893 }, cost: 0.3 }],
        result_text: "done",
      },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    const table = await screen.findByRole("table", { name: "Calls" });
    const scroller = table.closest(".steps-scroll");
    expect(scroller).not.toBeNull();
    expect(scroller?.closest("dd")).toHaveClass("kv-wide");
    expect(within(table).getByText("41,210 / 6,893")).toBeInTheDocument();
  });

  it("a handoff run lists its calls, the analysis marked handoff (MAE-225, MAE-227)", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: {
        ...record({ id: RUN_DONE, status: "completed", runtime: "claude-cli", model: "claude-haiku" }),
        chained: false,
        cost: 0.7277,
        steps: [
          { index: 1, agent: "research", runtime: "claude-cli", model: "claude-haiku", tokens: { input: 90, output: 20609 }, cost: 0.324, handoff: true },
          { index: 2, agent: "javascript-engineer", runtime: "claude-cli", model: "claude-haiku", tokens: { input: 10, output: 773 }, cost: 0.4037, handoff: false },
        ],
        result_text: "done",
      },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    const table = await screen.findByRole("table", { name: "Calls" });
    expect(screen.queryByRole("table", { name: "Chain steps" })).not.toBeInTheDocument();
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent(/research \(handoff\)/);
    expect(rows[2]).toHaveTextContent(/javascript-engineer/);
    expect(rows[2]).not.toHaveTextContent(/handoff/);
  });

  it("an older record without `chained` reads as a chain when it has several non-handoff steps (MAE-227 review)", async () => {
    const steps = (handoff: boolean): Record<string, unknown>[] => [
      { index: 1, agent: "research", runtime: "claude-cli", model: "claude-haiku", tokens: null, cost: 0.1, ...(handoff ? { handoff: true } : {}) },
      { index: 2, agent: "engineer", runtime: "claude-cli", model: "claude-haiku", tokens: null, cost: 0.2 },
    ];
    const cases: [Record<string, unknown>[], string][] = [
      [steps(false), "Chain steps"],
      [steps(true), "Calls"],
      [steps(false).slice(0, 1), "Calls"],
      [[...steps(false).slice(0, 1), { index: 2, agent: "review.blind-reader", runtime: "claude-cli", model: "claude-haiku", tokens: null, cost: 0.05 }], "Calls"],
    ];
    for (const [rows, caption] of cases) {
      const routes = baseRoutes();
      const legacy: Record<string, unknown> = { ...record({ id: RUN_DONE, status: "completed" }) };
      delete legacy.chained;
      routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: { ...legacy, steps: rows, result_text: "done" } };
      routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
      mockFetch(routes);
      const { unmount } = renderApp(`/runs/${RUN_DONE}`);
      expect(await screen.findByRole("table", { name: caption })).toBeInTheDocument();
      unmount();
    }
  });

  it("lists the models seen and the subagent off-pin notice (MAE-217)", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: {
        ...record({ id: RUN_DONE, status: "completed", runtime: "claude-cli", model: "claude-haiku" }),
        runtime_mismatch: true,
        models_seen: ["claude-haiku-4-5", "claude-opus-5-5"],
        notices: ["Spend outside the pinned model claude-haiku: claude-opus-5-5 $1.1171 (nested agents, e.g. Claude Code subagents)."],
        result_text: "done",
      },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    expect(await screen.findByTestId("run-models-seen")).toHaveTextContent("claude-haiku-4-5, claude-opus-5-5");
    expect(screen.getByRole("alert", { name: "Run notices" })).toHaveTextContent(/claude-opus-5-5 \$1\.1171/);
  });

  it("says when a subagent's model is unknown (MAE-217)", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: { ...record({ id: RUN_DONE, status: "completed" }), subagent_models: "unknown", usage_partial: true, result_text: "done" },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    expect(await screen.findByTestId("run-models-seen")).toHaveTextContent("subagents: unknown");
  });

  it("an unpinned mixed-runtime chain is informational, not the red mismatch alert", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: {
        ...record({ id: RUN_DONE, status: "completed" }),
        mixed_runtimes: true,
        steps: [
          { index: 1, agent: "research", runtime: "kimi-cli", model: "kimi-k2", tokens: null, cost: null },
          { index: 2, agent: "qa", runtime: "claude-cli", model: "claude-haiku", tokens: null, cost: null },
        ],
        result_text: "done",
      },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    expect(await screen.findByTestId("run-mixed-runtimes")).toHaveTextContent(/cost-selected onto several runtimes/);
    expect(screen.queryByText(/ran off the pinned runtime/)).not.toBeInTheDocument();
  });

  it("partial usage renders the totals as a lower bound", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: { ...record({ id: RUN_DONE, status: "completed", cost: 0.01 }), usage_partial: true, result_text: "done" },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    const strip = await screen.findByRole("group", { name: "Run metrics" });
    expect(strip).toHaveTextContent("Cost≥ $0.01");
  });

  it("a warning notice shows a persistent banner for the active run", async () => {
    FakeEventSource.install();
    mockFetch(liveRoutes());
    renderApp(`/runs/${RUN_LIVE}`);
    await screen.findByRole("status", { name: "Status: running" });
    expect(screen.queryByRole("alert", { name: "Run notices" })).not.toBeInTheDocument();

    act(() => {
      FakeEventSource.latest().emit("notice", {
        seq: 50,
        run_seq: 2,
        run_id: RUN_LIVE,
        event: "notice",
        level: "warning",
        message: "Pinned model claude-haiku is out of quota (402); continuing on claude-cli/claude-sonnet (same runtime).",
      });
      FakeEventSource.latest().emit("tool.call", { seq: 51, run_seq: 3, run_id: RUN_LIVE, event: "tool.call", tool_name: "Read", input_summary: "x" });
    });
    const banner = await screen.findByRole("alert", { name: "Run notices" });
    expect(banner).toHaveTextContent(/out of quota.*same runtime/);
  });

  it("a finished run shows the notices kept on its record", async () => {
    const routes = baseRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: { ...record({ id: RUN_DONE, status: "failed" }), notices: ["pinned runtime kimi-cli unavailable; the run stops."], result_text: "x" },
    };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    expect(await screen.findByRole("alert", { name: "Run notices" })).toHaveTextContent("pinned runtime kimi-cli unavailable; the run stops.");
  });

  it("says so when the run id is unknown", async () => {
    mockFetch(baseRoutes());
    renderApp("/runs/01JEXXXXXXXXXXXXXXXXXXXXXX");
    expect(await screen.findByText(/No run record with this id\./)).toBeInTheDocument();
  });

  it("moving to another run resets cancel state", async () => {
    const routes = liveRoutes();
    routes[`GET /api/runs/${RUN_FOLLOW}`] = { status: 200, body: { ...fixtureLiveRecord, id: RUN_FOLLOW } };
    routes[`GET /api/runs/${RUN_FOLLOW}/events`] = { status: 200, body: { events: [] } };
    mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/runs/${RUN_LIVE}`);

    await user.click(await screen.findByRole("button", { name: "Cancel run" }));
    await screen.findByRole("status", { name: "Status: cancelling" });
    act(() => {
      useConsoleStore.getState().setActiveRun({ runId: RUN_FOLLOW, promptId: "design-001", startedAt: new Date().toISOString() });
    });
    await user.click(screen.getByRole("link", { name: /^Running design-001/ }));

    expect(await screen.findByText(RUN_FOLLOW)).toBeInTheDocument();
    expect(await screen.findByRole("status", { name: "Status: running" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel run" })).toBeEnabled();
  });

  it("links a milestone run to the artifact diff since it started (e2 B1.6)", async () => {
    const routes = baseRoutes();
    const head = "8f14e45fceea167a5a36dedd4bea2543c0a3b9e1";
    routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: record({ id: RUN_DONE, git_head: head }) };
    routes[`GET /api/runs/${RUN_DONE}/events`] = { status: 200, body: [] };
    mockFetch(routes);
    renderApp(`/runs/${RUN_DONE}`);

    expect(await screen.findByRole("link", { name: "Diff since this run" })).toHaveAttribute(
      "href",
      `/gates?view=artifacts&milestone=claims-intake%2Fdesign-blueprint&base=run%3A${RUN_DONE}`,
    );
  });
});
