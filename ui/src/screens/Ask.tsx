import { useState, type SyntheticEvent } from "react";
import { useNavigate } from "react-router";
import { useAgents, useModels, useStartRun } from "../api/runQueries";
import { RunConflict } from "../components/RunConflict";
import { Button } from "../ds/Button";
import { PageHeader } from "../ds/PageHeader";
import { askBody, AUTO_AGENT, chainDefault, CONSOLE_DEFAULT, consoleDefaultLabel, type AskForm } from "../lib/runs";
import { useConsoleStore } from "../state/store";

/**
 * Why: MAE-124: work the playbook does not cover, routed like the REPL.
 * What: request textarea, Agent and Model selects (from /api/agents and
 * /api/models), chain / swarm / dry-run toggles (chain defaults to the
 * console's `--chain/--no-chain`, MAE-201); submit posts the turn and
 * opens its Run detail (a dry run shows the routing plan there and saves no
 * session). A 409 shows the lock holder.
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
  const consoleDefault = models.data?.consoleDefault ?? { runtime: null, model: null, chain: true };
  const model = form.model ?? CONSOLE_DEFAULT;
  const chain = form.chain ?? chainDefault(null, consoleDefault);
  const runtime = modelList.find((m) => m.id === model)?.runtime ?? null;

  const submit = (e: SyntheticEvent) => {
    e.preventDefault();
    if (!form.text.trim()) return;
    start.mutate(askBody({ ...form, model, chain }, runtime), {
      onSuccess: ({ run_id }) => {
        if (!form.dryRun) useConsoleStore.getState().setActiveRun({ runId: run_id, promptId: null, startedAt: new Date().toISOString() });
        void navigate(`/runs/${run_id}`);
      },
    });
  };

  const toggle = (key: "chain" | "swarm" | "dryRun", label: string) => (
    <label className="check">
      <input
        type="checkbox"
        checked={key === "chain" ? chain : form[key]}
        onChange={(e) => {
          setForm((f) => ({ ...f, [key]: e.target.checked }));
        }}
      />{" "}
      {label}
    </label>
  );

  return (
    <>
      <PageHeader title="Ask" sub="A free-form turn routed like the REPL. Toggles map to the same turn settings." />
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
              <option value={CONSOLE_DEFAULT}>{consoleDefaultLabel(consoleDefault)}</option>
              {modelList.map((m) => (
                <option key={m.id} value={m.id} disabled={m.available === false}>
                  {m.id}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="row section-gap">
          {toggle("chain", "chain")}
          {toggle("swarm", "swarm")}
          {toggle("dryRun", "dry-run")}
          <span className="spacer" />
          <Button type="submit" variant="primary" disabled={start.isPending || !form.text.trim()}>
            {form.dryRun ? "Preview routing" : "Send"}
          </Button>
        </div>
        {start.isError && (
          <div className="section-gap">
            <RunConflict error={start.error} />
          </div>
        )}
      </form>
    </>
  );
}
