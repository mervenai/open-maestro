import { useId, useState } from "react";
import { Link } from "react-router";
import { ApiError } from "../../api/client";
import { REVIEWS_LIMIT, useReviewReport, useReviews, type ReviewEntry } from "../../api/gateQueries";
import { Button } from "../../ds/Button";
import { CodeChip } from "../../ds/CodeChip";
import { DataTable, type Column } from "../../ds/DataTable";
import { MonoText } from "../../ds/MonoText";
import { StatusBadge } from "../../ds/StatusBadge";
import { fmtWhen, shortId } from "../../lib/format";
import { errorCode, personaStatus } from "./gateText";
import { ReportText } from "./PersonaReviews";

/** The report the drawer shows: one persona of one listed review. */
type OpenReport = { reviewId: string; persona: string };

/** Why/What: `/gates?doc=<doc>`, the doc's Gates & review panel. Test: ReviewsList.test row link. */
const docHref = (doc: string) => `/gates?${new URLSearchParams({ doc }).toString()}`;

/**
 * Why/What: the table's columns; a persona chip whose report is stored
 * (`has_report`) is a toggle button that opens it in the drawer.
 * Test: ReviewsList.test.
 */
const columns = (open: OpenReport | null, onToggle: (next: OpenReport) => void, drawerId: string): Column<ReviewEntry>[] => [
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
        {r.personas.map((p) => {
          const badge = <StatusBadge status={personaStatus(p.result)} label={`${p.persona} ${p.result}`} />;
          const isOpen = open?.reviewId === r.id && open.persona === p.persona;
          return (
            <li key={p.persona}>
              {p.has_report ? (
                <button
                  type="button"
                  className="review-persona-btn"
                  title={`Open the ${p.persona} report`}
                  aria-pressed={isOpen}
                  aria-controls={isOpen ? drawerId : undefined}
                  onClick={() => {
                    onToggle({ reviewId: r.id, persona: p.persona });
                  }}
                >
                  {badge}
                </button>
              ) : (
                badge
              )}
            </li>
          );
        })}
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
 * Why: a listed review's reports must be readable even when its doc changed
 * or is gone (`/api/gates/report` reaches current and carried bytes only).
 * What: `GET /api/reviews/{id}/{persona}` under the table: a heading naming
 * the persona and review, a Close button, then the text (`ReportText`); a 404
 * `unknown_review` reads "No stored report".
 * Test: ReviewsList.test "opens a stored report from a persona chip".
 */
function ReviewReportDrawer({ id, open, onClose }: { id: string; open: OpenReport; onClose: () => void }) {
  const report = useReviewReport(open.reviewId, open.persona);
  return (
    <section className="gate-report section-gap" id={id} aria-label={`${open.persona} report of ${open.reviewId}`}>
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <b>{open.persona}</b>
        <MonoText>{open.reviewId}</MonoText>
        <span className="spacer" />
        <Button size="sm" onClick={onClose}>
          Close report
        </Button>
      </div>
      {report.isPending ? (
        <p className="loading small">Loading report…</p>
      ) : report.isError ? (
        <p className="small muted" role={report.error instanceof ApiError && report.error.code === "unknown_review" ? undefined : "alert"}>
          {report.error instanceof ApiError && report.error.code === "unknown_review" ? "No stored report for this review." : "Could not load the report."}
        </p>
      ) : (
        <ReportText persona={open.persona} report={report.data} />
      )}
    </section>
  );
}

/**
 * Why: MAE-133 lists persona reviews; the Gates & review panel shows one
 * doc's current bytes only, so earlier, stale and orphaned reviews need their
 * own list (e2 B1.5).
 * What: `GET /api/reviews` as a table, newest first: doc (links to
 * `/gates?doc=<doc>`; "doc not found" with the review id when no doc has that
 * stem), sha with `current`/`stale` tags (current rows highlighted), profile,
 * one chip per persona result (a chip with a stored report opens it in the
 * drawer under the table), the ledger's gate verdict, when, and the
 * `cli-review` run that wrote it; a footer says only the newest 100 are
 * listed. Loading, error (refusal code) and empty (the `maestro --review`
 * command, DN-e2-7) states. The table scrolls inside its own `.table-wrap`
 * at 400 px.
 * Test: ReviewsList.test.
 */
export function ReviewsList() {
  const reviews = useReviews();
  const [open, setOpen] = useState<OpenReport | null>(null);
  const drawerId = `${useId()}-review-report`;
  const toggle = (next: OpenReport) => {
    setOpen((cur) => (cur?.reviewId === next.reviewId && cur.persona === next.persona ? null : next));
  };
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
            Run <CodeChip>{"maestro --review <doc>"}</CodeChip> in the terminal; its results are listed here (the newest {REVIEWS_LIMIT}).
          </p>
        </div>
      ) : (
        <>
          <DataTable caption="Persona reviews" columns={columns(open, toggle, drawerId)} rows={reviews.data} rowKey={(r) => r.id} isCurrent={(r) => r.current} />
          <p className="small muted" style={{ margin: "8px 0 0" }}>
            {reviews.data.length >= REVIEWS_LIMIT
              ? `Showing newest ${String(REVIEWS_LIMIT)}; older reviews are not listed.`
              : `${String(reviews.data.length)} review${reviews.data.length === 1 ? "" : "s"}, newest first (showing newest ${String(REVIEWS_LIMIT)} at most).`}{" "}
            Click a persona chip to read its stored report.
          </p>
          {open && (
            <ReviewReportDrawer
              id={drawerId}
              open={open}
              onClose={() => {
                setOpen(null);
              }}
            />
          )}
        </>
      )}
    </section>
  );
}
