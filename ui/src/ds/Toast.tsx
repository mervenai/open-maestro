import { useEffect, useSyncExternalStore } from "react";
import { clearToast, subscribeToast, TOAST_MS, toastSnapshot } from "./toastStore";
import "./toast.css";

/**
 * Why: one polite live region for action confirmations and refusals.
 * What: renders the current toast; hides it TOAST_MS after each message.
 * Mount once per screen that toasts (Milestones does).
 * Test: Milestones.test reads its text after each action.
 */
export function ToastHost() {
  const { seq, text } = useSyncExternalStore(subscribeToast, toastSnapshot, toastSnapshot);
  useEffect(() => {
    if (!text) return undefined;
    const timer = setTimeout(clearToast, TOAST_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [seq, text]);
  return (
    <div className="toast" role="status" aria-live="polite" hidden={!text}>
      {text}
    </div>
  );
}
