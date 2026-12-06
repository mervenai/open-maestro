/**
 * Owner: S1 (MAE-290, DN-e3.1). Query keys and hooks for GET/PATCH /api/console/settings,
 * the console's default model saved in `.open-maestro/console.yaml`.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiFetch } from "./client";
import { queryKeys } from "./queries";
import { runKeys } from "./runQueries";
import type { components } from "./schema";

export type ConsoleSettings = components["schemas"]["ConsoleSettings"];
export type ConsoleSettingsBody = components["schemas"]["ConsoleSettingsBody"];

export const consoleSettingsKeys = {
  settings: ["console-settings"] as const,
};

/** The refusal codes the card explains (DN-e3.1, DN-e3.3); anything else shows the server's detail. */
export const SETTINGS_ERRORS = {
  PINNED_BY_FLAG: "pinned_by_flag",
  RUN_IN_PROGRESS: "run_in_progress",
  DRIFT: "drift",
  PRECONDITION_REQUIRED: "precondition_required",
  TRACKED_BY_GIT: "tracked_by_git",
  USE_MODEL_ID: "use_model_id",
  UNKNOWN_PIN: "unknown_pin",
  MODEL_NOT_ON_RUNTIME: "model_not_on_runtime",
  STALE_FILE: "stale_file",
  INVALID_FILE: "invalid_file",
  CONFIG_ERROR: "config_error",
} as const;

/** Refusals after which the page's copy of the settings is out of date, so they are refetched. */
const REFETCH_ON: readonly string[] = [
  SETTINGS_ERRORS.DRIFT,
  SETTINGS_ERRORS.PRECONDITION_REQUIRED,
  SETTINGS_ERRORS.STALE_FILE,
  SETTINGS_ERRORS.INVALID_FILE,
];

/** Why/What: `GET /api/console/settings`: the default, its source and the etag a save must send. Test: DefaultModelCard.test. */
export function useConsoleSettings() {
  return useQuery({
    queryKey: consoleSettingsKeys.settings,
    queryFn: ({ signal }) =>
      apiFetch<ConsoleSettings>("/api/console/settings", { signal }),
  });
}

/**
 * Why: a saved default must reach the Launch and Ask selects without a reload
 * (MAE-290 AC5); `useModels` caches `/api/models` forever, so it is invalidated
 * here (an invalidated query refetches when it is next used, even with
 * `staleTime: Infinity`), with the project header and the cached Launch/Ask
 * previews (their body is unchanged by a save, so their per-step model would be stale).
 * What: `PATCH /api/console/settings` with `If-Match: "<etag>"`; on success the
 * settings cache takes the answer; on `drift`, `precondition_required`,
 * `stale_file` or `invalid_file` the settings are refetched.
 * Test: DefaultModelCard.test (sent body and header, models and preview refetched, drift).
 */
export function useSaveDefaultModel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ body, etag }: { body: ConsoleSettingsBody; etag: string }) =>
      apiFetch<ConsoleSettings>("/api/console/settings", {
        method: "PATCH",
        json: body,
        headers: { "If-Match": `"${etag}"` },
      }),
    onSuccess: (settings) => {
      qc.setQueryData(consoleSettingsKeys.settings, settings);
      void qc.invalidateQueries({ queryKey: runKeys.models });
      void qc.invalidateQueries({ queryKey: queryKeys.project });
      void qc.invalidateQueries({ queryKey: ["runs", "preview"] });
    },
    onError: (err) => {
      if (
        err instanceof ApiError &&
        err.code !== null &&
        REFETCH_ON.includes(err.code)
      ) {
        void qc.invalidateQueries({ queryKey: consoleSettingsKeys.settings });
      }
    },
  });
}
