import { useState, type SyntheticEvent } from "react";
import { useNavigate } from "react-router";
import { NO_CONSOLE_DEFAULT } from "../api/normalize";
import { useRunPreview } from "../api/previewQueries";
import { useAgents, useModels, useStartRun } from "../api/runQueries";
import { ModelOptions } from "../components/ModelOptions";
import { RunConflict } from "../components/RunConflict";
import { TurnPreviewSummary } from "../components/TurnPreviewSummary";
import { Button } from "../ds/Button";
import { ConfigErrorBanner } from "../components/ConfigErrorBanner";
import { PageHeader } from "../ds/PageHeader";
import { askBody, AUTO_AGENT, chainDefault, CONSOLE_DEFAULT, type AskForm } from "../lib/runs";
import { useConsoleStore } from "../state/store";

/** MAE-198: why swarm is off on this console (scripted replays never swarm). */
export const SWARM_OFF_REASON = "This console replays a script (scripted runtime): swarm is off.";

/** Why/What: the id of the helper line that says why a toggle is off (MAE-198). Test: Ask.test aria-describedby. */
const offHelpId = (key: string) => `ask-${key}-off`;

/**
 * Why: MAE-124: work the playbook does not cover, routed like the REPL.
 * What: request textarea, Agent and Model selects (from /api/agents and
 * /api/models), chain / swarm / dry-run toggles (chain defaults to the
 * console's `--chain/--no-chain`, MAE-201; chain and swarm are disabled when
 * the console cannot run them, MAE-198, with the reason as visible helper
 * text under the toggles that each input names via `aria-describedby`), the
 * rule-based preview of what the turn will run, labelled "expected" when the
 * router picks the agent (e2.1 S1, M-8); submit posts the turn and opens its
 * Run detail (a dry run shows the routing plan there and saves no session).
 * A 409 shows the lock holder.
 * Test: `Ask.test.tsx`.
 */
export function Ask() {
  const agents = useAgents();
  const models = useModels();
  const start = useStartRun();
  const navigate = useNavigate();
  // `chain: null` = not touched yet: follow the console default once it loads.
  const [form, setForm] = useState<Omit<AskForm, "model" | "chain"> & { model: string | null; chain: boolean | null }>({
    text: "",
    agent: AUTO_AGENT,
    model: null,
    chain: null,
    swarm: false,
    dryRun: true,
  });
  const modelList = models.data?.models ?? [];
  const consoleDefault = models.data?.consoleDefault ?? NO_CONSOLE_DEFAULT;
  const model = form.model ?? CONSOLE_DEFAULT;
  const chain = consoleDefault.chain_supported && (form.chain ?? chainDefault(null, consoleDefault));
  const swarm = consoleDefault.swarm_supported && form.swarm;
  const runtime = modelList.find((m) => m.id === model)?.runtime ?? null;
  const body = form.text.trim() ? askBody({ ...form, model, chain, swarm }, runtime) : null;
  const preview = useRunPreview(body);

  const submit = (e: SyntheticEvent) => {
    e.preventDefault();
    if (!body) return;
    start.mutate(body, {
      onSuccess: ({ run_id }) => {
        if (!form.dryRun) useConsoleStore.getState().setActiveRun({ runId: run_id, promptId: null, startedAt: new Date().toISOString() });
        void navigate(`/runs/${run_id}`);
      },
    });
  };

  const toggle = (key: "chain" | "swarm" | "dryRun", label: string, off: string | null = null) => (
    <label className="check" title={off ?? undefined}>
      <input
        aria-describedby={off !== null ? offHelpId(key) : undefined}
        type="checkbox"
        checked={key === "chain" ? chain : key === "swarm" ? swarm : form[key]}
        disabled={off !== null}
        onChange={(e) => {
          setForm((f) => ({ ...f, [key]: e.target.checked }));
        }}
      />{" "}
      {label}
    </label>
  );
  const chainOff = consoleDefault.chain_supported ? null : (consoleDefault.chain_forced_reason ?? "This console cannot chain.");
  const swarmOff = consoleDefault.swarm_supported ? null : SWARM_OFF_REASON;
  const offReasons = [
    ["chain", chainOff],
    ["swarm", swarmOff],
  ] as const;

  return (
    <>
      <PageHeader title="Ask" sub="A free-form turn routed like the REPL. Toggles map to the same turn settings." />
      <ConfigErrorBanner error={models.data?.configError} adminLink />
      <form className="card" onSubmit={submit} aria-label="Free-form request">
        <label className="field" htmlFor="ask-text">
          Request
        </label>
        <textarea
          id="ask-text"
          value={form.text}
          placeholder="e.g. Which acme-claims-api endpoints touch claim attachments?"
          onChange={(e) => {
            setForm((f) => ({ ...f, text: e.target.value }));
          }}
        />
        <div className="row section-gap">
          <div style={{ minWidth: 160 }}>
            <label className="field" htmlFor="ask-agent">
              Agent
            </label>
            <select
              id="ask-agent"
              value={form.agent}
              onChange={(e) => {
                setForm((f) => ({ ...f, agent: e.target.value }));
              }}
            >
              <option value={AUTO_AGENT}>auto (router)</option>
              {(agents.data ?? []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.id}
                </option>
              ))}
            </select>
          </div>
          <div style={{ minWidth: 180 }}>
            <label className="field" htmlFor="ask-model">
              Model
            </label>
            <select
              id="ask-model"
              value={model}
              onChange={(e) => {
                setForm((f) => ({ ...f, model: e.target.value }));
              }}
            >
              <ModelOptions models={modelList} consoleDefault={consoleDefault} />
            </select>
          </div>
        </div>
        <div className="row section-gap">
          {toggle("chain", "chain", chainOff)}
          {toggle("swarm", "swarm", swarmOff)}
          {toggle("dryRun", "dry-run")}
          <span className="spacer" />
          <Button type="submit" variant="primary" disabled={start.isPending || !form.text.trim()}>
            {form.dryRun ? "Preview routing" : "Send"}
          </Button>
        </div>
        {(chainOff ?? swarmOff) !== null && (
          <div className="small muted" data-testid="ask-toggle-help">
            {offReasons.map(([key, reason]) =>
              reason === null ? null : (
                <div key={key} id={offHelpId(key)}>
                  {key} off: {reason}
                </div>
              ),
            )}
          </div>
        )}
        {start.isError && (
          <div className="section-gap">
            <RunConflict error={start.error} />
          </div>
        )}
        {body && (
          <div className="section-gap small" data-testid="ask-preview">
            <span className="muted">Will run: </span>
            <TurnPreviewSummary preview={preview.data} pending={preview.isPending} failed={preview.isError} stale={preview.stale} />
          </div>
        )}
      </form>
    </>
  );
}
