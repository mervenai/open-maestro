import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { queryKeys } from "./api/queries";
import { useConsoleStore } from "./state/store";

export const EVENTS_URL = "/api/events";

type Json = Record<string, unknown>;

const isObject = (v: unknown): v is Json => typeof v === "object" && v !== null;

/**
 * Why/What: SSE `data` is a frame `{seq, type, run_id, payload}` (build plan
 * §4.2); returns its `payload` object, or the frame itself when unwrapped.
 * Test: covered by events.test.tsx run.started case.
 */
function payloadOf(data: unknown): Json | null {
  if (typeof data !== "string") return null;
  try {
    const frame = JSON.parse(data) as unknown;
    if (!isObject(frame)) return null;
    return isObject(frame.payload) ? frame.payload : frame;
  } catch {
    return null;
  }
}

/**
 * Why: one EventSource per tab feeds the live slice and invalidates REST
 * caches (design §8). Slice A has no `/api/events` yet, so this must degrade
 * silently: a 404 makes the browser fail the connection (readyState CLOSED),
 * which we record as "unavailable" without retrying or throwing.
 * What: opens `/api/events`, maps `run.started`/`run.completed`/
 * `interaction.*` into the Zustand store and invalidates milestone/project
 * queries on `run.completed`. No-op where EventSource does not exist (jsdom).
 * Test: `events.test.ts` stubs EventSource, fires `error` with CLOSED and
 * asserts status "unavailable" and no second connection.
 */
export function useEventStream(): void {
  const queryClient = useQueryClient();

  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const store = useConsoleStore.getState();
    store.setStreamStatus("connecting");
    const source = new EventSource(EVENTS_URL, { withCredentials: true });

    source.onopen = () => {
      useConsoleStore.getState().setStreamStatus("open");
    };
    source.onerror = () => {
      // CLOSED means the server refused the stream (e.g. 404 before Slice B);
      // CONNECTING means the browser is already retrying a dropped stream.
      if (source.readyState === EventSource.CLOSED) {
        source.close();
        useConsoleStore.getState().setStreamStatus("unavailable");
      }
    };
    source.addEventListener("run.started", (ev: MessageEvent) => {
      const payload = payloadOf(ev.data);
      const runId = payload?.run_id;
      if (typeof runId !== "string" || !runId) return;
      const promptId = payload.prompt_id;
      useConsoleStore.getState().setActiveRun({
        runId,
        promptId: typeof promptId === "string" ? promptId : null,
        startedAt: new Date().toISOString(),
      });
    });
    source.addEventListener("run.completed", () => {
      useConsoleStore.getState().setActiveRun(null);
      void queryClient.invalidateQueries({ queryKey: queryKeys.milestones });
      void queryClient.invalidateQueries({ queryKey: queryKeys.project });
    });
    source.addEventListener("interaction.requested", () => {
      const s = useConsoleStore.getState();
      s.setPendingInteractions(s.pendingInteractions + 1);
    });
    source.addEventListener("interaction.resolved", () => {
      const s = useConsoleStore.getState();
      s.setPendingInteractions(s.pendingInteractions - 1);
    });

    return () => {
      source.close();
    };
  }, [queryClient]);
}
