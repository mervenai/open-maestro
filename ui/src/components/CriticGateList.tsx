import type { CriticGate } from "../api/runTypes";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { StatusBadge } from "../ds/StatusBadge";
import { verdictStatus } from "../lib/runs";

/** "step 1/2 · engineer", "turn · research", "swarm". */
function where(gate: CriticGate): string {
  const scope = gate.step != null ? `step ${gate.step}${gate.total != null ? `/${gate.total}` : ""}` : gate.scope;
  return [scope, gate.step_agent].filter(Boolean).join(" · ");
}

/**
 * Why: MAE-132/AC1 (e2 B1.2): a run's critic gates must show their findings
 * and affected files; the full Gates & Review screen comes in B2.
 * What: one list item per gate (in run order): verdict badge, critic, where it
 * ran (scope or step n/N, step agent), mode, files and every finding
 * (`loc` in mono, then the text). Renders nothing for no gates.
 * Test: RunDetail.test "lists each critic gate with its findings and files".
 */
export function CriticGateList({ gates }: { gates: CriticGate[] }) {
  if (gates.length === 0) return null;
  return (
    <ol className="list critic-gates" aria-label="Critic gates">
      {gates.map((gate) => (
        <li key={gate.n} aria-label={`Critic gate ${gate.n}`} style={{ display: "block", padding: "6px 0" }}>
          <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
            <StatusBadge status={verdictStatus(gate.verdict)} label={gate.verdict} />
            <b>{gate.critic}</b>
            <span className="small muted">{where(gate)}</span>
            <span className="small muted">{gate.mode}</span>
          </div>
          {gate.files.length > 0 && (
            <div className="row small" style={{ gap: 4, flexWrap: "wrap", marginTop: 4 }}>
              {gate.files.map((f, i) => (
                <CodeChip key={`${String(i)}-${f}`}>{f}</CodeChip>
              ))}
            </div>
          )}
          {gate.findings.length > 0 ? (
            <ul aria-label={`Findings of critic gate ${gate.n}`} style={{ margin: "4px 0 0", paddingLeft: 18 }}>
              {gate.findings.map((finding, i) => (
                <li key={i} className="small">
                  {finding.loc && <MonoText>{finding.loc}</MonoText>} {finding.text}
                </li>
              ))}
            </ul>
          ) : (
            <p className="small muted" style={{ margin: "4px 0 0" }}>
              No findings.
            </p>
          )}
        </li>
      ))}
    </ol>
  );
}
