export interface Metric {
  label: string;
  value: string;
}

/**
 * Why: Run detail's tokens in / out / cost / elapsed tick while the run
 * streams; one strip keeps them aligned and tabular.
 * What: the preview's `.metric-strip` as a labelled group; each value is
 * announced with its label (no live region: a ticking clock would chatter).
 * Test: RunDetail.test reads "Tokens in" and its value from the strip.
 */
export function MetricStrip({ metrics, label = "Run metrics" }: { metrics: Metric[]; label?: string }) {
  return (
    <div className="metric-strip" role="group" aria-label={label}>
      {metrics.map((m) => (
        <div key={m.label} data-testid={`metric-${m.label.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`}>
          <div className="kpi-label">{m.label}</div>
          <div className="v">{m.value}</div>
        </div>
      ))}
    </div>
  );
}
