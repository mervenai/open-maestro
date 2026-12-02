/**
 * Hand-written API types for the Slice A backend (`/api/health`, `/api/auth`,
 * `/api/project`, `/api/milestones`).
 *
 * Why: the FastAPI app is being built concurrently; until it exports
 * `openapi.json`, these types are the contract. `npm run gen:api` will
 * generate `schema.d.ts` from `../openapi.json`, and these hand-written types
 * should then be replaced by aliases into the generated schema.
 * What: mirrors `src/open_maestro/milestones/models.py` (`MilestonePlan`,
 * `Epic`, `Milestone`, `Artifact`, `Blocker`, `Summary`) as serialized by
 * `model_dump(mode="json", exclude_none=True)`, so nullable Python fields are
 * optional here.
 * Test: `src/test/fixtures.ts` is typed against these; `npm run typecheck`
 * fails if the fixture drifts from the shapes below.
 */

export const MILESTONE_STATUSES = [
  "not_started",
  "in_progress",
  "blocked",
  "completed",
  "skipped",
] as const;

export type MilestoneStatus = (typeof MILESTONE_STATUSES)[number];

export interface Health {
  status: "ok";
  version: string;
}

export interface LockInfo {
  held?: boolean;
  pid?: number | null;
  surface?: string | null;
  started?: string | null;
  run_id?: string | null;
}

export interface Project {
  name: string;
  /** Id of this project in the registry (`GET /api/projects`); lets the picker mark the served project. */
  registry_id?: string;
  /** Brief contract name; build plan §4.2 calls it `root`. Either may arrive. */
  path?: string;
  root?: string;
  initialized: boolean;
  version: string;
  lock: LockInfo | null;
  /** Set by `maestro --ui --demo` (Slice C). Absent means false. */
  demo?: boolean;
  active_run_id?: string | null;
  /** Where turns send prompts (MAE-207); drives the header trust note. */
  data_handling?: DataHandling;
}

/**
 * `GET /api/project` `data_handling`: a local runtime, the paid provider(s) a
 * turn may call, or `unknown` when the runtime could not be identified (fails
 * closed). `pinned` is false when the router picks the runtime per turn.
 */
export interface DataHandling {
  runtime_kind: "local" | "paid" | "unknown";
  providers: string[];
  pinned?: boolean;
}

export interface Artifact {
  path: string;
  required: boolean;
  detected: boolean;
  description?: string;
}

export interface Blocker {
  id: string;
  description: string;
  epic_id: string;
  milestone_id?: string | null;
  created_at: string;
  resolved_at?: string | null;
}

export interface Milestone {
  id: string;
  name: string;
  order: number;
  weight: number;
  client_visible?: boolean;
  status: MilestoneStatus;
  /** The server sends null when unset (pydantic `int | None`); never treat it as 0. */
  progress?: number | null;
  started_at?: string | null;
  completed_at?: string | null;
  artifacts: Artifact[];
  exit_criteria: string[];
  blockers: Blocker[];
  notes?: string;
  /** Live artifact check from the detector (MAE-122); absent on older servers. */
  artifact_check?: ArtifactCheck;
  /** Review-gate/diagram advisories, present on in-progress milestones (MAE-122). */
  gate_advisory?: string[];
}

export interface Epic {
  id: string;
  name: string;
  order: number;
  status: MilestoneStatus;
  milestones: Milestone[];
  notes?: string;
}

/**
 * Summary as named in the Slice A contract. `models.py` (and build plan §4.2)
 * use `overall_completion` / `current_milestone_ids` / `next_milestone_ids`;
 * `normalizeSummary` in `lib/milestones.ts` accepts both spellings.
 */
export interface Summary {
  overall_pct?: number;
  current_milestone?: string | null;
  next_milestone?: string | null;
  overall_completion?: number;
  /** Completed / all non-skipped milestone weight, over the same set as the overall % (MAE-205). */
  completed_weight?: number;
  total_weight?: number;
  current_milestone_ids?: string[];
  next_milestone_ids?: string[];
  active_blockers: Blocker[];
  client_ready: boolean;
}

export interface MilestonePlan {
  project_id: string;
  project_name?: string;
  schema_version: string;
  epics: Epic[];
  summary: Summary;
  gate_advisory?: string;
  /** Plan file version; sent back with mutations so a stale board gets 409 drift. */
  etag?: string;
  /**
   * MAE-228: `plan_unreadable: <detail>` when the plan file could not be read
   * and the server served the last good plan (`milestones.yaml.bak`).
   */
  warnings?: string[];
}

/** `artifact_check` on each milestone of `GET /api/milestones` (MAE-122). */
export interface ArtifactCheck {
  /** Required artifact globs with no match on disk. */
  required_missing: string[];
  /** Project-relative paths matched by any of the milestone's artifact globs. */
  detected: string[];
}

/** `PATCH /api/milestones/{epic}/{milestone}` body (MAE-122). */
export interface StatusChangeRequest {
  status: MilestoneStatus;
  progress?: number;
  /** Skip the artifact and review gates, like `/complete --force`. */
  force?: boolean;
  note?: string;
  etag?: string;
}

export interface StatusChangeResult {
  milestone: Milestone;
  old_status: MilestoneStatus;
  summary: Summary;
  etag: string;
}

/** `POST /api/milestones/{epic}/{milestone}/blockers` body (DN-14). */
export interface NewBlockerRequest {
  description: string;
  owner?: string;
  etag?: string;
}

export interface BlockerResult {
  blocker: Blocker;
  summary: Summary;
  etag: string;
  milestone_status?: MilestoneStatus;
}

/** Error envelope. The brief uses `code`; build plan §4.2 uses `error`. */
export interface ApiErrorBody {
  code?: string;
  error?: string;
  detail?: unknown;
  path?: string;
  /** 409 `artifact_check_failed`: the required globs with no match. */
  required_missing?: string[];
  /** 409 `review_gate_failed`: review-gate problems per artifact. */
  problems?: string[];
}

/**
 * `GET /api/projects` item (`routes/projects.py`, `registry.py`). `summary`
 * is null for an uninitialised or unreadable project; `current_milestone` is
 * a list of `"<epic>/<milestone>"` refs. `live` is the console serving the
 * path right now. `lib/milestones.ts#normalizeProjectSummary` also accepts the
 * `overall_pct` / singular spelling used elsewhere.
 */
export interface RegistryProject {
  id: string;
  name: string;
  path: string;
  last_opened: string;
  pinned: boolean;
  initialized: boolean;
  missing: boolean;
  summary: {
    overall_completion?: number;
    overall_pct?: number;
    current_milestone?: string[] | string | null;
  } | null;
  live: { port: number; pid: number } | null;
}

export interface ProjectsResponse {
  projects: RegistryProject[];
}

/** `POST /api/projects/{id}/open`. A `spawned` url carries the launch token in its fragment. */
export interface OpenResult {
  url: string;
  mode: "existing" | "spawned";
  port: number;
  pid: number;
}

/** `POST /api/project/init` (201 created, 200 already initialised). */
export interface InitResult {
  initialized: boolean;
  already_initialized: boolean;
  epics: number;
  milestones: number;
}
