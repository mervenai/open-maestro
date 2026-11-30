import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { PageHeader } from "../ds/PageHeader";

const INIT_PENDING_NOTE =
  "Available once the backend ships POST /api/project/init (next backend pull request).";

/**
 * Why: `/api/milestones` answers `404 not_initialized` for a directory with no
 * milestone plan; the console must say so and point to the fix instead of
 * showing an error.
 * What: explains the state and offers "Initialize project". The button stays
 * disabled (with a tooltip and a described-by note) until
 * `POST /api/project/init` exists.
 * Test: a 404 `{code:"not_initialized", path}` renders this heading, the path
 * and a disabled "Initialize project" button.
 */
export function NotInitialized({ path }: { path: string | null }) {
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
            {path ? <MonoText>{path}</MonoText> : "the project directory"}. Initializing creates the eight lifecycle
            milestones and adds the project to the registry.
          </p>
          <div className="row">
            <span title={INIT_PENDING_NOTE}>
              <Button variant="primary" disabled aria-describedby="init-pending">
                Initialize project
              </Button>
            </span>
          </div>
          <p id="init-pending" className="small muted">
            {INIT_PENDING_NOTE} Until then, run <MonoText>maestro --discover-milestones</MonoText> in the project
            directory; it creates the default plan, then reload this page.
          </p>
        </div>
      </section>
    </>
  );
}
