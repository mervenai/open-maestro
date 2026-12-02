import { errorDetail } from "../api/client";
import { useAcknowledgeExternalPlan, useRestorePlan } from "../api/queries";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";

const PREFIX = "plan_unreadable: ";
// MAE-234 (qa-003 D-25): a valid plan changed outside Maestro (an agent's Edit).
const EXTERNAL_PREFIX = "plan_externally_modified: ";

/**
 * Why: MAE-228 (qa-003 D-22): an agent wrote an invalid milestones.yaml and
 * every page that reads the plan hung. The server now serves the last good
 * plan with a `plan_unreadable` warning; the operator must see that, and why,
 * and be able to put the last good plan back without a terminal.
 * What: nothing without warnings; else a warning notice (on every page, from
 * the Shell) naming the read error, with "Restore last good plan" posting
 * `POST /api/milestones/restore`; a failed restore is shown inline.
 * An externally modified plan (MAE-234) also offers "Keep current plan"
 * (`POST /api/milestones/acknowledge-external`): the warning stays, even after
 * Maestro saves over the edit, until the operator keeps or restores.
 * Test: PlanWarning.test.tsx (banner on /, /milestones, /launch; restore;
 * failed restore; an externally modified plan gets its own wording and Keep).
 */
export function PlanWarning({ warnings }: { warnings: string[] | undefined }) {
  const restore = useRestorePlan();
  const keep = useAcknowledgeExternalPlan();
  if (!warnings?.length) return null;
  const external = !warnings.some((w) => w.startsWith(PREFIX)) && warnings.some((w) => w.startsWith(EXTERNAL_PREFIX));
  return (
    <div
      className="notice notice--warn"
      role="alert"
      aria-label={external ? "Milestone plan changed outside Maestro" : "Milestone plan unreadable"}
      style={{ marginBottom: 16 }}
    >
      {external ? (
        <p>
          <CodeChip>.open-maestro/milestones.yaml</CodeChip> was changed outside Maestro, not through the milestone commands. It
          still validates, so the console shows it as is. Keep it, or restore the plan from before the change; a Maestro save in
          the meantime keeps the changed file as <CodeChip>milestones.yaml.external-&lt;time&gt;</CodeChip>.
        </p>
      ) : (
        <p>
          <CodeChip>.open-maestro/milestones.yaml</CodeChip> could not be read, so the console is showing the last good plan.
          Edits are refused until it is restored; restoring keeps the unreadable file as <CodeChip>milestones.yaml.unreadable-&lt;time&gt;</CodeChip>.
        </p>
      )}
      <ul className="small">
        {warnings.map((w) => (
          <li key={w}>
            {w.startsWith(PREFIX) ? w.slice(PREFIX.length) : w.startsWith(EXTERNAL_PREFIX) ? w.slice(EXTERNAL_PREFIX.length) : w}
          </li>
        ))}
      </ul>
      <div className="row" style={{ marginTop: 8 }}>
        <Button
          size="sm"
          disabled={restore.isPending}
          onClick={() => {
            restore.mutate();
          }}
        >
          {restore.isPending ? "Restoring…" : "Restore last good plan"}
        </Button>
        {external && (
          <Button
            size="sm"
            disabled={keep.isPending || restore.isPending}
            onClick={() => {
              keep.mutate();
            }}
          >
            {keep.isPending ? "Keeping…" : "Keep current plan"}
          </Button>
        )}
      </div>
      {restore.isError && <p className="small">{errorDetail(restore.error)}</p>}
      {keep.isError && <p className="small">{errorDetail(keep.error)}</p>}
    </div>
  );
}
