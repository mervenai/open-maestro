import { errorDetail } from "../api/client";
import { useRestorePlan } from "../api/queries";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";

const PREFIX = "plan_unreadable: ";

/**
 * Why: MAE-228 (qa-003 D-22): an agent wrote an invalid milestones.yaml and
 * every page that reads the plan hung. The server now serves the last good
 * plan with a `plan_unreadable` warning; the operator must see that, and why,
 * and be able to put the last good plan back without a terminal.
 * What: nothing without warnings; else a warning notice (on every page, from
 * the Shell) naming the read error, with "Restore last good plan" posting
 * `POST /api/milestones/restore`; a failed restore is shown inline.
 * Test: PlanWarning.test.tsx (banner on /, /milestones, /launch; restore;
 * failed restore).
 */
export function PlanWarning({ warnings }: { warnings: string[] | undefined }) {
  const restore = useRestorePlan();
  if (!warnings?.length) return null;
  return (
    <div className="notice notice--warn" role="alert" aria-label="Milestone plan unreadable" style={{ marginBottom: 16 }}>
      <p>
        <CodeChip>.open-maestro/milestones.yaml</CodeChip> could not be read, so the console is showing the last good plan.
        Edits are refused until it is restored; restoring keeps the unreadable file as <CodeChip>milestones.yaml.unreadable-&lt;time&gt;</CodeChip>.
      </p>
      <ul className="small">
        {warnings.map((w) => (
          <li key={w}>{w.startsWith(PREFIX) ? w.slice(PREFIX.length) : w}</li>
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
      </div>
      {restore.isError && <p className="small">{errorDetail(restore.error)}</p>}
    </div>
  );
}
