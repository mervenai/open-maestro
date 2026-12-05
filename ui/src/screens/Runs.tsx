import { Link } from "react-router";
import { useRuns } from "../api/runQueries";
import type { RunRecord } from "../api/runTypes";
import { AnsweredIn } from "../components/AnsweredIn";
import { CodeChip } from "../ds/CodeChip";
import { DataTable, type Column } from "../ds/DataTable";
import { PageHeader } from "../ds/PageHeader";
import { StatusBadge } from "../ds/StatusBadge";
import { elapsedSeconds, fmtClock, fmtCost, fmtDur, fmtInt, fmtWhen, shortId } from "../lib/format";
import { atLeast, isLive, partialUsageReason } from "../lib/runs";
import { useNow } from "../lib/useNow";

/**
 * Why: a cancelled run's "25 / 5" must not read as the full count (MAE-236, D-27).
 * What: the formatted figure, "≥ "-prefixed with a reason tooltip on a `usage_partial` record.
 * Test: Runs.test "marks partial usage rows with ≥ and a reason".
 */
function Usage({ r, value, text }: { r: RunRecord; value: number | null | undefined; text: string }) {
  const shown = atLeast(r.usage_partial, value, text);
  const reason = shown === text ? null : partialUsageReason(r);
  return reason ? <span title={reason}>{shown}</span> : <>{text}</>;
}

function columns(now: number, statusOf: ReadonlyMap<string, RunRecord["status"]>): Column<RunRecord>[] {
  return [
    {
      key: "id",
      header: "Run",
      cell: (r) => (
        <Link className="row-link mono-text" to={`/runs/${r.id}`} title={r.id}>
          {shortId(r.id)}
          <span className="visually-hidden"> ({r.prompt_id ?? "free-form"})</span>
        </Link>
      ),
    },
    {
      key: "status",
      header: "Status",
      cell: (r) => (
        <>
          <StatusBadge status={r.status} /> <AnsweredIn by={r.answered_by} status={r.answered_by ? statusOf.get(r.answered_by) : undefined} />
        </>
      ),
    },
    {
      key: "prompt",
      header: "Prompt",
      cell: (r) => (r.prompt_id ? <CodeChip>{r.prompt_id}</CodeChip> : <span className="muted">{r.dry_run ? "free-form · dry run" : "free-form"}</span>),
    },
    { key: "agent", header: "Agent", cell: (r) => r.agent ?? "—" },
    { key: "runtime", header: "Runtime", cell: (r) => <span className="mono-text">{r.runtime ?? "—"}</span> },
    { key: "model", header: "Model", cell: (r) => <span className="mono-text">{r.model ?? "—"}</span> },
    { key: "tin", header: "Tokens in", numeric: true, cell: (r) => <Usage r={r} value={r.tokens?.input} text={fmtInt(r.tokens?.input)} /> },
    { key: "tout", header: "Tokens out", numeric: true, cell: (r) => <Usage r={r} value={r.tokens?.output} text={fmtInt(r.tokens?.output)} /> },
    { key: "cost", header: "Cost", numeric: true, cell: (r) => <Usage r={r} value={r.cost} text={fmtCost(r.cost)} /> },
    {
      key: "dur",
      header: "Duration",
      numeric: true,
      cell: (r) => (isLive(r.status) ? fmtClock(elapsedSeconds(r.started, null, now)) : fmtDur(elapsedSeconds(r.started, r.ended ?? r.started))),
    },
    { key: "started", header: "Started", cell: (r) => <span className="tabular">{fmtWhen(r.started)}</span> },
  ];
}

/**
 * Why: MAE-129: every recorded turn (REPL, UI, CLI) with status, model,
 * tokens and cost, newest first, the live one highlighted.
 * What: `GET /api/runs?limit=50` in the DataTable; run ids link to Run
 * detail; a running row ticks its duration.
 * Test: `Runs.test.tsx` (newest first, running row highlighted).
 */
export function Runs() {
  const runs = useRuns();
  const anyLive = (runs.data ?? []).some((r) => isLive(r.status));
  const now = useNow(anyLive);
  return (
    <>
      <PageHeader
        title="Runs"
        sub={
          <>
            Run records in <CodeChip>.open-maestro/runs/</CodeChip>. REPL turns appear here too.
          </>
        }
      />
      {runs.isPending ? (
        <p className="loading">Loading runs…</p>
      ) : runs.isError ? (
        <div className="notice notice--warn" role="alert">
          Could not load run records (GET /api/runs).
        </div>
      ) : (
        <DataTable
          caption="Run records, newest first"
          columns={columns(now, new Map(runs.data.map((r) => [r.id, r.status])))}
          rows={runs.data}
          rowKey={(r) => r.id}
          isCurrent={(r) => isLive(r.status)}
          empty="No runs recorded yet. Launch a prompt or Ask to start one."
        />
      )}
    </>
  );
}
