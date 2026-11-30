import { useMilestoneStatus } from "../../api/queries";
import type { Epic, Milestone, MilestoneStatus } from "../../api/types";
import { Button } from "../../ds/Button";
import { showToast } from "../../ds/toastStore";
import { useBoardError } from "./useBoardError";

const ACTIONS: Partial<Record<MilestoneStatus, { label: string; done: string }>> = {
  not_started: { label: "Start", done: "started" },
  completed: { label: "Reopen", done: "reopened" },
};

/**
 * Why: MAE-122, move a milestone without editing YAML. Completing goes
 * through the gate box; these are the ungated transitions.
 * What: **Start** on not_started and **Reopen** on completed, both PATCH
 * `{status:"in_progress", etag}`; nothing for other statuses.
 * Test: Milestones.test Start/Reopen case asserts the PATCH URL and body.
 */
export function StatusActions({ epic, milestone, etag }: { epic: Epic; milestone: Milestone; etag?: string }) {
  const status = useMilestoneStatus();
  const onError = useBoardError();
  const action = ACTIONS[milestone.status];
  if (!action) return null;

  function run(done: string) {
    status.mutate(
      { epicId: epic.id, milestoneId: milestone.id, body: { status: "in_progress", etag } },
      {
        onSuccess: () => {
          showToast(`${milestone.name} ${done}`);
        },
        onError,
      },
    );
  }

  return (
    <div className="ms-actions" style={{ marginTop: 6 }}>
      <Button
        size="sm"
        disabled={status.isPending}
        aria-label={`${action.label} ${milestone.name}`}
        onClick={() => {
          run(action.done);
        }}
      >
        {action.label}
      </Button>
    </div>
  );
}
