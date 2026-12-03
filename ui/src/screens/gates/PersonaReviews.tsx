import { useId, useState, type ReactNode } from "react";
import { ApiError } from "../../api/client";
import { useGateReport, type GateRow } from "../../api/gateQueries";
import { Button } from "../../ds/Button";
import { MonoText } from "../../ds/MonoText";
import { StatusBadge } from "../../ds/StatusBadge";
import { fmtWhen, shortId } from "../../lib/format";
import { PERSONA_PREFIX, personaDetail, personaStatus } from "./gateText";

/**
 * Why: both report drawers (this panel's and the Reviews list's) must show
 * model-written markdown the same safe way: never rendered as HTML.
 * What: an optional `note`, the report's path (and "cut at 256 KiB"), then
 * the text as a text node in a scrollable, focusable `<pre>`.
 * Test: GatesReview.test "opens a persona report as text"; ReviewsList.test.
 */
export function ReportText({ id, persona, report, note }: { id?: string; persona: string; report: { path: string; text: string; truncated: boolean }; note?: ReactNode }) {
  return (
    <div className="gate-report" id={id}>
      {note}
      <p className="small muted" style={{ margin: "0 0 6px" }}>
        <MonoText>{report.path}</MonoText>
        {report.truncated && " · cut at 256 KiB"}
      </p>
      <pre className="gate-report-text" role="region" tabIndex={0} aria-label={`${persona} report`}>
        {report.text}
      </pre>
    </div>
  );
}

/**
 * Why: MAE-133: a persona's RESULT line says pass or fail; the quoted findings
 * are in the report `deep_review` stored for these bytes.
 * What: fetches `GET /api/gates/report` while open and renders the text as a
 * text node in a `<pre>` (model-written markdown is never rendered as HTML);
 * a 404 `unknown_report` reads "No stored report"; a cut report says so. A
 * `carried` row's report is the earlier version's (`report.sha !== docSha`),
 * and says so (DN-e2-4).
 * Test: GatesReview.test "opens a persona report as text", "says a carried
 * row's report is of an earlier version".
 */
function ReportDrawer({ id, doc, docSha, persona }: { id: string; doc: string; docSha: string; persona: string }) {
  const report = useGateReport(doc, persona, true);
  if (report.isPending) return <p className="loading small">Loading report…</p>;
  if (report.isError) {
    const missing = report.error instanceof ApiError && report.error.code === "unknown_report";
    return (
      <p className="small muted" role={missing ? undefined : "alert"}>
        {missing ? "No stored report for these bytes; the ledger keeps the counts only." : "Could not load the report."}
      </p>
    );
  }
  return (
    <ReportText
      id={id}
      persona={persona}
      report={report.data}
      note={
        report.data.sha !== docSha && (
          <p className="small" style={{ margin: "0 0 6px" }}>
            Report of an earlier version (sha <MonoText>{shortId(report.data.sha)}</MonoText>); the result was carried over.
          </p>
        )
      }
    />
  );
}

/**
 * Why: MAE-133: persona reviews are listed with their ledger status for the
 * doc's current bytes; a `carried` row must be explained, not read as a fresh
 * pass (DN-e2-4).
 * What: one row per persona (blind-reader, fidelity, quote-context, then any
 * other ledger gate): status chip, when it was recorded, what it means, and a
 * "Report" toggle (not for `missing`/`skipped`) that opens the report drawer
 * under the row.
 * Test: GatesReview.test "lists persona rows with carried explained".
 */
export function PersonaReviews({ doc, sha, rows }: { doc: string; sha: string; rows: GateRow[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const idBase = useId();
  return (
    <ul className="list gate-personas" aria-label="Persona reviews">
      {rows.map((row) => {
        const persona = row.gate.replace(PERSONA_PREFIX, "");
        const hasReport = row.result !== "missing" && row.result !== "skipped";
        const isOpen = open === persona;
        const drawerId = `${idBase}-report-${persona}`;
        return (
          <li key={row.gate} aria-label={`Persona ${persona}`} style={{ display: "block", padding: "8px 0" }}>
            <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              <b>{persona}</b>
              <StatusBadge status={personaStatus(row.result)} label={row.result} />
              {row.at && <span className="small muted">{fmtWhen(row.at)}</span>}
              <span className="spacer" />
              {hasReport && (
                <Button
                  size="sm"
                  aria-expanded={isOpen}
                  aria-controls={isOpen ? drawerId : undefined}
                  onClick={() => {
                    setOpen(isOpen ? null : persona);
                  }}
                >
                  {isOpen ? "Hide report" : "Report"}
                </Button>
              )}
            </div>
            <p className="small muted" style={{ margin: "4px 0 0" }}>
              {personaDetail(row)}
            </p>
            {isOpen && <ReportDrawer id={drawerId} doc={doc} docSha={sha} persona={persona} />}
          </li>
        );
      })}
    </ul>
  );
}
