import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { ApiError, ERROR_CODES, errorDetail } from "../api/client";
import { useModels, usePrompts, useStartRun } from "../api/runQueries";
import type { Prompt } from "../api/runTypes";
import { ConfigErrorBanner } from "../components/ConfigErrorBanner";
import { LaunchConfirm } from "../components/LaunchConfirm";
import { PromptCard } from "../components/PromptCard";
import { CodeChip } from "../ds/CodeChip";
import { PageHeader } from "../ds/PageHeader";
import { NO_CONSOLE_DEFAULT } from "../api/normalize";
import { chainDefault, CONSOLE_DEFAULT, launchBody } from "../lib/runs";
import { useConsoleStore } from "../state/store";

function InputsCard({ prompt, answers, onChange }: { prompt: Prompt; answers: Record<string, string>; onChange: (key: string, value: string) => void }) {
  return (
    <section className="card" aria-labelledby="inputs-title">
      <div className="card-title">
        <h2 id="inputs-title">Inputs</h2>
        <span className="small muted">
          remembered in <CodeChip>.open-maestro/prompt_inputs.yaml</CodeChip>
        </span>
      </div>
      {prompt.inputs.length === 0 && <p className="muted small">This prompt takes no inputs.</p>}
      {prompt.inputs.map((i) => (
        <div className="field-row" key={i.key}>
          <label className="field" htmlFor={`in-${i.key}`}>
            {i.label} <CodeChip>{i.key}</CodeChip>
            {i.remembered && <span className="remembered">remembered answer</span>}
          </label>
          <input
            type="text"
            id={`in-${i.key}`}
            value={answers[i.key] ?? i.initial}
            onChange={(e) => {
              onChange(i.key, e.target.value);
            }}
          />
        </div>
      ))}
      {prompt.text && (
        <details className="section-gap">
          <summary className="small" style={{ cursor: "pointer" }}>
            Prompt text (rendered)
          </summary>
          <pre className="mono-text" style={{ whiteSpace: "pre-wrap", background: "var(--surface-2)", padding: 10, borderRadius: 6, marginTop: 8 }}>
            {prompt.text}
          </pre>
        </details>
      )}
    </section>
  );
}

/**
 * Why: MAE-123: launch the current milestone's playbook prompts from the
 * browser with remembered inputs, history and prerequisites visible.
 * What: PromptCards for `GET /api/prompts[?milestone=]`; selecting one
 * reveals the Inputs form (prefilled from remembered answers) and the
 * LaunchConfirm sheet; Launch posts `POST /api/runs` and opens the run; a 409
 * shows the lock holder inline. The chain toggle (MAE-201) defaults off for
 * read-only prompts, else to the console default, and is remembered per
 * prompt for this browser session. `?prompt=<id>` preselects that prompt
 * (H-6: the milestone gate's "Launch" link) unless it is still locked; the
 * sheet previews the exact body Launch will post (e2.1 S1).
 * Test: `Launch.test.tsx`.
 */
export function Launch() {
  const [params] = useSearchParams();
  const prompts = usePrompts(params.get("milestone"));
  const models = useModels();
  const start = useStartRun();
  const activeRun = useConsoleStore((s) => s.activeRun);
  const launchChain = useConsoleStore((s) => s.launchChain);
  const navigate = useNavigate();
  // undefined: nothing picked yet, so `?prompt=<id>` (a GateBox "Launch" link) preselects.
  const [selectedId, setSelectedId] = useState<string | null | undefined>(undefined);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [modelChoice, setModelChoice] = useState<string | null>(null);

  const modelList = models.data?.models ?? [];
  const consoleDefault = models.data?.consoleDefault ?? NO_CONSOLE_DEFAULT;
  const modelId = modelChoice ?? CONSOLE_DEFAULT;
  const model = modelList.find((m) => m.id === modelId) ?? null;
  const list = prompts.data?.prompts ?? [];
  const wantedId = selectedId === undefined ? params.get("prompt") : selectedId;
  const selected = list.find((p) => p.id === wantedId && p.afterSatisfied) ?? null;
  const milestoneName = prompts.data?.milestone?.name;
  const chain = selected ? (launchChain[selected.id] ?? chainDefault(selected, consoleDefault)) : false;
  const body = selected ? launchBody(selected, answers, model, chain) : null;

  const select = (id: string) => {
    const p = list.find((x) => x.id === id);
    if (!p) return;
    setSelectedId(id);
    setAnswers(Object.fromEntries(p.inputs.map((i) => [i.key, i.initial])));
    start.reset();
  };

  const launch = () => {
    if (!selected || !body) return;
    start.mutate(body, {
      onSuccess: ({ run_id }) => {
        useConsoleStore.getState().setActiveRun({ runId: run_id, promptId: selected.id, startedAt: new Date().toISOString() });
        void navigate(`/runs/${run_id}`);
      },
    });
  };

  const sub = milestoneName ? (
    <>
      Playbook prompts for the current milestone, <b>{milestoneName}</b>.
    </>
  ) : (
    "Playbook prompts for the current milestone."
  );

  if (prompts.isPending) {
    return (
      <>
        <PageHeader title="Launch" sub={sub} />
        <p className="loading">Loading prompts…</p>
      </>
    );
  }
  if (prompts.isError) {
    const notInit = prompts.error instanceof ApiError && prompts.error.code === ERROR_CODES.NOT_INITIALIZED;
    return (
      <>
        <PageHeader title="Launch" />
        <div className="notice notice--warn" role="alert">
          {notInit
            ? "This project is not initialized, so it has no playbook prompts yet."
            : `Could not load the playbook prompts (GET /api/prompts): ${errorDetail(prompts.error)}`}
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader title="Launch" sub={sub} />
      <ConfigErrorBanner error={models.data?.configError} adminLink />
      {list.length === 0 ? (
        <div className="planned">
          <h2>No prompts</h2>
          <p className="ink-2" style={{ marginTop: 6 }}>
            The playbook has no prompts for this milestone.
          </p>
        </div>
      ) : (
        <div className="prompt-grid">
          {list.map((p) => (
            <PromptCard key={p.id} prompt={p} selected={p.id === selected?.id} onSelect={select} />
          ))}
        </div>
      )}
      {selected && body && (
        <div className="launch-layout">
          <InputsCard
            prompt={selected}
            answers={answers}
            onChange={(key, value) => {
              setAnswers((a) => ({ ...a, [key]: value }));
            }}
          />
          <LaunchConfirm
            // One sheet per prompt: another prompt's preview is never shown as this one's.
            key={selected.id}
            prompt={selected}
            models={modelList}
            consoleDefault={consoleDefault}
            modelId={modelId}
            onModelChange={setModelChoice}
            chain={chain}
            onChainChange={(on) => {
              useConsoleStore.getState().setLaunchChain(selected.id, on);
            }}
            body={body}
            onLaunch={launch}
            onCancel={() => {
              setSelectedId(null);
              start.reset();
            }}
            pending={start.isPending}
            activeRunId={activeRun?.runId ?? null}
            error={start.error}
          />
        </div>
      )}
    </>
  );
}
