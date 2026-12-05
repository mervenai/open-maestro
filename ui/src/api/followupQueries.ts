import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "./client";
import { runKeys } from "./runQueries";
import type { components } from "./schema";

/** `POST /api/runs/{id}/follow-up` body and 202 (e2.1 S3, MAE-213). */
export type FollowUpBody = components["schemas"]["FollowUpBody"];
export type FollowUpAccepted = components["schemas"]["FollowUpAccepted"];

/**
 * Why: MAE-213: continue a finished run from its Run detail page.
 * What: `POST /api/runs/{id}/follow-up {text}` → `{run_id, seeded}`; a 409
 * `run_in_progress` reaches the caller as an `ApiError` naming the holder.
 * Refreshes the runs list on success.
 * Test: FollowUpBox.test (body sent, seeded label, 409 holder line).
 */
export function useFollowUp(runId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: FollowUpBody) =>
      apiFetch<FollowUpAccepted>(`/api/runs/${encodeURIComponent(runId)}/follow-up`, { method: "POST", json: body }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: runKeys.runs });
    },
  });
}
