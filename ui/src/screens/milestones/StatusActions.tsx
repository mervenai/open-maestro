import { useState } from "react";
import { useMilestoneStatus, usePlanWriteInFlight } from "../../api/queries";
import type { Epic, Milestone, MilestoneStatus } from "../../api/types";
import { Button } from "../../ds/Button";
import { CodeChip } from "../../ds/CodeChip";
import { showToast } from "../../ds/toastStore";
import { normalizeSummary, type MutationProblem } from "../../lib/milestones";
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
  const busy = usePlanWriteInFlight();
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
        disabled={busy}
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

interface MarkCompleteProps {
  epic: Epic;
  milestone: Milestone;
  etag?: string;
  /** Missing required artifacts: the button stays disabled (the gate's rule). */
  blocked: boolean;
  /** The id of the element explaining why `blocked`. */
  describedBy?: string;
}

/**
 * Why: DN-e2.1-2 / MAE-275: completing must not imply every exit criterion
 * holds, and MAE-242/AC2: a force-complete needs a reason on the record.
 * What: **Mark complete** opens a sheet listing the exit criteria as a
 * checklist (the board's ticks, live, plus the sheet's own changes, so a
 * tick saved on the board while the sheet is open is not undone); **Confirm
 * complete** PATCHes `{status:"completed", force:false, etag,
 * exit_criteria_met}` and the toast says how many stay unverified. A 409 gate
 * refusal shows the server's reason and a **Reason** field; **Force
 * complete** is enabled once a reason is typed and sends `force:true,
 * reason`.
 * Test: StatusActions.test.tsx; Milestones.test gate cases.
 */
export function MarkComplete({ epic, milestone, etag, blocked, describedBy }: MarkCompleteProps) {
  const status = useMilestoneStatus();
  const busy = usePlanWriteInFlight();
  const onError = useBoardError();
  const [open, setOpen] = useState(false);
  // Only the sheet's own changes; everything else follows the board (review #1).
  const [changes, setChanges] = useState<Record<string, boolean>>({});
  const [problem, setProblem] = useState<MutationProblem | null>(null);
  const [reason, setReason] = useState("");
  const criteria = [...new Set(milestone.exit_criteria)];
  const met = new Set(milestone.exit_criteria_met);
  const ticks = criteria.filter((c) => changes[c] ?? met.has(c));
  const unticked = criteria.length - ticks.length;
  const sheetId = `complete-${epic.id}-${milestone.id}`;

  const toggle = (c: string, on: boolean) => {
    setChanges((t) => ({ ...t, [c]: on }));
  };

  const complete = (force: boolean) => {
    setProblem(null);
    const exit_criteria_met = ticks;
    const body = force
      ? { status: "completed" as const, force, etag, exit_criteria_met, reason: reason.trim() }
      : { status: "completed" as const, force, etag, exit_criteria_met };
    status.mutate(
      { epicId: epic.id, milestoneId: milestone.id, body },
      {
        onSuccess: (r) => {
          const pct = normalizeSummary(r.summary).overallPct;
          const note = unticked ? ` · ${unticked} of ${criteria.length} exit criteria unverified` : "";
          showToast(`${milestone.name} marked complete · overall ${pct}%${note}`);
          setOpen(false);
        },
        onError: (err) => {
          setProblem(onError(err));
        },
      },
    );
  };

  return (
    <>
      <Button
        variant="primary"
        disabled={blocked || busy}
        aria-describedby={blocked ? describedBy : undefined}
        aria-expanded={open}
        aria-controls={open ? sheetId : undefined}
        onClick={() => {
          setChanges({});
          setReason("");
          setProblem(null);
          setOpen(true);
        }}
      >
        Mark complete
      </Button>
      {open && !blocked && (
        <section id={sheetId} className="gate-sheet" aria-label={`Mark ${milestone.name} complete`} style={{ marginTop: 8 }}>
          <div className="ms-sec">Exit criteria verified</div>
          {criteria.length === 0 ? (
            <p className="small muted">None defined.</p>
          ) : (
            <>
              <p className="small muted">Tick only what has been verified; the rest is recorded as unverified.</p>
              <ul className="ms-list" aria-label={`Exit criteria checklist for ${milestone.name}`}>
                {criteria.map((c, i) => (
                  <li key={c}>
                    <input
                      type="checkbox"
                      id={`${sheetId}-${i}`}
                      checked={ticks.includes(c)}
                      onChange={(e) => {
                        toggle(c, e.target.checked);
                      }}
                    />
                    <label htmlFor={`${sheetId}-${i}`}>{c}</label>
                  </li>
                ))}
              </ul>
              <p className="small" role="status">
                {unticked ? `${unticked} of ${criteria.length} exit criteria will be recorded as unverified.` : "Every exit criterion is ticked."}
              </p>
            </>
          )}
          <div className="row" style={{ gap: 6, marginTop: 6 }}>
            <Button
              variant="primary"
              size="sm"
              disabled={busy}
              onClick={() => {
                complete(false);
              }}
            >
              {status.isPending ? "Saving…" : "Confirm complete"}
            </Button>
            <Button
              size="sm"
              disabled={status.isPending}
              onClick={() => {
                setOpen(false);
              }}
            >
              Cancel
            </Button>
          </div>
          {problem && (
            <div role="alert" style={{ marginTop: 8 }}>
              <p className="gate-fail">{problem.message}</p>
              {problem.items.length > 0 && (
                <ul className="gate-list">
                  {problem.items.map((i) => (
                    <li key={i}>
                      <CodeChip>{i}</CodeChip>
                    </li>
                  ))}
                </ul>
              )}
              {problem.forceable && (
                <>
                  <label className="small" htmlFor={`${sheetId}-reason`}>
                    Reason (recorded on the plan)
                  </label>
                  <textarea
                    id={`${sheetId}-reason`}
                    rows={2}
                    value={reason}
                    onChange={(e) => {
                      setReason(e.target.value);
                    }}
                  />
                  <Button
                    size="sm"
                    disabled={busy || !reason.trim()}
                    onClick={() => {
                      complete(true);
                    }}
                  >
                    Force complete
                  </Button>
                </>
              )}
            </div>
          )}
        </section>
      )}
    </>
  );
}
