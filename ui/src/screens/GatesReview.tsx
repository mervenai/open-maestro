import { Link, useSearchParams } from "react-router";
import { useGateDocs, useGateStatus, type GateDoc } from "../api/gateQueries";
import { useMilestones } from "../api/queries";
import { useRun } from "../api/runQueries";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { PageHeader } from "../ds/PageHeader";
import { StatusBadge } from "../ds/StatusBadge";
import { shortId } from "../lib/format";
import { resolveCurrentOrLast } from "../lib/milestones";
import { ArtifactDiffView } from "./gates/ArtifactDiff";
import { CriticPanel, RunGates } from "./gates/CriticPanel";
import { docLabel, errorCode } from "./gates/gateText";
import { PersonaReviews } from "./gates/PersonaReviews";
import { ReviewCommand } from "./gates/ReviewCommand";
import { ReviewsList } from "./gates/ReviewsList";
import "./gates/gates.css";

type Tab = "gates" | "reviews" | "artifacts";

/**
 * Why: the selected doc's whole gate picture (MAE-132, MAE-133).
 * What: `GET /api/gates?doc=`: the doc and its sha, the ledger verdict
 * (problems listed when not passed), the persona reviews (persona-gated docs
 * only), the critic gates by run, and the review command box (DN-e2-7).
 * Loading, error (with the refusal code) and not-gated states.
 * Test: GatesReview.test.
 */
function DocPanel({ doc, focusRun }: { doc: string; focusRun: string | null }) {
  const status = useGateStatus(doc);
  if (status.isPending) return <p className="loading">Loading gates for {doc}…</p>;
  if (status.isError) {
    return (
      <p className="err-line" role="alert">
        Could not load the gates of <CodeChip>{doc}</CodeChip>: {errorCode(status.error)}
      </p>
    );
  }
  const s = status.data;
  const personas = s.rows.filter((r) => r.kind === "persona");
  const gated = personas.length > 0;
  return (
    <>
      <section className="card section-gap" aria-labelledby="doc-gate-title">
        <div className="card-title">
          <h2 id="doc-gate-title">Review gate</h2>
        </div>
        <div className="row small" style={{ gap: 8, flexWrap: "wrap" }}>
          <CodeChip>{s.doc}</CodeChip>
          <span className="muted">
            sha <MonoText>{s.sha}</MonoText>
          </span>
          {gated ? (
            <StatusBadge status={s.gate_passed ? "pass" : "block"} label={s.gate_passed ? "Gate passed" : "Gate not passed"} />
          ) : (
            <span className="muted">Not persona-gated: critic gates only.</span>
          )}
        </div>
        {s.problems.length > 0 && (
          <ul className="small" aria-label="Gate problems" style={{ margin: "8px 0 0", paddingLeft: 18 }}>
            {s.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}
        {gated && (
          <>
            <h3 className="gate-sub">Persona reviews</h3>
            <PersonaReviews doc={s.doc} sha={s.sha} rows={personas} />
          </>
        )}
      </section>
      <section className="card section-gap" aria-labelledby="critic-gates-title">
        <div className="card-title">
          <h2 id="critic-gates-title">Critic gates</h2>
        </div>
        <CriticPanel rows={s.rows} focusRun={focusRun} />
      </section>
      {gated && <ReviewCommand doc={s.doc} gatePassed={s.gate_passed} />}
    </>
  );
}

/**
 * Why: a `?run=` deep link from Run detail (B2.1) must show that run's gates
 * even when its gates name only code files (or another doc is picked).
 * What: every gate of the run with decisions (and the form once it ended).
 * Test: GatesReview.test deep-link case.
 */
function RunCard({ runId }: { runId: string }) {
  return (
    <section className="card section-gap" aria-labelledby="run-gates-title">
      <div className="card-title">
        <h2 id="run-gates-title">
          Run <MonoText>{shortId(runId)}</MonoText>
        </h2>
      </div>
      <RunGates runId={runId} rows={[]} ns={null} />
    </section>
  );
}

/**
 * Why: the doc picker (e2 B2): which docs have gates to look at.
 * What: a select of `GET /api/gates/docs` (label: path, open BLOCKs, gate
 * state, critic gate count); changing it rewrites `?doc=` and keeps `?run=`.
 * Test: GatesReview.test "switches docs from the picker".
 */
function DocPicker({ docs, value, onChange }: { docs: GateDoc[]; value: string | null; onChange: (doc: string) => void }) {
  return (
    <label className="field gate-picker">
      Document
      <select
        value={value ?? ""}
        onChange={(e) => {
          onChange(e.target.value);
        }}
      >
        {value !== null && !docs.some((d) => d.doc === value) && <option value={value}>{value}</option>}
        {docs.map((d) => (
          <option key={d.doc} value={d.doc}>
            {docLabel(d)}
          </option>
        ))}
      </select>
    </label>
  );
}

/**
 * Why/What: the run's gate files in order for a `?run=` link (`docs` null
 * when there is no run or its record failed to load); `settled` is false
 * while the record is loading, so the screen does not mount a doc it would
 * switch away from. Test: deep-link cases.
 */
function useRunDocs(runId: string | null): { settled: boolean; docs: string[] | null } {
  const run = useRun(runId);
  if (runId === null) return { settled: true, docs: null };
  if (run.isPending) return { settled: false, docs: null };
  if (!run.data) return { settled: true, docs: null };
  return { settled: true, docs: (run.data.critic_gates ?? []).flatMap((g) => g.files.map((f) => f.replace(/^\.\//, ""))) };
}

/** Why/What: `?milestone=`, else the plan's current milestone, else its last one when all are done (`<epic>/<id>`), else null. Test: ArtifactDiff.test default and all-completed cases. */
function useDiffMilestone(param: string | null): string | null {
  const plan = useMilestones();
  if (param) return param;
  const current = plan.data ? resolveCurrentOrLast(plan.data) : null;
  return current ? `${current.epic.id}/${current.milestone.id}` : null;
}

/**
 * Why: MAE-132 / MAE-133, build plan §3.2 B2.1: one screen for critic verdicts
 * (findings, files, decisions, Acknowledge / Override on ended runs) and the
 * persona reviews of the project's gated docs, with the review command
 * (DN-e2-7), and the milestone artifact diff (B1.6, MAE-134).
 * What: view switch "Gates & review" / "Reviews" / "Artifacts" (pressed
 * toggle buttons, not ARIA tabs), kept in `?view=reviews|artifacts`. Reviews
 * (B1.5) lists every stored persona review; a row opens `?doc=` here.
 * Artifacts: the Milestones board and Run
 * detail can link to a milestone's diff (`?milestone=<epic>/<id>`, optional
 * `?base=run:<id>`; default the current milestone). The doc comes from a
 * non-empty `?doc=`, else (once the `?run=` record has loaded) the first gate
 * file of the run that the picker lists, else the first listed doc. `?run=` highlights that run in the doc's
 * critic panel, or, when no gate of the run touched the doc, shows the run's
 * gates in a card on top. Live: `critic.decision`,
 * `chain.critic_gate` and `run.completed` frames refetch these queries
 * (`events.ts`). Empty state: "No critic verdict yet" with a link to Launch.
 * Test: GatesReview.test.
 */
export function GatesReview() {
  const [params, setParams] = useSearchParams();
  const view = params.get("view");
  const tab: Tab = view === "reviews" || view === "artifacts" ? view : "gates";
  const diffMilestone = useDiffMilestone(params.get("milestone"));
  const docs = useGateDocs();
  const runParam = params.get("run");
  const run = useRunDocs(runParam);
  const runDocs = run.docs;
  const listed = docs.data ?? [];
  // `||`: an empty `?doc=` is no doc (the API refuses `doc=""` with 422).
  const docParam = params.get("doc") || null;
  const doc = docParam ?? (run.settled ? (runDocs?.find((f) => listed.some((d) => d.doc === f)) ?? listed[0]?.doc ?? null) : null);
  // The run's own card only when the doc panel does not already list it.
  const showRunCard = runParam !== null && runDocs !== null && (doc === null || !runDocs.includes(doc));

  const setParam = (key: string, value: string | null) => {
    const p = new URLSearchParams(params);
    if (value === null) p.delete(key);
    else p.set(key, value);
    // A run baseline belongs to the milestone it was opened for.
    if (key === "milestone") p.delete("base");
    setParams(p, { replace: true });
  };
  const pick = (next: string) => {
    setParam("doc", next);
  };

  const tabButton = (id: Tab, label: string) => (
    <button
      type="button"
      aria-pressed={tab === id}
      onClick={() => {
        setParam("view", id === "gates" ? null : id);
      }}
    >
      {label}
    </button>
  );

  return (
    <>
      <PageHeader title="Gates & Review" sub="Critic verdicts and persona reviews of the project's docs. Decisions are recorded on the run; reviews run from the terminal." />
      <div className="tabs" role="group" aria-label="Gates & Review views">
        {tabButton("gates", "Gates & review")}
        {tabButton("reviews", "Reviews")}
        {tabButton("artifacts", "Artifacts")}
      </div>
      {tab === "reviews" ? (
        <ReviewsList />
      ) : tab === "artifacts" ? (
        <ArtifactDiffView
          milestone={diffMilestone}
          base={params.get("base")}
          onMilestone={(ref) => {
            setParam("milestone", ref);
          }}
        />
      ) : (
        <div>
          {showRunCard && <RunCard runId={runParam} />}
          {docs.isPending || (docParam === null && !run.settled) ? (
            <p className="loading">Loading reviewed docs…</p>
          ) : docs.isError ? (
            <p className="err-line" role="alert">
              Could not list the reviewed docs: {errorCode(docs.error)}
            </p>
          ) : listed.length === 0 && doc === null ? (
            <div className="card section-gap">
              <div className="empty">
                <p>
                  <b style={{ color: "var(--ink)" }}>No critic verdict yet</b>
                </p>
                <p className="small">
                  Gates appear when a run's critic reviews a doc or a blueprint is in <CodeChip>docs/</CodeChip>. <Link to="/launch">Go to Launch</Link>
                </p>
              </div>
            </div>
          ) : (
            <>
              <DocPicker docs={listed} value={doc} onChange={pick} />
              {doc !== null && <DocPanel key={doc} doc={doc} focusRun={runParam} />}
            </>
          )}
        </div>
      )}
    </>
  );
}
