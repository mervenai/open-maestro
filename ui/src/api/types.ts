/**
 * API types for the project, milestone and project-picker endpoints.
 *
 * Why: e1's hand-written types drifted from the backend (retro §3 row 6). The
 * contract is now `docs/api/openapi.json`, dumped from the FastAPI models in
 * `src/open_maestro/ui/contract.py`; `npm run gen:api` turns it into
 * `schema.d.ts` and CI fails when either is stale (DN-e2-10).
 * What: aliases into the generated `components["schemas"]`. Field types always
 * come from the schema; where SPA code deliberately tolerates a field being
 * absent (records and payloads from before the field existed, covered by
 * tests) the alias marks just that field optional with `Optional<>`, so the
 * tolerance stays visible and type-checked. Hand-written parts remain for the
 * legacy summary spellings `normalizeSummary` accepts, the error envelope's
 * variants and the picker summary's singular `current_milestone`.
 * Test: `npm run typecheck` checks the fixtures against these;
 * `src/api/contract.test.ts` validates the shared examples against the schema.
 */
import type { components } from "./schema";

type Schemas = components["schemas"];

/** Type-level equality (mutual assignability), for the drift guards below. */
export type Equal<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;
/** Compiles only when `T` is `true`. */
export type Assert<T extends true> = T;
/** `T` with the keys `K` made optional (and every other key as the schema says). */
export type Optional<T, K extends keyof T> = Omit<T, K> & Partial<Pick<T, K>>;

export const MILESTONE_STATUSES = [
  "not_started",
  "in_progress",
  "blocked",
  "completed",
  "skipped",
] as const;

export type MilestoneStatus = (typeof MILESTONE_STATUSES)[number];
/** Fails to compile when the server's `MilestoneStatus` enum and the list above differ. */
export type MilestoneStatusMatchesServer = Assert<Equal<MilestoneStatus, Schemas["MilestoneStatus"]>>;

export type Health = Schemas["Health"];
/** `GET /api/project` `lock`; `Shell` treats a lock without `held` as held. */
export type LockInfo = Optional<Schemas["LockStatus"], "held">;
/**
 * `GET /api/project` `data_handling`: a local runtime, the paid provider(s) a
 * turn may call, or `unknown` when the runtime could not be identified (fails
 * closed). `pinned` is false when the router picks the runtime per turn;
 * `TrustNote` reads a missing `pinned` as pinned.
 */
export type DataHandling = Optional<Schemas["DataHandling"], "pinned">;
export type Project = Omit<Schemas["ProjectInfo"], "data_handling"> & { data_handling: DataHandling };

export type Artifact = Schemas["Artifact"];
export type Blocker = Schemas["Blocker"];
/** `artifact_check` on each milestone of `GET /api/milestones` (MAE-122). */
export type ArtifactCheck = Schemas["ArtifactCheck"];

/**
 * A milestone. `GET /api/milestones` adds the live `artifact_check` and the
 * `gate_advisory` lines (`MilestoneView`); the PATCH result's milestone has neither.
 */
export type Milestone = Schemas["Milestone"] & Partial<Pick<Schemas["MilestoneView"], "artifact_check" | "gate_advisory">>;

export type Epic = Omit<Schemas["EpicView"], "milestones"> & { milestones: Milestone[] };

/**
 * The plan summary. The Slice A brief spelled three fields `overall_pct` /
 * `current_milestone` / `next_milestone`; `normalizeSummary` and `planWeight`
 * in `lib/milestones.ts` still accept them and default the server's fields
 * when absent (tested), so those are optional here and the legacy ones extras.
 */
export type Summary = Optional<
  Schemas["Summary"],
  "overall_completion" | "completed_weight" | "total_weight" | "current_milestone_ids" | "next_milestone_ids"
> & {
  overall_pct?: number;
  current_milestone?: string | null;
  next_milestone?: string | null;
};

/** `GET /api/milestones` (also restore / acknowledge-external): the plan plus `gate_advisory`, `etag` and `warnings`. */
export type MilestonePlan = Omit<Schemas["MilestonePlanView"], "epics" | "summary"> & {
  epics: Epic[];
  summary: Summary;
};

/** `PATCH /api/milestones/{epic}/{milestone}` body (MAE-122); the SPA only sends known statuses. */
export type StatusChangeRequest = Omit<Schemas["StatusChange"], "status"> & { status: MilestoneStatus };

export type StatusChangeResult = Schemas["StatusChangeResult"];

/** `PATCH /api/milestones/{epic}/{milestone}/criteria` body and 200 (e2.1 S5, MAE-275). */
export type CriterionChangeRequest = Schemas["CriterionChange"];
export type CriterionChangeResult = Schemas["CriterionChangeResult"];

/** `POST /api/milestones/{epic}/{milestone}/blockers` body (DN-14). */
export type NewBlockerRequest = Schemas["NewBlocker"];

/** Add (201, with `milestone_status`) or resolve (200) a blocker. */
export type BlockerResult = Schemas["BlockerResolved"] & Partial<Pick<Schemas["BlockerAdded"], "milestone_status">>;

/** Error envelope (`{error, detail, ...}`). Older drafts used `code`; both are read. */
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

/** Fails to compile if the server's documented error envelope (`ApiError`, every route's 4XX/5XX) stops fitting `ApiErrorBody`. */
export type ApiErrorMatchesServer = Assert<Schemas["ApiError"] extends ApiErrorBody ? true : false>;

/**
 * `GET /api/projects` item. `summary` is null for an uninitialised or
 * unreadable project; `current_milestone` is a list of `"<epic>/<milestone>"`
 * refs. `lib/projects.ts#normalizeProjectSummary` also accepts the
 * `overall_pct` / singular spelling, so the summary stays lax here.
 */
export type RegistryProject = Omit<Schemas["ProjectItem"], "summary"> & {
  summary: {
    overall_completion?: number;
    overall_pct?: number;
    current_milestone?: string[] | string | null;
  } | null;
};

export interface ProjectsResponse {
  projects: RegistryProject[];
}

/** `POST /api/projects/{id}/open`. A `spawned` url carries the launch token in its fragment. */
export type OpenResult = Schemas["OpenResult"];

/** `POST /api/project/init` (201 created, 200 already initialised). */
export type InitResult = Schemas["ProjectInitResult"];
