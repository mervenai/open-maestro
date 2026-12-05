import { describe, expect, it } from "vitest";
import { formatEvent, parseFrame, parseSseData, toLogLine, usageOf, type EventFrame } from "./events";

const f = (name: string, payload: Record<string, unknown>): EventFrame => ({ seq: 1, runId: "R", ts: "2026-11-30T10:00:00Z", name, payload });

describe("parseFrame", () => {
  it("reads run_seq into the envelope, not the payload", () => {
    const fr = parseFrame({ seq: 90, run_seq: 3, run_id: "R", ts: "t", event: "tool.call", tool_name: "Read" });
    expect(fr).toMatchObject({ seq: 90, runSeq: 3 });
    expect(fr?.payload).not.toHaveProperty("run_seq");
    expect(parseFrame({ seq: 4, run_id: "R", ts: "t", event: "x" })?.runSeq).toBeNull();
  });

  it("reads the brief's flat frame and the design's wrapped frame alike", () => {
    const flat = parseFrame({ seq: 4, run_id: "R", ts: "t", event: "tool.call", tool_name: "Read" });
    const wrapped = parseFrame({ seq: 4, run_id: "R", ts: "t", type: "tool.call", payload: { tool_name: "Read" } });
    expect(flat).toEqual({ seq: 4, runSeq: null, runId: "R", ts: "t", name: "tool.call", payload: { tool_name: "Read" } });
    expect(wrapped).toEqual(flat);
  });

  it("falls back to the SSE name and id, and the payload's run_id", () => {
    expect(parseSseData('{"payload":{"run_id":"X"}}', "run.started", "12")).toMatchObject({ name: "run.started", seq: 12, runId: "X" });
    expect(parseSseData("nope", "x")).toBeNull();
    expect(parseFrame({ no: "name" })).toBeNull();
    expect(parseFrame([1, 2])).toBeNull();
  });
});

describe("formatEvent", () => {
  it("formats Appendix A payloads into the preview's kinds", () => {
    expect(formatEvent(f("tool.result", { tool_name: "Grep", is_error: false, summary: "9 matches" }))).toMatchObject({ kind: "tool", msg: "Grep · ok · 9 matches" });
    expect(formatEvent(f("tool.result", { tool_name: "Bash", is_error: true, summary: "exit 1" }))).toMatchObject({ kind: "warn", msg: "Bash · error · exit 1" });
    expect(formatEvent(f("runtime.permission_denied", { tool_name: "Bash", input_summary: "git push" }))).toMatchObject({ kind: "warn", msg: "denied · Bash · git push" });
    expect(formatEvent(f("chain.critic_gate", { critic: "c", verdict: "BLOCK", finding_count: 1 }))).toMatchObject({ kind: "crit", msg: "BLOCK · c · 1 finding" });
    // e2 B1.3: a post-hoc decision on a gate (spec §5.2 payload).
    expect(formatEvent(f("critic.decision", { n: 1, decision: "overridden", decided_by: "operator", note: "accepted risk" }))).toMatchObject({
      kind: "warn",
      msg: "overridden · gate 1 · operator · accepted risk",
    });
    expect(formatEvent(f("critic.decision", { n: 2, decision: "acknowledged", decided_by: "operator", note: null }))).toMatchObject({
      kind: "done",
      msg: "acknowledged · gate 2 · operator",
    });
    expect(formatEvent(f("run.completed", { status: "awaiting_input", critic_verdict: "WARN", awaiting: 2 }))).toMatchObject({
      kind: "done",
      msg: "status=awaiting_input · critic_verdict=WARN · awaiting=2",
    });
    expect(formatEvent(f("notice", { level: "warning", message: "Escalation cancelled." }))).toMatchObject({ kind: "warn", msg: "Escalation cancelled." });
    // MAE-200: chain steps name the runtime/model they actually ran on.
    expect(formatEvent(f("chain.step_started", { step: 2, total: 3, agent_id: "code-critic", runtime: "kimi-cli", model: "kimi-for-coding", purpose: "review" }))).toMatchObject({
      kind: "",
      msg: "step 2/3 · code-critic · kimi-cli/kimi-for-coding",
    });
    expect(formatEvent(f("chain.step_completed", { step: 3, total: 3, agent_id: "code-critic", runtime: "claude-cli", model: "claude-haiku", is_error: false, verdict: "BLOCK" }))).toMatchObject({
      kind: "crit",
      msg: "step 3/3 · code-critic · claude-cli/claude-haiku · done · BLOCK",
    });
  });

  it("prefers an explicit msg and falls back to key=value pairs", () => {
    expect(formatEvent(f("task.received", { msg: "prompt_id=design-001" })).msg).toBe("prompt_id=design-001");
    expect(formatEvent(f("swarm.started", { workers: 3, run_id: "R", source: "x" })).msg).toBe("workers=3");
  });

  it("gives seq-less frames a stable id", () => {
    const line = toLogLine({ ...f("tool.call", {}), seq: null }, 3);
    expect(line.id).toBe("t2026-11-30T10:00:00Z|tool.call|3");
  });
});

describe("usageOf", () => {
  it("reads run.usage (MAE-195) and the final run.completed totals", () => {
    expect(usageOf(f("run.usage", { tokens_in: 900, tokens_out: 90, cost: null, cost_partial: true }))).toEqual({ tokensIn: 900, tokensOut: 90, cost: null, partial: true });
    expect(usageOf(f("run.completed", { status: "completed", tokens: { input: 5, output: 2 }, cost: 0.1, usage_partial: false }))).toEqual({ tokensIn: 5, tokensOut: 2, cost: 0.1, partial: false });
  });

  it("ignores per-call and usage-less frames (no per-call max)", () => {
    expect(usageOf(f("runtime.completed", { input_tokens: 7, output_tokens: 1, cost: 0.2 }))).toBeNull();
    expect(usageOf(f("runtime.usage", { input_tokens: 7, output_tokens: 1 }))).toBeNull();
    expect(usageOf(f("tool.call", { tokens: { input: 5, output: 2 }, cost: 0.1 }))).toBeNull();
    expect(usageOf(f("run.completed", { status: "refused", tokens: null, cost: null }))).toBeNull();
  });
});
