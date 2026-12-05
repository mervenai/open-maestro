import { ApiError, apiFetch } from "./api/client";

const TOKEN_PARAM = "t";

/**
 * Why: `maestro --ui` opens the browser at `/#t=<token>`; fragments never
 * reach the server or the Referer header, so the token is read client-side.
 * What: returns the `t` value from a `#t=...&...` fragment, or null.
 * Test: `readFragmentToken("#t=abc")` → "abc"; `"#x=1"` → null; `""` → null.
 */
export function readFragmentToken(hash: string): string | null {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash;
  if (!raw) return null;
  const value = new URLSearchParams(raw).get(TOKEN_PARAM);
  return value ? value : null;
}

/**
 * Why: the one-time token must not linger in the address bar, history or
 * bookmarks once exchanged.
 * What: replaces the current history entry with the same path and query but
 * no fragment.
 * Test: set `#t=abc` on `/milestones?x=1`, call it, assert
 * `location.href` ends with `/milestones?x=1` and `location.hash === ""`.
 */
export function stripFragment(): void {
  const { pathname, search } = window.location;
  window.history.replaceState(window.history.state, "", `${pathname}${search}`);
}

export type AuthOutcome = "exchanged" | "cookie" | "no-token" | "failed";

/**
 * Why: every `/api/*` call except health/auth needs the HttpOnly session
 * cookie, which only `POST /api/auth` sets.
 * What: if the fragment carries a token, strips the fragment first (so a
 * failed exchange still never leaves the token visible), then posts it.
 * MAE-274: a 401 from the exchange (a spent token, e.g. a reopened launch
 * URL) does not expire the session by itself: the cookie is checked with
 * `GET /api/project`, and only a 401 there shows Session expired.
 * Test: `auth.test.ts` asserts the POST body, the stripped URL, that a page
 * without a fragment makes no request, and the spent-token cases with and
 * without a valid cookie.
 */
export async function bootstrapAuth(): Promise<AuthOutcome> {
  const token = readFragmentToken(window.location.hash);
  if (!token) return "no-token";
  stripFragment();
  try {
    await apiFetch<undefined>("/api/auth", { method: "POST", json: { token }, onUnauthorized: false });
    return "exchanged";
  } catch (err) {
    if (!(err instanceof ApiError) || err.status !== 401) return "failed";
  }
  try {
    await apiFetch<unknown>("/api/project");
    return "cookie";
  } catch {
    return "failed";
  }
}
