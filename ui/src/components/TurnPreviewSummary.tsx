import type { TurnPreview } from "../api/runTypes";
import { MonoText } from "../ds/MonoText";
import { previewLine } from "../lib/runs";

const ROLE_LABEL = { research: "research", writer: "writer", single: "single" } as const;

/**
 * Why: e2.1 S1 (MAE-201, MAE-199; DN-e2.1-4): approval must cover every agent
 * the turn will call; the rehearsal's sheet hid a research → writer hand-off.
 * What: the rule-based preview: one plain line (`previewLine`), each step's
 * agent, role and runtime/model, why chain is forced off, and an "expected"
 * label when the router may pick another agent (Ask, M-8). While a preview
 * loads, or the one on hand is for an earlier choice (`stale`), it says
 * "updating…" rather than show steps that may not be this launch's; a failed
 * preview says it is unavailable. Both containers are `aria-live="polite"`,
 * so a screen reader hears the preview change as the choice changes.
 * Test: LaunchConfirm.test.tsx, Ask.test.tsx.
 */
export function TurnPreviewSummary({ preview, pending, failed, stale }: { preview: TurnPreview | undefined; pending: boolean; failed: boolean; stale: boolean }) {
  if (!preview || stale) {
    return (
      <span className="muted small" aria-live="polite">
        {failed ? "preview unavailable" : pending || stale ? "updating…" : "—"}
      </span>
    );
  }
  return (
    <div data-testid="turn-preview" aria-live="polite">
      <div>
        {previewLine(preview)}
        {preview.expected && <span className="muted small"> · expected: the router may pick another agent</span>}
      </div>
      {preview.steps.length > 0 && (
        <ol className="small" style={{ margin: "4px 0 0", paddingLeft: 18 }}>
          {preview.steps.map((s, i) => (
            <li key={`${s.agent}-${String(i)}`}>
              <b>{s.agent}</b> <span className="muted">{ROLE_LABEL[s.role]}</span> on <MonoText>{[s.runtime ?? "router", s.model ?? "model per step"].join("/")}</MonoText>
            </li>
          ))}
        </ol>
      )}
      {preview.chain_forced_off && preview.chain_forced_reason && (
        <div className="small muted" data-testid="chain-forced-reason">
          Chain forced off: {preview.chain_forced_reason}
        </div>
      )}
    </div>
  );
}
