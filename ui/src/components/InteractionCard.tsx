import type { ReactNode } from "react";
import type { AwaitedQuestion } from "../api/runTypes";
import { CodeChip } from "../ds/CodeChip";

export type Choice = "rule" | "defer";

export interface InteractionCardProps {
  question: AwaitedQuestion;
  choice: Choice | null;
  ruling: string;
  source?: ReactNode;
  onChoose: (choice: Choice) => void;
  onRulingChange: (text: string) => void;
}

/**
 * Why: MAE-127: each kickoff question is ruled on or deferred, with the
 * agent's recommendation one click away.
 * What: the preview's `.interaction-card`: "#id", register id, question,
 * "Agent recommends", "What it blocks", a Rule/Defer segmented control
 * (aria-pressed buttons in a labelled group) and, once Rule is chosen, a
 * ruling textarea (prefilled by the parent with the recommendation).
 * Test: Inbox.test chooses Rule/Defer and edits the ruling.
 */
export function InteractionCard({ question: q, choice, ruling, source, onChoose, onRulingChange }: InteractionCardProps) {
  const qid = `q-${q.id}`;
  return (
    <article className="interaction-card" aria-labelledby={qid}>
      <div className="row">
        <CodeChip>#{q.id}</CodeChip>
        {q.registerId && <CodeChip>{q.registerId}</CodeChip>}
        {source && <span className="small muted">{source}</span>}
      </div>
      <p className="q" id={qid}>
        {q.question}
      </p>
      {q.recommendation && (
        <div className="reco">
          <b>Agent recommends:</b> {q.recommendation}
        </div>
      )}
      {q.blocks && (
        <p className="small ink-2" style={{ margin: "8px 0 10px" }}>
          <b>What it blocks:</b> {q.blocks}
        </p>
      )}
      <div className="seg" role="group" aria-label={`Decision for question ${q.id}`}>
        <button
          type="button"
          aria-pressed={choice === "rule"}
          onClick={() => {
            onChoose("rule");
          }}
        >
          Rule
        </button>
        <button
          type="button"
          aria-pressed={choice === "defer"}
          onClick={() => {
            onChoose("defer");
          }}
        >
          Defer
        </button>
      </div>
      {choice === "rule" && (
        <div className="field-row" style={{ marginTop: 10 }}>
          <label className="field" htmlFor={`rt-${q.id}`}>
            Your ruling
          </label>
          <textarea
            id={`rt-${q.id}`}
            value={ruling}
            onChange={(e) => {
              onRulingChange(e.target.value);
            }}
          />
        </div>
      )}
      {choice === "defer" && (
        <p className="small muted" style={{ marginTop: 8 }}>
          Sent as DEFER; the item stays open in the blueprint.
        </p>
      )}
    </article>
  );
}
