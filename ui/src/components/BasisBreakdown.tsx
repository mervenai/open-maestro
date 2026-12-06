import { basesOf, COST_BASIS_LABELS, type UsageByBasis } from "../api/usageQueries";
import { fmtCost } from "../lib/format";
import { BASIS_SHORT } from "../lib/usage";
import "./basisBreakdown.css";

/**
 * Why: OQ-e3-6: notional and scripted amounts must never read as billed spend,
 * on Admin › Usage and on the Dashboard alike (critique M4/LOW 11: shared
 * here so the Dashboard does not import the Admin screen).
 * What: one amount per basis with a non-zero total ("$0.73 scripted"), each
 * titled with its legend line; notional and scripted set in italics; "—"
 * when nothing is priced.
 * Test: Usage.test, Dashboard.test (basis labels).
 */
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
