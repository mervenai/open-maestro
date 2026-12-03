import { Link } from "react-router";
import { useReviews, type ReviewEntry } from "../../api/gateQueries";
import { CodeChip } from "../../ds/CodeChip";
import { DataTable, type Column } from "../../ds/DataTable";
import { MonoText } from "../../ds/MonoText";
import { StatusBadge } from "../../ds/StatusBadge";
import { fmtWhen, shortId } from "../../lib/format";
import { errorCode, personaStatus } from "./gateText";

/** Why/What: `/gates?doc=<doc>`, the doc's Gates & review panel. Test: ReviewsList.test row link. */
const docHref = (doc: string) => `/gates?${new URLSearchParams({ doc }).toString()}`;

const COLUMNS: Column<ReviewEntry>[] = [
  {
    key: "doc",
    header: "Doc",
    cell: (r) =>
      r.doc ? (
        <Link className="row-link" to={docHref(r.doc)}>
          {r.doc}
        </Link>
      ) : (
        <span>
          <MonoText>{r.id}</MonoText> <span className="small muted">doc not found</span>
        </span>
      ),
  },
  {
    key: "sha",
    header: "Sha",
    cell: (r) => (
      <span className="row" style={{ gap: 6 }}>
        <MonoText>{r.sha}</MonoText>
        {/* The Artifacts view's tag styles: current = green, stale = amber (OQ-e2-4). */}
        {r.current && <span className="artifact-tag artifact-tag--added">current</span>}
        {r.stale && <span className="artifact-tag artifact-tag--warn">stale</span>}
      </span>
    ),
  },
  { key: "profile", header: "Profile", cell: (r) => <CodeChip>{r.profile}</CodeChip> },
  {
    key: "personas",
    header: "Personas",
    cell: (r) => (
      <ul className="review-personas" aria-label="Personas">
        {r.personas.map((p) => (
          <li key={p.persona}>
            <StatusBadge status={personaStatus(p.result)} label={`${p.persona} ${p.result}`} />
          </li>
        ))}
      </ul>
    ),
  },
  {
    key: "gate",
    header: "Gate",
    cell: (r) => <StatusBadge status={r.gate_passed ? "pass" : "block"} label={r.gate_passed ? "Gate passed" : "Gate not passed"} />,
  },
  { key: "at", header: "When", cell: (r) => <span className="tabular">{fmtWhen(r.at)}</span> },
  {
    key: "run",
    header: "Run",
    cell: (r) =>
      r.run_id ? (
        <Link className="mono-text" to={`/runs/${r.run_id}`} aria-label={`Run ${r.run_id}`} title={r.run_id}>
          {shortId(r.run_id)}
        </Link>
      ) : (
        <span className="muted">—</span>
      ),
  },
];

/**
 * Why: MAE-133 lists persona reviews; the Gates & review panel shows one
 * doc's current bytes only, so earlier, stale and orphaned reviews need their
 * own list (e2 B1.5).
 * What: `GET /api/reviews` as a table, newest first: doc (links to
 * `/gates?doc=<doc>`; "doc not found" with the review id when no doc has that
 * stem), sha with `current`/`stale` tags (current rows highlighted), profile,
 * one chip per persona result, the ledger's gate verdict, when, and the
 * `cli-review` run that wrote it. Loading, error (refusal code) and empty
 * (the `maestro --review` command, DN-e2-7) states. The table scrolls inside
 * its own `.table-wrap` at 400 px.
 * Test: ReviewsList.test.
 */
export function ReviewsList() {
  const reviews = useReviews();
  return (
    <section className="card section-gap" aria-labelledby="reviews-title">
      <div className="card-title">
        <h2 id="reviews-title">Persona reviews</h2>
      </div>
      <p className="small muted" style={{ marginTop: 0 }}>
        Every stored <CodeChip>maestro --review</CodeChip> result and ledger version, across docs. Open a doc for its reports and gates.
      </p>
      {reviews.isPending ? (
        <p className="loading">Loading reviews…</p>
      ) : reviews.isError ? (
        <p className="err-line" role="alert">
          Could not list the reviews: {errorCode(reviews.error)}
        </p>
      ) : reviews.data.length === 0 ? (
        <div className="empty">
          <p>
            <b style={{ color: "var(--ink)" }}>No persona reviews yet</b>
          </p>
          <p className="small">
            Run <CodeChip>{"maestro --review <doc>"}</CodeChip> in the terminal; its results are listed here.
          </p>
        </div>
      ) : (
        <DataTable caption="Persona reviews" columns={COLUMNS} rows={reviews.data} rowKey={(r) => r.id} isCurrent={(r) => r.current} />
      )}
    </section>
  );
}
