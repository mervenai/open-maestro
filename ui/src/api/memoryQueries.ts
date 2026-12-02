import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiFetch } from "./client";
import type { MemoryNote, MemoryNoteCreateRequest, MemorySearchResults, MemoryStatus } from "./notesTypes";

export const memoryKeys = {
  all: ["memory"] as const,
  status: ["memory", "status"] as const,
  search: (q: string, limit: number) => ["memory", "search", q, limit] as const,
};

/** The 503 code for "no Basic Memory here" (DN-e2-8). */
export const MEMORY_UNAVAILABLE = "memory_unavailable";

/** Results per search (the API allows 1-25). */
export const SEARCH_LIMIT = 10;

/**
 * Why: absent memory is a state the screen explains, not an error (DN-e2-8).
 * What: true for an `ApiError` 503 `memory_unavailable`.
 * Test: isMemoryUnavailable(new ApiError(503, {error: "memory_unavailable"})) is true.
 */
export function isMemoryUnavailable(err: unknown): boolean {
  return err instanceof ApiError && err.status === 503 && err.code === MEMORY_UNAVAILABLE;
}

/**
 * Why/What: `GET /api/memory/status` — whether search and "Remember" are
 * offered, and why not. Test: TodosNotes.test memory cases.
 */
export function useMemoryStatus() {
  return useQuery({
    queryKey: memoryKeys.status,
    queryFn: ({ signal }) => apiFetch<MemoryStatus>("/api/memory/status", { signal }),
    staleTime: 60_000,
  });
}

/**
 * Why: the notes panel searches only when memory is on, so an absent backend
 * never produces a failed request (or a console error) in the browser.
 * What: `GET /api/memory/search?q=&limit=` for a non-empty `q` when `enabled`;
 * a 503/504 is not retried (the screen shows it).
 * Test: TodosNotes.test "searches notes".
 */
export function useMemorySearch(q: string, enabled: boolean) {
  const query = q.trim();
  return useQuery({
    queryKey: memoryKeys.search(query, SEARCH_LIMIT),
    queryFn: ({ signal }) =>
      apiFetch<MemorySearchResults>(`/api/memory/search?${new URLSearchParams({ q: query, limit: String(SEARCH_LIMIT) }).toString()}`, { signal }),
    enabled: enabled && query.length > 0,
    retry: false,
  });
}

/**
 * Why/What: MAE-135/AC3 — `POST /api/memory/notes` (201 new, 200 duplicate);
 * then refetch searches so the new note is found. A 503 refreshes the status.
 * Test: TodosNotes.test "remember posts and shows the saved path".
 */
export function useRememberNote() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: MemoryNoteCreateRequest) => apiFetch<MemoryNote>("/api/memory/notes", { method: "POST", json: body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["memory", "search"] }),
    onError: (err) => {
      if (isMemoryUnavailable(err)) void qc.invalidateQueries({ queryKey: memoryKeys.status });
    },
  });
}
