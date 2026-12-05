import type { Prompt } from "../api/runTypes";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { StatusBadge } from "../ds/StatusBadge";
import { historyLine, resolvedTarget } from "../lib/runs";

/**
 * Why: MAE-123: each playbook prompt shows its id, agent hint, read-only
 * flag, prerequisite, tags, target artifact and run history, and stays
 * locked until its `after` prerequisite has run.
 * What: the preview's `.prompt-card` with a Select button ("Requires
 * <after>" and disabled when locked; "Selected" when chosen).
 * Test: Launch.test asserts the locked button and the history line.
 */
export function PromptCard({ prompt, selected, onSelect }: { prompt: Prompt; selected: boolean; onSelect: (id: string) => void }) {
  const locked = !prompt.afterSatisfied;
  const titleId = `prompt-${prompt.id}-title`;
  const cls = ["prompt-card", selected ? "is-selected" : "", locked ? "is-locked" : ""].filter(Boolean).join(" ");
  return (
    <article className={cls} aria-labelledby={titleId}>
      <div className="row">
        <CodeChip>{prompt.id}</CodeChip>
        <span className="spacer" />
        {selected && <StatusBadge status="in_progress" label="selected" />}
      </div>
      <h3 id={titleId}>{prompt.title}</h3>
      <div className="meta">
        <span>
          agent_hint <b>{prompt.agentHint ?? "router"}</b>
        </span>
        <span>
          · read_only <b>{prompt.readOnly ? "yes" : "no"}</b>
        </span>
        {prompt.after.length > 0 && (
          <span>
            · after <b>{prompt.after.join(" | ")}</b>
          </span>
        )}
      </div>
      {prompt.tags.length > 0 && (
        <div className="meta">
          {prompt.tags.map((t) => (
            <CodeChip key={t}>{t}</CodeChip>
          ))}
        </div>
      )}
      {prompt.target && (
        <div className="small muted">
          Writes <MonoText>{resolvedTarget(prompt)}</MonoText>
        </div>
      )}
      <div className="history">{historyLine(prompt)}</div>
      <Button
        size="sm"
        variant={selected ? "primary" : "default"}
        disabled={locked}
        aria-pressed={selected}
        onClick={() => {
          onSelect(prompt.id);
        }}
      >
        {locked ? `Requires ${prompt.after.join(" or ")}` : selected ? "Selected" : "Select"}{" "}
        <span className="visually-hidden">{prompt.id}</span>
      </Button>
    </article>
  );
}
