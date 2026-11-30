import type { ConsoleDefault, ModelInfo, Prompt } from "../api/runTypes";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { fmtCost, shortId } from "../lib/format";
import { CONSOLE_DEFAULT, consoleDefaultLabel, enforcedPin } from "../lib/runs";
import { RunConflict } from "./RunConflict";

export interface LaunchConfirmProps {
  prompt: Prompt;
  models: ModelInfo[];
  /** The console's CLI pins; the select's first option ("" = send no model/runtime). */
  consoleDefault: ConsoleDefault;
  modelId: string;
  onModelChange: (id: string) => void;
  /** MAE-201: whether the turn may plan a multi-agent chain. */
  chain: boolean;
  onChainChange: (chain: boolean) => void;
  onLaunch: () => void;
  onCancel: () => void;
  pending: boolean;
  /** Run currently holding the lock, as the live store knows it. */
  activeRunId: string | null;
  error: unknown;
}

/**
 * Why: the operator approves every launch before anything is written (design
 * §6, D-6: permission mode is `auto` and shown read-only).
 * What: the preview's forest "Confirm launch" sheet: prompt, agent (from
 * agent_hint, else the router), model select, the runtime every step is
 * held to (MAE-191), the chain toggle (MAE-201), permission mode, read-only,
 * cost tier, estimate (the prompt's last cost when known), and Launch /
 * Cancel with the lock-held error line.
 * Test: Launch.test drives model choice, the chain toggle, Launch and the 409 line.
 */
export function LaunchConfirm({ prompt, models, consoleDefault, modelId, onModelChange, chain, onChainChange, onLaunch, onCancel, pending, activeRunId, error }: LaunchConfirmProps) {
  const model = models.find((m) => m.id === modelId) ?? null;
  const pin = enforcedPin(model, consoleDefault, models);
  const runtime = pin.runtime ?? "router";
  const pinLabel = pin.runtime ? [pin.runtime, pin.model ?? "model per step"].join("/") : null;
  const lastCost = prompt.history?.cost ?? null;
  return (
    <section className="launch-confirm" aria-labelledby="lc-title">
      <header>
        <h2 id="lc-title" style={{ color: "inherit" }}>
          Confirm launch
        </h2>
        <p>Your approval before any code is written.</p>
      </header>
      <div className="body">
        <dl className="kv">
          <dt>Prompt</dt>
          <dd>
            <CodeChip>{prompt.id}</CodeChip> {prompt.title}
          </dd>
          <dt>Agent</dt>
          <dd>
            {prompt.agentHint ?? "router"} <span className="muted small">{prompt.agentHint ? "from agent_hint" : "no agent_hint"}</span>
          </dd>
          <dt>
            <label htmlFor="lc-model">Model</label>
          </dt>
          <dd>
            <select
              id="lc-model"
              value={modelId}
              onChange={(e) => {
                onModelChange(e.target.value);
              }}
            >
              <option value={CONSOLE_DEFAULT}>{consoleDefaultLabel(consoleDefault)}</option>
              {models.map((m) => (
                <option key={m.id} value={m.id} disabled={m.available === false}>
                  {m.id}
                  {m.available === false ? " (unavailable)" : ""}
                </option>
              ))}
            </select>
          </dd>
          <dt>Runtime</dt>
          <dd data-testid="lc-runtime">
            <MonoText>{runtime}</MonoText>{" "}
            <span className="muted small">{pinLabel ? `enforced for every step: ${pinLabel}` : "no pin: each step picks its own"}</span>
          </dd>
          <dt>Chain</dt>
          <dd>
            <label className="check">
              <input
                type="checkbox"
                aria-label="Chain"
                checked={chain}
                onChange={(e) => {
                  onChainChange(e.target.checked);
                }}
              />{" "}
              {chain ? "on: may plan several agent steps" : "off: one agent, one runtime"}
            </label>
          </dd>
          <dt>Permission mode</dt>
          <dd>
            <MonoText>auto</MonoText>
          </dd>
          <dt>Read-only</dt>
          <dd>{prompt.readOnly ? "yes" : "no"}</dd>
          <dt>Cost tier</dt>
          <dd>{model ? `${model.tier} · cost_level ${model.cost_level}` : "—"}</dd>
          <dt>Estimate</dt>
          <dd className="tabular">{lastCost != null ? `≈ ${fmtCost(lastCost)} (last run of ${prompt.id})` : "no estimate before the first run"}</dd>
        </dl>
      </div>
      <div className="foot">
        <Button variant="accent" onClick={onLaunch} disabled={pending}>
          {pending ? "Launching…" : "Launch"}
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        {activeRunId && !error && <span className="err-line">Lock held by {shortId(activeRunId)}</span>}
        <RunConflict error={error} />
      </div>
    </section>
  );
}
