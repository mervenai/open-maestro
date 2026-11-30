/**
 * Why: the Inbox nav item shows how many interactions wait on the operator.
 * What: a pill that lights (teal) when count > 0. The visible digit is
 * aria-hidden and a visually hidden "N pending" joins the parent link's
 * accessible name ("Inbox, 2 pending"); aria-label on a span would be ignored.
 * Test: count=0 → no "is-lit"; count=2 → "is-lit" and text ", 2 pending".
 */
export function CountBadge({ count, label = "pending" }: { count: number; label?: string }) {
  return (
    <span className={count > 0 ? "count-badge is-lit" : "count-badge"}>
      <span aria-hidden="true">{count}</span>
      <span className="visually-hidden">{`, ${count} ${label}`}</span>
    </span>
  );
}
