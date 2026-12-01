/**
 * Hand-written API types for the Slice B backend (runs, prompts, Inbox,
 * interactions, catalogue, SSE).
 *
 * Why: the backend for these screens is being built concurrently; until it
 * exports `openapi.json` these mirror the Slice B contract and
 * `src/open_maestro/turns/records.py` (RunRecord), `awaiting_input.py`
 * (AwaitedQuestion) and `milestones/playbook.py` (PromptTemplate).
 * What: wire shapes ("Wire*") as the server may send them, and the normalized
 * shapes the screens use. Build plan §4.2 and the Slice B brief disagree on a
 * few spellings; `normalize.ts` accepts both and these types allow both.
 * Test: `normalize.test.ts` feeds both spellings; `npm run typecheck` keeps the
 * fixtures honest.
 */

export const RUN_STATUSES = ["queued", "running", "awaiting_input", "completed", "failed", "cancelled"] as const;
export type RunStatus = (typeof RUN_STATUSES)[number];

export interface TokenUsage {
  input: number | null;
  output: number | null;
}

export interface PermissionDenial {
  tool: string;
  input_summary: string;
}

/** Appendix B / `turns/records.py` RunRecord. */
export interface RunRecord {
  id: string;
  surface: "repl" | "ui" | "cli" | "headless";
  status: RunStatus;
  started: string;
  ended: string | null;
  prompt: string;
  prompt_id: string | null;
  epic_id?: string | null;
  milestone_id?: string | null;
  agent: string | null;
  runtime: string | null;
  model: string | null;
  session_id: string | null;
  tokens: TokenUsage | null;
  cost: number | null;
  critic_verdict: string | null;
  permission_denials: PermissionDenial[];
  artifact_warning: string | null;
  awaiting: number;
  error: string | null;
  result_excerpt: string | null;
  dry_run?: boolean;
  /** MAE-200: one entry per chain step / swarm worker, or per call of a handoff or reviewed run (MAE-225); absent on older records. */
  steps?: RunStep[];
  /** MAE-227: the turn ran as a chain or swarm (steps table "Chain steps", else "Calls"). */
  chained?: boolean;
  /** MAE-200: a pinned turn's step ran off the pin (should never happen; MAE-191 enforces the pin). */
  runtime_mismatch?: boolean;
  /** Unpinned turn whose steps were cost-selected onto several runtimes (informational). */
  mixed_runtimes?: boolean;
  /** A quota fallback replaced the model mid-turn; runtime/model are the replacement's. */
  model_swapped?: boolean;
  /** Some counted call reported no usage: tokens/cost are a lower bound ("≥"). */
  usage_partial?: boolean;
  /** Text of every `notice` event the turn emitted, oldest first. */
  notices?: string[];
  /** MAE-217: every model the turn spent on (Claude Code subagents included). */
  models_seen?: string[];
  /** MAE-217: "unknown" when a subagent ran but its model could not be told. */
  subagent_models?: string | null;
}

/**
 * MAE-200 / `turns/records.py` RunStep: what one chain step, swarm worker or
 * counted pass (`agent` = "planner", "swarm.leader", "swarm.aggregate-critic",
 * "swarm.consistency") ran on and spent.
 */
export interface RunStep {
  index: number;
  agent: string | null;
  runtime: string | null;
  model: string | null;
  tokens: TokenUsage | null;
  cost: number | null;
  verdict?: string | null;
  is_error?: boolean;
  /** MAE-225: the read-only analysis call that handed off to the writer (the next row). */
  handoff?: boolean;
}

export interface RunDetailRecord extends RunRecord {
  result_text: string | null;
}

/** `{runs:[...]}` (brief) or a bare array (build plan §4.2). */
export type WireRunList = { runs: RunRecord[] } | RunRecord[];

/** One persisted or live event. `event` (brief) or `type` (design) names it. */
export interface WireEventFrame {
  seq?: number;
  run_id?: string | null;
  ts?: string;
  event?: string;
  type?: string;
  payload?: Record<string, unknown>;
  [key: string]: unknown;
}

export type WireEventList = { events: WireEventFrame[] } | WireEventFrame[];

export interface WirePromptInput {
  key?: string;
  name?: string;
  label?: string;
  question?: string;
  default?: string | null;
  remembered?: string | null;
}

export interface WirePromptHistory {
  last_run_at?: string | null;
  last_run?: string | null;
  status?: string | null;
  cost?: number | null;
  runs?: number;
}

export interface WirePrompt {
  id: string;
  title: string;
  agent_hint?: string | null;
  read_only?: boolean;
  after?: string | string[] | null;
  after_satisfied?: boolean;
  prerequisites_met?: boolean;
  tags?: string[];
  artifact_target?: string | null;
  text?: string;
  inputs?: WirePromptInput[];
  history?: WirePromptHistory | null;
}

export interface WirePromptList {
  milestone?: { id: string; name: string } | null;
  milestone_id?: string;
  epic_id?: string;
  prompts: WirePrompt[];
}

export interface PromptInput {
  key: string;
  label: string;
  /** What the form starts with: the remembered answer, else the default, else "". */
  initial: string;
  remembered: boolean;
}

export interface PromptHistory {
  lastRunAt: string | null;
  status: string | null;
  cost: number | null;
}

export interface Prompt {
  id: string;
  title: string;
  agentHint: string | null;
  readOnly: boolean;
  after: string[];
  afterSatisfied: boolean;
  tags: string[];
  target: string | null;
  text: string | null;
  inputs: PromptInput[];
  history: PromptHistory | null;
}

export interface PromptList {
  milestone: { id: string; name: string } | null;
  prompts: Prompt[];
}

export interface StartRunBody {
  text?: string;
  prompt_id?: string;
  input_answers?: Record<string, string>;
  agent_id?: string;
  model?: string;
  runtime?: string;
  chain?: boolean;
  swarm?: boolean;
  dry_run?: boolean;
  read_only?: boolean;
}

export interface StartRunAccepted {
  run_id: string;
}

/** 409 body of POST /api/runs (brief: run_in_progress; build plan: run_active / run_locked). */
export interface RunConflictBody {
  error?: string;
  code?: string;
  run_id?: string | null;
  holder?: { pid?: number | null; surface?: string | null; started?: string | null } | null;
  surface?: string | null;
  pid?: number | null;
  started?: string | null;
}

export interface WireAwaitedQuestion {
  id: string;
  register_id?: string | null;
  prompt?: string;
  question?: string;
  recommendation?: string;
  blocks?: string;
  options?: string[];
}

export interface WireAwaitingBatch {
  id?: string | null;
  batch_id?: string | null;
  created?: string;
  source_run_id?: string | null;
  source?: string;
  questions: WireAwaitedQuestion[];
}

/** Brief: `{batch: {...} | null}`; build plan: the batch fields at top level. */
export type WireAwaiting = { batch: WireAwaitingBatch | null } | WireAwaitingBatch;

export interface AwaitedQuestion {
  id: string;
  registerId: string | null;
  question: string;
  recommendation: string;
  blocks: string;
}

export interface AwaitingBatch {
  id: string;
  created: string | null;
  sourceRunId: string | null;
  questions: AwaitedQuestion[];
}

/** The ruling value that defers a question (server maps it to `awaiting_input.DEFER`). */
export const DEFER = "DEFER";

export interface RulingsBody {
  batch_id: string;
  answers: Record<string, string>;
}

export interface RulingsAccepted {
  run_id?: string;
  queued_behind?: string;
}

export type InteractionKind = "confirm" | "select" | "checkbox" | "text";

export interface PendingInteraction {
  id: string;
  runId: string | null;
  key: string;
  kind: InteractionKind;
  message: string;
  choices: { value: string; label: string }[];
  default: unknown;
}

export interface WireInteraction {
  id: string;
  run_id?: string | null;
  key?: string;
  kind?: string;
  message?: string;
  prompt?: string;
  choices?: (string | { value: string; label?: string })[] | null;
  default?: unknown;
}

export type WireInteractionList = { pending: WireInteraction[] } | WireInteraction[];

export interface ModelInfo {
  id: string;
  name: string;
  runtime: string;
  tier: string;
  cost_level: string;
  available?: boolean;
}

export interface AgentInfo {
  id: string;
  name: string;
  role: string;
}

/** The console's CLI pins (`--runtime` / `--model`); null fields mean the router decides. */
export interface ConsoleDefault {
  runtime: string | null;
  model: string | null;
  /** MAE-201: the chain toggle's default for a non-read-only turn (`--chain/--no-chain`). */
  chain: boolean;
}

/** `GET /api/models` normalised: the catalogue plus the console default. */
export interface ModelCatalog {
  models: ModelInfo[];
  consoleDefault: ConsoleDefault;
}

export type WireModels = { models: ModelInfo[]; default?: Partial<ConsoleDefault> | null } | ModelInfo[];
export type WireAgents = { agents: AgentInfo[] } | AgentInfo[];
