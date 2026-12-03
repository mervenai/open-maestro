import { ApiError } from "../../api/client";
import type { GateDoc, GateRow } from "../../api/gateQueries";
import type { CriticGate } from "../../api/runTypes";

/** Why/What: the refusal code a failed Gates & Review request shows (`HTTP <n>` without one; "request failed" off the API). Test: GatesReview/ArtifactDiff/ReviewsList error cases. */
export function errorCode(err: unknown): string {
  return err instanceof ApiError ? (err.code ?? `HTTP ${String(err.status)}`) : "request failed";
}

/** Persona rows of `GET /api/gates` name their gate `persona:<name>`. */
export const PERSONA_PREFIX = "persona:";

/**
 * Why: persona results share the run/milestone colour vocabulary.
 * What: `pass` → pass (green), `fail` → block (red), `carried` → in_progress
 * (teal), `skipped`/`missing`/anything else → cancelled (muted).
 * Test: gateText.test personaStatus cases.
 */
export function personaStatus(result: string): string {
  if (result === "pass") return "pass";
  if (result === "fail") return "block";
  if (result === "carried") return "in_progress";
  return "cancelled";
}

/**
 * Why: `carried` and `missing` must be explained, not read as a fresh pass or
 * an error (DN-e2-4, MAE-133).
 * What: one plain sentence per result for a persona row.
 * Test: gateText.test "explains a carried row with its source sha".
 */
export function personaDetail(row: GateRow): string {
  switch (row.result) {
    case "pass":
      return "Passed on these bytes.";
    case "fail":
      return "Failed on these bytes; open the report for the findings.";
    case "carried":
      return `Carried from ${row.carried_from ?? "an earlier version"}: a delta check found no blockers in the changes, so this result moved to the current bytes without a full re-review.`;
    case "skipped":
      return "Skipped: not applicable to this doc (no companion document).";
    case "missing":
      return "Not run on these bytes.";
    default:
      return row.result;
  }
}

/**
 * Why: the picker shows each doc's state at a glance.
 * What: "path · 1 open BLOCK · gate not passed · 2 critic gates" (parts that
 * apply only).
 * Test: gateText.test docLabel case.
 */
export function docLabel(d: GateDoc): string {
  const parts = [d.doc];
  if (d.open_blocks > 0) parts.push(`${String(d.open_blocks)} open BLOCK`);
  if (d.gated) parts.push(d.gate_passed ? "gate passed" : d.reviewed ? "gate not passed" : "not reviewed");
  if (d.critic_gates > 0) parts.push(`${String(d.critic_gates)} critic gate${d.critic_gates === 1 ? "" : "s"}`);
  return parts.join(" · ");
}

/** Why/What: a POSIX-shell-safe word: bare when only `[\w./@:+-]`, else single-quoted. Test: gateText.test. */
export function shellWord(word: string): string {
  return /^[\w./@:+-]+$/.test(word) ? word : `'${word.replaceAll("'", "'\\''")}'`;
}

/**
 * Why: DN-e2-7: reviews are not started from the console; the operator copies
 * the exact command, pinned to a runtime and model (MAE-248 honours the pin).
 * What: `maestro --review <doc> [--runtime <r>] [--model <m>]`, shell-quoted.
 * Test: gateText.test reviewCommand cases.
 */
export function reviewCommand(doc: string, runtime: string | null, model: string | null): string {
  const parts = ["maestro", "--review", shellWord(doc)];
  if (runtime) parts.push("--runtime", shellWord(runtime));
  if (model) parts.push("--model", shellWord(model));
  return parts.join(" ");
}

/**
 * Why: the Gates & Review panel lists gates by run, unresolved BLOCKs first
 * (spec §6).
 * What: critic rows grouped by `run_id` in server order (newest run first),
 * then groups holding a BLOCK with no decision moved to the top (stable).
 * Test: gateText.test groupByRun case.
 */
export function groupByRun(rows: GateRow[]): { runId: string; rows: GateRow[] }[] {
  const groups: { runId: string; rows: GateRow[] }[] = [];
  for (const row of rows) {
    if (row.kind !== "critic" || !row.run_id) continue;
    const group = groups.find((g) => g.runId === row.run_id);
    if (group) group.rows.push(row);
    else groups.push({ runId: row.run_id, rows: [row] });
  }
  const open = (g: { rows: GateRow[] }) => g.rows.some((r) => r.result === "BLOCK" && !r.decision);
  return [...groups.filter(open), ...groups.filter((g) => !open(g))];
}

/**
 * Why: B2.1: Run detail's verdict badge opens this run's gates on the Gates &
 * Review screen, on the doc its critic judged.
 * What: `/gates?doc=<first .md gate file>&run=<id>` (no `doc` when no gate
 * names a markdown file; the screen then shows the run's gates on top).
 * Test: gateText.test gatesHref case; RunDetail.test badge link.
 */
export function gatesHref(runId: string, gates: CriticGate[]): string {
  const doc = gates.flatMap((g) => g.files).find((f) => f.toLowerCase().endsWith(".md"));
  const p = new URLSearchParams();
  if (doc) p.set("doc", doc.replace(/^\.\//, ""));
  p.set("run", runId);
  return `/gates?${p.toString()}`;
}
