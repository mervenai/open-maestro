import { Link } from "react-router";
import { useAwaitingInput, useRuns } from "../api/runQueries";
import type { Epic, MilestonePlan } from "../api/types";
import { basesOf, useUsage } from "../api/usageQueries";
import { BasisBreakdown } from "../components/BasisBreakdown";
import { LogStream } from "../components/LogStream";
import { buttonClass } from "../ds/buttonClass";
import { Icon } from "../ds/Icon";
import { KpiCard } from "../ds/KpiCard";
import { KpiRow } from "../ds/KpiRow";
import { MonoText } from "../ds/MonoText";
import { PageHeader } from "../ds/PageHeader";
import { StatusBadge } from "../ds/StatusBadge";
import {
  awaitingItems,
  focusEpic,
  normalizeSummary,
  planWeight,
  resolveCurrent,
  resolveNext,
  statusLabel,
} from "../lib/milestones";
import { elapsedSeconds, fmtClock, fmtCost, fmtInt, fmtWhen } from "../lib/format";
import { shownUsage, verdictStatus } from "../lib/runs";
import { COVERAGE_NOTE, coverageText, USAGE_ERROR, USAGE_LOADING } from "../lib/usage";
import { useNow } from "../lib/useNow";
import { selectInboxBadge, useConsoleStore } from "../state/store";
import { MilestonesBoundary } from "./MilestonesBoundary";

/** Why/What: the five KPI tiles, all derived from `/api/milestones` (+ live store). Test: Dashboard.test KPI case. */
function Kpis({ plan }: { plan: MilestonePlan }) {
  const pending = useConsoleStore(selectInboxBadge);
  const summary = normalizeSummary(plan.summary);
  const cur = resolveCurrent(plan);
  const next = resolveNext(plan);
  const weight = planWeight(plan);
  const blockers = summary.activeBlockers;
  const firstBlocker = blockers[0];
  const curNote =
    cur?.milestone.status === "in_progress" && cur.milestone.progress != null
      ? ` · ${cur.milestone.name} at ${cur.milestone.progress}%`
      : "";

  return (
    <KpiRow id="kpis">
      <KpiCard
        label="Overall"
        value={`${summary.overallPct}%`}
        bar={summary.overallPct}
        sub={`${weight.done} of ${weight.total} weight done${curNote}`}
      />
      <KpiCard
        label="Current / next"
        textValue
        value={cur?.milestone.name ?? "None"}
        sub={`Next: ${next?.milestone.name ?? "none"}`}
      />
      <KpiCard
        label="Active blockers"
        value={blockers.length}
        sub={firstBlocker ? `on ${firstBlocker.milestone_id ?? firstBlocker.epic_id}` : "none open"}
      />
      <KpiCard label="Inbox pending" value={pending} sub={pending > 0 ? "questions waiting" : "nothing waiting"} />
      <KpiCard
        label="Client ready"
        textValue
        value={summary.clientReady ? "Yes" : "Not yet"}
        sub={summary.clientReady ? "every milestone complete" : "milestones still open"}
      />
    </KpiRow>
  );
}

/**
 * Why: MAE-121 part 2: the operator sees the active run without leaving the
 * Dashboard.
 * What: with an active run: status, prompt id, title, ticking clock, the
 * last 4 log lines, tokens/cost and "Open run"; otherwise the preview's
 * empty state with the last run from `GET /api/runs`.
 * Test: Dashboard.test "live run" and "No run in progress" cases.
 */
function LiveRun() {
  const run = useConsoleStore((s) => s.activeRun);
  const live = useConsoleStore((s) => (run ? s.runs[run.runId] : undefined));
  const runs = useRuns();
  const now = useNow(run !== null);
  const rec = run ? runs.data?.find((r) => r.id === run.runId) : undefined;
  const last = runs.data?.[0];
  const usage = shownUsage(rec, live?.usage, true);
  return (
    <section className="card" aria-labelledby="live-title">
      <div className="card-title">
        <h2 id="live-title">Live run</h2>
        <span className="spacer" />
        <span className="small muted">SSE · /api/events</span>
      </div>
      {run ? (
        <>
          <div className="row" style={{ marginBottom: 8 }}>
            <StatusBadge status="running" />
            <b>{run.promptId ?? "free-form"}</b>
            {rec?.prompt && <span className="muted">{rec.prompt.split("\n")[0]?.slice(0, 60)}</span>}
            <span className="spacer" />
            <MonoText>{fmtClock(elapsedSeconds(run.startedAt, null, now))}</MonoText>
          </div>
          <LogStream compact lines={(live?.lines ?? []).slice(-4)} label="Latest events of the live run" />
          <div className="row" style={{ marginTop: 10 }}>
            <MonoText>
              {usage.tokensIn} in · {usage.tokensOut} out · {usage.cost}
            </MonoText>
            <span className="spacer" />
            <Link className={buttonClass({ size: "sm" })} to={`/runs/${run.runId}`}>
              Open run
            </Link>
          </div>
        </>
      ) : (
        <div className="empty">
          <Icon name="play" size={28} strokeWidth={1.6} />
          <p>
            <b style={{ color: "var(--ink)" }}>No run in progress</b>
          </p>
          <p className="small" style={{ margin: "4px 0 12px" }}>
            {last ? `Last: ${last.prompt_id ?? "free-form"} · ${last.status} · ${fmtWhen(last.started)}` : "No runs recorded yet."}
            {last && (last.critic_verdict === "WARN" || last.critic_verdict === "BLOCK") && (
              <>
                {" "}
                {/* MAE-204: a run whose critic said WARN/BLOCK is flagged, not buried. */}
                <Link to={`/runs/${last.id}`} aria-label={`Last run critic ${last.critic_verdict}`}>
                  <StatusBadge status={verdictStatus(last.critic_verdict)} label={`critic ${last.critic_verdict}`} />
                </Link>
              </>
            )}
          </p>
          <Link className={buttonClass({ variant: "primary" })} to="/launch">
            Launch a prompt
          </Link>
        </div>
      )}
    </section>
  );
}

/**
 * Why/What: what needs the operator: kickoff questions from the Inbox and
 * mid-turn interactions first, then blockers and missing artifacts of the
 * current milestone. Test: Dashboard.test awaiting case.
 */
function AwaitingAction({ plan }: { plan: MilestonePlan }) {
  const items = awaitingItems(plan);
  const questions = useAwaitingInput().data?.questions ?? [];
  const interactions = useConsoleStore((s) => s.interactions);
  const nothing = items.length === 0 && questions.length === 0 && interactions.length === 0;
  return (
    <section className="card" aria-labelledby="awaiting-title">
      <div className="card-title">
        <h2 id="awaiting-title">Awaiting action</h2>
      </div>
      <ul className="list">
        {nothing && (
          <li>
            <span className="muted">Nothing awaiting action.</span>
          </li>
        )}
        {questions.map((q) => (
          <li key={`q:${q.id}`}>
            <StatusBadge status="warn" label="question" />
            <span className="grow">
              {q.registerId ? `${q.registerId} · ` : ""}
              {q.question.length > 72 ? `${q.question.slice(0, 72)}…` : q.question}
            </span>
            <Link className={buttonClass({ size: "sm" })} to="/inbox">
              Rule
            </Link>
          </li>
        ))}
        {interactions.map((i) => (
          <li key={`i:${i.id}`}>
            <StatusBadge status="warn" label={i.kind} />
            <span className="grow">{i.message}</span>
            <Link className={buttonClass({ size: "sm" })} to="/inbox">
              Answer
            </Link>
          </li>
        ))}
        {items.map((item) => (
          <li key={item.key}>
            {item.kind === "blocker" ? (
              <StatusBadge status="failed" label="blocker" />
            ) : (
              <StatusBadge status="warn" label="artifact" />
            )}
            <span className="grow">
              {item.kind === "blocker" ? (
                <>
                  <span>{item.text}</span> <span className="muted small">· {item.ref}</span>
                </>
              ) : (
                <>
                  <span>{item.text}</span>
                  {item.detail && (
                    <span className="small muted" style={{ display: "block" }}>
                      {item.detail.map((p, i) => (
                        <span key={p}>
                          {i > 0 && ", "}
                          <MonoText>{p}</MonoText>
                        </span>
                      ))}
                    </span>
                  )}
                </>
              )}
            </span>
            <Link className={buttonClass({ size: "sm" })} to="/milestones">
              View
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * Why: MAE-121, MAE-296/AC4 (MAE-136 AC3): spend per milestone of the epic
 * in focus at a glance, with what the numbers cover.
 * What: `GET /api/usage?group_by=milestone` (server-side, per step): one row
 * per milestone of `epic` with spend (its name, runs, cost and cost basis,
 * notional and scripted labelled), the all-runs total and the coverage line.
 * Display only, no budget.
 * Test: Dashboard.test usage cases.
 */
function Usage({ epic }: { epic: Epic | null }) {
  const usage = useUsage("milestone");
  const data = usage.data;
  // The epic's milestones, then spend on the epic with no milestone (`epic:<id>`).
  const rows = (data?.groups ?? []).filter((g) => epic !== null && (g.key.startsWith(`ms:${epic.id}/`) || g.key === `epic:${epic.id}`));
  const nameOf = (key: string) =>
    key === `epic:${epic?.id ?? ""}` ? "No milestone" : epic?.milestones.find((m) => `ms:${epic.id}/${m.id}` === key)?.name;
  return (
    <section className="card" aria-labelledby="usage-title">
      <div className="card-title">
        <h2 id="usage-title">Usage</h2>
        <span className="spacer" />
        <Link className={buttonClass({ variant: "ghost", size: "sm" })} to="/admin/usage">
          All usage
        </Link>
      </div>
      {usage.isError ? (
        <p className="ink-2 small">{USAGE_ERROR}</p>
      ) : !data ? (
        <p className="ink-2 small">{USAGE_LOADING}</p>
      ) : data.coverage.runs === 0 ? (
        <p className="ink-2 small">No run records yet. Spend per milestone appears here once turns run.</p>
      ) : (
        <>
          <ul className="list" aria-label="Spend per milestone">
            {rows.length === 0 && (
              <li>
                <span className="muted small">No spend recorded on {epic ? `epic ${epic.name}` : "this epic"} yet.</span>
              </li>
            )}
            {rows.map((g) => (
              <li key={g.key} style={{ padding: "5px 0" }}>
                <span className="grow small">{nameOf(g.key) ?? g.label}</span>
                <MonoText muted>
                  {fmtInt(g.runs)} run{g.runs === 1 ? "" : "s"}
                </MonoText>
                <span className="tabular small">
                  <BasisBreakdown byBasis={g.by_basis} />
                </span>
              </li>
            ))}
          </ul>
          <dl className="kv section-gap">
            <dt>All runs</dt>
            <dd className="tabular">
              {/* OQ-e3-6: the headline says its basis too ("$2.13 scripted"); a mix leads with the sum. */}
              {basesOf(data.totals.by_basis).length > 1 && `${fmtCost(data.totals.cost)}: `}
              <BasisBreakdown byBasis={data.totals.by_basis} /> · {fmtInt(data.totals.tokens_in + data.totals.tokens_out)} tokens
            </dd>
          </dl>
          <p className="small muted section-gap" aria-label="Usage coverage" title={COVERAGE_NOTE}>
            {coverageText(data.coverage, data.invalid_records)}
          </p>
        </>
      )}
      <p className="small muted">
        From <MonoText>.open-maestro/runs/</MonoText>. Display only; no budget is enforced.
      </p>
    </section>
  );
}

/** Why/What: weight-proportional status strip + per-milestone list for the focus epic. Test: 8 list items. */
function MilestoneProgress({ epic }: { epic: Epic | null }) {
  const milestones = [...(epic?.milestones ?? [])].sort((a, b) => a.order - b.order);
  const columns = milestones.reduce((s, m) => s + Math.max(1, m.weight), 0) || 1;
  return (
    <section className="card" aria-labelledby="progress-title">
      <div className="card-title">
        <h2 id="progress-title">Milestone progress</h2>
        <span className="spacer" />
        <Link className={buttonClass({ variant: "ghost", size: "sm" })} to="/milestones">
          Open board
        </Link>
      </div>
      <div
        className="ms-strip"
        style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
        role="img"
        aria-label="Milestone weights and status"
      >
        {milestones.map((m) => (
          <span
            key={m.id}
            className={`is-${m.status}`}
            style={{ gridColumn: `span ${Math.max(1, m.weight)}` }}
            title={`${m.name} · weight ${m.weight} · ${statusLabel(m.status)}`}
          />
        ))}
      </div>
      <ul className="list">
        {milestones.map((m) => (
          <li key={m.id} style={{ padding: "5px 0" }}>
            <span className="grow small">{m.name}</span>
            <MonoText muted>w{m.weight}</MonoText>
            <StatusBadge status={m.status} />
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * Why: MAE-121 part 1: the operator's at-a-glance view of the milestone plan.
 * What: page header, KPI row, Live run + Awaiting action, Usage (per
 * milestone, `/api/usage`) and the milestone progress card.
 * Test: `Dashboard.test.tsx`.
 */
export function Dashboard() {
  return (
    <MilestonesBoundary>
      {(plan) => {
        const epic = focusEpic(plan);
        const sub = [plan.project_name, epic ? `epic ${epic.name}` : null].filter(Boolean).join(" · ");
        return (
          <>
            <PageHeader title="Dashboard" sub={sub || undefined} />
            <Kpis plan={plan} />
            <div className="grid-2">
              <LiveRun />
              <AwaitingAction plan={plan} />
            </div>
            <div className="grid-even section-gap">
              <Usage epic={epic} />
              <MilestoneProgress epic={epic} />
            </div>
          </>
        );
      }}
    </MilestonesBoundary>
  );
}
