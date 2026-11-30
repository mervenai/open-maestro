import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { ApiError } from "../api/client";
import { useAwaitingInput, useSendRulings } from "../api/runQueries";
import { DEFER, type AwaitingBatch } from "../api/runTypes";
import { InteractionCard, type Choice } from "../components/InteractionCard";
import { PendingInteractionCard } from "../components/PendingInteractionCard";
import { RunConflict } from "../components/RunConflict";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { PageHeader } from "../ds/PageHeader";
import { shortId } from "../lib/format";
import { useConsoleStore } from "../state/store";

/**
 * Why: MAE-127: every question is ruled or deferred, then all rulings go back
 * together as the next turn in the same session.
 * What: one InteractionCard per question with local Rule/Defer state; the
 * ruling starts as the agent's recommendation; "Send as next turn" is enabled
 * only when every question has a choice and posts `{batch_id, answers}` with
 * "DEFER" for deferred ones, records what was sent in the store and opens the
 * follow-up run. Keyed by batch id so a new batch starts clean.
 * Test: Inbox.test.
 */
function Questions({ batch }: { batch: AwaitingBatch }) {
  const send = useSendRulings();
  const navigate = useNavigate();
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [rulings, setRulings] = useState<Record<string, string>>({});
  // Deferred, or ruled with a non-empty ruling (an emptied textarea is not a ruling).
  const ready = batch.questions.every((q) => choices[q.id] === "defer" || (choices[q.id] === "rule" && (rulings[q.id] ?? q.recommendation).trim() !== ""));

  const submit = () => {
    const answers = Object.fromEntries(
      batch.questions.map((q) => [q.id, choices[q.id] === "defer" ? DEFER : (rulings[q.id] ?? q.recommendation)]),
    );
    const payload = { batch_id: batch.id, answers };
    send.mutate(payload, {
      onSuccess: (res) => {
        const runId = res.run_id ?? null;
        useConsoleStore.getState().setLastRulings({
          batchId: batch.id,
          runId,
          queuedBehind: res.queued_behind ?? null,
          payload,
          deferred: batch.questions.filter((q) => choices[q.id] === "defer").map((q) => ({ id: q.id, registerId: q.registerId, question: q.question })),
        });
        useConsoleStore.getState().setInboxCount(0);
        if (runId) void navigate(`/runs/${runId}`);
      },
    });
  };

  const source = batch.sourceRunId ? (
    <>
      from run{" "}
      <Link className="mono-text" to={`/runs/${batch.sourceRunId}`}>
        {shortId(batch.sourceRunId)}
      </Link>
    </>
  ) : undefined;

  const stale = send.error instanceof ApiError && send.error.code === "stale_batch";

  return (
    <section aria-label="Kickoff questions">
      {batch.questions.map((q) => (
        <InteractionCard
          key={q.id}
          question={q}
          choice={choices[q.id] ?? null}
          ruling={rulings[q.id] ?? q.recommendation}
          source={source}
          onChoose={(c) => {
            setChoices((s) => ({ ...s, [q.id]: c }));
          }}
          onRulingChange={(t) => {
            setRulings((s) => ({ ...s, [q.id]: t }));
          }}
        />
      ))}
      <div className="row section-gap">
        <span className="small muted" aria-live="polite">
          {ready ? "Ready to send." : "Choose Rule (with a ruling) or Defer for each question."}
        </span>
        <span className="spacer" />
        <Button variant="primary" disabled={!ready || send.isPending} onClick={submit}>
          {send.isPending ? "Sending…" : "Send as next turn"}
        </Button>
      </div>
      {send.isError &&
        (stale ? (
          <p className="err-line" role="alert">
            These questions were replaced by a newer batch. Reload the Inbox before sending.
          </p>
        ) : (
          <p className="section-gap">
            <RunConflict error={send.error} />
          </p>
        ))}
    </section>
  );
}

function SentNotice() {
  const sent = useConsoleStore((s) => s.lastRulings);
  if (!sent) return null;
  return (
    <>
      <div className="notice" role="status">
        Rulings sent as batch <MonoText>{sent.batchId}</MonoText>.{" "}
        {sent.runId ? (
          <>
            Follow-up{" "}
            <Link className="row-link mono-text" to={`/runs/${sent.runId}`}>
              {shortId(sent.runId)}
            </Link>{" "}
            runs in the same session.
          </>
        ) : sent.queuedBehind ? (
          <>
            The follow-up is queued behind run <MonoText>{shortId(sent.queuedBehind)}</MonoText> and starts in the same session when it ends.
          </>
        ) : null}
      </div>
      <details className="section-gap">
        <summary className="small" style={{ cursor: "pointer" }}>
          POST /api/awaiting-input payload
        </summary>
        <pre className="mono-text" style={{ background: "var(--surface-2)", padding: 10, borderRadius: 6, overflowX: "auto" }}>
          {JSON.stringify(sent.payload, null, 2)}
        </pre>
      </details>
    </>
  );
}

/**
 * Why: MAE-127/128: the operator's queue: kickoff questions from
 * `.open-maestro/awaiting-input.yaml` and mid-turn interactions a running
 * turn is blocked on.
 * What: the sent-batch notice (with the collapsible payload), the question
 * cards (or the empty state), mid-turn interaction cards, and the Deferred
 * list from the last batch sent.
 * Test: `Inbox.test.tsx`.
 */
export function Inbox() {
  const awaiting = useAwaitingInput();
  const interactions = useConsoleStore((s) => s.interactions);
  const deferred = useConsoleStore((s) => s.lastRulings?.deferred ?? null);
  const batch = awaiting.data ?? null;

  return (
    <>
      <PageHeader
        title="Inbox"
        sub={
          <>
            Kickoff questions from <CodeChip>.open-maestro/awaiting-input.yaml</CodeChip>. Rulings go back as the next turn in the same session.
          </>
        }
      />
      {!batch && <SentNotice />}
      {interactions.length > 0 && (
        <section className="section-gap" aria-labelledby="mid-turn-title" style={{ marginBottom: 16 }}>
          <h2 id="mid-turn-title" style={{ marginBottom: 10 }}>
            Waiting mid-turn
          </h2>
          {interactions.map((i) => (
            <PendingInteractionCard key={i.id} interaction={i} />
          ))}
        </section>
      )}
      {awaiting.isPending ? (
        <p className="loading">Loading questions…</p>
      ) : batch ? (
        <Questions key={batch.id} batch={batch} />
      ) : (
        interactions.length === 0 && (
          <div className="card section-gap">
            <div className="empty">
              <p>
                <b style={{ color: "var(--ink)" }}>Nothing awaiting action</b>
              </p>
              <p className="small">Questions appear here when a run writes awaiting-input.yaml.</p>
            </div>
          </div>
        )
      )}
      {deferred && deferred.length > 0 && (
        <section className="card section-gap" aria-labelledby="deferred-title">
          <div className="card-title">
            <h2 id="deferred-title">Deferred</h2>
          </div>
          <ul className="list">
            {deferred.map((q) => (
              <li key={q.id}>
                <CodeChip>{q.registerId ?? `#${q.id}`}</CodeChip>
                <span className="grow">{q.question}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
