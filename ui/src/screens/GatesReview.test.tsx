import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { GateDoc, GateStatus, PersonaReport } from "../api/gateQueries";
import type { CriticGate, RunDetailRecord } from "../api/runTypes";
import { VISIBLE_RUNS } from "./gates/CriticPanel";
import { FakeEventSource } from "../test/fakeEventSource";
import { record, RUN_DONE, RUN_LIVE } from "../test/fixturesRuns";
import { mockFetch, renderApp, sentBodies, type MockRoutes } from "../test/render";
import { artifactRoutes } from "../test/routesArtifacts";
import { criticRow, exampleGateDocs, exampleGateReport, exampleGateStatus, gateRoutes as sharedGateRoutes, personaRow as persona } from "../test/routesGates";

/**
 * Gates & Review screen (e2 B2; build plan §3.2 B2.1, MAE-132, MAE-133).
 * Mock routes come from `test/routesGates.ts`, which reads the shared examples
 * `tests/fixtures/api/gates.json`, `gate-docs.json` and `gate-report.json`;
 * the scenario below overrides their values, never their shape.
 */

const DOC = "docs/blueprint-claims-intake.md";
const OTHER = "docs/template-spec.md";
const SHA = "b66aac51b92a6895";
const RUN_BLOCK = "01JE1F3K8M2NP5QR7ST9VW4XYZ";

const OTHER_SHA = "cdb6832608134e75";
const CARRIED_FROM = "8655c7e4fac0c8da";

// The example's blueprint entry (sha SHA, gated, reviewed, passed), turned into this scenario's two docs.
const blueprint = exampleGateDocs().docs.find((d) => d.doc === DOC);
if (!blueprint) throw new Error(`tests/fixtures/api/gate-docs.json lists no ${DOC}`);
const docs: GateDoc[] = [
  { ...blueprint, gate_passed: false, critic_gates: 2, open_blocks: 1 },
  { ...blueprint, doc: OTHER, sha: OTHER_SHA, critic_gates: 0, open_blocks: 0 },
];

const status: GateStatus = {
  ...exampleGateStatus(),
  doc: DOC,
  sha: SHA,
  gate_passed: false,
  problems: ["quote-context: not run on this version"],
  rows: [
    persona("blind-reader", "pass"),
    persona("fidelity", "carried", CARRIED_FROM),
    persona("quote-context", "missing"),
    criticRow(RUN_DONE, 1, "WARN", false, SHA, "acknowledged"),
    criticRow(RUN_BLOCK, 2, "BLOCK", true, SHA),
  ],
};

/** The example report, for `persona` of DOC at `sha`. */
const report = (personaName: string, sha: string, text: string): PersonaReport => ({
  ...exampleGateReport(),
  doc: DOC,
  persona: personaName,
  sha,
  path: `.open-maestro/reviews/blueprint-claims-intake-${sha}/${personaName}.md`,
  text,
});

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
  const routes = sharedGateRoutes();
  routes["GET /api/gates/docs"] = { status: 200, body: { docs } };
  routes["GET /api/gates"] = { status: 200, body: status };
  routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: detail(RUN_DONE, [warnGate]) };
  routes[`GET /api/runs/${RUN_BLOCK}`] = { status: 200, body: detail(RUN_BLOCK, [otherGate, blockGate]) };
  return routes;
}

const callsTo = (spy: ReturnType<typeof mockFetch>, prefix: string) => spy.mock.calls.filter(([input]) => typeof input === "string" && input.startsWith(prefix)).length;
const gateCalls = (spy: ReturnType<typeof mockFetch>) => callsTo(spy, "/api/gates?doc=");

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

  it("shows the refusal code when the doc list fails", async () => {
    const routes = gateRoutes();
    routes["GET /api/gates/docs"] = { status: 404, body: { error: "not_initialized", detail: "Initialise the project first." } };
    mockFetch(routes);
    renderApp("/gates");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not list the reviewed docs: not_initialized");
  });

  it("shows the refusal code when the doc's gates fail", async () => {
    const routes = gateRoutes();
    routes["GET /api/gates"] = { status: 422, body: { error: "doc_out_of_scope", detail: "no" } };
    mockFetch(routes);
    renderApp("/gates?doc=src%2Fapp.py");
    expect(await screen.findByText(/Could not load the gates of/)).toHaveTextContent("doc_out_of_scope");
  });

  it("treats an empty ?doc= as no doc and never asks for doc=\"\"", async () => {
    const spy = mockFetch(gateRoutes());
    renderApp("/gates?doc=");
    expect(await screen.findByRole("combobox", { name: "Document" })).toHaveValue(DOC);
    expect(await screen.findByText("Gate not passed")).toBeInTheDocument();
    expect(spy.mock.calls.some(([input]) => input === "/api/gates?doc=")).toBe(false);
  });

  it("lists persona rows with carried explained and opens a persona report as text", async () => {
    const routes = gateRoutes();
    routes["GET /api/gates/report"] = { status: 200, body: report("blind-reader", SHA, "# Blind reader\n<b>not html</b>\nRESULT correct=10 reconciles=0 blocking=0 confusions=1\n") };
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
    const toggle = within(blind).getByRole("button", { name: "Report" });
    await user.click(toggle);
    const text = await within(blind).findByRole("region", { name: "blind-reader report" });
    expect(text.tagName).toBe("PRE");
    expect(text).toHaveAttribute("tabindex", "0");
    const controlled = toggle.getAttribute("aria-controls");
    expect(controlled).toBeTruthy();
    expect(document.getElementById(controlled ?? "")).toContainElement(text);
    expect(blind).not.toHaveTextContent("Report of an earlier version");
    expect(text.textContent).toContain("<b>not html</b>");
    expect(text.querySelector("b")).toBeNull();
    expect(spy.mock.calls.some(([input]) => input === `/api/gates/report?doc=${encodeURIComponent(DOC)}&persona=blind-reader`)).toBe(true);

    routes["GET /api/gates/report"] = { status: 404, body: { error: "unknown_report", detail: "none" } };
    await user.click(within(fidelity).getByRole("button", { name: "Report" }));
    expect(await within(fidelity).findByText("No stored report for these bytes; the ledger keeps the counts only.")).toBeInTheDocument();
  });

  it("says a carried row's report is of an earlier version (DN-e2-4)", async () => {
    const routes = gateRoutes();
    routes["GET /api/gates/report"] = { status: 200, body: report("fidelity", CARRIED_FROM, "RESULT blockers=0 contradictions=0 weakened=0\n") };
    mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const fidelity = within(await screen.findByRole("list", { name: "Persona reviews" })).getByRole("listitem", { name: "Persona fidelity" });
    await user.click(within(fidelity).getByRole("button", { name: "Report" }));
    expect(await within(fidelity).findByRole("region", { name: "fidelity report" })).toHaveTextContent("RESULT blockers=0");
    expect(fidelity).toHaveTextContent("Report of an earlier version (sha 8655c7e4fac0…); the result was carried over.");
  });

  it("caps the run groups and fetches older runs only when revealed", async () => {
    const routes = gateRoutes();
    const ids = Array.from({ length: VISIBLE_RUNS + 2 }, (_, i) => `01RUN${String(i).padStart(21, "0")}`);
    routes["GET /api/gates"] = { status: 200, body: { ...status, rows: ids.map((id) => criticRow(id, 1, "PASS", true, SHA)) } };
    for (const id of ids) routes[`GET /api/runs/${id}`] = { status: 200, body: detail(id, [{ ...warnGate, verdict: "PASS", decisions: [] }]) };
    const spy = mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const panel = await screen.findByRole("region", { name: "Critic gates" });
    await within(panel).findByRole("button", { name: "Show older runs (2)" });
    expect(within(panel).getAllByRole("region", { name: /^Critic gates of run / })).toHaveLength(VISIBLE_RUNS);
    const older = ids.slice(VISIBLE_RUNS).map((id) => `/api/runs/${id}`);
    expect(spy.mock.calls.some(([input]) => older.includes(input as string))).toBe(false);
    await user.click(within(panel).getByRole("button", { name: "Show older runs (2)" }));
    expect(within(panel).getAllByRole("region", { name: /^Critic gates of run / })).toHaveLength(VISIBLE_RUNS + 2);
    await vi_waitFor(() => older.every((url) => spy.mock.calls.some(([input]) => input === url)));
    expect(within(panel).queryByRole("button", { name: /Show older runs/ })).not.toBeInTheDocument();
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

  it("shows a 404 unknown_gate refusal", async () => {
    const routes = gateRoutes();
    routes[`POST /api/runs/${RUN_BLOCK}/critic-gates/2/decision`] = { status: 404, body: { error: "unknown_gate", detail: "No critic gate 2 on this run." } };
    mockFetch(routes);
    const user = userEvent.setup();
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const block = await screen.findByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` });
    await user.click(await within(block).findByRole("button", { name: "Acknowledge" }));
    expect(await within(block).findByRole("alert")).toHaveTextContent("Decision refused: unknown_gate");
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

  it("an answered source's run header reads 'answered in <run>' (e2.1 S3, MAE-272)", async () => {
    const routes = gateRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: detail(RUN_DONE, [warnGate], { status: "completed", awaiting: 0, answered_by: RUN_LIVE, answered_at: "2026-11-30T10:30:00Z", answered_count: 2 }),
    };
    mockFetch(routes);
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const done = await screen.findByRole("region", { name: `Critic gates of run ${RUN_DONE}` });
    const note = await within(done).findByTestId("answered-in");
    expect(note).toHaveTextContent("answered in 01JE1C4M7P2Q…");
    expect(done).not.toHaveTextContent(/awaiting input/i);
  });

  it("an answered source's run header shows a cancelled follow-up (PM decision, DN-e2.1-5 kept)", async () => {
    const routes = gateRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = {
      status: 200,
      body: detail(RUN_DONE, [warnGate], { status: "completed", awaiting: 0, answered_by: RUN_LIVE, answered_count: 2 }),
    };
    routes[`GET /api/runs/${RUN_LIVE}`] = { status: 200, body: detail(RUN_LIVE, [], { status: "cancelled" }) };
    mockFetch(routes);
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    const done = await screen.findByRole("region", { name: `Critic gates of run ${RUN_DONE}` });
    const note = await within(done).findByTestId("answered-in");
    await waitFor(() => {
      expect(note).toHaveTextContent("answered in 01JE1C4M7P2Q… (cancelled)");
    });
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
    routes[`GET /api/gates?doc=${encodeURIComponent(OTHER)}`] = { status: 200, body: { ...status, doc: OTHER, sha: OTHER_SHA, gate_passed: true, problems: [], rows: [persona("blind-reader", "pass")] } };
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

  it("deep link ?run= waits for the run before picking its doc, so the first listed doc is never loaded", async () => {
    const routes = gateRoutes();
    routes[`GET /api/runs/${RUN_DONE}`] = { status: 200, body: detail(RUN_DONE, [{ ...warnGate, files: [OTHER] }]) };
    routes[`GET /api/gates?doc=${encodeURIComponent(OTHER)}`] = { status: 200, body: { ...status, doc: OTHER, sha: OTHER_SHA, gate_passed: true, problems: [], rows: [criticRow(RUN_DONE, 1, "WARN", true, OTHER_SHA)] } };
    const spy = mockFetch(routes);
    // Hold the run record until the doc list has loaded: the screen must not fall back to the first listed doc meanwhile.
    const respond = spy.getMockImplementation();
    if (!respond) throw new Error("mockFetch has no implementation");
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    spy.mockImplementation((input, init) => (input === `/api/runs/${RUN_DONE}` ? held.then(() => respond(input, init)) : respond(input, init)));
    renderApp(`/gates?run=${RUN_DONE}`);
    await vi_waitFor(() => callsTo(spy, "/api/gates/docs") > 0);
    expect(await screen.findByText("Loading reviewed docs…")).toBeInTheDocument();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(gateCalls(spy)).toBe(0);
    expect(screen.queryByRole("combobox", { name: "Document" })).not.toBeInTheDocument();
    release();
    expect(await screen.findByRole("combobox", { name: "Document" })).toHaveValue(OTHER);
    expect(await screen.findByRole("region", { name: `Critic gates of run ${RUN_DONE}` })).toHaveAttribute("aria-current", "true");
    expect(callsTo(spy, `/api/gates?doc=${encodeURIComponent(DOC)}`)).toBe(0);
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

  it("refetches the panel and the decided run on critic.decision, the panel on chain.critic_gate", async () => {
    FakeEventSource.install();
    const spy = mockFetch(gateRoutes());
    renderApp(`/gates?doc=${encodeURIComponent(DOC)}`);
    await screen.findByRole("region", { name: `Critic gates of run ${RUN_BLOCK}` });
    const es = FakeEventSource.latest();
    act(() => {
      es.open();
    });
    const before = gateCalls(spy);
    const runBefore = callsTo(spy, `/api/runs/${RUN_BLOCK}`);
    const otherRunBefore = callsTo(spy, `/api/runs/${RUN_DONE}`);
    act(() => {
      es.emit("critic.decision", { seq: 90, run_id: RUN_BLOCK, event: "critic.decision", n: 2, decision: "acknowledged", note: null, decided_by: "operator" }, "90");
    });
    await vi_waitFor(() => gateCalls(spy) > before);
    await vi_waitFor(() => callsTo(spy, `/api/runs/${RUN_BLOCK}`) > runBefore);
    // Only the decided run's record, not every run query.
    expect(callsTo(spy, `/api/runs/${RUN_DONE}`)).toBe(otherRunBefore);
    const mid = gateCalls(spy);
    act(() => {
      es.emit("chain.critic_gate", { seq: 91, run_id: RUN_LIVE, event: "chain.critic_gate", verdict: "WARN", critic: "code-critic", files: [DOC], findings: [] }, "91");
    });
    await vi_waitFor(() => gateCalls(spy) > mid);
  });

  it("switches to the Artifacts view and keeps the choice in ?view= (B1.6)", async () => {
    mockFetch(artifactRoutes());
    const user = userEvent.setup();
    renderApp("/gates");
    const views = await screen.findByRole("group", { name: "Gates & Review views" });
    expect(within(views).getByRole("button", { name: "Gates & review" })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(views).getByRole("button", { name: "Artifacts" }));
    expect(within(views).getByRole("button", { name: "Artifacts" })).toHaveAttribute("aria-pressed", "true");
    expect(within(views).getByRole("button", { name: "Gates & review" })).toHaveAttribute("aria-pressed", "false");
    expect(new URLSearchParams(window.location.search).get("view")).toBe("artifacts");
    expect(await screen.findByRole("heading", { name: "Artifact diff", level: 2 })).toBeInTheDocument();
    await user.click(within(views).getByRole("button", { name: "Gates & review" }));
    expect(new URLSearchParams(window.location.search).has("view")).toBe(false);
  });
});

/** Polls `cond` until true (fails after ~1 s): refetches are async. */
async function vi_waitFor(cond: () => boolean): Promise<void> {
  const { waitFor } = await import("@testing-library/react");
  await waitFor(() => {
    expect(cond()).toBe(true);
  });
}
