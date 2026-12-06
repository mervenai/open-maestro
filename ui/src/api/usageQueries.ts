/**
 * Owner: S4 (MAE-296). Query keys and hooks for GET /api/usage.
 * Created empty by S0 (MAE-288) so each e3 slice adds its hooks in its own
 * file and never edits another slice's (plan §3.2).
 */
import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "./client";
import { runKeys } from "./runQueries";
import type { components } from "./schema";

export type UsageRollup = components["schemas"]["UsageRollup"];
export type UsageGroup = components["schemas"]["UsageGroup"];
export type UsageCoverage = components["schemas"]["UsageCoverage"];
export type UsageByBasis = components["schemas"]["UsageByBasis"];
export type UsageGroupBy = UsageRollup["group_by"];

/** The groupings `GET /api/usage` accepts, in the order the Usage screen offers them. */
export const USAGE_GROUP_BYS: readonly UsageGroupBy[] = ["milestone", "agent", "model", "runtime"];

/**
 * Query keys under `runKeys.runs`, so every event that refreshes the runs
 * list (`run.started`, `run.completed`, a reconnect's `reset`; `events.ts`
 * `invalidationsFor`) refreshes the rollups too: a finished run counts at once.
 */
export const usageKeys = {
  all: [...runKeys.runs, "usage"] as const,
  rollup: (groupBy: UsageGroupBy, since: string | null) => [...runKeys.runs, "usage", groupBy, since ?? ""] as const,
};

/**
 * Why: MAE-296: Admin › Usage and the Dashboard show spend per milestone (and
 * agent, model, runtime) from one server-side rollup, with its coverage.
 * What: `GET /api/usage?group_by=&since=` as a `UsageRollup`.
 * Test: Usage.test, Dashboard.test (usage cases); events.test (invalidation).
 */
export function useUsage(groupBy: UsageGroupBy = "milestone", since: string | null = null) {
  const params = new URLSearchParams({ group_by: groupBy });
  if (since) params.set("since", since);
  return useQuery({
    queryKey: usageKeys.rollup(groupBy, since),
    queryFn: ({ signal }) => apiFetch<UsageRollup>(`/api/usage?${params.toString()}`, { signal }),
  });
}

/** The `by_basis` keys, in legend order (DN-e3.6). */
export const COST_BASES = ["reported", "estimated", "notional", "scripted", "unknown"] as const satisfies readonly (keyof UsageByBasis)[];

/** What each cost basis means, for the legend and cell titles (DN-e3.6, OQ-e3-6). */
export const COST_BASIS_LABELS: Record<(typeof COST_BASES)[number], string> = {
  reported: "reported: billed to an API key or cloud account",
  estimated: "estimated: tokens × registry prices",
  notional: "notional (login): a subscription login's list-price figure, not billed per call",
  scripted: "scripted: demo fixture numbers, nothing was spent",
  unknown: "unknown: not recorded (runs before cost bases existed, or a runtime that does not say)",
};

/**
 * Why: OQ-e3-6: notional and scripted amounts must never read as billed spend.
 * What: the bases with a non-zero amount in `byBasis`, in legend order, as
 * `{basis, cost}`. Test: Usage.test (scripted only on the demo fixture).
 */
export function basesOf(byBasis: UsageByBasis): { basis: (typeof COST_BASES)[number]; cost: number }[] {
  return COST_BASES.filter((b) => byBasis[b] > 0).map((basis) => ({ basis, cost: byBasis[basis] }));
}
