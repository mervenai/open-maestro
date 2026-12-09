import { useState } from "react";
import { errorDetail } from "../api/client";
import { useOpenProject, usePinProject, useProject, useProjects } from "../api/queries";
import type { RegistryProject } from "../api/types";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { DataTable, type Column } from "../ds/DataTable";
import { MonoText } from "../ds/MonoText";
import { PageHeader } from "../ds/PageHeader";
import { normalizeProjectSummary } from "../lib/milestones";
import { fmtStamp } from "../lib/format";
import { openedMessage, PROJECT_STRINGS } from "../lib/projects";

/**
 * Why: favourites sort first in the picker (pinning is server side).
 * What: the star toggle for `pinned`; `aria-pressed` reflects the state.
 * Test: Projects.test "pin toggles".
 */
function PinButton({ project, onToggle }: { project: RegistryProject; onToggle: (p: RegistryProject) => void }) {
  return (
    <button
      type="button"
      className="pin-btn"
      aria-pressed={project.pinned}
      aria-label={`${project.pinned ? "Unpin" : "Pin"} ${project.name}`}
      title={project.pinned ? "Unpin" : "Pin to top"}
      onClick={() => {
        onToggle(project);
      }}
    >
      {project.pinned ? "★" : "☆"}
    </button>
  );
}

/**
 * Why: MAE-119 / OQ-e1-2: one console serves one project, so "Open" asks the
 * API to find or spawn that project's console and hands the browser to it.
 * What: a `spawned` URL carries a single-use token in its fragment, so it is
 * only passed to `window.open` (and to the fallback link), never logged. An
 * `existing` URL is token-less. The demo refuses to open other consoles (409
 * `disabled_in_demo`, h1 MAE-309), so it shows no Open at all, and Open
 * waits for `/api/project` so it never flashes there.
 * Test: Projects.test (spawned → window.open + toast, existing → note, 504 → detail,
 * no Open on the demo, none while /api/project is pending).
 */
export function Projects() {
  const list = useProjects();
  const current = useProject();
  const pin = usePinProject();
  const open = useOpenProject();
  const [toast, setToast] = useState<{ text: string; url: string | null } | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});

  const currentId = current.data?.registry_id;
  const isDemo = current.data?.demo === true;
  // No Open until /api/project has said whether this is the demo (no flash; critique F12).
  const offerOpen = current.data !== undefined && !isDemo;

  const onOpen = (p: RegistryProject) => {
    setErrors((e) => ({ ...e, [p.id]: "" }));
    open.mutate(p.id, {
      onSuccess: (r) => {
        window.open(r.url, "_blank", "noopener");
        setToast({ text: openedMessage(r), url: r.mode === "spawned" ? r.url : null });
      },
      onError: (err) => {
        setErrors((e) => ({ ...e, [p.id]: errorDetail(err) }));
      },
    });
  };

  const columns: Column<RegistryProject>[] = [
    {
      key: "project",
      header: "Project",
      cell: (p) => {
        const dim = p.missing || !p.initialized;
        return (
          <span className={p.missing ? "is-missing" : undefined}>
            <PinButton project={p} onToggle={(x) => {
                pin.mutate({ id: x.id, pinned: !x.pinned });
              }} />
            <b className={dim ? "muted" : undefined}>{p.name}</b>
            {p.id === currentId && isDemo && (
              <>
                {" "}
                <span className="tag-phase tag-demo">demo</span>
              </>
            )}
            {p.missing && (
              <>
                {" "}
                <span className="tag-phase">{PROJECT_STRINGS.PATH_NOT_FOUND}</span>
              </>
            )}
            {!p.missing && !p.initialized && (
              <>
                {" "}
                <span className="muted small">{PROJECT_STRINGS.NOT_INITIALISED}</span>
              </>
            )}
            {p.live && (
              <>
                {" "}
                <span className="code-chip" title={`Console running (pid ${p.live.pid})`}>
                  live :{p.live.port}
                </span>
              </>
            )}
          </span>
        );
      },
    },
    {
      key: "milestone",
      header: "Current milestone",
      cell: (p) => {
        const s = normalizeProjectSummary(p.summary);
        if (!p.initialized) {
          return (
            <span className="muted">
              No <CodeChip>.open-maestro/</CodeChip>
            </span>
          );
        }
        return s.current ?? <span className="muted">—</span>;
      },
    },
    {
      key: "overall",
      header: "Overall",
      numeric: true,
      cell: (p) => {
        const { pct } = normalizeProjectSummary(p.summary);
        return pct === null ? <span className="muted">—</span> : `${pct}%`;
      },
    },
    { key: "opened", header: "Last opened", cell: (p) => <span className="tabular">{fmtStamp(p.last_opened)}</span> },
    { key: "path", header: "Path", cell: (p) => (
        <span className="path-cell" title={p.path}>
          <MonoText>{p.path}</MonoText>
        </span>
      ),
    },
    {
      key: "actions",
      header: "",
      cell: (p) => {
        const busy = open.isPending && open.variables === p.id;
        return (
          <>
            <div className="row">
              {offerOpen && (
                <Button
                  size="sm"
                  variant={p.id === currentId ? "primary" : "default"}
                  disabled={p.missing || busy}
                  aria-label={`Open ${p.name}`}
                  onClick={() => {
                    onOpen(p);
                  }}
                >
                  {busy ? "Opening…" : "Open"}
                </Button>
              )}
              {!p.missing && !p.initialized && (
                <span title={PROJECT_STRINGS.INIT_HINT}>
                  <Button size="sm" disabled aria-label={`Initialize ${p.name}`}>
                    Initialize project
                  </Button>
                </span>
              )}
            </div>
            {errors[p.id] && (
              <p className="notice notice--warn small" role="alert" style={{ marginTop: 6 }}>
                {errors[p.id]}
              </p>
            )}
          </>
        );
      },
    },
  ];

  return (
    <>
      <PageHeader
        title="Projects"
        sub={
          <>
            Registry at <CodeChip>~/.open-maestro/projects.yaml</CodeChip>. One project per console process.
          </>
        }
      />
      {toast && (
        <div className="notice" role="status" style={{ marginBottom: 12 }}>
          {toast.text}
          {toast.url && (
            <>
              {" "}
              <a href={toast.url} target="_blank" rel="noopener">
                Nothing opened? Open it here.
              </a>
            </>
          )}
        </div>
      )}
      {list.isPending && (
        <p className="loading" role="status">
          Loading projects…
        </p>
      )}
      {list.isError && (
        <div className="notice notice--warn" role="alert">
          <p>Could not load the project registry ({errorDetail(list.error)}).</p>
          <div className="row" style={{ marginTop: 8 }}>
            <Button
              size="sm"
              onClick={() => {
                void list.refetch();
              }}
            >
              Retry
            </Button>
          </div>
        </div>
      )}
      {list.data && (
        <DataTable
          caption="Registered projects"
          columns={columns}
          rows={list.data.projects}
          rowKey={(p) => p.id}
          isCurrent={(p) => p.id === currentId}
          empty={PROJECT_STRINGS.EMPTY}
        />
      )}
      <p className="small muted section-gap">
        Initialize works on the project this console serves. For another project, open its console first.
      </p>
    </>
  );
}
