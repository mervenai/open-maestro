import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { apiFetch } from "./client";
import type { StartRunBody, TurnPreview } from "./runTypes";

/** How long a body must stay unchanged before its preview is asked for (inputs and Ask are typed). */
export const PREVIEW_DEBOUNCE_MS = 250;

/**
 * Why: e2.1 S1 (MAE-201, MAE-199; DN-e2.1-4): the confirm sheet shows what a
 * launch will run (one agent, a research → writer hand-off, or a chain), each
 * agent's runtime, and why chain is off, before approval and for free.
 * What: `POST /api/runs/preview` with the exact body the launch would post,
 * once that body has been stable for `PREVIEW_DEBOUNCE_MS`; idle for `null`.
 * `stale` is true while the answer on hand is for another body (the debounce
 * has not settled, or the previous answer is held while the next loads): the
 * caller must not present it as this body's. The server writes nothing, so
 * the serialized body is the cache key.
 * Test: LaunchConfirm.test.tsx (hand-off line, "updating…"), Ask.test.tsx ("expected").
 */
export function useRunPreview(body: StartRunBody | null) {
  const current = body === null ? null : JSON.stringify(body);
  const key = useDebounced(current);
  const query = useQuery({
    queryKey: ["runs", "preview", key],
    queryFn: ({ signal }) => apiFetch<TurnPreview>("/api/runs/preview", { method: "POST", json: JSON.parse(key ?? "null") as unknown, signal }),
    enabled: key !== null,
    placeholderData: keepPreviousData,
    retry: false,
  });
  return { data: query.data, isPending: query.isPending, isError: query.isError, stale: key !== current || query.isPlaceholderData };
}

/**
 * Why/What: `value` once it has stopped changing for `ms` (compare by value:
 * pass strings, not fresh objects). Test: via useRunPreview.
 */
function useDebounced<T>(value: T, ms = PREVIEW_DEBOUNCE_MS): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => {
      setSettled(value);
    }, ms);
    return () => {
      clearTimeout(timer);
    };
  }, [value, ms]);
  return settled;
}
