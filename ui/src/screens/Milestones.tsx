import type { Artifact, Epic, Milestone, MilestonePlan } from "../api/types";
import { CodeChip } from "../ds/CodeChip";
import { PageHeader } from "../ds/PageHeader";
import { StatusBadge } from "../ds/StatusBadge";
import { normalizeSummary, resolveCurrent } from "../lib/milestones";
import { MilestonesBoundary } from "./MilestonesBoundary";

type ArtifactState = "ok" | "miss" | "no";

/**
 * Why/What: ✓ detected; ✕ required-but-missing once work has started; ○
 * otherwise (the preview's rule). Test: Milestones.test checks the ✕ label.
 */
function artifactState(a: Artifact, m: Milestone): ArtifactState {
  if (a.detected) return "ok";
  return a.required && m.status !== "not_started" ? "miss" : "no";
}

const ARTIFACT_MARK: Record<ArtifactState, { glyph: string; sr: string }> = {
  ok: { glyph: "✓", sr: "detected" },
  miss: { glyph: "✕", sr: "missing" },
  no: { glyph: "○", sr: "not detected" },
};

/**
 * Why: MAE-122's board, read-only until the PATCH endpoints land (Slice C).
 * What: one `.milestone-column` per milestone: order, status, name, id,
 * weight, progress bar (in progress), exit criteria, artifacts, open blockers.
 * Exit criteria have no per-item state in `milestones.yaml`, so they show met
 * only when the milestone is completed.
 * Test: Milestones.test asserts 8 columns, the current column and a blocker.
 */
function MilestoneColumn({ m, isCurrent }: { m: Milestone; isCurrent: boolean }) {
  const done = m.status === "completed";
  const cls = ["milestone-column", isCurrent && "is-current", done && "is-done"].filter(Boolean).join(" ");
  const openBlockers = m.blockers.filter((b) => !b.resolved_at);
  return (
    <section className={cls} role="listitem" aria-label={m.name} aria-current={isCurrent ? "step" : undefined}>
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
        {m.status === "in_progress" && m.progress !== undefined && (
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
      <div>
        <div className="ms-sec">Exit criteria</div>
        <ul className="ms-list">
          {m.exit_criteria.length === 0 && <li className="muted">None defined</li>}
          {m.exit_criteria.map((c) => (
            <li key={c}>
              <span className={done ? "ok" : "no"} aria-hidden="true">
                {done ? "✓" : "○"}
              </span>
              <span>
                {c}
                <span className="visually-hidden">{done ? " (met)" : " (not yet met)"}</span>
              </span>
            </li>
          ))}
        </ul>
      </div>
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
      </div>
      {openBlockers.map((b) => (
        <div key={b.id} className="blocker">
          <b>Blocker {b.id}</b>
          <br />
          {b.description}
          <div className="row small muted" style={{ marginTop: 4 }}>
            raised {b.created_at.slice(0, 10)}
          </div>
        </div>
      ))}
    </section>
  );
}

function EpicBoard({ epic, currentId, showHeading }: { epic: Epic; currentId: string | null; showHeading: boolean }) {
  const milestones = [...epic.milestones].sort((a, b) => a.order - b.order);
  return (
    <section className="epic-section" aria-label={`Epic ${epic.name}`}>
      {showHeading && <h2>{epic.name}</h2>}
      <div className="board" role="list" tabIndex={0} aria-label={`${epic.name} milestones`}>
        {milestones.map((m) => (
          <MilestoneColumn key={m.id} m={m} isCurrent={`${epic.id}/${m.id}` === currentId} />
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
      · overall {overall}% · read-only until Slice C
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
        <EpicBoard key={e.id} epic={e} currentId={currentId} showHeading={epics.length > 1} />
      ))}
    </>
  );
}

/** Why/What: the `/milestones` route. Test: Milestones.test.tsx. */
export function Milestones() {
  return <MilestonesBoundary>{(plan) => <Board plan={plan} />}</MilestonesBoundary>;
}
