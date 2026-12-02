import { useState, type SubmitEvent } from "react";
import { ApiError, errorDetail } from "../../api/client";
import { isMemoryUnavailable, useMemorySearch, useMemoryStatus, useRememberNote } from "../../api/memoryQueries";
import { MEMORY_NOTE_TYPES, type MemoryNote, type MemoryNoteType } from "../../api/notesTypes";
import { Button } from "../../ds/Button";
import { CodeChip } from "../../ds/CodeChip";
import { showToast } from "../../ds/toastStore";

const NOTE_TYPE_LABELS: Record<MemoryNoteType, string> = {
  note: "Note",
  decision: "Decision",
  gotcha: "Gotcha",
  milestone: "Milestone",
};

/**
 * Why: absent memory (demo, CI, many installs) is the common case and must
 * read as a calm state with a way forward, never as an error (DN-e2-8).
 * What: a `.notice` titled "Memory not available" with the server's reason
 * (which carries the install hint).
 * Test: TodosNotes.test "memory absent notice".
 */
function MemoryUnavailable({ reason }: { reason: string | null | undefined }) {
  return (
    <div className="notice" role="note" aria-label="Memory not available">
      <b>Memory not available</b>
      <p className="small" style={{ margin: "4px 0 0" }}>
        {reason ?? "Project memory is not available for this console."}
      </p>
    </div>
  );
}

function SearchResults({ q }: { q: string }) {
  const search = useMemorySearch(q, true);
  if (!q.trim()) return null;
  if (search.isPending) return <p className="muted small">Searching…</p>;
  if (search.error) {
    return <p className="muted small">{isMemoryUnavailable(search.error) ? "Memory is not available." : errorDetail(search.error)}</p>;
  }
  const results = search.data.results;
  if (results.length === 0) return <p className="muted small">No notes match “{q.trim()}”.</p>;
  return (
    <ul className="stack" aria-label="Search results" style={{ listStyle: "none", padding: 0, margin: 0 }}>
      {results.map((r) => (
        <li key={r.permalink}>
          <b>{r.title}</b>
          {r.snippet && <div className="small">{r.snippet}</div>}
          <CodeChip>{r.permalink}</CodeChip>
        </li>
      ))}
    </ul>
  );
}

function RememberForm({ onUnavailable }: { onUnavailable: () => void }) {
  const remember = useRememberNote();
  const [content, setContent] = useState("");
  const [noteType, setNoteType] = useState<MemoryNoteType>("note");
  const [saved, setSaved] = useState<MemoryNote | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  function submit(e: SubmitEvent<HTMLFormElement>) {
    e.preventDefault();
    const text = content.trim();
    if (!text) return;
    setProblem(null);
    remember.mutate(
      { content: text, note_type: noteType },
      {
        onSuccess: (note) => {
          setSaved(note);
          setContent("");
          showToast(note.duplicate ? `Already in memory · ${note.path}` : `Remembered · ${note.path}`);
        },
        onError: (err) => {
          if (isMemoryUnavailable(err)) {
            onUnavailable();
            return;
          }
          if (err instanceof ApiError && err.status === 401) return; // the session screen takes over
          setProblem(errorDetail(err));
        },
      },
    );
  }

  return (
    <form aria-label="Remember a note" onSubmit={submit} className="stack">
      <div className="field-row">
        <label className="field" htmlFor="remember-content">
          Remember
        </label>
        <textarea
          id="remember-content"
          value={content}
          placeholder="A decision, gotcha or fact a future session should know"
          onChange={(e) => {
            setContent(e.target.value);
          }}
        />
      </div>
      <div className="row">
        <label className="field" htmlFor="remember-type" style={{ margin: 0 }}>
          Type
        </label>
        <select
          id="remember-type"
          value={noteType}
          style={{ width: "auto" }}
          onChange={(e) => {
            setNoteType(e.target.value as MemoryNoteType);
          }}
        >
          {MEMORY_NOTE_TYPES.map((t) => (
            <option key={t} value={t}>
              {NOTE_TYPE_LABELS[t]}
            </option>
          ))}
        </select>
        <span className="spacer" />
        <Button type="submit" variant="primary" size="sm" disabled={remember.isPending || !content.trim()}>
          Remember
        </Button>
      </div>
      {problem && (
        <p className="notice notice--warn small" role="alert">
          {problem}
        </p>
      )}
      {saved && (
        <p className="small muted" role="status">
          {saved.duplicate ? "Already in memory: " : "Saved to "}
          <CodeChip>{saved.path}</CodeChip>
        </p>
      )}
    </form>
  );
}

/**
 * Why: MAE-135/AC3 — find and record project notes in Basic Memory without
 * leaving the console.
 * What: reads `/api/memory/status` first; when memory is on, a search box
 * with results (title, snippet, permalink) and the "Remember" form; when it
 * is off (or a request answers 503), the calm {@link MemoryUnavailable}
 * notice. Search only runs on submit, and never while memory is off.
 * Test: TodosNotes.test memory cases.
 */
export function NotesPanel() {
  const status = useMemoryStatus();
  const [draft, setDraft] = useState("");
  const [q, setQ] = useState("");
  const [lost, setLost] = useState(false);

  let body;
  if (status.isPending) {
    body = <p className="muted small">Checking project memory…</p>;
  } else if (status.error || !status.data.available || lost) {
    body = <MemoryUnavailable reason={status.data?.reason ?? (status.error ? errorDetail(status.error) : null)} />;
  } else {
    body = (
      <div className="stack">
        <form
          role="search"
          aria-label="Search notes"
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            setQ(draft);
          }}
        >
          <input
            type="text"
            aria-label="Search notes"
            placeholder="Search notes"
            value={draft}
            maxLength={200}
            style={{ flex: 1, width: "auto" }}
            onChange={(e) => {
              setDraft(e.target.value);
            }}
          />
          <Button type="submit" size="sm" disabled={!draft.trim()}>
            Search
          </Button>
        </form>
        <SearchResults q={q} />
        <RememberForm
          onUnavailable={() => {
            setLost(true);
          }}
        />
      </div>
    );
  }

  return (
    <section className="card" aria-labelledby="notes-title">
      <div className="card-title">
        <h2 id="notes-title">Notes</h2>
        {status.data?.available && status.data.project && <CodeChip>{status.data.project}</CodeChip>}
      </div>
      {body}
    </section>
  );
}
