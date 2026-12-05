import { useEffect } from "react";
import { Link, useParams } from "react-router";
import { ApiError } from "../api/client";
import { useCancelRun, useRun, useRunEvents } from "../api/runQueries";
import type { RunDetailRecord, RunStatus, RunStep } from "../api/runTypes";
import { AnsweredIn } from "../components/AnsweredIn";
import { CriticGateList } from "../components/CriticGateList";
import { FollowUpBox } from "../components/FollowUpBox";
import { LogStream } from "../components/LogStream";
import { MetricStrip } from "../components/MetricStrip";
import { PendingInteractionCard } from "../components/PendingInteractionCard";
import { ResetSessionAction } from "../components/ResetSession";
import { buttonClass } from "../ds/buttonClass";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { DataTable, type Column } from "../ds/DataTable";
import { MonoText } from "../ds/MonoText";
import { PageHeader } from "../ds/PageHeader";
import { StatusBadge } from "../ds/StatusBadge";
import { artifactDiffHref } from "../lib/diff";
import { parseFrame, type EventFrame, type LogLine } from "../lib/events";
import { elapsedSeconds, fmtClock, fmtCost, fmtDur, fmtInt, fmtWhen, promptTitle, shortId } from "../lib/format";
import { isLive, shownUsage, verdictStatus } from "../lib/runs";
import { useNow } from "../lib/useNow";
import { useConsoleStore, type RunLive } from "../state/store";
import { gatesHref } from "./gates/gateText";

/**
 * Why: the record lags the stream: `run.completed` arrives before the
 * refetched record, and a Cancel is pending until the server confirms.
 * What: the status to show and its badge label: the record's, unless the
 * live stream already finished the run, or a cancel was accepted while the
 * record still says running ("cancelling").
 * Test: RunDetail.test cancel case sees "cancelling" then "cancelled".
 */
function displayStatus(rec: RunDetailRecord, live: RunLive | undefined, cancelling: boolean): { status: RunStatus; label?: string } {
  const status = isLive(rec.status) && live?.status ? live.status : rec.status;
  if (cancelling && isLive(status)) return { status: "cancelled", label: "cancelling" };
  return { status };
}

/**
 * Why: MAE-200: a chained run must show what every step ran on and spent,
 * not just the record's top-level runtime (qa-003 D-1, D-7); MAE-225/227: a
 * handoff or reviewed run lists its calls too, and must not read as a chain.
 * What: a table of steps and counted passes (agent, with "(handoff)" on a
 * read-only analysis call, runtime/model, tokens, cost, verdict), captioned
 * "Chain steps" for a chained run and "Calls" otherwise; nothing without rows.
 * Test: RunDetail.test "chained run lists its steps", "a handoff run lists its calls".
 */
const STEP_COLUMNS: Column<RunStep>[] = [
  { key: "index", header: "#", numeric: true, cell: (s) => s.index },
  { key: "agent", header: "Agent", cell: (s) => (s.agent ? `${s.agent}${s.handoff ? " (handoff)" : ""}` : "—") },
  { key: "where", header: "Runtime / model", cell: (s) => <MonoText>{[s.runtime, s.model].filter(Boolean).join("/") || "—"}</MonoText> },
  { key: "tokens", header: "Tokens in / out", numeric: true, cell: (s) => `${fmtInt(s.tokens?.input ?? null)} / ${fmtInt(s.tokens?.output ?? null)}` },
  { key: "cost", header: "Cost", numeric: true, cell: (s) => fmtCost(s.cost) },
  { key: "verdict", header: "Verdict", cell: (s) => s.verdict ?? (s.is_error ? "error" : "—") },
];

/**
 * Why: records written before MAE-227 have no `chained` field, so a real chain
 * would be captioned "Calls" (review follow-up).
 * What: `chained` when the record says; otherwise true when it has more than one
 * step, none a handoff analysis call (MAE-225) and none an auto deep-review
 * persona row (`review.<persona>`, which follows a single agent's row).
 * Test: RunDetail.test "an older record without `chained` reads as a chain".
 */
function isChained(rec: Pick<RunDetailRecord, "chained" | "steps">): boolean {
  if (rec.chained !== undefined) return rec.chained;
  const steps = rec.steps ?? [];
  return steps.length > 1 && !steps.some((s) => s.handoff || s.agent?.startsWith("review."));
}

/**
 * Why: MAE-244 (D-34): squeezed into the record's value column, the table's
 * Tokens and Cost columns were clipped at 1280 px.
 * What: the steps table in its own `.steps-scroll` container (`overflow-x: auto`,
 * visible scrollbar); the caller gives it a full-width `.kv-wide` row.
 * Test: RunDetail.test "the steps table scrolls sideways in its own full-width row".
 */
function StepsTable({ steps, chained }: { steps: RunStep[]; chained: boolean }) {
  return (
    <div className="steps-scroll">
      <DataTable caption={chained ? "Chain steps" : "Calls"} columns={STEP_COLUMNS} rows={steps} rowKey={(s) => String(s.index)} />
    </div>
  );
}

function RunRecordPanel({ rec, status }: { rec: RunDetailRecord; status: RunStatus }) {
  const running = isLive(status);
  return (
    <section className="card" aria-labelledby="rec-title">
      <div className="card-title">
        <h2 id="rec-title">Run record</h2>
      </div>
      <dl className="kv">
        <dt>Agent</dt>
        <dd>{rec.agent ?? "—"}</dd>
        <dt>Model</dt>
        <dd className="mono-text">{rec.model ?? "—"}</dd>
        <dt>Runtime</dt>
        <dd className="mono-text">{rec.runtime ?? "—"}</dd>
        {((rec.models_seen?.length ?? 0) > 0 || rec.subagent_models === "unknown") && (
          <>
            <dt>Models seen</dt>
            <dd className="mono-text" data-testid="run-models-seen">
              {[...(rec.models_seen ?? []), ...(rec.subagent_models === "unknown" ? ["subagents: unknown"] : [])].join(", ")}
            </dd>
          </>
        )}
        {rec.runtime_mismatch && (
          <>
            <dt>Runtime mismatch</dt>
            <dd className="err-line" role="alert">
              Some steps ran off the pinned runtime or model; see Steps, Models seen and the notices.
            </dd>
          </>
        )}
        {rec.mixed_runtimes && !rec.runtime_mismatch && (
          <>
            <dt>Runtimes</dt>
            <dd className="muted" data-testid="run-mixed-runtimes">
              Unpinned: steps were cost-selected onto several runtimes; see Steps.
            </dd>
          </>
        )}
        {rec.model_swapped && (
          <>
            <dt>Model swapped</dt>
            <dd>A quota fallback replaced the model mid-turn; Model shows the replacement.</dd>
          </>
        )}
        {(rec.steps?.length ?? 0) > 0 && (
          <>
            <dt className="kv-wide">{isChained(rec) ? "Steps" : "Calls"}</dt>
            <dd className="kv-wide">
              <StepsTable steps={rec.steps ?? []} chained={isChained(rec)} />
            </dd>
          </>
        )}
        {(rec.critic_gates?.length ?? 0) > 0 && (
          <>
            <dt className="kv-wide">Critic gates</dt>
            <dd className="kv-wide">
              <CriticGateList gates={rec.critic_gates ?? []} runId={rec.id} canDecide={!isLive(rec.status)} />
            </dd>
          </>
        )}
        <dt>Permission mode</dt>
        <dd>auto</dd>
        <dt>Surface</dt>
        <dd>{rec.surface}</dd>
        <dt>Session</dt>
        <dd className="mono-text" data-testid="run-session">{rec.session_id ?? "—"}</dd>
        <dt>Started</dt>
        <dd>{fmtWhen(rec.started)}</dd>
        {rec.ended && (
          <>
            <dt>Ended</dt>
            <dd>{fmtWhen(rec.ended)}</dd>
          </>
        )}
        {rec.epic_id && rec.milestone_id && (
          <>
            <dt>Artifacts</dt>
            <dd>
              <Link to={artifactDiffHref(rec.epic_id, rec.milestone_id, rec.git_head ? rec.id : undefined)}>{rec.git_head ? "Diff since this run" : "Milestone diff"}</Link>
            </dd>
          </>
        )}
        <dt>Critic verdict</dt>
        <dd data-testid="run-critic-verdict">
          {rec.critic_verdict && (rec.critic_gates?.length ?? 0) > 0 ? (
            <Link to={gatesHref(rec.id, rec.critic_gates ?? [])} title="Open this run's critic gates on Gates & Review">
              <StatusBadge status={verdictStatus(rec.critic_verdict)} label={rec.critic_verdict} />
            </Link>
          ) : rec.critic_verdict ? (
            <StatusBadge status={verdictStatus(rec.critic_verdict)} label={rec.critic_verdict} />
          ) : (
            <span className="muted">{running ? "pending" : "none"}</span>
          )}
        </dd>
        <dt>Permission denials</dt>
        <dd>
          {rec.permission_denials.length === 0 ? (
            "none"
          ) : (
            <ul className="list" aria-label="Permission denials">
              {rec.permission_denials.map((d, i) => (
                <li key={i} style={{ padding: "4px 0" }}>
                  <CodeChip>{d.tool}</CodeChip>
                  <span className="grow mono-text small">{d.input_summary}</span>
                </li>
              ))}
            </ul>
          )}
        </dd>
        {rec.artifact_warning && (
          <>
            <dt>Artifact warning</dt>
            <dd className="err-line">{rec.artifact_warning}</dd>
          </>
        )}
        {rec.awaiting > 0 && (
          <>
            <dt>Awaiting input</dt>
            <dd>
              {rec.awaiting} {rec.awaiting === 1 ? "question" : "questions"} ·{" "}
              <Link className="row-link" style={{ color: "var(--teal-ink)" }} to="/inbox">
                Open Inbox
              </Link>
            </dd>
          </>
        )}
        {rec.answered_by && (
          <>
            <dt>Questions</dt>
            <dd data-testid="run-answered">
              {rec.answered_count ?? 0} {rec.answered_count === 1 ? "question" : "questions"} · <AnsweredIn by={rec.answered_by} />
            </dd>
          </>
        )}
        {rec.dry_run && (
          <>
            <dt>Dry run</dt>
            <dd>yes · no model call, no session saved</dd>
          </>
        )}
        {rec.error && (
          <>
            <dt>Error</dt>
            <dd className="err-line">{rec.error}</dd>
            {status === "failed" && rec.surface === "ui" && <dd><ResetSessionAction /></dd>}
          </>
        )}
      </dl>
    </section>
  );
}

/**
 * Why: MAE-191 review: a pin swap or a pinned-runtime failure was one warn
 * line in a busy log; the operator must not miss it.
 * What: the run's warning/error notices, deduplicated: the record's
 * `notices` plus `notice` lines already in the (persisted + live) log.
 * Test: RunDetail.test "a warning notice shows a persistent banner".
 */
function runNotices(rec: RunDetailRecord, lines: LogLine[]): string[] {
  const live = lines.filter((l) => l.name === "notice" && (l.kind === "warn" || l.kind === "crit")).map((l) => l.msg);
  return [...new Set([...(rec.notices ?? []), ...live])];
}

/**
 * Why: MAE-125/126/129: audit one run (prompt, result, event log, tokens,
 * cost, critic verdict, permission denials) and watch or cancel a live one.
 * What: header (mono run id, Cancel while running, All runs), status pill +
 * prompt chip + title, the ticking MetricStrip, mid-turn interaction cards
 * for this run, the LogStream (persisted `/events` merged with live SSE
 * lines from the store), the Run record panel and the Result panel.
 * Test: `RunDetail.test.tsx`.
 */
function RunDetailView({ id }: { id: string }) {
  const run = useRun(id);
  const events = useRunEvents(id);
  const live = useConsoleStore((s) => s.runs[id]);
  const allInteractions = useConsoleStore((s) => s.interactions);
  const cancel = useCancelRun(id);

  useEffect(() => {
    if (!events.data) return;
    const frames = events.data.map((raw) => parseFrame(raw)).filter((f): f is EventFrame => f !== null);
    useConsoleStore.getState().seedRunEvents(id, frames);
  }, [events.data, id]);

  const rec = run.data;
  const { status, label } = rec ? displayStatus(rec, live, cancel.isSuccess) : { status: "running" as RunStatus, label: undefined };
  const running = isLive(status);
  const now = useNow(running);

  if (run.isPending) return <p className="loading">Loading run…</p>;
  if (run.isError || !rec) {
    const unknown = run.error instanceof ApiError && run.error.status === 404;
    return (
      <>
        <PageHeader title="Run detail" sub={<MonoText>{id}</MonoText>} />
        <div className="notice notice--warn" role="alert">
          {unknown ? "No run record with this id." : "Could not load the run record."} <Link to="/runs">All runs</Link>
        </div>
      </>
    );
  }

  const usage = shownUsage(rec, live?.usage, running);
  const elapsed = running ? fmtClock(elapsedSeconds(rec.started, null, now)) : fmtDur(elapsedSeconds(rec.started, rec.ended ?? rec.started));
  const lines = live?.lines ?? [];
  const interactions = allInteractions.filter((i) => i.runId === id);
  const result = rec.result_text ?? rec.result_excerpt;
  const title = promptTitle(rec.prompt) || (rec.prompt_id ?? "Free-form request");
  const notices = runNotices(rec, lines);

  return (
    <>
      <PageHeader
        title="Run detail"
        sub={<MonoText>{rec.id}</MonoText>}
        actions={
          <>
            {running && !cancel.isSuccess && (
              <Button variant="danger" onClick={() => { cancel.mutate(); }} disabled={cancel.isPending}>
                {cancel.isPending ? "Cancelling…" : "Cancel run"}
              </Button>
            )}
            <Link className={buttonClass()} to="/runs">
              All runs
            </Link>
          </>
        }
      />
      <div className="row" style={{ marginBottom: 12 }}>
        <span role="status" aria-label={`Status: ${label ?? status.replace("_", " ")}`}>
          <StatusBadge status={status} label={label} />
        </span>
        <CodeChip>{rec.prompt_id ?? "free-form"}</CodeChip>
        <b>{title}</b>
      </div>
      {cancel.isError && (
        <p className="err-line" role="alert" style={{ marginBottom: 12 }}>
          Cancel refused: {cancel.error instanceof ApiError ? (cancel.error.code ?? `HTTP ${cancel.error.status}`) : "request failed"} (the run is no longer active).
        </p>
      )}
      {notices.length > 0 && (
        <div className="notice notice--warn" role="alert" aria-label="Run notices" style={{ marginBottom: 12 }}>
          {notices.map((n) => (
            <div key={n}>{n}</div>
          ))}
        </div>
      )}
      <MetricStrip
        metrics={[
          { label: "Tokens in", value: usage.tokensIn },
          { label: "Tokens out", value: usage.tokensOut },
          { label: "Cost", value: usage.cost },
          { label: running ? "Elapsed" : "Duration", value: elapsed },
        ]}
      />
      {interactions.length > 0 && (
        <section className="section-gap" style={{ marginBottom: 16 }} aria-label="Waiting for your answer">
          {interactions.map((i) => (
            <PendingInteractionCard key={i.id} interaction={i} showRun={false} />
          ))}
        </section>
      )}
      <section className="card" aria-labelledby="log-title">
        <div className="card-title">
          <h2 id="log-title">Live log</h2>
          <span className="spacer" />
          <span className="small muted">{running ? `SSE /api/events · run ${shortId(rec.id)}` : `${rec.id}.ndjson`}</span>
        </div>
        <LogStream lines={lines} label="Run event log" emptyText={running ? "waiting for first event…" : events.isPending ? "loading the event log…" : "No events were recorded for this run."} />
      </section>
      <div className="grid-2 section-gap">
        <RunRecordPanel rec={rec} status={status} />
        <section className="card" aria-labelledby="result-title">
          <div className="card-title">
            <h2 id="result-title">Result</h2>
          </div>
          {result ? (
            <p style={{ whiteSpace: "pre-wrap" }}>{result}</p>
          ) : (
            <p className="muted">{running ? "Streaming… the result appears when runtime.completed arrives." : "No result."}</p>
          )}
          {rec.prompt && (
            <details className="section-gap">
              <summary className="small" style={{ cursor: "pointer" }}>
                Prompt
              </summary>
              <pre className="mono-text" style={{ whiteSpace: "pre-wrap", background: "var(--surface-2)", padding: 10, borderRadius: 6, marginTop: 8 }}>
                {rec.prompt}
              </pre>
            </details>
          )}
        </section>
      </div>
      <FollowUpBox runId={rec.id} live={running} awaiting={status === "awaiting_input"} />
    </>
  );
}

/**
 * Why: react-router keeps the element mounted when only `:id` changes (e.g.
 * clicking the lock pill on another run's page); cancel state, the log's
 * scroll/fade refs and local UI state must not carry over to the next run.
 * What: remounts the view per run id.
 * Test: RunDetail.test "moving to another run resets cancel state".
 */
export function RunDetail() {
  const { id = "" } = useParams();
  return <RunDetailView key={id} id={id} />;
}
