import { Link } from "react-router";
import type { Epic, Milestone } from "../../api/types";
import { CodeChip } from "../../ds/CodeChip";
import { launchHref, requiredMissing } from "../../lib/milestones";
import { MarkComplete } from "./StatusActions";

/**
 * Why: MAE-242: "N required artifacts missing" with no way forward left the
 * operator stuck; the gate names the prompt that writes each one.
 * What: per missing glob, "Produced by <prompt> · Launch" for every prompt in
 * `artifact_check.producers[glob]` (Launch → `/launch?milestone=<epic>/<ms>&prompt=<id>`,
 * which S1's Launch preselects), or "No playbook prompt writes this".
 * Test: GateBox.test.tsx.
 */
function Producers({ epic, milestone, glob }: { epic: Epic; milestone: Milestone; glob: string }) {
  const ids = milestone.artifact_check?.producers[glob] ?? [];
  if (ids.length === 0) return <div className="small muted">No playbook prompt writes this.</div>;
  return (
    <div className="small">
      Produced by{" "}
      {ids.map((id, i) => (
        <span key={id}>
          {i > 0 && ", "}
          <CodeChip>{id}</CodeChip> ·{" "}
          <Link to={launchHref(epic.id, milestone.id, id)} aria-label={`Launch ${id} to produce ${glob}`}>
            Launch
          </Link>
        </span>
      ))}
    </div>
  );
}

/**
 * Why: design §6 / the preview: "Mark complete" is gated by the same artifact
 * check as `/complete`, and the operator must see why it is unavailable and
 * how to unblock it (MAE-242).
 * What: the current milestone's Artifact check box. Missing required globs,
 * each with its producing prompts and a Launch link → Mark complete disabled
 * with the globs as the reason; otherwise enabled. Completing (the criteria
 * checklist, Force with a reason) is `MarkComplete`.
 * Test: Milestones.test — disabled with reason; GateBox.test — producers.
 */
export function GateBox({ epic, milestone, etag }: { epic: Epic; milestone: Milestone; etag?: string }) {
  const missing = requiredMissing(milestone);
  const advisory = milestone.gate_advisory ?? [];
  const whyId = `gate-why-${epic.id}-${milestone.id}`;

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
                <Producers epic={epic} milestone={milestone} glob={g} />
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
      <MarkComplete epic={epic} milestone={milestone} etag={etag} blocked={missing.length > 0} describedBy={whyId} />
      {missing.length > 0 && (
        <p className="small muted" style={{ marginTop: 6 }}>
          Mark complete unlocks when every required artifact exists.
        </p>
      )}
    </div>
  );
}
