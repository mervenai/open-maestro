import { useState } from "react";
import { Link } from "react-router";
import type { GateRow } from "../../api/gateQueries";
import { useRun } from "../../api/runQueries";
import type { CriticGate } from "../../api/runTypes";
import { CriticGateList } from "../../components/CriticGateList";
import { Button } from "../../ds/Button";
import { MonoText } from "../../ds/MonoText";
import { StatusBadge } from "../../ds/StatusBadge";
import { AnsweredIn } from "../../components/AnsweredIn";
import { fmtWhen, shortId } from "../../lib/format";
import { isLive } from "../../lib/runs";
import { groupByRun } from "./gateText";

/**
 * Why: a critic row is only as good as the bytes it saw (DN-e2-4: `current`
 * is true when the run ended after the doc's last review of these bytes).
 * What: "current" (teal) or "older bytes" (muted) with the reason as a title.
 * Test: GatesReview.test reads both chips.
 */
export function CurrentChip({ current }: { current: boolean | null }) {
  if (current === null) return null;
  return current ? (
    <StatusBadge status="in_progress" label="current" />
  ) : (
    <span title="The run ended before the doc's last review or edit; it judged older bytes.">
      <StatusBadge status="cancelled" label="older bytes" />
    </span>
  );
}

/**
 * Why: MAE-132: the panel shows each gate's findings, files and decisions,
 * with Acknowledge / Override on an ended run (DN-e2-4); the gates view rows
 * carry only the verdict and the latest decision, so the run record supplies
 * the rest.
 * What: one run's block: a link to the run, its prompt and status, then
 * `CriticGateList` with the gates the doc's rows name (all of them when `ns`
 * is null), the `current` chip from the row, and the decision form once the
 * run has ended. `highlight` marks a `?run=` deep link.
 * Test: GatesReview.test decision and deep-link cases.
 */
export function RunGates({ runId, rows, ns, highlight = false }: { runId: string; rows: GateRow[]; ns: number[] | null; highlight?: boolean }) {
  const run = useRun(runId);
  const label = `Critic gates of run ${runId}`;
  if (run.isPending) {
    return (
      <section className="gate-run" aria-label={label}>
        <p className="loading small">Loading run {shortId(runId)}…</p>
      </section>
    );
  }
  if (run.isError) {
    return (
      <section className="gate-run" aria-label={label}>
        <p className="err-line" role="alert">
          Could not load run <MonoText>{shortId(runId)}</MonoText>; it may have been pruned.
        </p>
      </section>
    );
  }
  const rec = run.data;
  const gates: CriticGate[] = (rec.critic_gates ?? []).filter((g) => ns === null || ns.includes(g.n));
  const rowFor = (n: number) => rows.find((r) => r.n === n);
  return (
    <section className={highlight ? "gate-run is-current" : "gate-run"} aria-label={label} aria-current={highlight ? "true" : undefined}>
      <div className="row small" style={{ gap: 8, flexWrap: "wrap" }}>
        <Link className="mono-text" to={`/runs/${runId}`}>
          {shortId(runId)}
        </Link>
        <span className="muted">{rec.prompt_id ?? "free-form"}</span>
        <StatusBadge status={rec.status} />
        <AnsweredIn by={rec.answered_by} />
        <span className="muted">ended {fmtWhen(rec.ended)}</span>
      </div>
      {gates.length === 0 ? (
        <p className="small muted">This run's record holds no matching critic gate.</p>
      ) : (
        <CriticGateList gates={gates} runId={runId} canDecide={!isLive(rec.status)} extra={(g) => <CurrentChip current={rowFor(g.n)?.current ?? null} />} />
      )}
    </section>
  );
}

/** Run groups shown before "Show older runs": each one fetches `GET /api/runs/{id}` (up to 200 retained runs). */
export const VISIBLE_RUNS = 10;

/**
 * Why: spec §6: the Gates & Review panel lists gates by run, unresolved
 * BLOCKs first; MAE-132/AC1 (findings and files per gate) and AC3 (decisions).
 * What: the doc's critic rows grouped by run (`groupByRun`), one `RunGates`
 * per run; the `?run=` run is highlighted. The first `VISIBLE_RUNS` groups
 * (plus the `?run=` one) render; "Show older runs" mounts the rest, so their
 * records are fetched only then. An empty state when no retained run's
 * critic touched the doc.
 * Test: GatesReview.test, incl. "caps the run groups".
 */
export function CriticPanel({ rows, focusRun }: { rows: GateRow[]; focusRun: string | null }) {
  const [showAll, setShowAll] = useState(false);
  const groups = groupByRun(rows);
  if (groups.length === 0) {
    return <p className="small muted">No critic gate of a retained run touched this doc.</p>;
  }
  const visible = showAll ? groups : groups.filter((g, i) => i < VISIBLE_RUNS || g.runId === focusRun);
  const hidden = groups.length - visible.length;
  return (
    <div className="stack gate-runs">
      {visible.map((g) => (
        <RunGates key={g.runId} runId={g.runId} rows={g.rows} ns={g.rows.map((r) => r.n ?? -1)} highlight={g.runId === focusRun} />
      ))}
      {hidden > 0 && (
        <Button
          size="sm"
          onClick={() => {
            setShowAll(true);
          }}
        >
          Show older runs ({hidden})
        </Button>
      )}
    </div>
  );
}
