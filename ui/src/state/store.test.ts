import { describe, expect, it } from "vitest";
import { toLogLine, type EventFrame } from "../lib/events";
import { appendLine, LOG_CAP, mergeLines, RUN_BUFFERS_KEPT, useConsoleStore } from "./store";

const frame = (seq: number | null, ts: string, name = "tool.call", payload: Record<string, unknown> = { tool_name: "Read" }): EventFrame => ({ seq, runId: "R", ts, name, payload });

describe("mergeLines", () => {
  it("collapses duplicate seqs and orders by seq", () => {
    const a = toLogLine(frame(2, "2026-11-30T10:00:02Z"));
    const b = toLogLine(frame(1, "2026-11-30T10:00:01Z", "task.received", { msg: "start" }));
    expect(mergeLines([a], [b, a]).map((l) => l.seq)).toEqual([1, 2]);
  });

  it("merges a seq-less persisted log with live SSE lines once, in time order", () => {
    // /api/runs/{id}/events without seq; SSE delivered the second event live with seq 8.
    const persisted = [
      toLogLine(frame(null, "2026-11-30T10:00:01Z", "task.received", { msg: "start" }), 0),
      toLogLine(frame(null, "2026-11-30T10:00:02Z", "tool.call", { tool_name: "Read", input_summary: "a.md" }), 1),
    ];
    const live = [toLogLine(frame(8, "2026-11-30T10:00:02Z", "tool.call", { tool_name: "Read", input_summary: "a.md" })), toLogLine(frame(9, "2026-11-30T10:00:03Z", "tool.result", { tool_name: "Read", summary: "ok" }))];
    const merged = mergeLines(persisted, live);
    expect(merged.map((l) => l.name)).toEqual(["task.received", "tool.call", "tool.result"]);
  });

  it("keeps the newest LOG_CAP lines", () => {
    const lines = Array.from({ length: LOG_CAP + 5 }, (_, i) => toLogLine(frame(i + 1, `2026-11-30T10:00:00.${String(i % 1000).padStart(3, "0")}Z`, "tool.call", { n: i })));
    const merged = mergeLines([], lines);
    expect(merged).toHaveLength(LOG_CAP);
    expect(merged[0]?.seq).toBe(6);
  });
});

describe("appendLine", () => {
  it("appends in-order lines without re-merging and drops a replayed seq", () => {
    const l1 = toLogLine(frame(1, "2026-11-30T10:00:01Z", "a", { x: 1 }));
    const l2 = toLogLine(frame(2, "2026-11-30T10:00:02Z", "b", { x: 2 }));
    const once = appendLine([l1], l2);
    expect(once.map((l) => l.seq)).toEqual([1, 2]);
    expect(appendLine(once, l1).map((l) => l.seq)).toEqual([1, 2]);
  });
});

describe("ingest + seedRunEvents", () => {
  const events = ["run.started", "tool.call", "run.completed"];
  const persisted = events.map((name, i) => ({ seq: i + 1, runId: "R2", ts: `2026-11-30T10:00:0${i}.001Z`, name, payload: { n: i } }));

  it("shows each event once when the persisted log and live frames number it differently (second run)", () => {
    const { ingest, seedRunEvents } = useConsoleStore.getState();
    // Live: console-wide seq 90.. with the per-run run_seq 1..; the copies' ts differ by 1 ms.
    events.forEach((name, i) => {
      ingest({ seq: 90 + i, runSeq: i + 1, runId: "R2", ts: `2026-11-30T10:00:0${i}.002Z`, name, payload: { n: i } });
    });
    seedRunEvents("R2", persisted);
    expect(useConsoleStore.getState().runs.R2?.lines.map((l) => l.name)).toEqual(events);
  });

  it("does not let overlapping console-wide and per-run numbers hide lines (first run)", () => {
    const { ingest, seedRunEvents } = useConsoleStore.getState();
    // The feed's seq 1 was a run-less event, so live seq 2..4 vs persisted seq 1..3.
    events.forEach((name, i) => {
      ingest({ seq: 2 + i, runSeq: i + 1, runId: "R2", ts: `2026-11-30T10:00:0${i}.002Z`, name, payload: { n: i } });
    });
    seedRunEvents("R2", persisted);
    ingest({ seq: 5, runSeq: 4, runId: "R2", ts: "2026-11-30T10:00:04Z", name: "session.saved", payload: {} });
    expect(useConsoleStore.getState().runs.R2?.lines.map((l) => l.name)).toEqual([...events, "session.saved"]);
  });

  it("keeps at most RUN_BUFFERS_KEPT run buffers and never evicts the active run", () => {
    const { ingest } = useConsoleStore.getState();
    ingest({ seq: 1, runId: "ACTIVE", ts: "2026-11-30T10:00:00Z", name: "run.started", payload: { prompt_id: "design-001" } });
    for (let i = 0; i < RUN_BUFFERS_KEPT + 5; i++) ingest({ seq: 10 + i, runId: `OLD${i}`, ts: "2026-11-30T10:00:00Z", name: "tool.call", payload: {} });
    const runs = useConsoleStore.getState().runs;
    expect(Object.keys(runs)).toHaveLength(RUN_BUFFERS_KEPT);
    expect(runs.ACTIVE).toBeDefined();
    expect(runs.OLD0).toBeUndefined();
    expect(runs[`OLD${RUN_BUFFERS_KEPT + 4}`]).toBeDefined();
  });
});

describe("live usage (MAE-195, e2.1 S2)", () => {
  const usage = (runSeq: number, tokensIn: number, tokensOut: number, cost: number | null, partial: boolean): EventFrame => ({
    seq: 100 + runSeq,
    runSeq,
    runId: "U",
    ts: `2026-12-06T10:00:${String(runSeq).padStart(2, "0")}Z`,
    name: "run.usage",
    payload: { run_id: "U", tokens_in: tokensIn, tokens_out: tokensOut, cost, cost_partial: partial },
  });
  const usageOfU = () => useConsoleStore.getState().runs.U?.usage;

  it("run.usage replaces the value; per-call events no longer feed it (no max)", () => {
    const { ingest } = useConsoleStore.getState();
    ingest(usage(1, 28, 7, null, true));
    expect(usageOfU()).toEqual({ tokensIn: 28, tokensOut: 7, cost: null, partial: true });
    // A big per-call cost or token count used to win through max; it is ignored now.
    ingest({ seq: 110, runSeq: 2, runId: "U", ts: "2026-12-06T10:00:02Z", name: "runtime.completed", payload: { input_tokens: 9999, cost: 5 } });
    // The call's result replaces the estimate even where it is lower (input 18 < 28).
    ingest(usage(3, 18, 720, 0.09, false));
    expect(usageOfU()).toEqual({ tokensIn: 18, tokensOut: 720, cost: 0.09, partial: false });
    ingest(usage(4, 28, 722, 0.09, true));
    expect(usageOfU()?.tokensIn).toBe(28);
  });

  it("an older replayed frame never rolls the value back", () => {
    const { ingest, seedRunEvents } = useConsoleStore.getState();
    ingest(usage(5, 900, 90, null, true));
    seedRunEvents("U", [usage(2, 400, 20, null, true), { ...usage(3, 0, 0, null, false), name: "tool.call", payload: { tool_name: "Read" } }]);
    expect(usageOfU()?.tokensIn).toBe(900);
    seedRunEvents("U", [usage(2, 400, 20, null, true), usage(6, 1200, 340, 0.0116, false)]);
    expect(usageOfU()).toEqual({ tokensIn: 1200, tokensOut: 340, cost: 0.0116, partial: false });
  });
});

describe("pending interactions (MAE-212)", () => {
  it("keep one card per id whether listed twice or replayed on the stream", () => {
    const wire = { id: "ia-9", run_id: "R", key: "repo.clarify", kind: "select", message: "Which repo?", choices: [] };
    const card = { id: "ia-9", runId: "R", key: "repo.clarify", kind: "select" as const, message: "Which repo?", choices: [], default: null };
    const { setInteractions, ingest } = useConsoleStore.getState();
    setInteractions([card, card]);
    ingest({ seq: 1, runId: "R", ts: "2026-12-02T10:00:00Z", name: "interaction.requested", payload: wire });
    ingest({ seq: 2, runId: "R", ts: "2026-12-02T10:00:00Z", name: "interaction.requested", payload: wire });
    expect(useConsoleStore.getState().interactions.map((i) => i.id)).toEqual(["ia-9"]);
  });
});
