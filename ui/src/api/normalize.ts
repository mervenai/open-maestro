import type {
  AgentInfo,
  AwaitingBatch,
  InteractionKind,
  ModelCatalog,
  ModelInfo,
  PendingInteraction,
  Prompt,
  PromptList,
  RunRecord,
  WireAgents,
  WireAwaiting,
  WireAwaitingBatch,
  WireEventFrame,
  WireEventList,
  WireInteraction,
  WireInteractionList,
  WireModels,
  WirePrompt,
  WirePromptList,
  WireRunList,
} from "./runTypes";

/**
 * Why: a playbook input's `question`/`default` is raw YAML (a number, a list,
 * a mapping), but the Launch form shows text.
 * What: null/undefined → null; a string as is; a number or boolean via
 * `String`; a list joined with "," ("a,b", as the form showed it before); a
 * mapping as JSON.
 * Test: normalize.test "renders raw-YAML input labels and defaults as text".
 */
function asText(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) return value.map((item) => asText(item) ?? "").join(",");
  if (typeof value === "object") return JSON.stringify(value);
  return null;
}

/**
 * Why: list endpoints are `{runs:[...]}` in the Slice B brief but bare arrays
 * in build plan §4.2; the screens must not care which ships.
 * What: returns the array under `key`, the value itself if it is an array, or [].
 * Test: unwrapList({runs:[1]}, "runs") and unwrapList([1], "runs") both → [1].
 */
export function unwrapList<T>(value: unknown, key: string): T[] {
  if (Array.isArray(value)) return value as T[];
  if (value && typeof value === "object") {
    const inner = (value as Record<string, unknown>)[key];
    if (Array.isArray(inner)) return inner as T[];
  }
  return [];
}

export const runsOf = (v: WireRunList | null | undefined): RunRecord[] => unwrapList<RunRecord>(v, "runs");
export const eventsOf = (v: WireEventList | null | undefined): WireEventFrame[] => unwrapList<WireEventFrame>(v, "events");
/**
 * Why/What: `GET /api/models` → the catalogue and the console default (pins
 * null for a bare list or an older server without `default`; `chain` true
 * there, the server's own default before MAE-201) and `configError` (e3 S2;
 * null when absent).
 * Test: Launch.test console-default case; normalize.test catalogOf.
 */
export function catalogOf(v: WireModels | null | undefined): ModelCatalog {
  const d = v && !Array.isArray(v) ? v.default : null;
  return {
    models: unwrapList<ModelInfo>(v, "models"),
    consoleDefault: {
      runtime: d?.runtime ?? null,
      model: d?.model ?? null,
      chain: d?.chain ?? true,
      // e2.1 S1: an older console sent no capability flags; it could do both.
      chain_supported: d?.chain_supported ?? true,
      swarm_supported: d?.swarm_supported ?? true,
      chain_forced_reason: d?.chain_forced_reason ?? null,
      cost_tier: d?.cost_tier ?? null,
    },
    // e3 S2: an older console sent no config_error.
    configError: v && !Array.isArray(v) ? (v.config_error ?? null) : null,
  };
}

/** Why/What: the console default before `GET /api/models` answers (Launch and Ask). Test: normalize.test catalogOf. */
export const NO_CONSOLE_DEFAULT = catalogOf(null).consoleDefault;
export const agentsOf = (v: WireAgents | null | undefined): AgentInfo[] => unwrapList<AgentInfo>(v, "agents");

/**
 * Why: Runs must read newest first whatever order the server returns.
 * What: sorts by `started` descending, falling back to the id (ULIDs sort by
 * time) when timestamps tie or are missing.
 * Test: three records out of order → newest `started` first.
 */
export function sortRunsNewestFirst(runs: RunRecord[]): RunRecord[] {
  return [...runs].sort((a, b) => {
    const ta = Date.parse(a.started);
    const tb = Date.parse(b.started);
    if (!Number.isNaN(ta) && !Number.isNaN(tb) && ta !== tb) return tb - ta;
    return a.id < b.id ? 1 : a.id > b.id ? -1 : 0;
  });
}

function asAfter(after: WirePrompt["after"]): string[] {
  if (!after) return [];
  return Array.isArray(after) ? after.filter(Boolean) : [after];
}

/**
 * Why: the brief sends inputs as `{key,label,default,remembered}`, build plan
 * §4.2 as `{name,question,remembered}` (PromptTemplate.inputs uses name/question).
 * What: one Prompt shape; `initial` is the remembered answer, else the
 * default, else ""; `afterSatisfied` reads `after_satisfied` or
 * `prerequisites_met` and is true when the prompt has no prerequisite.
 * Test: both spellings yield the same inputs; remembered wins over default.
 */
export function normalizePrompt(p: WirePrompt): Prompt {
  const after = asAfter(p.after);
  const satisfied = p.after_satisfied ?? p.prerequisites_met ?? after.length === 0;
  const h = p.history;
  return {
    id: p.id,
    title: p.title,
    agentHint: p.agent_hint || null,
    readOnly: p.read_only === true,
    after,
    afterSatisfied: satisfied,
    tags: p.tags ?? [],
    target: p.artifact_target || null,
    text: p.text ?? null,
    inputs: (p.inputs ?? []).map((i) => {
      const key = i.key ?? i.name ?? "";
      const remembered = typeof i.remembered === "string" && i.remembered !== "" ? i.remembered : null;
      return {
        key,
        label: asText(i.label ?? i.question) ?? key,
        initial: remembered ?? asText(i.default) ?? "",
        remembered: remembered !== null,
      };
    }),
    history: h
      ? { lastRunAt: h.last_run_at ?? h.last_run ?? null, status: h.status ?? null, cost: h.cost ?? null }
      : null,
  };
}

/** Why/What: `GET /api/prompts` → PromptList (milestone may be absent in the build-plan shape). Test: normalize.test. */
export function normalizePromptList(v: WirePromptList): PromptList {
  const milestone = v.milestone ?? (v.milestone_id ? { id: v.milestone_id, name: v.milestone_id } : null);
  return { milestone, prompts: v.prompts.map(normalizePrompt) };
}

/**
 * Why: brief `{batch:{id, created, source_run_id, questions:[{id, register_id,
 * prompt, ...}]}|null}` vs build plan `{batch_id, source, questions:[{id,
 * question, ...}]}` (batch_id = created_at).
 * What: one AwaitingBatch, or null when there is no batch or no question.
 * Test: both shapes → same batch; `{batch:null}` and `{batch_id:null,
 * questions:[]}` → null.
 */
export function normalizeAwaiting(v: WireAwaiting | null | undefined): AwaitingBatch | null {
  if (!v) return null;
  const raw: WireAwaitingBatch | null = "batch" in v ? v.batch : v;
  if (!raw || raw.questions.length === 0) return null;
  const id = raw.id ?? raw.batch_id ?? raw.created ?? null;
  if (!id) return null;
  return {
    id,
    created: raw.created ?? raw.batch_id ?? null,
    sourceRunId: raw.source_run_id ?? null,
    questions: raw.questions.map((q) => ({
      id: q.id,
      registerId: q.register_id ?? null,
      question: q.prompt ?? q.question ?? "",
      recommendation: q.recommendation ?? "",
      blocks: q.blocks ?? "",
    })),
  };
}

const KINDS: readonly InteractionKind[] = ["confirm", "select", "checkbox", "text"];

/**
 * Why: WebIO interactions arrive both from `GET /api/interactions` and from
 * the `interaction.requested` SSE payload (which uses `prompt`, not `message`).
 * What: one PendingInteraction; unknown kinds fall back to "text"; string
 * choices become `{value,label}`.
 * Test: `{id, kind:"select", prompt:"Pick", choices:["a"]}` → message "Pick",
 * choices [{value:"a",label:"a"}].
 */
export function normalizeInteraction(w: WireInteraction): PendingInteraction {
  const kind = KINDS.find((k) => k === w.kind) ?? "text";
  return {
    id: w.id,
    runId: w.run_id ?? null,
    key: w.key ?? "",
    kind,
    message: w.message ?? w.prompt ?? "",
    choices: (w.choices ?? []).map((c) => (typeof c === "string" ? { value: c, label: c } : { value: c.value, label: c.label ?? c.value })),
    default: w.default ?? null,
  };
}

export const interactionsOf = (v: WireInteractionList | null | undefined): PendingInteraction[] =>
  unwrapList<WireInteraction>(v, "pending").map(normalizeInteraction);
