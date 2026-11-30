import { QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiFetch } from "./client";
import type { InitResult, MilestonePlan, OpenResult, Project, ProjectsResponse } from "./types";

export const queryKeys = {
  project: ["project"] as const,
  milestones: ["milestones"] as const,
  projects: ["projects"] as const,
};

/**
 * Why: 4xx answers (401 session, 404 not_initialized) are states, not
 * transient failures; retrying them only delays the right screen.
 * What: retries network/5xx errors up to twice, never a 4xx.
 * Test: `shouldRetry(0, new ApiError(404, null))` is false;
 * `shouldRetry(0, new TypeError())` is true; `shouldRetry(2, ...)` is false.
 */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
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
