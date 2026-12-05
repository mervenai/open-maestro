import { QueryClient, useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiFetch } from "./client";
import type {
  BlockerResult,
  CriterionChangeRequest,
  CriterionChangeResult,
  InitResult,
  MilestonePlan,
  NewBlockerRequest,
  OpenResult,
  Project,
  ProjectsResponse,
  StatusChangeRequest,
  StatusChangeResult,
} from "./types";

export const queryKeys = {
  project: ["project"] as const,
  milestones: ["milestones"] as const,
  projects: ["projects"] as const,
};

/** Gateway answers that mean "the console is restarting", worth a retry. */
const TRANSIENT_STATUSES = new Set([502, 503, 504]);

/**
 * Why: an answer from the server (401 session, 404 not_initialized, 500
 * plan_unreadable) is a state, not a transient failure; retrying it with
 * backoff kept pages on "Loading…" (qa-003 D-22, MAE-228).
 * What: retries network failures and 502/503/504 up to twice; never any other
 * `ApiError`.
 * Test: `shouldRetry(0, new ApiError(500, {...}))` is false; `shouldRetry(0,
 * new TypeError())` and `shouldRetry(0, new ApiError(503, null))` are true;
 * `shouldRetry(2, ...)` is false.
 */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && !TRANSIENT_STATUSES.has(error.status)) return false;
  return failureCount < 2;
}

/**
 * Why: tests and the app need identical query defaults.
 * What: builds a QueryClient with the 4xx-aware retry and no refetch on focus
 * churn (SSE invalidation drives freshness once Slice B lands).
 * Test: covered by every screen test, which builds its client through here.
 */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: shouldRetry, staleTime: 5_000, refetchOnWindowFocus: false },
    },
  });
}

/** Why/What: `GET /api/project` header data. Test: Shell test renders `name`. */
export function useProject() {
  return useQuery({
    queryKey: queryKeys.project,
    queryFn: ({ signal }) => apiFetch<Project>("/api/project", { signal }),
  });
}

/**
 * Why/What: `GET /api/milestones`; a 404 surfaces as `ApiError` with
 * `code === "not_initialized"` for the caller to branch on.
 * Test: Dashboard and Milestones tests drive both branches.
 */
export function useMilestones() {
  return useQuery({
    queryKey: queryKeys.milestones,
    queryFn: ({ signal }) => apiFetch<MilestonePlan>("/api/milestones", { signal }),
  });
}

/**
 * Why: MAE-228: the operator's recovery path when the plan file is unreadable.
 * What: `POST /api/milestones/restore` (the server puts `milestones.yaml.bak`
 * back), then (on success or refusal) refetches every query, since the plan
 * feeds most screens.
 * Test: PlanWarning.test "Restore posts /api/milestones/restore".
 */
export function useRestorePlan() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<MilestonePlan>("/api/milestones/restore", { method: "POST" }),
    // A refusal (409 plan_readable: fixed elsewhere) also means the banner may be stale.
    onSettled: () => qc.invalidateQueries(),
  });
}

/**
 * Why: MAE-234 review: a plan changed outside Maestro stays flagged until the
 * operator decides; "Keep current plan" accepts it.
 * What: `POST /api/milestones/acknowledge-external`, then refetches every query.
 * Test: PlanWarning.test "Keep current plan posts acknowledge-external".
 */
export function useAcknowledgeExternalPlan() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<MilestonePlan>("/api/milestones/acknowledge-external", { method: "POST" }),
    onSettled: () => qc.invalidateQueries(),
  });
}

/** Why/What: `GET /api/projects`, the registry with live progress. Test: Projects.test. */
export function useProjects() {
  return useQuery({
    queryKey: queryKeys.projects,
    queryFn: ({ signal }) => apiFetch<ProjectsResponse>("/api/projects", { signal }),
  });
}

/**
 * Why/What: `POST /api/projects/{id}/pin`; refetches the list so pinned rows re-sort.
 * Test: Projects.test "pin toggles".
 */
export function usePinProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { id: string; pinned: boolean }) =>
      apiFetch<unknown>(`/api/projects/${encodeURIComponent(v.id)}/pin`, { method: "POST", json: { pinned: v.pinned } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.projects }),
  });
}

/**
 * Why/What: `POST /api/projects/{id}/open`: spawns or finds that project's console.
 * Refetches the list afterwards (`last_opened` and `live` change).
 * Test: Projects.test open cases.
 */
export function useOpenProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => apiFetch<OpenResult>(`/api/projects/${encodeURIComponent(id)}/open`, { method: "POST" }),
    onSettled: () => qc.invalidateQueries({ queryKey: queryKeys.projects }),
  });
}

/**
 * Why/What: `POST /api/project/init` on the served project; on success the
 * plan, project header and registry are refetched so the Dashboard renders.
 * Test: NotInitialized.test.
 */
export function useInitProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<InitResult>("/api/project/init", { method: "POST" }),
    onSuccess: () =>
      Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.milestones }),
        qc.invalidateQueries({ queryKey: queryKeys.project }),
        qc.invalidateQueries({ queryKey: queryKeys.projects }),
      ]),
  });
}

const milestonePath = (epicId: string, milestoneId: string): string =>
  `/api/milestones/${encodeURIComponent(epicId)}/${encodeURIComponent(milestoneId)}`;

/**
 * Why: after our own write the cached plan's `etag` is stale until the
 * refetch lands; a second quick action would otherwise 409 drift on itself.
 * What: an onSuccess that stores the returned etag, then invalidates
 * `milestones` (the refetch updates the board and the Dashboard KPIs).
 * Test: Milestones.test asserts a GET follows each mutation.
 */
function useAfterMilestoneWrite() {
  const qc = useQueryClient();
  return async (result: { etag: string }) => {
    qc.setQueryData<MilestonePlan>(queryKeys.milestones, (old) => (old ? { ...old, etag: result.etag } : old));
    await qc.invalidateQueries({ queryKey: queryKeys.milestones });
  };
}

export interface StatusChangeVars {
  epicId: string;
  milestoneId: string;
  body: StatusChangeRequest;
}

/**
 * Why/What: MAE-122, `PATCH /api/milestones/{epic}/{ms}`. A 409 (`drift`,
 * `artifact_check_failed`, `review_gate_failed`) rejects with `ApiError` for
 * the caller to render.
 * Test: Milestones.test asserts the PATCH body and the 409 rendering.
 */
/** Every status write shares this key, so criterion ticks wait while one saves. */
export const STATUS_MUTATION = ["milestone-status"] as const;

export function useMilestoneStatus() {
  const onSuccess = useAfterMilestoneWrite();
  return useMutation({
    mutationKey: STATUS_MUTATION,
    mutationFn: ({ epicId, milestoneId, body }: StatusChangeVars) =>
      apiFetch<StatusChangeResult>(milestonePath(epicId, milestoneId), { method: "PATCH", json: body }),
    onSuccess,
  });
}

export interface CriterionVars {
  epicId: string;
  milestoneId: string;
  body: CriterionChangeRequest;
}

/** Every criterion write shares this key, so the board can tell one is in flight. */
export const CRITERION_MUTATION = ["milestone-criterion"] as const;

/** Blocker add and resolve share this key so they count as plan writes too. */
export const BLOCKER_MUTATION = ["milestone-blocker"] as const;

/**
 * Why: M-5: a plan write must carry the etag the previous write returned, so
 * no criterion tick, status change or blocker write may start while another is saving.
 * What: true while any criterion, status or blocker write is in flight.
 * Test: Milestones.test in-flight case; StatusActions.test.
 */
export function usePlanWriteInFlight(): boolean {
  return (
    useIsMutating({ mutationKey: CRITERION_MUTATION }) +
      useIsMutating({ mutationKey: STATUS_MUTATION }) +
      useIsMutating({ mutationKey: BLOCKER_MUTATION }) >
    0
  );
}

/**
 * Why: DN-e2.1-2 / MAE-275: an exit criterion is verified only when the
 * operator ticks it on the board.
 * What: `PATCH /api/milestones/{epic}/{ms}/criteria {criterion, met, etag}`;
 * on success the returned etag is cached before the refetch, so the next tick
 * sends it (M-5). A 409 `drift` rejects with `ApiError`.
 * Test: Milestones.test "ticks a criterion with the etag".
 */
export function useSetCriterion() {
  const onSuccess = useAfterMilestoneWrite();
  return useMutation({
    mutationKey: CRITERION_MUTATION,
    mutationFn: ({ epicId, milestoneId, body }: CriterionVars) =>
      apiFetch<CriterionChangeResult>(`${milestonePath(epicId, milestoneId)}/criteria`, { method: "PATCH", json: body }),
    onSuccess,
  });
}

export interface AddBlockerVars {
  epicId: string;
  milestoneId: string;
  body: NewBlockerRequest;
}

/** Why/What: DN-14, `POST .../blockers`. Test: Milestones.test add-blocker case. */
export function useAddBlocker() {
  const onSuccess = useAfterMilestoneWrite();
  return useMutation({
    mutationKey: BLOCKER_MUTATION,
    mutationFn: ({ epicId, milestoneId, body }: AddBlockerVars) =>
      apiFetch<BlockerResult>(`${milestonePath(epicId, milestoneId)}/blockers`, { method: "POST", json: body }),
    onSuccess,
  });
}

export interface ResolveBlockerVars {
  epicId: string;
  milestoneId: string;
  blockerId: string;
  etag?: string;
}

/**
 * Why/What: DN-14, `DELETE .../blockers/{id}` (the server keeps the history).
 * Test: Milestones.test resolve case.
 */
export function useResolveBlocker() {
  const onSuccess = useAfterMilestoneWrite();
  return useMutation({
    mutationKey: BLOCKER_MUTATION,
    mutationFn: ({ epicId, milestoneId, blockerId, etag }: ResolveBlockerVars) =>
      apiFetch<BlockerResult>(`${milestonePath(epicId, milestoneId)}/blockers/${encodeURIComponent(blockerId)}`, {
        method: "DELETE",
        json: { etag },
      }),
    onSuccess,
  });
}
