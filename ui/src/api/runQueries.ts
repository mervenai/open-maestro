import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "./client";
import { gateKeys } from "./gateQueries";
import {
  agentsOf,
  eventsOf,
  interactionsOf,
  catalogOf,
  normalizeAwaiting,
  normalizePromptList,
  runsOf,
  sortRunsNewestFirst,
} from "./normalize";
import type {
  CriticDecisionBody,
  CriticDecisionResult,
  RulingsAccepted,
  RulingsBody,
  RunDetailRecord,
  StartRunAccepted,
  StartRunBody,
  WireAgents,
  WireAwaiting,
  WireEventList,
  WireInteractionList,
  WireModels,
  WirePromptList,
  WireRunList,
} from "./runTypes";

/** Slice B query keys. `["runs"]` is a prefix of every run query, so one invalidation refreshes list, detail and events. */
export const runKeys = {
  runs: ["runs"] as const,
  list: (limit: number) => ["runs", "list", limit] as const,
  detail: (id: string) => ["runs", "detail", id] as const,
  events: (id: string) => ["runs", "events", id] as const,
  prompts: ["prompts"] as const,
  promptsFor: (milestone: string | null) => ["prompts", milestone ?? ""] as const,
  awaiting: ["awaiting-input"] as const,
  interactions: ["interactions"] as const,
  models: ["models"] as const,
  agents: ["agents"] as const,
};

export const RUNS_LIMIT = 50;

/** Why/What: `GET /api/runs?limit=`, normalized and newest first. Test: Runs.test sort case. */
export function useRuns(limit = RUNS_LIMIT) {
  return useQuery({
    queryKey: runKeys.list(limit),
    queryFn: async ({ signal }) => sortRunsNewestFirst(runsOf(await apiFetch<WireRunList>(`/api/runs?limit=${limit}`, { signal }))),
  });
}

/**
 * Why/What: `GET /api/runs/{id}`: the record plus `result_text`; idle for
 * `null` (the Gates screen reads only the runs a row or `?run=` names).
 * Test: RunDetail.test; GatesReview.test deep-link case.
 */
export function useRun(id: string | null) {
  return useQuery({
    queryKey: runKeys.detail(id ?? ""),
    queryFn: ({ signal }) => apiFetch<RunDetailRecord>(`/api/runs/${encodeURIComponent(id ?? "")}`, { signal }),
    enabled: id !== null,
  });
}

/** Why/What: `GET /api/runs/{id}/events`: the persisted log, unwrapped. Test: RunDetail.test seeds lines. */
export function useRunEvents(id: string) {
  return useQuery({
    queryKey: runKeys.events(id),
    queryFn: async ({ signal }) => eventsOf(await apiFetch<WireEventList>(`/api/runs/${encodeURIComponent(id)}/events`, { signal })),
  });
}

/** Why/What: `GET /api/prompts[?milestone=]` normalized for Launch. Test: Launch.test. */
export function usePrompts(milestone: string | null) {
  return useQuery({
    queryKey: runKeys.promptsFor(milestone),
    queryFn: async ({ signal }) => {
      const qs = milestone ? `?milestone=${encodeURIComponent(milestone)}` : "";
      return normalizePromptList(await apiFetch<WirePromptList>(`/api/prompts${qs}`, { signal }));
    },
  });
}

/** Why/What: `GET /api/awaiting-input` → AwaitingBatch | null. Test: Inbox.test. */
export function useAwaitingInput() {
  return useQuery({
    queryKey: runKeys.awaiting,
    queryFn: async ({ signal }) => normalizeAwaiting(await apiFetch<WireAwaiting>("/api/awaiting-input", { signal })),
  });
}

/** Why/What: `GET /api/interactions` → PendingInteraction[]. Test: Inbox.test interactions case. */
export function useInteractions() {
  return useQuery({
    queryKey: runKeys.interactions,
    queryFn: async ({ signal }) => interactionsOf(await apiFetch<WireInteractionList>("/api/interactions", { signal })),
  });
}

/** Why/What: `GET /api/models` for the Launch and Ask selects; cached for the session. Test: Ask.test. */
export function useModels() {
  return useQuery({
    queryKey: runKeys.models,
    queryFn: async ({ signal }) => catalogOf(await apiFetch<WireModels>("/api/models", { signal })),
    staleTime: Infinity,
  });
}

/** Why/What: `GET /api/agents` for the Ask select. Test: Ask.test. */
export function useAgents() {
  return useQuery({
    queryKey: runKeys.agents,
    queryFn: async ({ signal }) => agentsOf(await apiFetch<WireAgents>("/api/agents", { signal })),
    staleTime: Infinity,
  });
}

/**
 * Why: Launch and Ask both start a turn; 409 must reach the caller as an
 * `ApiError` whose body names the holder.
 * What: `POST /api/runs` → `{run_id}`; refreshes the runs list on success.
 * Test: Launch.test asserts the body and the 409 holder line.
 */
export function useStartRun() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: StartRunBody) => apiFetch<StartRunAccepted>("/api/runs", { method: "POST", json: body }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: runKeys.runs });
    },
  });
}

/** Why/What: `POST /api/runs/{id}/cancel` (202, or 409 not_active). Test: RunDetail.test cancel case. */
export function useCancelRun(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiFetch<unknown>(`/api/runs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: runKeys.runs });
    },
  });
}

/**
 * Why: MAE-132/AC3 (e2 B1.3): acknowledge or override an ended run's critic
 * gate, with an optional note, recorded on the run record.
 * What: `POST /api/runs/{id}/critic-gates/{n}/decision {decision, note?}` →
 * `{gate}`; 409 `run_in_progress` reaches the caller as an `ApiError`. On
 * success the run's detail and log (the new `critic.decision` line) and the
 * Gates & Review queries refetch.
 * Test: RunDetail.test "records an acknowledge with a note on an ended run's gate".
 */
export function useCriticDecision(runId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ n, ...body }: CriticDecisionBody & { n: number }) =>
      apiFetch<CriticDecisionResult>(`/api/runs/${encodeURIComponent(runId)}/critic-gates/${String(n)}/decision`, {
        method: "POST",
        json: body,
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: runKeys.detail(runId) });
      void qc.invalidateQueries({ queryKey: runKeys.events(runId) });
      // e2 B2: the Gates & Review panel shows the latest decision per gate.
      void qc.invalidateQueries({ queryKey: gateKeys.all });
    },
  });
}

/** Why/What: `POST /api/awaiting-input` with rulings / "DEFER" → follow-up run id. Test: Inbox.test. */
export function useSendRulings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: RulingsBody) => apiFetch<RulingsAccepted>("/api/awaiting-input", { method: "POST", json: body }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: runKeys.awaiting });
      void qc.invalidateQueries({ queryKey: runKeys.runs });
    },
  });
}

/** Why/What: `POST /api/interactions/{id} {value}` → 204. Test: Inbox.test interactions case. */
export function useResolveInteraction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, value }: { id: string; value: unknown }) =>
      apiFetch<undefined>(`/api/interactions/${encodeURIComponent(id)}`, { method: "POST", json: { value } }),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: runKeys.interactions });
    },
  });
}
