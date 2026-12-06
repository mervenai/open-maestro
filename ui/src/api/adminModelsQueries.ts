/**
 * Owner: S2 (MAE-291, MAE-292). Query keys and hooks for GET /api/admin/models,
 * PATCH /api/admin/capabilities/{model_id}, POST /api/admin/quota/clear.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "./client";
import { runKeys } from "./runQueries";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type AdminModels = Schemas["AdminModels"];
export type AdminModelRow = Schemas["AdminModelRow"];
export type AdminCapabilityResult = Schemas["AdminCapabilityResult"];
export type CapabilityPatch = Omit<Schemas["CapabilityPatchBody"], "confirm_tracked"> & { confirm_tracked?: boolean };
export type QuotaCleared = Schemas["QuotaCleared"];

export const adminModelsKeys = { table: ["admin", "models"] as const };

/**
 * Why: MAE-291 AC4: the table fetches once and does not poll (each request
 * probes runtimes and Ollama).
 * What: `GET /api/admin/models`, never stale; refetched only after an edit or a quota clear.
 * Test: `ModelsTable.test.tsx` (one GET while the page is open).
 */
export function useAdminModels() {
  return useQuery({
    queryKey: adminModelsKeys.table,
    queryFn: ({ signal }) => apiFetch<AdminModels>("/api/admin/models", { signal }),
    staleTime: Infinity,
  });
}

/**
 * Why: MAE-292: an edit must name the file version it was made against, and the
 * Launch and Ask pickers (`/api/models`, cached forever) must see the new values.
 * What: `PATCH /api/admin/capabilities/{id}` with `If-Match: <etag>`; on success
 * refreshes the table and invalidates `runKeys.models`.
 * Test: `ModelsTable.test.tsx` edit flow.
 */
export function usePatchCapability() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, etag, patch }: { id: string; etag: string; patch: CapabilityPatch }) =>
      apiFetch<AdminCapabilityResult>(`/api/admin/capabilities/${encodeURIComponent(id)}`, {
        method: "PATCH",
        json: patch,
        headers: { "If-Match": `"${etag}"` },
      }),
    onSettled: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: adminModelsKeys.table }),
        qc.invalidateQueries({ queryKey: runKeys.models }),
      ]);
    },
  });
}

/**
 * Why: MAE-291 AC3: retry a topped-up credential without restarting the console.
 * What: `POST /api/admin/quota/clear` → `{cleared}`; refreshes the table.
 * Test: `ModelsTable.test.tsx` clear case.
 */
export function useClearQuota() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<QuotaCleared>("/api/admin/quota/clear", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: adminModelsKeys.table }),
  });
}
