import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { usageKeys, type UsageCoverage } from "../api/usageQueries";
import { invalidationsFor } from "../events";
import { coverageText } from "./usage";

const COVERAGE: UsageCoverage = {
  runs: 11,
  oldest: "2026-11-24T15:07:04Z",
  newest: "2026-12-06T14:46:04Z",
  since: null,
  keep: 200,
  truncated: false,
  unattributed_runs: 1,
};

describe("coverageText (e3 S4, DN-e3.6)", () => {
  it("states runs, the oldest start and the unattributed count", () => {
    expect(coverageText(COVERAGE)).toMatch(/^Over the last 11 runs since 2026-11-2[45]; 1 unattributed to a milestone\.$/);
  });

  it("adds the retention note and skipped records; one run is singular", () => {
    const text = coverageText({ ...COVERAGE, runs: 1, unattributed_runs: 0, truncated: true }, 2);
    expect(text).toMatch(/^Over the last 1 run since \d{4}-\d{2}-\d{2}\. Only the newest 200 run records are kept; older runs may not be counted\. 2 unreadable records skipped\.$/);
  });

  it("says when nothing is counted", () => {
    expect(coverageText({ ...COVERAGE, runs: 0, oldest: null, newest: null })).toBe("No run records counted yet.");
  });
});

describe("usage queries follow the run lifecycle (MAE-296/AC5)", () => {
  it.each(["run.completed", "run.started", "reset"])("%s invalidates every usage rollup", async (event) => {
    const qc = new QueryClient();
    const key = usageKeys.rollup("milestone", null);
    qc.setQueryData(key, { stale: false });
    for (const queryKey of invalidationsFor(event)) await qc.invalidateQueries({ queryKey });
    expect(qc.getQueryState(key)?.isInvalidated).toBe(true);
  });

  it("an unrelated event leaves the rollup alone", async () => {
    const qc = new QueryClient();
    const key = usageKeys.rollup("agent", "2026-12-01");
    qc.setQueryData(key, { stale: false });
    for (const queryKey of invalidationsFor("todo.updated")) await qc.invalidateQueries({ queryKey });
    expect(qc.getQueryState(key)?.isInvalidated).toBe(false);
  });
});
