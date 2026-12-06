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

/**
 * Why: DN-e3.6: the rollup covers only the records on disk (the newest 200),
 * so every figure says what it covers.
 * What: "Over the last N runs since <date>; M unattributed to a milestone."
 * plus the retention note when the store is full and any unreadable records
 * skipped; "No run records counted yet." for none.
 * Test: usage.test.ts; Usage.test, Dashboard.test (coverage line).
 */
export function coverageText(coverage: UsageCoverage, invalid = 0): string {
  if (coverage.runs === 0) return "No run records counted yet.";
  const runs = `${fmtInt(coverage.runs)} run${coverage.runs === 1 ? "" : "s"}`;
  const parts = [`Over the last ${runs} since ${fmtStamp(coverage.oldest, true)}`];
  if (coverage.unattributed_runs > 0) parts.push(`${fmtInt(coverage.unattributed_runs)} unattributed to a milestone`);
  let text = `${parts.join("; ")}.`;
  if (coverage.truncated) text += ` Only the newest ${fmtInt(coverage.keep)} run records are kept; older runs are not counted.`;
  if (invalid > 0) text += ` ${fmtInt(invalid)} unreadable record${invalid === 1 ? "" : "s"} skipped.`;
  return text;
}
