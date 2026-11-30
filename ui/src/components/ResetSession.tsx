import { useMutation } from "@tanstack/react-query";
import { apiFetch, errorDetail } from "../api/client";
import { Button } from "../ds/Button";

/** `POST /api/session/reset` (design §7.11, MAE-203). */
export const SESSION_RESET_PATH = "/api/session/reset";

interface SessionResetResponse {
  reset: boolean;
  session_id: string | null;
}

/**
 * Why: after a chained run the console could keep resuming a session its
 * runtime does not know, failing every turn until a terminal restart (UAT
 * qa-003, D-3). The operator needs a way out from the browser.
 * What: a "Reset session" button that posts once to `/api/session/reset`,
 * then says the next turn starts a new session; a refusal (409 while a run
 * is active) is shown inline.
 * Test: `ResetSession.test.tsx` (posts once and confirms; shows a 409 detail).
 */
export function ResetSessionAction() {
  const reset = useMutation({
    mutationFn: () => apiFetch<SessionResetResponse>(SESSION_RESET_PATH, { method: "POST" }),
  });
  if (reset.isSuccess) {
    return (
      <p className="small" role="status">
        Session reset. The next turn starts a new session.
      </p>
    );
  }
  return (
    <div className="small" style={{ marginTop: 6 }}>
      <Button size="sm" onClick={() => { reset.mutate(); }} disabled={reset.isPending}>
        Reset session
      </Button>{" "}
      <span className="muted">If later turns fail at once too, start a new conversation session.</span>
      {reset.isError && (
        <p className="err-line" role="alert">
          {errorDetail(reset.error)}
        </p>
      )}
    </div>
  );
}
