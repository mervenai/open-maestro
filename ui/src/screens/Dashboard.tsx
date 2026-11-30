import { Link } from "react-router";
import type { Epic, MilestonePlan } from "../api/types";
import { buttonClass } from "../ds/buttonClass";
import { Icon } from "../ds/Icon";
import { KpiCard } from "../ds/KpiCard";
import { KpiRow } from "../ds/KpiRow";
import { MonoText } from "../ds/MonoText";
import { PageHeader } from "../ds/PageHeader";
import { StatusBadge } from "../ds/StatusBadge";
import {
  awaitingItems,
  doneWeight,
  focusEpic,
  normalizeSummary,
  resolveCurrent,
  resolveNext,
  statusLabel,
} from "../lib/milestones";
import { useConsoleStore } from "../state/store";
import { MilestonesBoundary } from "./MilestonesBoundary";

/** Why/What: the five KPI tiles, all derived from `/api/milestones` (+ live store). Test: Dashboard.test KPI case. */
function Kpis({ plan }: { plan: MilestonePlan }) {
  const pending = useConsoleStore((s) => s.pendingInteractions);
  const summary = normalizeSummary(plan.summary);
  const cur = resolveCurrent(plan);
  const next = resolveNext(plan);
  const epic = focusEpic(plan);
  const weight = doneWeight(epic?.milestones ?? []);
  const blockers = summary.activeBlockers;
  const firstBlocker = blockers[0];
  const curNote =
    cur?.milestone.status === "in_progress" && cur.milestone.progress !== undefined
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
 * Why/What: Live run card; Slice A has no runs API, so it shows the store's
 * active run (fed by SSE once it exists) or the preview's empty state.
 * Test: Dashboard.test "No run in progress".
 */
function LiveRun() {
  const run = useConsoleStore((s) => s.activeRun);
  return (
    <section className="card" aria-labelledby="live-title">
      <div className="card-title">
        <h2 id="live-title">Live run</h2>
        <span className="spacer" />
        <span className="small muted">SSE · /api/events</span>
      </div>
      {run ? (
        <div className="row">
          <StatusBadge status="running" />
          <b>{run.promptId ?? "free-form"}</b>
          <span className="spacer" />
          <MonoText muted>{run.runId}</MonoText>
        </div>
      ) : (
        <div className="empty">
          <Icon name="play" size={28} strokeWidth={1.6} />
          <p>
            <b style={{ color: "var(--ink)" }}>No run in progress</b>
          </p>
          <p className="small" style={{ margin: "4px 0 12px" }}>
            Launching prompts from the console arrives in Slice B.
          </p>
          <Link className={buttonClass({ variant: "primary" })} to="/launch">
            Launch a prompt
          </Link>
        </div>
      )}
    </section>
  );
}

/** Why/What: blockers + missing artifacts of the current milestone. Test: Dashboard.test awaiting case. */
function AwaitingAction({ plan }: { plan: MilestonePlan }) {
  const items = awaitingItems(plan);
  return (
    <section className="card" aria-labelledby="awaiting-title">
      <div className="card-title">
        <h2 id="awaiting-title">Awaiting action</h2>
      </div>
      <ul className="list">
        {items.length === 0 && (
          <li>
            <span className="muted">Nothing awaiting action.</span>
          </li>
        )}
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
 * What: page header, KPI row, Live run + Awaiting action, Usage placeholder
 * and the milestone progress card; everything derives from `/api/milestones`.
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
              <section className="card" aria-labelledby="usage-title">
                <div className="card-title">
                  <h2 id="usage-title">Usage</h2>
                  <span className="tag-phase">Slice B</span>
                </div>
                <p className="ink-2 small">
                  Tokens and cost per run appear here once run records are served (<MonoText>GET /api/runs</MonoText>).
                  Display only; no budget is enforced.
                </p>
              </section>
              <MilestoneProgress epic={epic} />
            </div>
          </>
        );
      }}
    </MilestonesBoundary>
  );
}
