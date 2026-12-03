/** The `confirm` key a paused blocking critic asks on (spec §4.2, DN-e2-2). */
export const CRITIC_GATE_KEY = "critic.gate";
/** The toast a newly pending `critic.gate` shows (DN-e2-14). */
export const CRITIC_GATE_TOAST = "A critic gate is waiting for your decision in the Inbox.";

/** Why/What: `"(n) title"` with any earlier `(n) ` prefix replaced; the bare title for 0. Test: Inbox.test title case. */
export function titleWithCount(title: string, count: number): string {
  const base = title.replace(/^\(\d+\)\s+/, "");
  return count > 0 ? `(${String(count)}) ${base}` : base;
}
