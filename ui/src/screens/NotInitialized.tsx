import { useNavigate } from "react-router";
import { errorDetail } from "../api/client";
import { useInitProject } from "../api/queries";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { PageHeader } from "../ds/PageHeader";

/**
 * Why: `/api/milestones` answers `404 not_initialized` for a directory with no
 * milestone plan (MAE-120); the console must offer the fix, not an error.
 * What: "Initialize project" posts `POST /api/project/init`; on 201/200 it
 * refetches the plan and goes to the Dashboard; a failure is shown inline.
 * Test: NotInitialized.test.tsx (init → Dashboard + refetch, error detail).
 */
export function NotInitialized({ path }: { path: string | null }) {
  // The 404 body carries the plan-file path; show the project directory once.
  const dir = path ? path.replace(/[\\/]\.open-maestro[\\/]milestones\.yaml$/, "") : null;
  const init = useInitProject();
  const navigate = useNavigate();

  const onInit = () => {
    init.mutate(undefined, { onSuccess: () => void navigate("/") });
  };

  return (
    <>
      <PageHeader title="Initialize project" sub="This directory has no milestone plan yet." />
      <section className="card" aria-labelledby="init-title">
        <div className="card-title">
          <h2 id="init-title">Project not initialized</h2>
        </div>
        <div className="stack">
          <p className="ink-2">
            No <CodeChip>.open-maestro/milestones.yaml</CodeChip> in{" "}
            {dir ? <MonoText>{dir}</MonoText> : "the project directory"}. Initializing creates the eight lifecycle
            milestones and adds the project to the registry.
          </p>
          <div className="row">
            <Button variant="primary" disabled={init.isPending} onClick={onInit}>
              {init.isPending ? "Initializing…" : "Initialize project"}
            </Button>
          </div>
          {init.isError && (
            <p className="notice notice--warn small" role="alert">
              {errorDetail(init.error)}
            </p>
          )}
        </div>
      </section>
    </>
  );
}
