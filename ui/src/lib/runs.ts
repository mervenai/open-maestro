import { ApiError } from "../api/client";
import type { ConsoleDefault, ModelInfo, Prompt, RunConflictBody, StartRunBody, TurnPreview } from "../api/runTypes";
import type { UsageSnapshot } from "./events";
import { fmtCost, fmtInt, fmtWhen } from "./format";

/** Why/What: a run that can still stream events or be cancelled. Test: isLive("queued") && !isLive("completed"). */
export function isLive(status: string | null | undefined): boolean {
  return status === "running" || status === "queued";
}

/**
 * Why: one badge colour per critic verdict (PASS/WARN/BLOCK; the server
 * normalises a pre-e2 APPROVE, but stay lenient).
 * What: the `StatusBadge` status for `verdict`: "block", "warn" or "pass".
 * Test: verdictStatus("BLOCK") === "block"; verdictStatus("APPROVE") === "pass".
 */
export function verdictStatus(verdict: string): "block" | "warn" | "pass" {
  const v = verdict.toLowerCase();
  return v === "block" ? "block" : v === "warn" ? "warn" : "pass";
}

/** The usage fields of a run record or Runs-list row. */
interface RecordUsage {
  tokens?: { input?: number | null; output?: number | null } | null;
  cost?: number | null;
  usage_partial?: boolean;
}

/**
 * Why: MAE-195 (e2.1 S2, X-3): Run detail's strip and the Dashboard live card
 * show one set of figures: while a run streams, the meter's running total,
 * with "≥" on output and cost until each call's result; once ended, the record.
 * What: formatted tokens in / out and cost. Running: the live `run.usage`
 * value per field, else the record's; "≥ …" for a cost no call has reported yet.
 * Ended: the record, else the last live value. "≥" on every figure of a
 * `usage_partial` record, and on output and cost while the live frame is partial.
 * Test: RunDetail.test "ticks with ≥ while running", "partial usage"; Dashboard.test live run;
 * runs.test shownUsage.
 */
export function shownUsage(rec: RecordUsage | undefined, live: UsageSnapshot | undefined, running: boolean): { tokensIn: string; tokensOut: string; cost: string } {
  const [recIn, recOut, recCost] = [rec?.tokens?.input ?? null, rec?.tokens?.output ?? null, rec?.cost ?? null];
  const ticking = running && live?.partial === true;
  const tin = running ? (live?.tokensIn ?? recIn) : (recIn ?? live?.tokensIn ?? null);
  const tout = running ? (live?.tokensOut ?? recOut) : (recOut ?? live?.tokensOut ?? null);
  const cost = running ? (live?.cost ?? recCost) : (recCost ?? live?.cost ?? null);
  const all = rec?.usage_partial === true;
  const shownCost = ticking && cost === null ? "≥ …" : atLeast(all || ticking, cost, fmtCost(cost));
  return { tokensIn: atLeast(all, tin, fmtInt(tin)), tokensOut: atLeast(all || ticking, tout, fmtInt(tout)), cost: shownCost };
}

/** Why/What: "≥ " before a known total when some call reported no usage (HIGH-2). Test: RunDetail.test partial usage; Runs.test partial rows. */
export function atLeast(partial: boolean | undefined, value: number | null | undefined, text: string): string {
  return partial && value !== null && value !== undefined ? `≥ ${text}` : text;
}

/**
 * Why: a "≥" alone does not say why the totals are a lower bound (MAE-236, D-27).
 * What: the tooltip for a `usage_partial` record; null when usage is complete.
 * Test: runs.test partialUsageReason (cancelled, subagent unknown, baseline unknown).
 */
export function partialUsageReason(rec: { usage_partial?: boolean; status?: string | null; subagent_models?: string | null }): string | null {
  if (!rec.usage_partial) return null;
  if (rec.status === "cancelled") return "Lower bound: the run was cancelled and the call in flight reported no usage.";
  if (rec.status === "failed") return "Lower bound: the run failed and the call in flight reported no usage.";
  if (rec.subagent_models === "unknown") return "Lower bound: a subagent's usage could not be read.";
  return "Lower bound: a call reported no usage (cost baseline unknown).";
}

/** Model-select value for "use the console default" (no model/runtime in the body). */
export const CONSOLE_DEFAULT = "";

/**
 * Why: the pickers must default to the console's `--runtime`/`--model` pin;
 * defaulting to the first catalogue entry overrode the pin (a premium
 * claude-cli run on a `--runtime scripted` demo console).
 * What: the label of the default option: "console default (scripted)",
 * "console default (claude-cli/claude-sonnet)", or "router (no pin)".
 * Test: Launch.test console-default case.
 */
export function consoleDefaultLabel(d: ConsoleDefault): string {
  const pin = [d.runtime, d.model].filter(Boolean).join("/");
  return pin ? `console default (${pin})` : "router (no pin)";
}

/**
 * Why: MAE-201: a chain multiplies the models a turn calls; read-only
 * discovery prompts gain nothing from it (qa-003 D-9), and the rest follow
 * the console's `--chain/--no-chain` instead of a hard-coded `true`.
 * What: the chain toggle's default for `prompt` (null = a free-form turn).
 * Test: runs.test: read-only prompt → false; otherwise consoleDefault.chain.
 */
export function chainDefault(prompt: Prompt | null, d: ConsoleDefault): boolean {
  return prompt?.readOnly ? false : d.chain;
}

/**
 * Why: MAE-191: the confirm sheet must show the runtime/model every step will
 * be held to, not only the first agent's.
 * What: `{runtime, model}` the turn is pinned to: the picked model and its
 * runtime, else the console pins; nulls where the router decides.
 * Test: runs.test enforcedPin cases.
 */
export function enforcedPin(model: ModelInfo | null, d: ConsoleDefault, models: ModelInfo[] = []): { runtime: string | null; model: string | null } {
  if (model) return { runtime: model.runtime, model: model.id };
  const pinned = d.model ? models.find((m) => m.id === d.model) : undefined;
  return { runtime: d.runtime ?? pinned?.runtime ?? null, model: d.model };
}

/**
 * Why/What: the POST /api/runs body for a playbook launch: prompt id, the
 * answers to every declared input, the chosen model with its runtime
 * (omitted when the project default applies) and the chain toggle (MAE-201;
 * always sent so the approved sheet is what runs). The server applies the
 * prompt's agent_hint (MAE-123) and saves the answers to prompt_inputs.yaml.
 * Test: Launch.test asserts the exact body.
 */
export function launchBody(prompt: Prompt, answers: Record<string, string>, model: ModelInfo | null, chain: boolean): StartRunBody {
  const body: StartRunBody = { prompt_id: prompt.id, chain };
  if (prompt.inputs.length > 0) {
    body.input_answers = Object.fromEntries(prompt.inputs.map((i) => [i.key, answers[i.key] ?? i.initial]));
  }
  if (model) {
    body.model = model.id;
    body.runtime = model.runtime;
  }
  return body;
}

export const AUTO_AGENT = "auto";

export interface AskForm {
  text: string;
  agent: string;
  model: string;
  chain: boolean;
  swarm: boolean;
  dryRun: boolean;
}

/**
 * Why/What: the POST /api/runs body for a free-form turn (MAE-124): the text,
 * the agent unless "auto" (router), the model and its runtime, and the three
 * toggles sent explicitly (the API default for swarm is false).
 * Test: Ask.test asserts the exact body.
 */
export function askBody(f: AskForm, runtime: string | null): StartRunBody {
  const body: StartRunBody = { text: f.text.trim(), chain: f.chain, swarm: f.swarm, dry_run: f.dryRun };
  if (f.agent !== AUTO_AGENT) body.agent_id = f.agent;
  if (f.model) body.model = f.model;
  if (f.model && runtime) body.runtime = runtime;
  return body;
}

/**
 * Why: MAE-199 (DN-e2.1-4): the sheet must say what the turn will run in plain
 * words: the 2026-12-03 rehearsal's "one agent" was followed by a hand-off.
 * What: "one agent: research", "research → writer hand-off (data-engineer)",
 * or the chain line (no step named: the planner picks them at run time,
 * DN-e2.1-4) with the planner's cost on the last chained run: "≈ $0.00" only
 * for a cost that is truly 0, "< $0.01" for one that rounds to it, "unknown"
 * when none is recorded.
 * Test: runs.test previewLine cases; LaunchConfirm.test hand-off line.
 */
export function previewLine(p: TurnPreview): string {
  const writer = p.steps.find((s) => s.role === "writer");
  if (p.mode === "handoff" && writer) return `research → writer hand-off (${writer.agent})`;
  if (p.mode === "chain") {
    const c = p.planner_estimate;
    const cost = c == null ? "unknown" : c > 0 && c < 0.005 ? "< $0.01" : `≈ ${fmtCost(c)}`;
    return `chain: steps chosen by the planner when the run starts; planner cost ${cost} (last chained run)`;
  }
  const first = p.steps[0];
  return first ? `one agent: ${first.agent}` : "one agent, chosen by the router";
}

/**
 * Why: MAE-214 (qa-003 F-4): "console default" had no cost tier.
 * What: "fast · cost_level low" for the picked model, else the console
 * default's `cost_tier`, else "set per task by the router".
 * Test: LaunchConfirm.test cost tier rows.
 */
export function costTierLabel(model: ModelInfo | null, d: ConsoleDefault): string {
  const tier = model ?? d.cost_tier;
  return tier ? `${tier.tier} · cost_level ${tier.cost_level}` : "set per task by the router";
}

const WRITE_LINE = /^Write the output to (.+?)\.\s*$/m;

/**
 * Why: MAE-214 AC2: the card showed the raw `{date}` of `artifact_target`.
 * What: the path as the server resolved it in the rendered prompt ("Write the
 * output to <path>."), else the target with `{date}`/`{{date}}` set to today.
 * Test: runs.test resolvedTarget; Launch.test card line.
 */
export function resolvedTarget(p: Pick<Prompt, "target" | "text">, today: Date = new Date()): string | null {
  if (!p.target) return null;
  const fromText = p.text ? WRITE_LINE.exec(p.text)?.[1] : undefined;
  if (fromText) return fromText;
  const pad = (n: number) => String(n).padStart(2, "0");
  const iso = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
  return p.target.replace(/\{\{?date\}\}?/g, iso);
}

/** Why/What: "Last run Today 09:41 · completed · $0.32" or "Never run". Test: Launch.test history line. */
export function historyLine(p: Prompt): string {
  const h = p.history;
  if (!h?.lastRunAt) return "Never run";
  return [`Last run ${fmtWhen(h.lastRunAt)}`, h.status, h.cost != null ? fmtCost(h.cost) : null].filter(Boolean).join(" · ");
}

export interface Holder {
  code: string;
  runId: string | null;
  surface: string | null;
  pid: number | null;
  started: string | null;
}

/**
 * Why: a 409 from POST /api/runs (or /api/awaiting-input) must say who holds
 * `.open-maestro/run.lock`, whichever shape the server uses: the brief's
 * `{error:"run_in_progress", run_id, holder:{pid,surface,started}}` or build
 * plan §4.2's `run_active {run_id}` / `run_locked {surface, pid, run_id}`.
 * What: the holder from an ApiError(409), else null.
 * Test: runs.test: both shapes give the same Holder; a 500 gives null.
 */
export function holderOf(err: unknown): Holder | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const b = (err.body ?? {}) as RunConflictBody;
  const h = b.holder ?? null;
  return {
    code: err.code ?? "run_in_progress",
    runId: b.run_id ?? null,
    surface: h?.surface ?? b.surface ?? null,
    pid: h?.pid ?? b.pid ?? null,
    started: h?.started ?? b.started ?? null,
  };
}
