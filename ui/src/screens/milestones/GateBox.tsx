import { useState } from "react";
import { useMilestoneStatus } from "../../api/queries";
import type { Epic, Milestone } from "../../api/types";
import { Button } from "../../ds/Button";
import { CodeChip } from "../../ds/CodeChip";
import { showToast } from "../../ds/toastStore";
import { normalizeSummary, requiredMissing, type MutationProblem } from "../../lib/milestones";
import { useBoardError } from "./useBoardError";

/**
 * Why: design §6 / the preview: "Mark complete" is gated by the same artifact
 * check as `/complete`, and the operator must see why it is unavailable.
 * What: the current milestone's Artifact check box. Missing required globs →
 * Mark complete disabled with the globs as the reason; otherwise enabled and
 * PATCHes `{status:"completed", etag}`. A 409 (artifact or review gate) shows
 * the server's reason and a secondary "Force complete" (`force: true`).
 * Test: Milestones.test — disabled with reason; PATCH body; 409 → Force.
 */
export function GateBox({ epic, milestone, etag }: { epic: Epic; milestone: Milestone; etag?: string }) {
  const status = useMilestoneStatus();
  const onError = useBoardError();
  const [problem, setProblem] = useState<MutationProblem | null>(null);
  const missing = requiredMissing(milestone);
  const advisory = milestone.gate_advisory ?? [];
  const whyId = `gate-why-${epic.id}-${milestone.id}`;

  const complete = (force: boolean) => {
    setProblem(null);
    status.mutate(
      { epicId: epic.id, milestoneId: milestone.id, body: { status: "completed", force, etag } },
      {
        onSuccess: (r) => {
          const pct = normalizeSummary(r.summary).overallPct;
          showToast(`${milestone.name} marked complete · overall ${pct}%`);
        },
        onError: (err) => { setProblem(onError(err)); },
      },
    );
  };

  return (
    <div className={`gate-box${missing.length ? "" : " is-ready"}`} style={{ marginTop: "auto" }}>
      <div className="ms-sec">Artifact check</div>
      {missing.length > 0 ? (
        <>
          <p className="gate-fail">
            {missing.length} required {missing.length === 1 ? "artifact" : "artifacts"} missing:
          </p>
          <ul className="gate-list" id={whyId} aria-label="Missing required artifacts">
            {missing.map((g) => (
              <li key={g}>
                <CodeChip>{g}</CodeChip>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="gate-ok">All required artifacts detected.</p>
      )}
      {advisory.length > 0 && (
        <ul className="gate-list small muted" aria-label="Review advisories">
          {advisory.map((a) => (
            <li key={a}>{a}</li>
          ))}
        </ul>
      )}
      <Button
        variant="primary"
        disabled={missing.length > 0 || status.isPending}
        aria-describedby={missing.length > 0 ? whyId : undefined}
        onClick={() => { complete(false); }}
      >
        {status.isPending ? "Saving…" : "Mark complete"}
      </Button>
      {missing.length > 0 && (
        <p className="small muted" style={{ marginTop: 6 }}>
          Mark complete unlocks when every required artifact exists.
        </p>
      )}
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
            <Button size="sm" disabled={status.isPending} onClick={() => { complete(true); }}>
              Force complete
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
