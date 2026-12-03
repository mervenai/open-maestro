import { useMemo, useState } from "react";
import { ApiError } from "../../api/client";
import { useArtifactFileDiff, useArtifacts, type ArtifactFile, type DiffBase } from "../../api/gateQueries";
import { useMilestones } from "../../api/queries";
import { MonoText } from "../../ds/MonoText";
import { parseUnifiedDiff } from "../../lib/diff";
import { fmtWhen, shortId } from "../../lib/format";

/** Tag text per file status; `untracked` reads "new" like the preview. */
const STATUS_TAG: Record<ArtifactFile["status"], string> = {
  added: "new",
  untracked: "new · untracked",
  modified: "modified",
  deleted: "deleted",
  unchanged: "unchanged",
  excluded: "excluded",
};

/** Changed files opened on first render (each open file fetches its diff). */
const OPEN_FIRST = 1;

function errorCode(err: unknown): string {
  return err instanceof ApiError ? (err.code ?? `HTTP ${String(err.status)}`) : "request failed";
}

/** Why/What: the base label: "since run 01JE… (Dec 2 07:04) · 8f14e45" or "since HEAD · 8f14e45". Test: ArtifactDiff.test. */
function BaseLabel({ base }: { base: DiffBase }) {
  const sha = <MonoText>{base.ref.slice(0, 7)}</MonoText>;
  if (base.kind === "run" && base.run_id) {
    return (
      <span className="small muted" data-testid="artifact-base">
        Changes since run <MonoText>{shortId(base.run_id)}</MonoText> ({fmtWhen(base.at)}) · {sha}
      </span>
    );
  }
  return (
    <span className="small muted" data-testid="artifact-base">
      Changes since HEAD · {sha}
    </span>
  );
}

/**
 * Why: MAE-134/AC1: the unified diff of one artifact, readable and scrollable
 * by keyboard (`role="region"`, `tabindex=0`) without widening the page.
 * What: the preview's `.diff` table (old/new line numbers, hunk and meta
 * rows, +/− colour from tokens); text nodes only, never HTML.
 * Test: ArtifactDiff.test.
 */
function DiffTable({ path, text }: { path: string; text: string }) {
  const rows = useMemo(() => parseUnifiedDiff(text), [text]);
  return (
    <div className="diff" role="region" aria-label={`Unified diff of ${path}`} tabIndex={0}>
      <table>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className={r.kind === "meta" || r.kind === "note" ? "meta-line" : r.kind}>
              <td className="ln">{r.oldNo ?? ""}</td>
              <td className="ln">{r.newNo ?? ""}</td>
              <td>{r.text}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * Why: a milestone may match many files, so each diff loads when its file is
 * expanded (`GET /api/artifacts/diff?path=`).
 * What: a native `<details>` (keyboard: Enter/Space on the summary) with the
 * path, status and binary/truncated tags and `+N −M`; open, the diff table, a
 * "binary" or "no text" line, or the refusal code.
 * Test: ArtifactDiff.test "expands a collapsed file".
 */
function FileDiff({ milestone, base, file, initiallyOpen }: { milestone: string; base: string | null; file: ArtifactFile; initiallyOpen: boolean }) {
  const [open, setOpen] = useState(initiallyOpen);
  const diff = useArtifactFileDiff(milestone, file.path, base, open && !file.binary);
  const truncated = diff.data?.truncated ?? false;
  return (
    <li className="artifact-file" aria-label={`Artifact ${file.path}`}>
      <details
        open={open}
        onToggle={(e) => {
          setOpen(e.currentTarget.open);
        }}
      >
        <summary>
          <MonoText>{file.path}</MonoText>
          <span className={`artifact-tag artifact-tag--${file.status}`}>{STATUS_TAG[file.status]}</span>
          {file.binary && <span className="artifact-tag">binary</span>}
          {truncated && <span className="artifact-tag artifact-tag--warn">truncated at 256 KiB</span>}
          <span className="spacer" />
          <span className="small tabular artifact-counts" aria-label={`${String(file.added)} added, ${String(file.removed)} removed`}>
            <span className="artifact-add">+{file.added}</span> <span className="artifact-del">−{file.removed}</span>
          </span>
        </summary>
        {open &&
          (file.binary ? (
            <p className="small muted">Binary file: no text diff.</p>
          ) : diff.isPending ? (
            <p className="loading">Loading the diff of {file.path}…</p>
          ) : diff.isError ? (
            <p className="err-line" role="alert">
              Could not load the diff of {file.path}: {errorCode(diff.error)}
            </p>
          ) : diff.data?.diff ? (
            <DiffTable path={file.path} text={diff.data.diff} />
          ) : (
            <p className="small muted">No text changes.</p>
          ))}
      </details>
    </li>
  );
}

/**
 * Why/What: the milestone picker (every epic's milestones, `<epic>/<id>`);
 * changing it rewrites `?milestone=`. With no milestone, a "Choose a
 * milestone" placeholder is selected, so the select never shows one the
 * view is not about. Test: ArtifactDiff.test.
 */
function MilestonePicker({ value, onChange }: { value: string | null; onChange: (ref: string) => void }) {
  const plan = useMilestones();
  const options = (plan.data?.epics ?? []).flatMap((e) => [...e.milestones].sort((a, b) => a.order - b.order).map((m) => ({ ref: `${e.id}/${m.id}`, label: plan.data && plan.data.epics.length > 1 ? `${e.name} · ${m.name}` : m.name })));
  return (
    <label className="field gate-picker">
      Milestone
      <select
        value={value ?? ""}
        onChange={(e) => {
          onChange(e.target.value);
        }}
      >
        {value === null && (
          <option value="" disabled>
            Choose a milestone
          </option>
        )}
        {value !== null && !options.some((o) => o.ref === value) && <option value={value}>{value}</option>}
        {options.map((o) => (
          <option key={o.ref} value={o.ref}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

/**
 * Why: MAE-134 (build plan §3.2 B2.2, DN-e2-6): what a milestone's runs
 * changed, view-only (no Submit PR in v1, design §5.1).
 * What: the milestone picker; `GET /api/artifacts`: a friendly notice for a
 * project outside git (AC2) or any base fallback, the base label, then the
 * changed files (the first opened, each with a lazily loaded unified diff)
 * and the unchanged ones; "No changes" and "no matching files" states.
 * Test: ArtifactDiff.test.
 */
export function ArtifactDiffView({ milestone, base, onMilestone }: { milestone: string | null; base: string | null; onMilestone: (ref: string) => void }) {
  const plan = useMilestones();
  const list = useArtifacts(milestone, base);
  const body = list.data;
  const changed = body?.files.filter((f) => f.status !== "unchanged" && f.status !== "excluded") ?? [];
  const unchanged = body?.files.filter((f) => f.status === "unchanged") ?? [];
  const excluded = body?.files.filter((f) => f.status === "excluded") ?? [];
  return (
    <section className="card section-gap" aria-labelledby="artifact-diff-title">
      <div className="card-title">
        <h2 id="artifact-diff-title">Artifact diff</h2>
        <span className="spacer" />
        <span className="small muted">view only · no Submit PR in v1</span>
      </div>
      <MilestonePicker value={milestone} onChange={onMilestone} />
      {milestone === null ? (
        plan.isPending ? (
          <p className="loading">Loading the plan…</p>
        ) : plan.isError ? (
          <p className="err-line" role="alert">
            Could not load the plan: {errorCode(plan.error)}
          </p>
        ) : (
          <p className="small muted">The plan has no milestones yet.</p>
        )
      ) : list.isPending ? (
        <p className="loading">Loading the artifacts of {milestone}…</p>
      ) : list.isError ? (
        <p className="err-line" role="alert">
          Could not load the artifacts of {milestone}: {errorCode(list.error)}
        </p>
      ) : body && !body.git ? (
        <p className="notice section-gap" role="status">
          {body.notice}
        </p>
      ) : body ? (
        <>
          {body.notice && (
            <p className="notice notice--warn section-gap" role="status">
              {body.notice}
            </p>
          )}
          <div className="row section-gap" style={{ flexWrap: "wrap", gap: 8 }}>
            {body.base && <BaseLabel base={body.base} />}
            <span className="small muted">
              {changed.length} changed · {unchanged.length} unchanged
              {excluded.length > 0 && ` · ${String(excluded.length)} not shown`}
            </span>
          </div>
          {body.files.length === 0 ? (
            <div className="empty">
              <p>
                <b style={{ color: "var(--ink)" }}>No artifacts yet</b>
              </p>
              <p className="small">No file matches this milestone's artifact paths.</p>
            </div>
          ) : changed.length === 0 ? (
            <div className="empty">
              <p>
                <b style={{ color: "var(--ink)" }}>No changes</b>
              </p>
              <p className="small">Every matched artifact is unchanged since the base.</p>
            </div>
          ) : (
            <ul className="artifact-files" aria-label="Changed artifacts">
              {changed.map((f, i) => (
                <FileDiff key={`${milestone}:${base ?? ""}:${f.path}`} milestone={milestone} base={base} file={f} initiallyOpen={i < OPEN_FIRST} />
              ))}
            </ul>
          )}
          {excluded.length > 0 && (
            <>
              <h3 className="gate-sub">Not shown</h3>
              <p className="small muted">These files may hold secrets (keys, env or credential files), so their contents are never read.</p>
              <ul className="artifact-unchanged small" aria-label="Excluded artifacts">
                {excluded.map((f) => (
                  <li key={f.path}>
                    <MonoText>{f.path}</MonoText> <span className="artifact-tag artifact-tag--excluded">{STATUS_TAG.excluded}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
          {unchanged.length > 0 && (
            <>
              <h3 className="gate-sub">Unchanged</h3>
              <ul className="artifact-unchanged small" aria-label="Unchanged artifacts">
                {unchanged.map((f) => (
                  <li key={f.path}>
                    <MonoText>{f.path}</MonoText>
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      ) : null}
    </section>
  );
}
