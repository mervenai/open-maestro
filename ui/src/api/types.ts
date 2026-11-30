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
}

/** Error envelope. The brief uses `code`; build plan §4.2 uses `error`. */
export interface ApiErrorBody {
  code?: string;
  error?: string;
  detail?: unknown;
  path?: string;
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
