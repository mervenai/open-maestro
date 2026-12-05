import { MonoText } from "../ds/MonoText";

/** Session-storage key holding when "Reopen console" was last clicked (epoch ms). */
const REOPEN_KEY = "maestro.reopenAt";
/** A Session expired page this soon after a click means the reopen did not help. */
const REOPEN_WINDOW_MS = 30_000;

const SESSION_STRINGS = {
  TITLE: "Session expired",
  SIGNED_OUT: "This console tab is no longer signed in. If the console is still running, reopening it in this browser usually recovers the session.",
  REOPEN: "Reopen console",
  NO_SESSION: "Reopening did not help: this browser has no valid session, so a fresh launch URL is needed.",
} as const;

/**
 * Why: MAE-274: the second click on "Reopen console" must not loop; a page
 * shown right after one means the cookie is gone.
 * What: true when "Reopen console" was clicked in this tab within
 * `REOPEN_WINDOW_MS`; false when storage is unavailable.
 * Test: SessionExpired.test "states that a fresh launch URL is needed".
 */
function reopenJustFailed(now: number = Date.now()): boolean {
  try {
    const at = Number(window.sessionStorage.getItem(REOPEN_KEY));
    return at > 0 && now - at < REOPEN_WINDOW_MS;
  } catch {
    return false;
  }
}

function markReopen(): void {
  try {
    window.sessionStorage.setItem(REOPEN_KEY, String(Date.now()));
  } catch {
    // No storage: the reopen still happens; a failure shows the first page again.
  }
}

/**
 * Why: a 401 means this tab has no session; the cookie may still be valid in
 * this browser (MAE-274: a reopened launch URL whose token was spent), so the
 * first offer is to reopen the console at `/` (no fragment), and only then to
 * relaunch `maestro --ui` for a fresh one-time link.
 * What: full-page message replacing the whole app: "Reopen console" first and
 * the relaunch advice second; after a reopen that came straight back here, it
 * states that a fresh launch URL is needed.
 * Test: SessionExpired.test.tsx; App.test (any `/api/*` 401 renders the heading).
 */
export function SessionExpired() {
  const relaunch = (
    <>
      Relaunch <MonoText>maestro --ui</MonoText> from the project directory; it opens a new tab with a fresh one-time link.
    </>
  );
  return (
    <div className="fullpage">
      <section className="card" role="alert" aria-labelledby="expired-title">
        <h1 id="expired-title">{SESSION_STRINGS.TITLE}</h1>
        {reopenJustFailed() ? (
          <>
            <p className="ink-2">{SESSION_STRINGS.NO_SESSION}</p>
            <p className="ink-2">{relaunch}</p>
          </>
        ) : (
          <>
            <p className="ink-2">{SESSION_STRINGS.SIGNED_OUT}</p>
            <p>
              <a className="btn btn--primary" href="/" onClick={markReopen}>
                {SESSION_STRINGS.REOPEN}
              </a>
            </p>
            <p className="small muted">If that does not work: {relaunch}</p>
          </>
        )}
      </section>
    </div>
  );
}
