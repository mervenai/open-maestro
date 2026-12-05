import { useIsMutating } from "@tanstack/react-query";
import { Link } from "react-router";
import { CRITERION_MUTATION, useSetCriterion } from "../api/queries";
import type { Artifact, Epic, Milestone, MilestonePlan } from "../api/types";
import { CodeChip } from "../ds/CodeChip";
import { PageHeader } from "../ds/PageHeader";
import { StatusBadge } from "../ds/StatusBadge";
import { ToastHost } from "../ds/Toast";
import { artifactDiffHref } from "../lib/diff";
import { isArtifactDetected, normalizeSummary, resolveCurrent, unverifiedLine } from "../lib/milestones";
import { MilestonesBoundary } from "./MilestonesBoundary";
import { Blockers } from "./milestones/Blockers";
import { GateBox } from "./milestones/GateBox";
import { StatusActions } from "./milestones/StatusActions";
import { useBoardError } from "./milestones/useBoardError";

type ArtifactState = "ok" | "miss" | "no";

/**
 * Why/What: ✓ detected; ✕ required-but-missing once work has started; ○
 * otherwise (the preview's rule). Test: Milestones.test checks the ✕ label.
 */
function artifactState(a: Artifact, m: Milestone): ArtifactState {
  if (isArtifactDetected(a, m)) return "ok";
  return a.required && m.status !== "not_started" ? "miss" : "no";
}

const ARTIFACT_MARK: Record<ArtifactState, { glyph: string; sr: string }> = {
  ok: { glyph: "✓", sr: "detected" },
  miss: { glyph: "✕", sr: "missing" },
  no: { glyph: "○", sr: "not detected" },
};

/**
 * Why: DN-e2.1-2 / MAE-275: a criterion is a human claim with nothing to
 * detect, so it shows ✓ only when the operator ticked it — never just
 * because the milestone is completed (older plans included).
 * What: one checkbox per exit criterion, checked = `exit_criteria_met`;
 * toggling PATCHes `.../criteria {criterion, met, etag}`. Every criterion
 * checkbox on the board is disabled while one write is in flight, so the
 * next tick sends the etag that write returned (M-5). On a completed
 * milestone an unticked criterion reads "not verified", and a line says how
 * many are unverified.
 * Test: Milestones.test exit-criteria cases.
 */
function ExitCriteria({ epic, m, etag }: { epic: Epic; m: Milestone; etag?: string }) {
  const setCriterion = useSetCriterion();
  const onError = useBoardError();
  const busy = useIsMutating({ mutationKey: CRITERION_MUTATION }) > 0;
  const done = m.status === "completed";
  const met = new Set(m.exit_criteria_met);
  const line = done ? unverifiedLine(m) : null;
  const toggle = (criterion: string, on: boolean) => {
    setCriterion.mutate({ epicId: epic.id, milestoneId: m.id, body: { criterion, met: on, etag } }, { onError });
  };
  return (
    <div>
      <div className="ms-sec">Exit criteria</div>
      <ul className="ms-list" aria-label={`Exit criteria of ${m.name}`}>
        {m.exit_criteria.length === 0 && <li className="muted">None defined</li>}
        {m.exit_criteria.map((c, i) => {
          const ok = met.has(c);
          const id = `crit-${epic.id}-${m.id}-${i}`;
          return (
            <li key={c}>
              <input
                type="checkbox"
                id={id}
                className="ms-check"
                checked={ok}
                disabled={busy}
                onChange={(e) => {
                  toggle(c, e.target.checked);
                }}
              />
              <label htmlFor={id} className={ok ? "ok" : undefined}>
                {c}
                {!ok && done && <span className="small muted"> · not verified</span>}
              </label>
            </li>
          );
        })}
      </ul>
      {line && (
        <p className="small muted" data-testid="criteria-unverified" style={{ marginTop: 4 }}>
          {line}
        </p>
      )}
    </div>
  );
}

interface ColumnProps {
  epic: Epic;
  m: Milestone;
  isCurrent: boolean;
  etag?: string;
}

/**
 * Why: MAE-122's board: status changes and blockers without editing YAML.
 * What: one `.milestone-column` per milestone: order, status, name, id,
 * weight, Start/Reopen, progress bar (in progress), exit criteria, artifacts
 * (live check) with a "View diff" link to the milestone's artifact diff (e2 B1.6),
 * open blockers with Resolve, Add blocker, and on the current
 * milestone the artifact-check gate box with Mark complete.
 * Exit criteria are ticked by the operator (`ExitCriteria`, DN-e2.1-2).
 * Test: Milestones.test asserts 8 columns, the gate, and every action.
 */
function MilestoneColumn({ epic, m, isCurrent, etag }: ColumnProps) {
  const done = m.status === "completed";
  const cls = ["milestone-column", isCurrent && "is-current", done && "is-done"].filter(Boolean).join(" ");
  const gated = isCurrent && !done && m.status !== "skipped";
  return (
    <section className={cls} role="listitem" aria-label={m.name} aria-current={isCurrent ? "step" : undefined} data-testid="milestone-column" data-status={m.status}>
      <div>
        <div className="row">
          <span className="ms-order">{String(m.order).padStart(2, "0")}</span>
          <span className="spacer" />
          <StatusBadge status={m.status} />
        </div>
        <h3 style={{ marginTop: 6 }}>{m.name}</h3>
        <div className="row small muted" style={{ marginTop: 2 }}>
          <CodeChip>{m.id}</CodeChip>
          <span className="tabular">weight {m.weight}</span>
        </div>
        <StatusActions epic={epic} milestone={m} etag={etag} />
        {m.status === "in_progress" && m.progress != null && (
          <>
            <div className="bar" role="meter" aria-label={`${m.name} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={m.progress}>
              <span style={{ width: `${m.progress}%` }} />
            </div>
            <div className="small muted tabular" style={{ marginTop: 3 }}>
              {m.progress}% progress
            </div>
          </>
        )}
      </div>
      <ExitCriteria epic={epic} m={m} etag={etag} />
      <div>
        <div className="ms-sec">Artifacts</div>
        <ul className="ms-list">
          {m.artifacts.length === 0 && <li className="muted">None defined</li>}
          {m.artifacts.map((a) => {
            const st = artifactState(a, m);
            return (
              <li key={a.path}>
                <span className={st} aria-hidden="true">
                  {ARTIFACT_MARK[st].glyph}
                </span>
                <span>
                  <CodeChip>{a.path}</CodeChip>
                  {a.required && <span className="small muted"> required</span>}
                  <span className="visually-hidden"> ({ARTIFACT_MARK[st].sr})</span>
                </span>
              </li>
            );
          })}
        </ul>
        {m.artifacts.length > 0 && (
          <Link className="small" to={artifactDiffHref(epic.id, m.id)} aria-label={`View diff of ${m.name}`}>
            View diff
          </Link>
        )}
      </div>
      <Blockers epic={epic} milestone={m} etag={etag} />
      {gated && <GateBox epic={epic} milestone={m} etag={etag} />}
    </section>
  );
}

function EpicBoard({ epic, currentId, showHeading, etag }: { epic: Epic; currentId: string | null; showHeading: boolean; etag?: string }) {
  const milestones = [...epic.milestones].sort((a, b) => a.order - b.order);
  return (
    <section className="epic-section" aria-label={`Epic ${epic.name}`}>
      {showHeading && <h2>{epic.name}</h2>}
      <div className="board" role="list" tabIndex={0} aria-label={`${epic.name} milestones`}>
        {milestones.map((m) => (
          <MilestoneColumn key={m.id} epic={epic} m={m} isCurrent={`${epic.id}/${m.id}` === currentId} etag={etag} />
        ))}
      </div>
    </section>
  );
}

function Board({ plan }: { plan: MilestonePlan }) {
  const cur = resolveCurrent(plan);
  const currentId = cur ? `${cur.epic.id}/${cur.milestone.id}` : null;
  const epics = [...plan.epics].sort((a, b) => a.order - b.order);
  const count = epics.reduce((s, e) => s + e.milestones.length, 0);
  const overall = normalizeSummary(plan.summary).overallPct;
  const only = epics.length === 1 ? epics[0] : undefined;
  const sub = (
    <>
      {only ? (
        <>
          Epic <b>{only.name}</b> · {count} lifecycle milestones
        </>
      ) : (
        <>
          {epics.length} epics · {count} milestones
        </>
      )}{" "}
      · overall {overall}%
    </>
  );
  return (
    <>
      <PageHeader
        title="Milestones"
        sub={sub}
        actions={
          <span className="small muted">
            Source: <CodeChip>.open-maestro/milestones.yaml</CodeChip>
          </span>
        }
      />
      {epics.length === 0 && <p className="muted">The plan has no epics.</p>}
      {epics.map((e) => (
        <EpicBoard key={e.id} epic={e} currentId={currentId} showHeading={epics.length > 1} etag={plan.etag} />
      ))}
    </>
  );
}

/** Why/What: the `/milestones` route. Test: Milestones.test.tsx. */
export function Milestones() {
  return (
    <>
      <MilestonesBoundary>{(plan) => <Board plan={plan} />}</MilestonesBoundary>
      <ToastHost />
    </>
  );
}
