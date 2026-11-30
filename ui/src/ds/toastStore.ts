/**
 * Minimal toast store (the preview's `.toast`): one message at a time.
 * Module-level so any screen can `showToast()` without a provider in App;
 * `<ToastHost />` (Toast.tsx) renders it.
 */

export const TOAST_MS = 4200;

let message: string | null = null;
let seq = 0;
const listeners = new Set<() => void>();
let snap = { seq: 0, text: "" };

function emit(): void {
  for (const l of listeners) l();
}

/**
 * Why: board actions confirm what was written (preview: "Blocker resolved ·
 * written to milestones.yaml").
 * What: replaces the current toast with `text` (a repeat re-arms the timer).
 * Test: render <ToastHost/>, call showToast("x"), assert role=status has "x".
 */
export function showToast(text: string): void {
  message = text;
  seq += 1;
  emit();
}

/** Why/What: clears the toast (auto-hide timer). Test: host renders hidden. */
export function clearToast(): void {
  message = null;
  emit();
}

/** Why/What: useSyncExternalStore subscription. Test: via ToastHost. */
export function subscribeToast(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Why/What: a snapshot that changes on every showToast, even with equal text. */
export function toastSnapshot(): { seq: number; text: string } {
  return snap.seq === seq && snap.text === (message ?? "") ? snap : (snap = { seq, text: message ?? "" });
}
