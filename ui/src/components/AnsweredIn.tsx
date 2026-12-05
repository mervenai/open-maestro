import { Link } from "react-router";
import { shortId } from "../lib/format";

/**
 * Why: MAE-272 (DN-e2.1-5): a source run whose questions were answered must
 * say so instead of "awaiting input", on Run detail, Runs and the Gates header.
 * What: "answered in <run>" linking to the follow-up run; nothing when the
 * record has no `answered_by` (records before S3 included).
 * Test: Runs.test, RunDetail.followup.test, GatesReview answered case.
 */
export function AnsweredIn({ by }: { by: string | null | undefined }) {
  if (!by) return null;
  return (
    <span className="small muted" data-testid="answered-in">
      answered in{" "}
      <Link className="mono-text" to={`/runs/${by}`} title={by}>
        {shortId(by)}
      </Link>
    </span>
  );
}
