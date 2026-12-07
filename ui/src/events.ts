import { useQueryClient, type QueryClient, type QueryKey } from "@tanstack/react-query";
import { useEffect } from "react";
import { ApiError, apiFetch } from "./api/client";
import { gateKeys } from "./api/gateQueries";
import { queryKeys } from "./api/queries";
import type { components } from "./api/schema";
import { runKeys, useAwaitingInput, useInteractions, useRuns } from "./api/runQueries";
import { todoKeys } from "./api/todoQueries";
import { parseSseData } from "./lib/events";
import { isLive } from "./lib/runs";
import { useConsoleStore } from "./state/store";

export const EVENTS_URL = "/api/events";

/**
 * Bus events shown in the run log (design Appendix A, existing and new).
 * EventSource only delivers named events it listens for, so this list is
 * explicit; a name not listed here is ignored by the browser, and unnamed
 * frames (`message`) are still parsed and reduced via `onmessage`.
 */
export const LOG_EVENTS = [
  "task.received",
  "source.load",
  "memory.recalled",
  "search.completed",
  "context.threshold",
  "agent.selected",
  "model.quota_exhausted",
  "runtime.started",
  "runtime.working",
  "runtime.text",
  "runtime.permission_denied",
  "runtime.completed",
  "tool.call",
  "tool.result",
  "chain.step_started",
  "chain.step_completed",
  "chain.critic_gate",
  "swarm.started",
  "swarm.worker_started",
  "swarm.worker_completed",
  "session.saved",
] as const;

/** Lifecycle events that change shared state (store and/or REST caches). */
export const LIFECYCLE_EVENTS = [
  "run.started",
  "run.completed",
  // e2.1 S2 (MAE-195): the run's live usage; drives the metric strip, not the log.
  "run.usage",
  "notice",
  "interaction.requested",
  "interaction.resolved",
  "critic.decision",
  "awaiting.updated",
  "awaiting.written",
  "awaiting.cleared",
  "milestone.updated",
  "blocker.added",
  "blocker.resolved",
  "todo.updated",
  "reset",
] as const;

/*
 * e3 Admin sentinel sections (S0, MAE-288; plan §3.2): each slice lists the
 * bus events it subscribes to in its own array, and its invalidations in its
 * own section of `invalidationsFor`, so S1-S4 never edit each other's lines.
 */
// --- e3-S1 --- console default model (MAE-290); owner S1.
const E3_S1_EVENTS: readonly string[] = [
];
// --- end e3-S1 ---
// --- e3-S2 --- Admin > Models (MAE-291/292); owner S2.
const E3_S2_EVENTS: readonly string[] = [
];
// --- end e3-S2 ---
// --- e3-S3 --- agents, sources, skills, MCP (MAE-293/294); owner S3.
/** MAE-294: a Sync now started or ended (`AdminSourcesSyncedEvent`). */
export const ADMIN_SOURCES_SYNCED = "admin.sources.synced";
const E3_S3_EVENTS: readonly string[] = [ADMIN_SOURCES_SYNCED];
/** = `adminRegistryKeys.all` (`api/adminRegistryQueries.ts`; events.test asserts it), kept here so this section needs no import. */
const ADMIN_REGISTRY_KEY: QueryKey = ["admin-registry"];
// --- end e3-S3 ---
// --- e3-S4 --- usage rollups (MAE-295/296); owner S4.
const E3_S4_EVENTS: readonly string[] = [
];
// --- end e3-S4 ---
// --- e3-S7 --- per-session secret, SSE tickets (MAE-179); owner S7.
/** `EventSource` cannot send `X-Maestro-Session`: each open spends a single-use ticket from here. */
export const EVENTS_TICKET_URL = "/api/events/ticket";
/** Delay before reopening a stream that was open and dropped (with a fresh ticket). */
export const RECONNECT_MS = 1_000;
/** A stream that drops sooner than this after opening counts as a failure (backoff), not a drop. */
export const STABLE_MS = 5_000;
type EventTicket = components["schemas"]["EventTicket"];
const E3_S7_EVENTS: readonly string[] = [
];

/**
 * Why: MAE-179: a stream URL carries a ticket that works once, for this
 * session, for 30 s; the browser's own retry would replay a spent one.
 * What: `POST /api/events/ticket` (with the secret header, via `apiFetch`),
 * then the stream URL `?since=<seq>&ticket=<ticket>` (`since` only when known).
 * Test: events.test "opens one stream" and "reopens it with backoff".
 */
export async function eventsUrl(since: number | null): Promise<string> {
  const { ticket } = await apiFetch<EventTicket>(EVENTS_TICKET_URL, { method: "POST" });
  const query = new URLSearchParams();
  if (since !== null) query.set("since", String(since));
  query.set("ticket", ticket);
  return `${EVENTS_URL}?${query.toString()}`;
}
// --- end e3-S7 ---

export const SUBSCRIBED_EVENTS: readonly string[] = [
  ...LOG_EVENTS,
  ...LIFECYCLE_EVENTS,
  ...E3_S1_EVENTS,
  ...E3_S2_EVENTS,
  ...E3_S3_EVENTS,
  ...E3_S4_EVENTS,
  ...E3_S7_EVENTS,
];

/**
 * Why: REST caches must follow the live state without polling (design §8).
 * What: the query keys to invalidate for an event name: `run.started` →
 * runs + project + gates (an answered source, e2.1 S3); `run.completed` →
 * runs, project, milestones, prompts, awaiting-input; `milestone.*` and `blocker.*` (#50's names) →
 * milestones, project, prompts;
 * `interaction.*` → interactions; `awaiting.*` → awaiting-input;
 * `todo.updated` (e2 B3.1) → todos; `critic.decision` → gates and that
 * run's detail (`runId`, the frame's run); `reset`
 * (the client fell behind the server's buffer) → every live query. Anything
 * else invalidates nothing.
 * Test: events.test asserts run.completed and interaction.requested keys.
 */
export function invalidationsFor(name: string, runId: string | null = null): QueryKey[] {
  // e2.1 S3: a rulings follow-up starts after its source is amended
  // (DN-e2.1-5), so the Gates header refetches too.
  if (name === "run.started") return [runKeys.runs, queryKeys.project, gateKeys.all];
  if (name === "run.completed") return [runKeys.runs, queryKeys.project, queryKeys.milestones, runKeys.prompts, runKeys.awaiting, gateKeys.all];
  // e2 B2: a decision or a new critic gate changes the Gates & Review panel; a decision also that run's record.
  if (name === "critic.decision") return runId === null ? [gateKeys.all] : [gateKeys.all, runKeys.detail(runId)];
  if (name === "chain.critic_gate") return [gateKeys.all];
  if (name.startsWith("milestone.") || name.startsWith("blocker.")) return [queryKeys.milestones, queryKeys.project, runKeys.prompts];
  if (name.startsWith("interaction.")) return [runKeys.interactions];
  if (name.startsWith("awaiting.")) return [runKeys.awaiting];
  if (name === "todo.updated") return [todoKeys.all];
  if (name === "reset") return LIVE_QUERIES;
  // --- e3-S1 --- console default model (MAE-290); owner S1.
  // --- end e3-S1 ---
  // --- e3-S2 --- Admin > Models (MAE-291/292); owner S2.
  // --- end e3-S2 ---
  // --- e3-S3 --- agents, sources, skills, MCP (MAE-293/294); owner S3.
  // A sync may have reloaded the agents: Ask's picker (cached forever) and every Admin registry view refetch.
  if (name === ADMIN_SOURCES_SYNCED) return [runKeys.agents, ADMIN_REGISTRY_KEY];
  // --- end e3-S3 ---
  // --- e3-S4 --- usage rollups (MAE-295/296); owner S4.
  // No case: `usageKeys` live under `runKeys.runs`, so `run.started`,
  // `run.completed` and `reset` above already refresh GET /api/usage.
  // --- end e3-S4 ---
  return [];
}

/** Queries refetched after a reconnect or a `reset`: what may have changed while we were away. */
const LIVE_QUERIES: QueryKey[] = [runKeys.runs, runKeys.awaiting, runKeys.interactions, queryKeys.project, queryKeys.milestones, runKeys.prompts, gateKeys.all];

function invalidate(qc: QueryClient, keys: QueryKey[]): void {
  for (const queryKey of keys) void qc.invalidateQueries({ queryKey });
}

/** First and maximum delay before reopening a stream the server closed (non-2xx, proxy 502 while the backend restarts). */
export const RETRY_BASE_MS = 5_000; // 404 before Slice B: at most 3 opens in 20 s (0, 5, 15 s)
export const RETRY_MAX_MS = 30_000;

/**
 * Why: one EventSource per app feeds the live store and keeps REST caches
 * fresh (design §7.7, §8; MAE-125). Every open needs a fresh single-use
 * ticket (MAE-179), so the browser's own reconnect (which would replay the
 * spent ticket) is never used: on any error the stream is closed and reopened
 * here, resuming with `?since=<last seq>` so the server replays what we missed.
 * What: fetches a ticket and opens `/api/events` (`eventsUrl`), listens for SUBSCRIBED_EVENTS (and unnamed
 * frames), reduces each frame into the store (`ingest`: log lines, active
 * run, interactions, inbox count, last seq) and invalidates the queries from
 * `invalidationsFor` (on `run.completed`, after cancelling an in-flight
 * fetch of that run's record, which would otherwise absorb the refetch and
 * keep the "running" record). On an open after the first (a reconnect) it refetches
 * runs, awaiting-input, interactions, project and milestones. A stream that
 * was open for `STABLE_MS` and dropped is reopened after `RECONNECT_MS`
 * ("connecting"); one that never opened or dropped sooner (a refusal, a proxy
 * 502 during a restart, a server closing at once, a failed ticket request) is
 * marked "unavailable" and reopened with backoff (5 s doubling to 30 s). A
 * 401 on the ticket expires the session (`apiFetch`) and stops the stream for
 * good. No-op where EventSource does not exist.
 * Test: `events.test.tsx` with a fake EventSource and fake timers.
 */
export function useEventStream(): void {
  const queryClient = useQueryClient();

  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    let source: EventSource | null = null;
    let retryTimer: number | undefined;
    let failures = 0;
    let opens = 0;
    let stopped = false;

    const handle = (ev: MessageEvent<unknown>) => {
      const named = ev.type && ev.type !== "message" ? ev.type : undefined;
      const frame = parseSseData(ev.data, named, ev.lastEventId);
      if (!frame) return;
      useConsoleStore.getState().ingest(frame);
      const keys = invalidationsFor(frame.name, frame.runId);
      if (frame.name === "run.completed" && frame.runId) {
        // A first `GET /api/runs/{id}` still in flight would absorb the
        // invalidation (no data yet: TanStack joins it) and keep the running
        // record for good; cancel it so the refetch reads the final one.
        void queryClient.cancelQueries({ queryKey: runKeys.detail(frame.runId) }).finally(() => {
          invalidate(queryClient, keys);
        });
      } else invalidate(queryClient, keys);
    };

    const retry = () => {
      if (stopped) return;
      useConsoleStore.getState().setStreamStatus("unavailable");
      failures += 1;
      retryTimer = window.setTimeout(connect, Math.min(RETRY_MAX_MS, RETRY_BASE_MS * 2 ** (failures - 1)));
    };

    const open = (url: string) => {
      const es = new EventSource(url, { withCredentials: true });
      source = es;
      let openedAt: number | null = null;
      es.onopen = () => {
        openedAt = Date.now();
        opens += 1;
        useConsoleStore.getState().setStreamStatus("open");
        if (opens > 1) invalidate(queryClient, LIVE_QUERIES);
      };
      es.onerror = () => {
        es.close(); // a browser retry would replay the spent ticket (MAE-179)
        if (openedAt === null || Date.now() - openedAt < STABLE_MS) {
          retry();
          return;
        }
        failures = 0;
        useConsoleStore.getState().setStreamStatus("connecting");
        retryTimer = window.setTimeout(connect, RECONNECT_MS);
      };
      es.onmessage = handle;
      for (const name of SUBSCRIBED_EVENTS) es.addEventListener(name, handle);
    };

    function connect(): void {
      useConsoleStore.getState().setStreamStatus("connecting");
      eventsUrl(useConsoleStore.getState().lastSeq).then(
        (url) => {
          if (!stopped) open(url);
        },
        (err: unknown) => {
          if (err instanceof ApiError && err.status === 401) {
            stopped = true; // the session is gone (Session expired is showing)
            useConsoleStore.getState().setStreamStatus("unavailable");
            return;
          }
          retry();
        },
      );
    }

    connect();
    return () => {
      stopped = true;
      window.clearTimeout(retryTimer);
      source?.close();
    };
  }, [queryClient]);
}

/** Delay before re-reading the runs list when it still reports a run the stream has finished. */
const STALE_RECORD_RECHECK_MS = 1_000;

/**
 * Why: the store must be right on first load and after a reconnect, not only
 * after the next event: a run may already be active, questions may already
 * be waiting.
 * What: mirrors `GET /api/awaiting-input` into `inboxCount`, `GET
 * /api/interactions` into `interactions`, and adopts the running (else
 * queued) record from `GET /api/runs` as the active run, clearing it once
 * that record has finished. A record that still says running after the
 * stream delivered its `run.completed` (the refetch raced the record write)
 * is never re-adopted; the list is re-read once a second later instead.
 * Test: Dashboard.test "live run"; events.test "does not re-adopt".
 */
export function useLiveSync(): void {
  const queryClient = useQueryClient();
  const runs = useRuns();
  const awaiting = useAwaitingInput();
  const interactions = useInteractions();

  useEffect(() => {
    if (awaiting.data !== undefined) useConsoleStore.getState().setInboxCount(awaiting.data?.questions.length ?? 0);
  }, [awaiting.data]);

  useEffect(() => {
    if (interactions.data) useConsoleStore.getState().setInteractions(interactions.data);
  }, [interactions.data]);

  useEffect(() => {
    if (!runs.data) return;
    const store = useConsoleStore.getState();
    const finishedByStream = (id: string) => {
      const st = store.runs[id]?.status;
      return st != null && !isLive(st);
    };
    const candidates = runs.data.filter((r) => isLive(r.status));
    const stale = candidates.some((r) => finishedByStream(r.id));
    const live = candidates.filter((r) => !finishedByStream(r.id));
    const next = live.find((r) => r.status === "running") ?? live.find((r) => r.status === "queued");
    const current = store.activeRun;
    if (next && current?.runId !== next.id) {
      store.setActiveRun({ runId: next.id, promptId: next.prompt_id, startedAt: next.started });
    } else if (!next && current) {
      const rec = runs.data.find((r) => r.id === current.runId);
      if (rec || finishedByStream(current.runId)) store.setActiveRun(null);
    }
    if (!stale) return;
    const t = window.setTimeout(() => {
      void queryClient.invalidateQueries({ queryKey: runKeys.runs });
    }, STALE_RECORD_RECHECK_MS);
    return () => {
      window.clearTimeout(t);
    };
  }, [runs.data, queryClient]);
}
