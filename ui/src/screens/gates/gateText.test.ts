import { describe, expect, it } from "vitest";
import type { GateRow } from "../../api/gateQueries";
import { docLabel, gatesHref, groupByRun, personaDetail, personaStatus, reviewCommand, shellWord } from "./gateText";

const row = (over: Partial<GateRow>): GateRow => ({
  gate: "persona:fidelity",
  kind: "persona",
  result: "pass",
  mode: "review",
  decision: null,
  run_id: null,
  n: null,
  at: null,
  carried_from: null,
  sha: null,
  current: null,
  ...over,
});

describe("gate text helpers", () => {
  it("maps persona results onto the status colours", () => {
    expect(["pass", "fail", "carried", "skipped", "missing"].map(personaStatus)).toEqual(["pass", "block", "in_progress", "cancelled", "cancelled"]);
  });

  it("explains a carried row with its source sha", () => {
    expect(personaDetail(row({ result: "carried", carried_from: "8655c7e4fac0c8da" }))).toMatch(/^Carried from 8655c7e4fac0c8da: a delta check/);
    expect(personaDetail(row({ result: "missing" }))).toBe("Not run on these bytes.");
  });

  it("labels a doc with what applies", () => {
    expect(docLabel({ doc: "docs/spec-a.md", gated: true, sha: "x", reviewed: false, gate_passed: false, critic_gates: 2, open_blocks: 1 })).toBe(
      "docs/spec-a.md · 1 open BLOCK · not reviewed · 2 critic gates",
    );
    expect(docLabel({ doc: "NOTES.md", gated: false, sha: "x", reviewed: false, gate_passed: true, critic_gates: 1, open_blocks: 0 })).toBe("NOTES.md · 1 critic gate");
  });

  it("builds a shell-safe review command", () => {
    expect(reviewCommand("docs/blueprint-a.md", "claude-cli", "claude-opus-5-5")).toBe("maestro --review docs/blueprint-a.md --runtime claude-cli --model claude-opus-5-5");
    expect(reviewCommand("docs/my spec.md", null, null)).toBe("maestro --review 'docs/my spec.md'");
    expect(shellWord("it's.md")).toBe(`'it'\\''s.md'`);
  });

  it("groups critic rows by run with unresolved BLOCKs first", () => {
    const rows = [
      row({ gate: "persona:fidelity" }),
      row({ gate: "artifact-critic", kind: "critic", result: "WARN", run_id: "A", n: 1 }),
      row({ gate: "code-critic", kind: "critic", result: "BLOCK", run_id: "B", n: 1, decision: "acknowledged" }),
      row({ gate: "code-critic", kind: "critic", result: "BLOCK", run_id: "C", n: 2 }),
      row({ gate: "code-critic", kind: "critic", result: "PASS", run_id: "A", n: 2 }),
    ];
    expect(groupByRun(rows).map((g) => [g.runId, g.rows.map((r) => r.n)])).toEqual([
      ["C", [2]],
      ["A", [1, 2]],
      ["B", [1]],
    ]);
  });

  it("links a run to its gates on the first markdown doc", () => {
    const gate = { n: 1, verdict: "WARN" as const, critic: "artifact-critic" as const, scope: "turn" as const, mode: "advisory" as const, step: null, total: null, step_agent: null, findings: [], review_path: null, decisions: [] };
    expect(gatesHref("01R", [{ ...gate, files: ["src/a.py", "./docs/blueprint-x.md"] }])).toBe("/gates?doc=docs%2Fblueprint-x.md&run=01R");
    expect(gatesHref("01R", [{ ...gate, files: ["src/a.py"] }])).toBe("/gates?run=01R");
  });
});
