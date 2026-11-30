import { useEffect, useState } from "react";

/**
 * Why: the lock pill, the metric strip and the Runs table tick an elapsed
 * clock while a run is active, without re-rendering when nothing runs.
 * What: returns `Date.now()`, refreshed every `intervalMs` while `enabled`.
 * Test: with fake timers, enabled → value advances after 1 s; disabled → static.
 */
export function useNow(enabled: boolean, intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!enabled) return;
    const t = window.setInterval(() => {
      setNow(Date.now());
    }, intervalMs);
    return () => {
      window.clearInterval(t);
    };
  }, [enabled, intervalMs]);
  return now;
}

/** Why/What: true when the operator asked the OS for reduced motion; false where matchMedia is missing. Test: LogStream.test. */
export function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}
