import { useRunPreview } from "../api/previewQueries";
import type { ConsoleDefault, ModelInfo, Prompt, StartRunBody } from "../api/runTypes";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { MonoText } from "../ds/MonoText";
import { fmtCost, shortId } from "../lib/format";
import { costTierLabel, enforcedPin } from "../lib/runs";
import { ModelOptions } from "./ModelOptions";
import { RunConflict } from "./RunConflict";
import { TurnPreviewSummary } from "./TurnPreviewSummary";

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
  /** The `POST /api/runs` body Launch would send; previewed as is (e2.1 S1). */
  body: StartRunBody;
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
 * held to (MAE-191), the chain toggle (MAE-201), what the turn will run (the
 * free rule-based preview: one agent, research → writer hand-off or chain,
 * each step's runtime, why chain is off; e2.1 S1), permission mode,
 * read-only, cost tier (the console default's too, MAE-214), estimate (the
 * prompt's last cost when known), and Launch / Cancel with the lock-held line.
 * Test: Launch.test drives model choice, the chain toggle, Launch and the 409
 * line; LaunchConfirm.test the preview and the cost tier.
 */
export function LaunchConfirm({ prompt, models, consoleDefault, modelId, onModelChange, chain, onChainChange, body, onLaunch, onCancel, pending, activeRunId, error }: LaunchConfirmProps) {
  const model = models.find((m) => m.id === modelId) ?? null;
  const preview = useRunPreview(body);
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
              <ModelOptions models={models} consoleDefault={consoleDefault} />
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
              {!chain
                ? "off: no planner, the steps below"
                : preview.data?.chain_forced_off && !preview.stale
                  ? "on, but this launch cannot chain (reason below)"
                  : "on: the planner may plan several agent steps"}
            </label>
            {!chain && !model && !consoleDefault.chain_supported && consoleDefault.chain_forced_reason && (
              <div className="small muted" data-testid="lc-chain-reason">
                Chain forced off on this console: {consoleDefault.chain_forced_reason}
              </div>
            )}
          </dd>
          <dt>Will run</dt>
          <dd data-testid="lc-preview">
            <TurnPreviewSummary preview={preview.data} pending={preview.isPending} failed={preview.isError} stale={preview.stale} />
          </dd>
          <dt>Permission mode</dt>
          <dd>
            <MonoText>auto</MonoText>
          </dd>
          <dt>Read-only</dt>
          <dd>{prompt.readOnly ? "yes" : "no"}</dd>
          <dt>Cost tier</dt>
          <dd data-testid="lc-cost-tier">{costTierLabel(model, consoleDefault)}</dd>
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
