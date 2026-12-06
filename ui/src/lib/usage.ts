import type { COST_BASES, UsageCoverage } from "../api/usageQueries";
import { fmtInt, fmtStamp } from "./format";

/** Short basis names for table cells; `notional` always says it is a login figure (OQ-e3-6). */
export const BASIS_SHORT: Record<(typeof COST_BASES)[number], string> = {
  reported: "reported",
  estimated: "estimated",
  notional: "notional (login)",
  scripted: "scripted",
  unknown: "unknown basis",
};

/** Shared by Admin › Usage and the Dashboard card (critique LOW 8: loading and error are not "empty"). */
export const USAGE_LOADING = "Loading usage…";
export const USAGE_ERROR = "Usage could not be loaded.";

/** Coverage tooltip: what "runs" and "priced" count while a run is still going (QA note c). */
export const COVERAGE_NOTE = "Counts the run records on disk. A run still in progress counts as a run with an unpriced step until it finishes.";

/** Legend line on a demo console (QA note b): every runtime's rows are fixture numbers there. */
export const DEMO_BASIS_NOTE = "demo fixture data: on this demo console every runtime's rows (claude-cli, openai-sdk too) are scripted.";

/**
 * Why: DN-e3.6: the rollup covers only the records on disk (the newest 200),
 * so every figure says what it covers.
 * What: "Over the last N runs since <date>; M unattributed to a milestone."
 * plus the retention note when the store is at its limit (a heuristic: pruning
 * leaves no trace, so older runs "may" be missing) and any unreadable records
 * skipped; "No run records counted yet." for none.
 * Test: usage.test.ts; Usage.test, Dashboard.test (coverage line).
 */
export function coverageText(coverage: UsageCoverage, invalid = 0): string {
  if (coverage.runs === 0) return "No run records counted yet.";
  const runs = `${fmtInt(coverage.runs)} run${coverage.runs === 1 ? "" : "s"}`;
  const parts = [`Over the last ${runs} since ${fmtStamp(coverage.oldest, true)}`];
  if (coverage.unattributed_runs > 0) parts.push(`${fmtInt(coverage.unattributed_runs)} unattributed to a milestone`);
  let text = `${parts.join("; ")}.`;
  if (coverage.truncated) text += ` Only the newest ${fmtInt(coverage.keep)} run records are kept; older runs may not be counted.`;
  if (invalid > 0) text += ` ${fmtInt(invalid)} unreadable record${invalid === 1 ? "" : "s"} skipped.`;
  return text;
}
