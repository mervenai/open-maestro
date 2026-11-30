import { statusLabel } from "../lib/milestones";

/**
 * Why: milestone and run statuses share one colour vocabulary
 * (`.status-badge--completed|in_progress|blocked|failed|...`).
 * What: renders a dot + label; `label` overrides the humanized status.
 * Test: status "in_progress" → class status-badge--in_progress, text "in progress".
 */
export function StatusBadge({ status, label }: { status: string; label?: string }) {
  return <span className={`status-badge status-badge--${status}`}>{label ?? statusLabel(status)}</span>;
}
