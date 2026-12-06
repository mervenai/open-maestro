import { useState } from "react";
import {
  basesOf,
  COST_BASES,
  COST_BASIS_LABELS,
  USAGE_GROUP_BYS,
  useUsage,
  type UsageByBasis,
  type UsageGroup,
  type UsageGroupBy,
} from "../../api/usageQueries";
import { DataTable, type Column } from "../../ds/DataTable";
import { MonoText } from "../../ds/MonoText";
import { fmtCost, fmtInt } from "../../lib/format";
import { BASIS_SHORT, coverageText } from "../../lib/usage";
import { AdminEmpty, AdminTab } from "./AdminLayout";

const GROUP_LABELS: Record<UsageGroupBy, string> = { milestone: "Milestone", agent: "Agent", model: "Model", runtime: "Runtime" };

/** Why/What: one group's spend split by basis ("$0.73 scripted"), notional and scripted named. Test: Usage.test. */
export function BasisBreakdown({ byBasis }: { byBasis: UsageByBasis }) {
  const parts = basesOf(byBasis);
  if (parts.length === 0) return <span className="muted">—</span>;
  return (
    <span className="basis-list">
      {parts.map(({ basis, cost }, i) => (
        <span key={basis} className={`basis is-${basis}`} title={COST_BASIS_LABELS[basis]}>
          {i > 0 && " · "}
          {fmtCost(cost)} {BASIS_SHORT[basis]}
        </span>
      ))}
    </span>
  );
}

const COLUMNS: Column<UsageGroup>[] = [
  { key: "label", header: "Group", cell: (g) => <span className={g.key === "unattributed" ? "muted" : undefined}>{g.label}</span> },
  { key: "runs", header: "Runs", numeric: true, cell: (g) => fmtInt(g.runs) },
  { key: "in", header: "Tokens in", numeric: true, cell: (g) => fmtInt(g.tokens_in) },
  { key: "out", header: "Tokens out", numeric: true, cell: (g) => fmtInt(g.tokens_out) },
  { key: "cost", header: "Cost", numeric: true, cell: (g) => fmtCost(g.cost) },
  { key: "priced", header: "Priced", numeric: true, cell: (g) => `${fmtInt(g.priced)} of ${fmtInt(g.priced + g.unpriced)}` },
  { key: "basis", header: "Cost basis", cell: (g) => <BasisBreakdown byBasis={g.by_basis} /> },
];

/**
 * Why: MAE-296/AC3 (MAE-136 AC3): where the money goes, per milestone, agent,
 * model or runtime, and how complete and how real the numbers are.
 * What: a group-by select driving `GET /api/usage`, the coverage line, a
 * table (runs, tokens, cost, "n of m priced" steps, cost by basis) and the
 * basis legend; notional and scripted amounts are labelled as such.
 * Owner: S4 (replaces the S0 stub).
 * Test: `Usage.test.tsx`; e2e `admin-usage.spec.ts`.
 */
export function Usage() {
  const [groupBy, setGroupBy] = useState<UsageGroupBy>("milestone");
  const usage = useUsage(groupBy);
  const data = usage.data;
  return (
    <AdminTab title="Usage">
      <div className="row" style={{ marginBottom: 8 }}>
        <label className="field">
          Group by
          <select
            value={groupBy}
            onChange={(e) => {
              setGroupBy(e.target.value as UsageGroupBy);
            }}
          >
            {USAGE_GROUP_BYS.map((g) => (
              <option key={g} value={g}>
                {GROUP_LABELS[g]}
              </option>
            ))}
          </select>
        </label>
      </div>
      {usage.isError ? (
        <AdminEmpty>Usage could not be loaded.</AdminEmpty>
      ) : !data ? (
        <AdminEmpty>Loading usage…</AdminEmpty>
      ) : (
        <>
          <p className="small ink-2" role="note" aria-label="Coverage">
            {coverageText(data.coverage, data.invalid_records)}
          </p>
          <DataTable
            caption={`Spend by ${groupBy}`}
            columns={COLUMNS}
            rows={data.groups}
            rowKey={(g) => g.key}
            empty="No run records yet. Spend appears here once turns run."
          />
          {data.groups.length > 0 && (
            <p className="small section-gap">
              Total <b className="tabular">{fmtCost(data.totals.cost)}</b> over {fmtInt(data.totals.runs)} runs:{" "}
              <BasisBreakdown byBasis={data.totals.by_basis} />
            </p>
          )}
          <ul className="small muted section-gap" aria-label="Cost basis legend">
            {COST_BASES.map((b) => (
              <li key={b}>{COST_BASIS_LABELS[b]}</li>
            ))}
          </ul>
          <p className="small muted">
            Summed per step from <MonoText>.open-maestro/runs/</MonoText>. Display only; no budget is enforced.
          </p>
        </>
      )}
    </AdminTab>
  );
}
