import { describe, expect, it } from "vitest";
import { record } from "../test/fixturesRuns";
import { normalizeAwaiting, normalizeInteraction, normalizePrompt, runsOf, sortRunsNewestFirst } from "./normalize";

describe("normalize", () => {
  it("unwraps {runs} and bare arrays and sorts newest first", () => {
    const a = record({ id: "01A", started: "2026-11-18T10:00:00Z" });
    const b = record({ id: "01B", started: "2026-11-30T10:00:00Z" });
    const c = record({ id: "01C", started: "2026-11-25T10:00:00Z" });
    expect(runsOf({ runs: [a] })).toEqual([a]);
    expect(runsOf([a])).toEqual([a]);
    expect(runsOf(null)).toEqual([]);
    expect(sortRunsNewestFirst([a, b, c]).map((r) => r.id)).toEqual(["01B", "01C", "01A"]);
  });

  it("reads prompt inputs in both spellings; remembered wins over default", () => {
    const brief = normalizePrompt({
      id: "design-001",
      title: "T",
      inputs: [{ key: "repo", label: "Target repo", default: "x", remembered: "acme-claims-api" }],
      history: { last_run_at: "2026-11-28T15:12:00Z", status: "completed", cost: 0.3 },
    });
    const plan = normalizePrompt({
      id: "design-001",
      title: "T",
      inputs: [{ name: "repo", question: "Target repo", remembered: "acme-claims-api" }],
      history: { last_run: "2026-11-28T15:12:00Z", status: "completed", cost: 0.3 },
    });
    expect(brief.inputs).toEqual([{ key: "repo", label: "Target repo", initial: "acme-claims-api", remembered: true }]);
    expect(plan.inputs).toEqual(brief.inputs);
    expect(plan.history).toEqual(brief.history);
    expect(normalizePrompt({ id: "p", title: "T", inputs: [{ key: "k", default: "d", remembered: null }] }).inputs[0]).toMatchObject({ initial: "d", remembered: false });
  });

  it("renders raw-YAML input labels and defaults as text", () => {
    const p = normalizePrompt({
      id: "p",
      title: "T",
      inputs: [
        { key: "when", label: "Start date?", default: "2026-01-01", remembered: null },
        { key: "repos", label: "Repos?", default: ["a", "b"], remembered: null },
        { key: "opts", label: "Options?", default: { a: 1 }, remembered: null },
        { key: "count", label: 42, default: 3, remembered: null },
        { key: "none", label: "None?", default: null, remembered: null },
      ],
    });
    expect(p.inputs.map((i) => [i.label, i.initial])).toEqual([
      ["Start date?", "2026-01-01"],
      ["Repos?", "a,b"],
      ["Options?", '{"a":1}'],
      ["42", "3"],
      ["None?", ""],
    ]);
  });

  it("derives prerequisites from after / after_satisfied / prerequisites_met", () => {
    expect(normalizePrompt({ id: "p", title: "T" })).toMatchObject({ after: [], afterSatisfied: true });
    expect(normalizePrompt({ id: "p", title: "T", after: "design-001", after_satisfied: false })).toMatchObject({ after: ["design-001"], afterSatisfied: false });
    expect(normalizePrompt({ id: "p", title: "T", after: ["a", "b"], prerequisites_met: true })).toMatchObject({ after: ["a", "b"], afterSatisfied: true });
  });

  it("reads the awaiting-input batch in both shapes; empty is null", () => {
    const q = { id: "1", recommendation: "R", blocks: "B" };
    const brief = normalizeAwaiting({ batch: { id: "2026-11-30T10:00:00Z", created: "2026-11-30T10:00:00Z", source_run_id: "01X", questions: [{ ...q, register_id: "OQ-3", prompt: "Q?" }] } });
    const plan = normalizeAwaiting({ batch_id: "2026-11-30T10:00:00Z", source: "design-001", questions: [{ ...q, question: "Q?" }] });
    expect(brief).toEqual({ id: "2026-11-30T10:00:00Z", created: "2026-11-30T10:00:00Z", sourceRunId: "01X", questions: [{ id: "1", registerId: "OQ-3", question: "Q?", recommendation: "R", blocks: "B" }] });
    expect(plan?.id).toBe("2026-11-30T10:00:00Z");
    expect(plan?.questions[0]?.question).toBe("Q?");
    expect(normalizeAwaiting({ batch: null })).toBeNull();
    expect(normalizeAwaiting({ batch_id: null, questions: [] })).toBeNull();
  });

  it("normalizes interactions from REST or SSE", () => {
    expect(normalizeInteraction({ id: "i", kind: "select", prompt: "Pick", choices: ["a", { value: "b", label: "B" }] })).toEqual({
      id: "i",
      runId: null,
      key: "",
      kind: "select",
      message: "Pick",
      choices: [
        { value: "a", label: "a" },
        { value: "b", label: "B" },
      ],
      default: null,
    });
    expect(normalizeInteraction({ id: "i", kind: "weird", message: "m" }).kind).toBe("text");
  });
});
