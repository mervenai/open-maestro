import { useEffect, useId, useSyncExternalStore } from "react";
import { clearToast, subscribeToast, TOAST_MS, toastSnapshot } from "./toastStore";
import "./toast.css";

// Mounted hosts, oldest first: only the oldest renders, so a screen's own host
// and the Shell's app-wide one (e2 B2) never show the same toast twice.
let hosts: string[] = [];
const hostListeners = new Set<() => void>();

function setHosts(next: string[]): void {
  hosts = next;
  for (const l of hostListeners) l();
}

function subscribeHosts(listener: () => void): () => void {
  hostListeners.add(listener);
  return () => {
    hostListeners.delete(listener);
  };
}

const firstHost = (): string | null => hosts[0] ?? null;

/**
 * Why: one polite live region for action confirmations and refusals.
 * What: renders the current toast; hides it TOAST_MS after each message.
 * Screens that toast mount one (Milestones does) and the Shell mounts one
 * (critic-gate alerts, e2 B2); when several are mounted only the first
 * registered renders, so a message is announced once.
 * Test: Milestones.test reads its text after each action; Inbox.test toast case.
 */
export function ToastHost() {
  const id = useId();
  const { seq, text } = useSyncExternalStore(subscribeToast, toastSnapshot, toastSnapshot);
  const primary = useSyncExternalStore(subscribeHosts, firstHost, firstHost) === id;
  useEffect(() => {
    setHosts([...hosts, id]);
    return () => {
      setHosts(hosts.filter((h) => h !== id));
    };
  }, [id]);
  useEffect(() => {
    if (!text || !primary) return undefined;
    const timer = setTimeout(clearToast, TOAST_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [seq, text, primary]);
  if (!primary) return null;
  return (
    <div className="toast" role="status" aria-live="polite" hidden={!text}>
      {text}
    </div>
  );
}
