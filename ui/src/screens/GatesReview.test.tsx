import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { GateDoc, GateStatus } from "../api/gateQueries";
import type { CriticGate, RunDetailRecord } from "../api/runTypes";
import { FakeEventSource } from "../test/fakeEventSource";
import { record, RUN_DONE, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies, type MockRoutes } from "../test/render";
import { baseRoutes } from "../test/routesRuns";

/**
 * Gates & Review screen (e2 B2; build plan §3.2 B2.1, MAE-132, MAE-133).
 * Mock routes are shaped like the shared examples `tests/fixtures/api/gates.json`,
 * `gate-docs.json` and `gate-report.json`.
 */

const DOC = "docs/blueprint-claims-intake.md";
const OTHER = "docs/template-spec.md";
const SHA = "b66aac51b92a6895";
const RUN_BLOCK = "01JE1F3K8M2NP5QR7ST9VW4XYZ";

const docs: GateDoc[] = [
  { doc: DOC, gated: true, sha: SHA, reviewed: true, gate_passed: false, critic_gates: 2, open_blocks: 1 },
  { doc: OTHER, gated: true, sha: "cdb6832608134e75", reviewed: true, gate_passed: true, critic_gates: 0, open_blocks: 0 },
];

const persona = (name: string, result: string, carried_from: string | null = null) => ({
  gate: `persona:${name}`,
  kind: "persona" as const,
  result,
  mode: "review" as const,
  decision: null,
  run_id: null,
  n: null,
  at: "2026-11-30T09:44:00",
  carried_from,
  sha: null,
  current: null,
});

const criticRow = (run_id: string, n: number, result: string, current: boolean, decision: GateStatus["rows"][number]["decision"] = null) => ({
  gate: "code-critic",
  kind: "critic" as const,
  result,
  mode: "advisory" as const,
  decision,
  run_id,
  n,
  at: "2026-11-30T10:00:00Z",
  carried_from: null,
  sha: SHA,
  current,
});

const status: GateStatus = {
  doc: DOC,
  sha: SHA,
  profile: "deep-review",
  gate_passed: false,
  problems: ["quote-context: not run on this version"],
  rows: [
    persona("blind-reader", "pass"),
    persona("fidelity", "carried", "8655c7e4fac0c8da"),
    persona("quote-context", "missing"),
    criticRow(RUN_DONE, 1, "WARN", false, "acknowledged"),
    criticRow(RUN_BLOCK, 2, "BLOCK", true),
  ],
};

const blockGate: CriticGate = {
  n: 2,
  verdict: "BLOCK",
  critic: "code-critic",
  scope: "chain",
  mode: "advisory",
  step: 1,
  total: 2,
  step_agent: "engineer",
  files: ["src/intake.ts", DOC],
  findings: [{ loc: "src/intake.ts:12", text: "HIGH — the idempotency key is never checked" }],
  review_path: null,
  decisions: [],
};
const otherGate: CriticGate = { ...blockGate, n: 1, verdict: "PASS", files: ["src/other.ts"], findings: [] };
const warnGate: CriticGate = {
  ...blockGate,
  n: 1,
  verdict: "WARN",
  critic: "artifact-critic",
  scope: "turn",
  step: null,
  total: null,
  files: [DOC],
  findings: [{ loc: `${DOC}:20`, text: "lossType values come from the PRD" }],
  decisions: [{ decision: "acknowledged", decided_by: "operator", note: "tracked", at: "2026-11-30T10:20:00Z", surface: "ui" }],
};

const detail = (id: string, gates: CriticGate[], over: Partial<RunDetailRecord> = {}): RunDetailRecord => ({
  ...record({ id, critic_verdict: gates.some((g) => g.verdict === "BLOCK") ? "BLOCK" : "WARN", critic_gates: gates.map((g) => ({ ...g, decisions: g.decisions ?? [] })) }),
  result_text: "done",
  ...over,
});

function gateRoutes(): MockRoutes {
  const routes = baseRoutes();
  routes["GET /api/gates/docs"] = { status: 200, body: { docs } };
  routes["GET /api/gates"] = { status: 200, body: status };
  routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: detail(RUN_DONE, [warnGate]) };
  routes[`GET /api/runs/${RUN_BLOCK}`] = { status: 200, body: detail(RUN_BLOCK, [otherGate, blockGate]) };
  return routes;
}

const gateCalls = (spy: ReturnType<typeof mockFetch>) =>
  spy.mock.calls.filter(([input]) => typeof input === "string" && input.startsWith("/api/gates?doc=")).length;

describe("Gates & Review", () => {
  it("is a live nav item and shows loading, then the first doc's gate picture", async () => {
    mockFetch(gateRoutes());
    renderApp("/gates");
    expect(await screen.findByRole("heading", { name: "Gates & Review", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Gates & Review" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("Loading reviewed docs…")).toBeInTheDocument();
    const picker = await screen.findByRole("combobox", { name: "Document" });
    expect(picker).toHaveValue(DOC);
    expect(within(picker).getAllByRole("option").map((o) => o.textContent)).toEqual([
      `${DOC} · 1 open BLOCK · gate not passed · 2 critic gates`,
      `${OTHER} · gate passed`,
    ]);
    expect(await screen.findByText("Gate not passed")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Gate problems" })).toHaveTextContent("quote-context: not run on this version");
  });

  it("shows the empty state with a link to Launch when nothing has gates", async () => {
    const routes = gateRoutes();
    routes["GET /api/gates/docs"] = { status: 200, body: { docs: [] } };
    mockFetch(routes);
    renderApp("/gates");
    expect(await screen.findByText("No critic verdict yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Launch" })).toHaveAttribute("href", "/launch");
  });

  it("shows the refusal code when the doc list or the doc's gates fail", async () => {
    const routes = gateRoutes();
    routes["GET /api/gates/docs"] = { status: 404, body: { error: "not_initialized", detail: "Initialise the project first." } };
    mockFetch(routes);
    renderApp("/gates");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not list the reviewed docs: not_initialized");

    const again = gateRoutes();
    again["GET /api/gates"] = { status: 422, body: { error: "doc_out_of_scope", detail: "no" } };
    mockFetch(again);
    renderApp("/gates?doc=src%2Fapp.py");
    expect(await screen.findByText(/Could not load the gates of/)).toHaveTextContent("doc_out_of_scope");
  });

  it("lists persona rows with carried explained and opens a persona report as text", async () => {
    const routes = gateRoutes();
    routes["GET /api/gates/report"] = {
      status: 200,
      body: {
        doc: DOC,
        persona: "blind-reader",
        sha: SHA,
        path: `.open-maestro/reviews/blueprint-claims-intake-${SHA}/blind-reader.md`,
        text: "# Blind reader\n<b>not html</b>\nRESULT correct=10 reconciles=0 blocking=0 confusions=1\n",
        truncated: false,
      },
    };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);

    const personas = await screen.findByRole("list", { name: "Persona reviews" });
    const fidelity = within(personas).getByRole("listitem", { name: "Persona fidelity" });
    expect(fidelity).toHaveTextContent("carried");
    expect(fidelity).toHaveTextContent("Carried from 8655c7e4fac0c8da: a delta check found no blockers");
    const missing = within(personas).getByRole("listitem", { name: "Persona quote-context" });
    expect(missing).toHaveTextContent("Not run on these bytes.");
    expect(within(missing).queryByRole("button", { name: "Report" })).not.toBeInTheDocument();

    const blind = within(personas).getByRole("listitem", { name: "Persona blind-reader" });
    await user.click(within(blind).getByRole("button", { name: "Report" }));
    const text = await within(blind).findByLabelText("blind-reader report");
    expect(text.tagName).toBe("PRE");
    expect(text.textContent).toContain("<b>not html</b>");
    expect(text.querySelector("b")).toBeNull();
    expect(spy.mock.calls.some(([input]) => input === `/api/gates/report?doc=${encodeURIComponent(DOC)}&persona=blind-reader`)).toBe(true);

    routes["GET /api/gates/report"] = { status: 404, body: { error: "unknown_report", detail: "none" } };
    await user.click(within(fidelity).getByRole("button", { name: "Report" }));
    expect(await within(fidelity).findByText("No stored report for these bytes; the ledger keeps the counts only.")).toBeInTheDocument();
  });

  it("lists critic gates by run with unresolved BLOCKs first, findings, files, current chip and decisions", async () => {
    mockFetch(gateRoutes());
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const block = await screen.findByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` });
    const done = await screen.findByRole("region", { name: `Critic gates of run ${RUN_DONE}` });
    // Unresolved BLOCK run first.
    expect(block.compareDocumentPosition(done) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Only the gate whose files include the doc (gate 2), not gate 1 of the same run.
    expect(within(block).getAllByRole("listitem", { name: /^Critic gate \d$/ }).map((li) => li.getAttribute("aria-label"))).toEqual(["Critic gate 2"]);
    const gate = within(block).getByRole("listitem", { name: "Critic gate 2" });
    expect(gate).toHaveTextContent(/BLOCK.*code-critic.*step 1\/2 · engineer.*advisory.*current/);
    expect(within(gate).getByRole("list", { name: "Findings of critic gate 2" })).toHaveTextContent("src/intake.ts:12 HIGH — the idempotency key is never checked");
    expect(gate).toHaveTextContent("src/intake.ts");
    expect(gate).toHaveTextContent("Override is recorded only; no effect on the milestone.");
    expect(within(done).getByText("older bytes")).toBeInTheDocument();
    expect(within(done).getByRole("list", { name: "Decisions on critic gate 1" })).toHaveTextContent("acknowledged · operator · ui");
  });

  it("acknowledges a gate with a note, re-renders it as acknowledged and refreshes the panel", async () => {
    const routes = gateRoutes();
    const decided: CriticGate = { ...blockGate, decisions: [{ decision: "acknowledged", decided_by: "operator", note: "known", at: "2026-11-30T11:00:00Z", surface: "ui" }] };
    routes[`POST /api/runs/${RUN_BLOCK}/critic-gates/2/decision`] = { status: 200, body: { gate: decided } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const block = await screen.findByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` });
    await user.type(await within(block).findByRole("textbox", { name: "Note for critic gate 2" }), "known");
    const before = gateCalls(spy);
    routes[`GET /api/runs/${RUN_BLOCK}`] = { status: 200, body: detail(RUN_BLOCK, [otherGate, decided]) };
    await user.click(within(block).getByRole("button", { name: "Acknowledge" }));
    expect(sentBodies(spy, `POST /api/runs/${RUN_BLOCK}/critic-gates/2/decision`)).toEqual([{ decision: "acknowledged", note: "known" }]);
    expect(await within(block).findByRole("list", { name: "Decisions on critic gate 2" })).toHaveTextContent("acknowledged · operator · ui");
    await vi_waitFor(() => gateCalls(spy) > before);
  });

  it("overrides without a note and shows a 409 refusal", async () => {
    const routes = gateRoutes();
    routes[`POST /api/runs/${RUN_BLOCK}/critic-gates/2/decision`] = { status: 409, body: { error: "run_in_progress", detail: "Run is running.", run_status: "running" } };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const block = await screen.findByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` });
    await user.click(await within(block).findByRole("button", { name: "Override" }));
    expect(sentBodies(spy, `POST /api/runs/${RUN_BLOCK}/critic-gates/2/decision`)).toEqual([{ decision: "overridden", note: null }]);
    expect(await within(block).findByRole("alert")).toHaveTextContent("Decision refused: run_in_progress");
  });

  it("hides the decision buttons while the run is still running", async () => {
    const routes = gateRoutes();
    routes[`GET /api/runs/${RUN_BLOCK}`] = { status: 200, body: detail(RUN_BLOCK, [otherGate, blockGate], { status: "running", ended: null }) };
    mockFetch(routes);
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const block = await screen.findByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` });
    expect(await within(block).findByRole("listitem", { name: "Critic gate 2" })).toBeInTheDocument();
    expect(within(block).queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
    expect(within(block).queryByRole("form", { name: "Decide on critic gate 2" })).not.toBeInTheDocument();
  });

  it("shows the review command with the cost note and copies it (DN-e2-7)", async () => {
    mockFetch(gateRoutes());
    const user = userEvent.setup();
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const box = await screen.findByRole("region", { name: "Run review" });
    expect(box).toHaveTextContent("The review gate has not passed on these bytes.");
    const command = within(box).getByLabelText("Review command");
    await within(box).findByRole("combobox", { name: "Model" }); // the catalogue has loaded
    expect(command).toHaveTextContent(`maestro --review ${DOC} --runtime claude-cli --model claude-opus-5-5`);
    expect(box).toHaveTextContent(/three persona agents.*up to 24 turns each.*does not start reviews \(DN-e2-7\)/);
    await user.selectOptions(within(box).getByRole("combobox", { name: "Model" }), "deepseek-flash");
    expect(command).toHaveTextContent(`maestro --review ${DOC} --runtime openai-sdk --model deepseek-flash`);
    await user.click(within(box).getByRole("button", { name: "Copy" }));
    expect(await within(box).findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe(`maestro --review ${DOC} --runtime openai-sdk --model deepseek-flash`);
  });

  it("switches docs from the picker and keeps the run in the URL", async () => {
    const routes = gateRoutes();
    routes[`GET /api/gates?doc=${encodeURIComponent(OTHER)}`] = { status: 200, body: { ...status, doc: OTHER, sha: "cdb6832608134e75", gate_passed: true, problems: [], rows: [persona("blind-reader", "pass")] } };
    mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/gates?run=${RUN_DONE}`);
    await user.selectOptions(await screen.findByRole("combobox", { name: "Document" }), OTHER);
    expect(await screen.findByText("Gate passed")).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get("doc")).toBe(OTHER);
    expect(new URLSearchParams(window.location.search).get("run")).toBe(RUN_DONE);
    expect(screen.getByRole("region", { name: "Run review" })).toHaveTextContent("The review gate passed on these bytes.");
  });

  it("deep link ?run= picks the doc its gate touched and highlights the run in the panel", async () => {
    mockFetch(gateRoutes());
    renderApp(`/gates?run=${RUN_BLOCK}`);
    const panel = await screen.findByRole("region", { name: "Critic gates" });
    expect(screen.getByRole("combobox", { name: "Document" })).toHaveValue(DOC);
    const focused = await within(panel).findByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` });
    expect(focused).toHaveAttribute("aria-current", "true");
    expect(within(panel).getByRole("region", { name: `Critic gates of run ${RUN_DONE}` })).not.toHaveAttribute("aria-current");
    // The panel lists it, so no separate run card (one decision form per gate).
    expect(screen.getAllByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` })).toHaveLength(1);
    expect(screen.queryByRole("region", { name: /^Run 01JE1F3K8M2N/ })).not.toBeInTheDocument();
  });

  it("deep link ?run= to a run whose gates name only code files shows its gates in a run card", async () => {
    const routes = gateRoutes();
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: detail(RUN_LIVE, [otherGate]) };
    mockFetch(routes);
    renderApp(`/gates?run=${RUN_LIVE}`);
    const runCard = await screen.findByRole("region", { name: /^Run 01JE1C4M7P2Q/ });
    const gate = await within(runCard).findByRole("listitem", { name: "Critic gate 1" });
    expect(gate).toHaveTextContent("src/other.ts");
    expect(within(gate).getByRole("button", { name: "Acknowledge" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Document" })).toHaveValue(DOC);
  });

  it("refetches the panel on critic.decision and chain.critic_gate frames", async () => {
    FakeEventSource.install();
    const spy = mockFetch(gateRoutes());
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    await screen.findByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` });
    const es = FakeEventSource.latest();
    act(() => {
      es.open();
    });
    const before = gateCalls(spy);
    act(() => {
      es.emit("critic.decision", { seq: 90, run_id: RUN_BLOCK, event: "critic.decision", n: 2, decision: "acknowledged", note: null, decided_by: "operator" }, "90");
    });
    await vi_waitFor(() => gateCalls(spy) > before);
    const mid = gateCalls(spy);
    act(() => {
      es.emit("chain.critic_gate", { seq: 91, run_id: RUN_LIVE, event: "chain.critic_gate", verdict: "WARN", critic: "code-critic", files: [DOC], findings: [] }, "91");
    });
    await vi_waitFor(() => gateCalls(spy) > mid);
  });

  it("has an Artifacts tab placeholder until B1.6", async () => {
    mockFetch(gateRoutes());
    const user = userEvent.setup();
    renderApp("/gates");
    await user.click(await screen.findByRole("tab", { name: "Artifacts" }));
    expect(screen.getByRole("tab", { name: "Artifacts" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Artifacts — coming in B1.6");
  });
});

/** Polls `cond` until true (fails after ~1 s): refetches are async. */
async function vi_waitFor(cond: () => boolean): Promise<void> {
  const { waitFor } = await import("@testing-library/react");
  await waitFor(() => {
    expect(cond()).toBe(true);
  });
}
