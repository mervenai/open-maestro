import type { ReactNode } from "react";

/** Why/What: responsive KPI grid (`.kpi-row`), labelled as a group. Test: Dashboard test queries it by its label. */
export function KpiRow({ children, label = "Key figures", id }: { children: ReactNode; label?: string; id?: string }) {
  return (
    <div className="kpi-row" id={id} role="group" aria-label={label}>
      {children}
    </div>
  );
}
