import { Link } from "react-router";
import { useRun } from "../api/runQueries";
import type { RunStatus } from "../api/runTypes";
import { shortId } from "../lib/format";

/** Follow-up outcomes that leave the source's questions effectively unanswered (DN-e2.1-5 kept). */
const UNANSWERED: ReadonlySet<RunStatus> = new Set<RunStatus>(["cancelled", "failed"]);

/**
 * Why: MAE-272 (DN-e2.1-5): a source run whose questions were answered must
 * say so instead of "awaiting input", on Run detail, Runs and the Gates header;
 * the source stays `completed` when its follow-up is cancelled or fails, so
 * that outcome is shown beside the link (PM decision, e2.1 S3 critique).
 * What: "answered in <run>" linking to the follow-up run, plus " (cancelled)"
 * or " (failed)" from the follow-up's status: `status` when the caller has it
 * (Runs' list), else `GET /api/runs/{by}`; nothing when the record has no
 * `answered_by` (records before S3 included).
 * Test: AnsweredIn.test, Runs.test, RunDetail.followup.test, GatesReview answered case.
 */
export function AnsweredIn({ by, status }: { by: string | null | undefined; status?: RunStatus }) {
  const follow = useRun(by && status === undefined ? by : null);
  if (!by) return null;
  const outcome = status ?? follow.data?.status;
  return (
    <span className="small muted" data-testid="answered-in">
      answered in{" "}
      <Link className="mono-text" to={`/runs/${by}`} title={by}>
        {shortId(by)}
      </Link>
      {outcome && UNANSWERED.has(outcome) ? ` (${outcome})` : null}
    </span>
  );
}
