import type { ApiErrorBody } from "./types";

/**
 * Why: one place decides how every `/api/*` call handles the session cookie,
 * JSON, the error envelope and the global "session expired" transition.
 * What: `ApiError` carries the HTTP status and the normalized error code
 * (`code`, `error`, or FastAPI's `detail.code`/`detail.error`).
 * Test: `client.test.ts` asserts a 404 `{code:"not_initialized"}` and a 404
 * `{detail:{error:"not_initialized"}}` both yield `code === "not_initialized"`.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string | null;
  readonly body: ApiErrorBody | null;

  constructor(status: number, body: ApiErrorBody | null) {
    const code = errorCode(body);
    super(`HTTP ${status}${code ? ` ${code}` : ""}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

export const ERROR_CODES = {
  NOT_INITIALIZED: "not_initialized",
} as const;

function errorCode(body: ApiErrorBody | null): string | null {
  if (!body) return null;
  if (typeof body.code === "string") return body.code;
  if (typeof body.error === "string") return body.error;
  const detail = body.detail;
  if (detail && typeof detail === "object") {
    const d = detail as Record<string, unknown>;
    if (typeof d.code === "string") return d.code;
    if (typeof d.error === "string") return d.error;
  }
  return null;
}

/**
 * Why: the API's `{error, detail}` envelope carries an operator-readable
 * `detail` (already token-redacted server side); screens show it inline.
 * What: that string for an `ApiError`, else the error's message.
 * Test: `ApiError(504, {error:"spawn_timeout", detail:"too slow"})` → "too slow";
 * a plain `Error("x")` → "x"; an ApiError without detail → "HTTP 500".
 */
export function errorDetail(err: unknown): string {
  if (err instanceof ApiError && typeof err.body?.detail === "string") return err.body.detail;
  return err instanceof Error ? err.message : "Unexpected error";
}

/** MAE-179: the header carrying the per-session secret (`ui/auth.py` `SESSION_HEADER`). */
export const SESSION_HEADER = "X-Maestro-Session";
/**
 * `sessionStorage` key of that secret: origin-scoped (so per console port,
 * never readable by another 127.0.0.1 service) and per tab; it survives a
 * reload, unlike module memory, and dies with the tab, unlike `localStorage`.
 */
export const SESSION_SECRET_KEY = "maestro.sessionSecret";
/** Used only when `sessionStorage` is unavailable (blocked site data). */
let memorySecret: string | null = null;
/** The secret the server last accepted (a 2xx with it); only that one is lent to sibling tabs. */
let confirmedSecret: string | null = null;
/** Asks sibling tabs for a secret (`auth.ts` registers `askPeers`); resolves true when one was stored. */
let recoverSecret: () => Promise<boolean> = () => Promise.resolve(false);

/**
 * Why: the session cookie alone no longer authorises (MAE-179): every
 * `/api/*` call must prove it comes from this console's own page.
 * What: the secret `POST /api/auth` returned to this tab (or a sibling tab,
 * see `auth.ts`), or null.
 * Test: `client.test.ts` "sends the session secret".
 */
export function sessionSecret(): string | null {
  try {
    return window.sessionStorage.getItem(SESSION_SECRET_KEY) ?? memorySecret;
  } catch {
    return memorySecret;
  }
}

/** What: stores the secret for this tab (see `SESSION_SECRET_KEY`). Test: as `sessionSecret`. */
export function setSessionSecret(secret: string): void {
  try {
    window.sessionStorage.setItem(SESSION_SECRET_KEY, secret);
  } catch {
    memorySecret = secret;
  }
}

/**
 * Why: critique L-2: a secret the server rejected must not linger in the tab
 * (a reload would keep it) nor be lent to siblings.
 * What: forgets this tab's secret and its confirmation. Test: `auth.test.ts`.
 */
export function clearSessionSecret(): void {
  try {
    window.sessionStorage.removeItem(SESSION_SECRET_KEY);
  } catch {
    // storage blocked: only the memory copy exists
  }
  memorySecret = null;
  confirmedSecret = null;
}

/** What: this tab's secret if the server has accepted it, else null (`answerPeers`). Test: `auth.test.ts`. */
export function confirmedSessionSecret(): string | null {
  const secret = sessionSecret();
  return secret !== null && secret === confirmedSecret ? secret : null;
}

/** What: registers how `apiFetch` asks sibling tabs for a secret after a `session_mismatch`. Test: `auth.test.ts`. */
export function setSecretRecovery(recover: () => Promise<boolean>): void {
  recoverSecret = recover;
}

/**
 * Why: critique L-2: a stale secret (console restarted on a fixed port, or a
 * new launch URL in another tab) must not show Session expired while a
 * sibling tab holds the live one.
 * What: clears `sent` if it is still this tab's secret, then true when a
 * secret is available again: already replaced by a concurrent recovery, or
 * borrowed now from a sibling.
 */
async function recoverFrom(sent: string): Promise<boolean> {
  if (sessionSecret() === sent) clearSessionSecret();
  return sessionSecret() !== null || (await recoverSecret());
}

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler = () => undefined;

/**
 * Why: a 401 on any request means the cookie is gone (server restarted or
 * token rotated); the UI must stop and tell the operator to relaunch.
 * What: registers the single callback `apiFetch` invokes on 401.
 * Test: register a spy, make `fetch` return 401, assert the spy ran once.
 */
export function setUnauthorizedHandler(handler: UnauthorizedHandler): void {
  onUnauthorized = handler;
}

async function readJson(res: Response): Promise<unknown> {
  const text = await res.text();
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

/**
 * Why: typed fetch wrapper so screens never touch `Response`.
 * What: sends same-origin credentials and the session secret header (when
 * this tab has one, MAE-179), encodes a JSON body, adds any extra
 * `headers` (e.g. `If-Match`), returns the parsed JSON (or `undefined` for
 * 204), throws `ApiError` for non-2xx and calls the unauthorized handler on
 * 401 unless `onUnauthorized: false` (MAE-274: the token exchange, whose 401
 * says nothing about the cookie).
 * Test: mock `fetch` to answer 200 `{a:1}` → resolves `{a:1}`; 204 →
 * `undefined`; 401 → rejects with `ApiError(401)` and fires the handler;
 * with `onUnauthorized: false` it rejects without firing it.
 */
export async function apiFetch<T>(
  path: string,
  init: { method?: string; json?: unknown; signal?: AbortSignal; headers?: Record<string, string>; onUnauthorized?: false; retried?: true } = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...init.headers };
  const secret = sessionSecret();
  if (secret) headers[SESSION_HEADER] = secret;
  const req: RequestInit = {
    method: init.method ?? "GET",
    credentials: "same-origin",
    headers,
  };
  if (init.signal) req.signal = init.signal;
  if (init.json !== undefined) {
    headers["Content-Type"] = "application/json";
    req.body = JSON.stringify(init.json);
  }
  const res = await fetch(path, req);
  if (res.ok && secret) confirmedSecret = secret;
  if (!res.ok) {
    const body = (await readJson(res)) as ApiErrorBody | null;
    if (res.status === 401 && init.onUnauthorized !== false) {
      // Critique L-2: drop a rejected secret and ask the sibling tabs once more.
      if (secret && body?.error === "session_mismatch" && !init.retried && (await recoverFrom(secret))) {
        return apiFetch<T>(path, { ...init, retried: true });
      }
      onUnauthorized();
    }
    throw new ApiError(res.status, body);
  }
  if (res.status === 204) return undefined as T;
  return (await readJson(res)) as T;
}
