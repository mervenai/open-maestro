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
 * What: sends same-origin credentials, encodes a JSON body, adds any extra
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
  init: { method?: string; json?: unknown; signal?: AbortSignal; headers?: Record<string, string>; onUnauthorized?: false } = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...init.headers };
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
  if (res.status === 401 && init.onUnauthorized !== false) onUnauthorized();
  if (!res.ok) {
    const body = (await readJson(res)) as ApiErrorBody | null;
    throw new ApiError(res.status, body);
  }
  if (res.status === 204) return undefined as T;
  return (await readJson(res)) as T;
}
