import { useState, type SyntheticEvent } from "react";
import { Link } from "react-router";
import { useFollowUp } from "../api/followupQueries";
import { Button } from "../ds/Button";
import { shortId } from "../lib/format";
import { RunConflict } from "./RunConflict";

/** OQ-e2.1-5: the label of a follow-up that could not resume the run's session. */
export const SEEDED_LABEL = "new session seeded from this run's result";

/**
 * Why: MAE-213: ask a finished run to save or fix its output without a
 * free-form Ask that names files under `.open-maestro/runs/`.
 * What: a text box and Send on an ended run's detail page →
 * `POST /api/runs/{id}/follow-up`; then a line linking the new run, labelled
 * "continues this run's session" or, when the server `seeded` it,
 * `SEEDED_LABEL`. A 409 shows who holds the run slot. Hidden while the run is
 * live; while its questions are open (`awaiting`), it points to the Inbox
 * instead, so free text never overtakes the rulings in that session.
 * Test: FollowUpBox.test.tsx.
 */
export function FollowUpBox({
  runId,
  live,
  awaiting = false,
}: {
  runId: string;
  live: boolean;
  awaiting?: boolean;
}) {
  const [text, setText] = useState("");
  const send = useFollowUp(runId);
  if (live) return null;
  const onSubmit = (e: SyntheticEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    send.mutate(
      { text: text.trim() },
      {
        onSuccess: () => {
          setText("");
        },
      },
    );
  };
  return (
    <section className="card section-gap" aria-labelledby="followup-title">
      <div className="card-title">
        <h2 id="followup-title">Follow up</h2>
      </div>
      {awaiting ? (
        <p className="small muted">
          Answer this run's questions in the Inbox first:{" "}
          <Link to="/inbox">Inbox</Link>
        </p>
      ) : (
        <form onSubmit={onSubmit}>
          <label className="field" htmlFor="followup-text">
            Ask this run's agent to continue (for example: save the result to a
            file)
          </label>
          <textarea
            id="followup-text"
            rows={3}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
            }}
          />
          <div className="row section-gap">
            <span className="spacer" />
            <Button
              type="submit"
              variant="primary"
              disabled={send.isPending || !text.trim()}
            >
              {send.isPending ? "Sending…" : "Send follow-up"}
            </Button>
          </div>
        </form>
      )}
      {send.isError && (
        <div className="section-gap">
          <RunConflict error={send.error} />
        </div>
      )}
      {send.data && (
        <p
          className="small section-gap"
          role="status"
          aria-label="Follow-up started"
        >
          Follow-up{" "}
          <Link
            className="mono-text"
            to={`/runs/${send.data.run_id}`}
            title={send.data.run_id}
          >
            {shortId(send.data.run_id)}
          </Link>{" "}
          started ·{" "}
          {send.data.seeded ? SEEDED_LABEL : "continues this run's session"}
        </p>
      )}
    </section>
  );
}
