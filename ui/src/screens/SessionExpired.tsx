import { MonoText } from "../ds/MonoText";

/**
 * Why: a 401 means the session cookie is gone (server restarted, or the
 * one-time token was already used); nothing in the console can work, and the
 * only fix is a fresh launch URL from the CLI.
 * What: full-page message replacing the whole app.
 * Test: any `/api/*` 401 renders the "Session expired" heading.
 */
export function SessionExpired() {
  return (
    <div className="fullpage">
      <section className="card" role="alert" aria-labelledby="expired-title">
        <h1 id="expired-title">Session expired</h1>
        <p className="ink-2">
          This console tab is no longer signed in. Relaunch <MonoText>maestro --ui</MonoText> from the project directory;
          it opens a new tab with a fresh one-time link.
        </p>
      </section>
    </div>
  );
}
