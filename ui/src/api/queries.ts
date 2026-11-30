import { QueryClient, useQuery } from "@tanstack/react-query";
import { ApiError, apiFetch } from "./client";
import type { MilestonePlan, Project } from "./types";

export const queryKeys = {
  project: ["project"] as const,
  milestones: ["milestones"] as const,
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
