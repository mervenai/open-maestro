/**
 * API types for the Slice B endpoints (runs, prompts, Inbox, interactions,
 * catalogue, SSE).
 *
 * Why: these used to be hand-written and drifted (e1 retro §3 row 6); the
 * server shapes now come from the committed contract (`docs/api/openapi.json`
 * -> `schema.d.ts`, DN-e2-10).
 * What: exact server shapes are aliases into the generated schema. The
 * `Wire*` types stay hand-written on purpose: `normalize.ts` accepts both the
 * Slice B brief's and build plan §4.2's spellings (and bare arrays), so they
 * are wider than the server; `WireShapesAcceptServer` below fails to compile
 * if the server's canonical shape stops fitting them. The normalized shapes
 * (`Prompt`, `AwaitingBatch`, `PendingInteraction`...) are the SPA's own.
 * Test: `normalize.test.ts`; `contract.test.ts` feeds the shared examples
 * through `normalize.ts`; `npm run typecheck` keeps the fixtures honest.
 */
import type { components } from "./schema";
import type { Assert, Equal, Optional } from "./types";

type Schemas = components["schemas"];

export const RUN_STATUSES = ["queued", "running", "awaiting_input", "completed", "failed", "cancelled"] as const;
export type RunStatus = (typeof RUN_STATUSES)[number];
/** Fails to compile when the server's `RunStatus` enum and the list above differ. */
export type RunStatusMatchesServer = Assert<Equal<RunStatus, Schemas["RunStatus"]>>;

export type TokenUsage = Schemas["TokenUsage"];
export type PermissionDenial = Schemas["PermissionDenial"];

/**
 * Fields added to the run record after e1 (MAE-200 steps, MAE-217
 * models_seen, MAE-219 usage_partial, MAE-227 chained...). The server always
 * sends them, but Run detail and the Runs list still render a record without
 * them (tested: "an older record without `chained` reads as a chain").
 */
type LateRunFields =
  | "dry_run"
  | "epic_id"
  | "milestone_id"
  | "steps"
  | "chained"
  | "runtime_mismatch"
  | "mixed_runtimes"
  | "model_swapped"
  | "usage_partial"
  | "notices"
  | "models_seen"
  | "subagent_models"
  | "critic_gates"
  | "git_head"
  | "review_doc"
  | "review_sha"
  | "answered_by"
  | "answered_at"
  | "answered_count";

/**
 * e2 B1.2 (DN-e2-4): one critic pass of a run, as `critic_gates[]` rows hold
 * it. `decisions` (B1.3) is always sent; records seen before B1.3 lack it.
 */
export type CriticGate = Optional<Schemas["CriticGate"], "decisions">;
/** e2 B1.3 (MAE-132/AC3): one decision on a gate (who, when, note, where). */
export type CriticDecision = Schemas["CriticDecision"];
/** `POST /api/runs/{id}/critic-gates/{n}/decision` body: a post-hoc decision on an ended run. */
export type CriticDecisionBody = Schemas["CriticDecisionBody"];
/** ... its 200 response: the gate with every decision so far. */
export type CriticDecisionResult = Schemas["CriticDecisionResult"];
/** e2 B1.3 (spec §5.2): the `critic.decision` event payload. */
export type CriticDecisionEvent = Schemas["CriticDecisionEvent"];
/** e2 B1.3 (DN-e2-4): `GET /api/gates?doc=`, ledger personas merged with critic rows. */
export type GateStatus = Schemas["GateStatus"];
export type CriticFinding = Schemas["CriticFinding"];
/** e2 B1.2 (DN-e2-5): the `chain.critic_gate` event payload, every critic path. */
export type CriticGateEvent = Schemas["CriticGateEvent"];

/** Appendix B / `turns/records.py` RunRecord (see `LateRunFields`). */
export type RunRecord = Optional<Schemas["RunRecord"], LateRunFields>;

/**
 * MAE-200 / `turns/records.py` RunStep: what one chain step, swarm worker or
 * counted pass (`agent` = "planner", "swarm.leader", "swarm.aggregate-critic",
 * "swarm.consistency", "chain.artifact-critic") ran on and spent; `handoff`
 * marks MAE-225's analysis call.
 */
export type RunStep = Optional<Schemas["RunStep"], "verdict" | "is_error" | "handoff" | "models_seen">;

/** `GET /api/runs/{id}`: the record plus `result_text`. */
export type RunDetailRecord = Optional<Schemas["RunDetail"], LateRunFields>;

/** `{runs:[...]}` (brief) or a bare array (build plan §4.2). */
export type WireRunList = { runs: RunRecord[] } | RunRecord[];

/** One persisted or live event. `event` (brief) or `type` (design) names it. */
export interface WireEventFrame {
  seq?: number;
  run_id?: string | null;
  ts?: string;
  event?: string | null;
  type?: string;
  payload?: Record<string, unknown>;
  [key: string]: unknown;
}

export type WireEventList = { events: WireEventFrame[] } | WireEventFrame[];

/** `label`/`question` and `default` are raw playbook YAML: any JSON value (`normalizePrompt` renders text). */
export interface WirePromptInput {
  key?: string;
  name?: string;
  label?: unknown;
  question?: unknown;
  default?: unknown;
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

/** `POST /api/runs` body (`RunBody`: `text` or `prompt_id`, per-turn pins and toggles). */
export type StartRunBody = Schemas["RunBody"];

export type StartRunAccepted = Schemas["RunAccepted"];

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

export type RulingsBody = Schemas["RulingsBody"];

/** `POST /api/awaiting-input` 202 (`queued_behind` is read for older drafts; the server queues itself). */
export type RulingsAccepted = Optional<Schemas["RunAccepted"], "run_id"> & { queued_behind?: string };

export type InteractionKind = Schemas["Interaction"]["kind"];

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

/** A catalogue model; the pickers treat a missing `available` as available. */
export type ModelInfo = Optional<Schemas["ModelInfo"], "available">;

export type AgentInfo = Schemas["AgentInfo"];

/**
 * The console's CLI pins (`--runtime` / `--model`; null = the router decides),
 * MAE-201's chain toggle default for a non-read-only turn, whether this console
 * can chain or swarm at all (MAE-198) and the default's cost tier (MAE-214).
 */
export type ConsoleDefault = Schemas["ConsoleDefault"];

/** `POST /api/runs/preview` (e2.1 S1): mode, steps, why chain is off, planner estimate. */
export type TurnPreview = Schemas["TurnPreview"];
export type PreviewStep = Schemas["PreviewStep"];

/** An invalid capability file (e3 S2): the catalogue is then the packaged one. */
export type CapabilityConfigError = Schemas["CapabilityConfigError"];

/** `GET /api/models` normalised: the catalogue, the console default and any capability-file error (e3 S2). */
export interface ModelCatalog {
  models: ModelInfo[];
  consoleDefault: ConsoleDefault;
  configError: CapabilityConfigError | null;
}

export type WireModels =
  | { models: ModelInfo[]; default?: Partial<ConsoleDefault> | null; config_error?: CapabilityConfigError | null }
  | ModelInfo[];
export type WireAgents = { agents: AgentInfo[] } | AgentInfo[];

/**
 * Fails to compile if a canonical server response stops fitting the tolerant
 * `Wire*` type `normalize.ts` reads it through.
 */
export type WireShapesAcceptServer = Assert<
  [
    Schemas["PromptList"] extends WirePromptList ? true : false,
    Schemas["RunList"] extends WireRunList ? true : false,
    Schemas["RunEventList"] extends WireEventList ? true : false,
    Schemas["AwaitingInput"] extends WireAwaiting ? true : false,
    Schemas["InteractionList"] extends WireInteractionList ? true : false,
    Schemas["ModelCatalog"] extends WireModels ? true : false,
    Schemas["AgentList"] extends WireAgents ? true : false,
  ] extends true[]
    ? true
    : false
>;
