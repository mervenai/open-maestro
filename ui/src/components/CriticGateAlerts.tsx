import { useEffect, useRef } from "react";
import { ToastHost } from "../ds/Toast";
import { showToast } from "../ds/toastStore";
import { CRITIC_GATE_KEY, CRITIC_GATE_TOAST, titleWithCount } from "../lib/criticGate";
import { useConsoleStore } from "../state/store";

/**
 * Why: DN-e2-14 (OQ-2 closed, no OS notification): a pending `critic.gate`
 * pauses a chain for up to 30 minutes, so the operator must notice it from
 * any screen: the Inbox badge already counts it (`selectInboxBadge`); this
 * adds the page title count and a toast (B2.3 polish over B1.4's card, D-A).
 * What: prefixes `document.title` with "(n)" while n `critic.gate`
 * interactions are pending (restored at 0 and on unmount), and shows a toast
 * once per newly seen interaction id. Renders the app-wide toast host.
 * Test: Inbox.test "counts a pending critic gate in the title and toasts once".
 */
export function CriticGateAlerts() {
  const ids = useConsoleStore((s) =>
    s.interactions
      .filter((i) => i.key === CRITIC_GATE_KEY)
      .map((i) => i.id)
      .join("\n"),
  );
  const seen = useRef<Set<string>>(new Set());

  useEffect(() => {
    const pending = ids ? ids.split("\n") : [];
    document.title = titleWithCount(document.title, pending.length);
    const fresh = pending.filter((id) => !seen.current.has(id));
    for (const id of fresh) seen.current.add(id);
    if (fresh.length > 0) showToast(CRITIC_GATE_TOAST);
  }, [ids]);

  useEffect(
    () => () => {
      document.title = titleWithCount(document.title, 0);
    },
    [],
  );

  return <ToastHost />;
}
