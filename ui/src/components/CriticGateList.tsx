import { useState, type ReactNode, type SyntheticEvent } from "react";
import { ApiError } from "../api/client";
import { useCriticDecision } from "../api/runQueries";
import type { CriticDecision, CriticDecisionBody, CriticGate } from "../api/runTypes";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { StatusBadge } from "../ds/StatusBadge";
import { fmtWhen } from "../lib/format";
import { verdictStatus } from "../lib/runs";

/** "step 1/2 · engineer", "turn · research", "swarm". */
function where(gate: CriticGate): string {
  const scope = gate.step != null ? `step ${gate.step}${gate.total != null ? `/${gate.total}` : ""}` : gate.scope;
  return [scope, gate.step_agent].filter(Boolean).join(" · ");
}

/**
 * Why: MAE-132/AC3 (e2 B1.3): a gate's decisions say who decided, when, where
 * and why.
 * What: one line per decision, oldest first: the word, `decided_by`, the
 * surface and the time, then the note. Nothing for no decisions.
 */
function DecisionList({ n, decisions }: { n: number; decisions: CriticDecision[] }) {
  if (decisions.length === 0) return null;
  return (
    <ul aria-label={`Decisions on critic gate ${n}`} style={{ margin: "4px 0 0", paddingLeft: 18 }}>
      {decisions.map((d, i) => (
        <li key={`${String(i)}-${d.at}`} className="small">
          <b>{d.decision}</b> <span className="muted">· {d.decided_by} · {d.surface} · {fmtWhen(d.at)}</span>
          {d.note && <> — {d.note}</>}
        </li>
      ))}
    </ul>
  );
}

/**
 * Why: MAE-132/AC3 (e2 B1.3): an ended run's gate can be acknowledged or
 * overridden with an optional note; the Gates & Review screen proper is B2.
 * What: a note field and Acknowledge / Override buttons; on success the run
 * refetches (the new decision is listed) and the note clears. A refusal
 * (409 `run_in_progress`, 404) shows its code. An override of a BLOCK on an
 * ended run changes nothing else (OQ-e2-2): it is recorded only.
 */
function DecisionForm({ runId, n, verdict }: { runId: string; n: number; verdict: string }) {
  const [note, setNote] = useState("");
  const decide = useCriticDecision(runId);
  const send = (decision: CriticDecisionBody["decision"]) => {
    decide.mutate(
      { n, decision, note: note.trim() || null },
      {
        onSuccess: () => {
          setNote("");
        },
      },
    );
  };
  const submit = (e: SyntheticEvent) => {
    e.preventDefault();
    send("acknowledged");
  };
  return (
    <form className="row small" aria-label={`Decide on critic gate ${n}`} style={{ gap: 6, flexWrap: "wrap", marginTop: 6 }} onSubmit={submit}>
      <input
        aria-label={`Note for critic gate ${n}`}
        placeholder="Note (optional)"
        maxLength={2000}
        value={note}
        onChange={(e) => {
          setNote(e.target.value);
        }}
      />
      <Button size="sm" type="submit" disabled={decide.isPending}>
        Acknowledge
      </Button>
      <Button
        size="sm"
        variant="danger"
        disabled={decide.isPending}
        onClick={() => {
          send("overridden");
        }}
      >
        Override
      </Button>
      {verdict === "BLOCK" && <span className="small muted">Override is recorded only; no effect on the milestone.</span>}
      {decide.isError && (
        <span className="err-line" role="alert">
          Decision refused: {decide.error instanceof ApiError ? (decide.error.code ?? `HTTP ${String(decide.error.status)}`) : "request failed"}
        </span>
      )}
    </form>
  );
}

/**
 * Why: MAE-132/AC1 (e2 B1.2): a run's critic gates must show their findings
 * and affected files; MAE-132/AC3 (B1.3): and their recorded decisions, with
 * Acknowledge / Override on an ended run. The full Gates & Review screen
 * comes in B2.
 * What: one list item per gate (in run order): verdict badge, critic, where it
 * ran (scope or step n/N, step agent), mode, files, every finding (`loc` in
 * mono, then the text) and the decisions; with `runId` and `canDecide` (the
 * run has ended; the server refuses a live run with 409) a decision form.
 * Renders nothing for no gates. `extra` adds chips to a gate's heading row
 * (the Gates & Review screen's `current` chip, e2 B2).
 * Test: RunDetail.test "lists each critic gate with its findings and files",
 * "records an acknowledge with a note on an ended run's gate"; GatesReview.test.
 */
export function CriticGateList({
  gates,
  runId,
  canDecide = false,
  extra,
}: {
  gates: CriticGate[];
  runId?: string;
  canDecide?: boolean;
  extra?: (gate: CriticGate) => ReactNode;
}) {
  if (gates.length === 0) return null;
  return (
    <ol className="list critic-gates" aria-label="Critic gates">
      {gates.map((gate) => (
        <li key={gate.n} aria-label={`Critic gate ${gate.n}`} style={{ display: "block", padding: "6px 0" }}>
          <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
            <StatusBadge status={verdictStatus(gate.verdict)} label={gate.verdict} />
            <b>{gate.critic}</b>
            <span className="small muted">{where(gate)}</span>
            <span className="small muted">{gate.mode}</span>
            {extra?.(gate)}
          </div>
          {gate.files.length > 0 && (
            <div className="row small" style={{ gap: 4, flexWrap: "wrap", marginTop: 4 }}>
              {gate.files.map((f, i) => (
                <CodeChip key={`${String(i)}-${f}`}>{f}</CodeChip>
              ))}
            </div>
          )}
          {gate.findings.length > 0 ? (
            <ul aria-label={`Findings of critic gate ${gate.n}`} style={{ margin: "4px 0 0", paddingLeft: 18 }}>
              {gate.findings.map((finding, i) => (
                <li key={i} className="small">
                  {finding.loc && <MonoText>{finding.loc}</MonoText>} {finding.text}
                </li>
              ))}
            </ul>
          ) : (
            <p className="small muted" style={{ margin: "4px 0 0" }}>
              No findings.
            </p>
          )}
          <DecisionList n={gate.n} decisions={gate.decisions ?? []} />
          {runId && canDecide && <DecisionForm runId={runId} n={gate.n} verdict={gate.verdict} />}
        </li>
      ))}
    </ol>
  );
}
