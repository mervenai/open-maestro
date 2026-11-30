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

describe("ingest", () => {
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
