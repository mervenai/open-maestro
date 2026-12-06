import { Link } from "react-router";
import type { CapabilityConfigError } from "../api/runTypes";
import { CodeChip } from "../ds/CodeChip";

/**
 * Why: e3 S2 (MAE-292 AC5, DN-e3.3): a hand-corrupted capabilities.yaml used to
 * break Launch, Ask and the header; the server now falls back to the packaged
 * catalogue and says which file is invalid, and the operator must see that.
 * What: nothing without an error; else a warning naming the file (and line)
 * with the parser's (redacted) message, saying the pickers use the packaged
 * catalogue and a model pin is refused; `adminLink` adds a link to Admin › Models.
 * Test: `ModelsTable.test.tsx` (banner), `Launch.test.tsx` (banner with link).
 */
export function ConfigErrorBanner({ error, adminLink = false }: { error: CapabilityConfigError | null | undefined; adminLink?: boolean }) {
  if (!error) return null;
  return (
    <div className="notice notice--warn" role="alert" aria-label="Capability file invalid" style={{ marginBottom: 16 }}>
      <p>
        The capability file <CodeChip>{error.file}</CodeChip>
        {error.line != null ? ` (line ${error.line})` : ""} is invalid, so the model lists use the packaged catalogue and a
        launch pinned to a model is refused until it is fixed.
        {adminLink && (
          <>
            {" "}
            See <Link to="/admin/models">Admin › Models</Link>.
          </>
        )}
      </p>
      <pre className="small muted" style={{ whiteSpace: "pre-wrap", margin: "6px 0 0" }}>
        {error.message}
      </pre>
    </div>
  );
}
