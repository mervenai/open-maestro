import { ApiError, apiFetch, confirmedSessionSecret, sessionSecret, setSecretRecovery, setSessionSecret } from "./api/client";
import type { components } from "./api/schema";

const TOKEN_PARAM = "t";
/** MAE-179: tabs of one console share the session secret over this channel (same origin, so same port, only). */
export const PEER_CHANNEL = "maestro.session";
/** How long a tab without a secret waits for a sibling tab's answer. */
export const PEER_WAIT_MS = 300;
const PEER_ASK = "ask";
type AuthSession = components["schemas"]["AuthSession"];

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
 * Why: MAE-179: the secret lives in one tab's `sessionStorage`, but the
 * operator opens the console in several tabs (or reopens a spent launch URL,
 * MAE-274) and the one-time token cannot be spent twice.
 * What: makes this tab answer a sibling tab's request with its secret, over a
 * `BroadcastChannel`, which only pages of this exact origin can join. Only a
 * secret the server has accepted is lent (critique L-2), so a tab holding a
 * dead one stays silent.
 * Returns the channel (null where `BroadcastChannel` does not exist).
 * Test: `auth.test.ts` "a second tab borrows the secret".
 */
export function answerPeers(): BroadcastChannel | null {
  if (typeof BroadcastChannel === "undefined") return null;
  const channel = new BroadcastChannel(PEER_CHANNEL);
  channel.onmessage = (ev: MessageEvent<unknown>) => {
    const secret = confirmedSessionSecret();
    if (ev.data === PEER_ASK && secret) channel.postMessage({ secret });
  };
  return channel;
}

/**
 * Why: see `answerPeers`.
 * What: asks open tabs of this console for the secret; stores the first
 * answer and resolves true, or false after `waitMs` with no answer.
 * Test: `auth.test.ts` (with and without a sibling tab).
 */
export function askPeers(waitMs: number = PEER_WAIT_MS): Promise<boolean> {
  if (typeof BroadcastChannel === "undefined") return Promise.resolve(false);
  return new Promise((resolve) => {
    const channel = new BroadcastChannel(PEER_CHANNEL);
    const finish = (ok: boolean) => {
      window.clearTimeout(timer);
      channel.close();
      resolve(ok);
    };
    const timer = window.setTimeout(() => {
      finish(false);
    }, waitMs);
    channel.onmessage = (ev: MessageEvent<unknown>) => {
      const secret = (ev.data as { secret?: unknown } | null)?.secret;
      if (typeof secret !== "string" || !secret) return;
      setSessionSecret(secret);
      finish(true);
    };
    channel.postMessage(PEER_ASK);
  });
}

// Critique L-2: after a `session_mismatch`, `apiFetch` asks the sibling tabs once more.
setSecretRecovery(() => askPeers());

async function signIn(token: string | null): Promise<AuthOutcome> {
  if (!token) {
    if (!sessionSecret()) await askPeers();
    return "no-token";
  }
  stripFragment();
  try {
    const granted = await apiFetch<AuthSession>("/api/auth", {
      method: "POST",
      json: { token },
      onUnauthorized: false,
    });
    setSessionSecret(granted.session_secret);
    return "exchanged";
  } catch (err) {
    if (!(err instanceof ApiError) || err.status !== 401) return "failed";
  }
  if (!sessionSecret()) await askPeers();
  try {
    await apiFetch<unknown>("/api/project");
    return "cookie";
  } catch {
    return "failed";
  }
}

/**
 * Why: every `/api/*` call except health/auth needs the HttpOnly session
 * cookie and, since MAE-179, the per-session secret; only `POST /api/auth`
 * issues both.
 * What: if the fragment carries a token, strips the fragment first (so a
 * failed exchange still never leaves the token visible), then posts it and
 * keeps the returned secret for this tab (`setSessionSecret`).
 * MAE-274: a 401 from the exchange (a spent token, e.g. a reopened launch
 * URL) does not expire the session by itself: a tab without a secret first
 * borrows one from a sibling tab (`askPeers`), then the session is checked
 * with `GET /api/project`, and only a 401 there shows Session expired. A
 * page without a token (a reload, a second tab) makes no request; it only
 * asks the sibling tabs when it has no secret. `main.tsx` then makes this
 * tab answer its siblings (`answerPeers`). A stored secret the server
 * rejects (401 `session_mismatch`) is cleared by `apiFetch`, which asks the
 * siblings once more before Session expired (critique L-2).
 * Test: `auth.test.ts` asserts the POST body, the stored secret, the stripped
 * URL, that a page without a fragment makes no request, and the spent-token
 * cases with and without a valid session.
 */
export async function bootstrapAuth(): Promise<AuthOutcome> {
  return signIn(readFragmentToken(window.location.hash));
}
