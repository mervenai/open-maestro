import type { ReactNode } from "react";

export interface KpiCardProps {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  /** 0-100; renders the progress bar under the value. */
  bar?: number;
  /** Text values (milestone names) use the smaller `.kpi-value--text` size. */
  textValue?: boolean;
}

/**
 * Why/What: one KPI tile (`.kpi-card`): uppercase label, large tabular value,
 * optional bar and sub-line. The bar is exposed as a meter to assistive tech.
 * Test: Dashboard test reads label and value text from each card.
 */
export function KpiCard({ label, value, sub, bar, textValue = false }: KpiCardProps) {
  const pct = bar === undefined ? null : Math.max(0, Math.min(100, bar));
  return (
    <div className="kpi-card" data-testid={`kpi-${label.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`}>
      <div className="kpi-label">{label}</div>
      <div className={textValue ? "kpi-value kpi-value--text" : "kpi-value"}>{value}</div>
      {pct !== null && (
        <div className="bar" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
          <span style={{ width: `${pct}%` }} />
        </div>
      )}
      {sub !== undefined && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}
