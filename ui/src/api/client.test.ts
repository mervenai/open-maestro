import { describe, expect, it, vi } from "vitest";
import { mockFetch } from "../test/render";
import { ApiError, apiFetch, SESSION_HEADER, SESSION_SECRET_KEY, sessionSecret, setSessionSecret, setUnauthorizedHandler } from "./client";
import { shouldRetry } from "./queries";

describe("apiFetch", () => {
  it("returns parsed JSON and undefined for 204", async () => {
    mockFetch({ "GET /api/health": { status: 200, body: { status: "ok", version: "3.9.0" } }, "DELETE /api/todos/t1": { status: 204 } });
    await expect(apiFetch("/api/health")).resolves.toEqual({ status: "ok", version: "3.9.0" });
    await expect(apiFetch("/api/todos/t1", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it.each([
    [{ code: "not_initialized", path: "/p" }],
    [{ error: "not_initialized" }],
    [{ detail: { error: "not_initialized" } }],
    [{ detail: { code: "not_initialized" } }],
  ])("normalizes the error code from %j", async (body) => {
    mockFetch({ "GET /api/milestones": { status: 404, body } });
    const err = await apiFetch("/api/milestones").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(404);
    expect((err as ApiError).code).toBe("not_initialized");
  });

  it("calls the unauthorized handler on 401", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    mockFetch({ "GET /api/project": { status: 401 } });
    await expect(apiFetch("/api/project")).rejects.toBeInstanceOf(ApiError);
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("does not call the unauthorized handler when the caller opts out (MAE-274)", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    mockFetch({ "POST /api/auth": { status: 401, body: { error: "bad_token" } } });
    const err = await apiFetch("/api/auth", { method: "POST", json: { token: "x" }, onUnauthorized: false }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).code).toBe("bad_token");
    expect(handler).not.toHaveBeenCalled();
  });

  it("sends the session secret on every call once this tab has one (MAE-179)", async () => {
    const spy = mockFetch({ "GET /api/project": { status: 200, body: {} }, "PATCH /api/console/settings": { status: 200, body: {} } });
    await apiFetch("/api/project");
    expect(new Headers(spy.mock.calls[0]?.[1]?.headers).has(SESSION_HEADER)).toBe(false);

    setSessionSecret("tab-secret");
    expect(window.sessionStorage.getItem(SESSION_SECRET_KEY)).toBe("tab-secret");
    expect(window.localStorage.length).toBe(0);
    await apiFetch("/api/project");
    await apiFetch("/api/console/settings", { method: "PATCH", json: {}, headers: { "If-Match": "e1" } });
    for (const call of spy.mock.calls.slice(1)) {
      const headers = new Headers(call[1]?.headers);
      expect(headers.get(SESSION_HEADER)).toBe("tab-secret");
    }
    expect(new Headers(spy.mock.calls[2]?.[1]?.headers).get("If-Match")).toBe("e1");
    expect(sessionSecret()).toBe("tab-secret");
  });

  it("treats a session_mismatch 401 like any 401: the session-expired path", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    mockFetch({ "GET /api/project": { status: 401, body: { error: "session_mismatch" } } });
    const err = await apiFetch("/api/project").catch((e: unknown) => e);
    expect((err as ApiError).code).toBe("session_mismatch");
    expect(handler).toHaveBeenCalledTimes(1);
  });
});

describe("shouldRetry", () => {
  it("never retries 4xx, retries other failures twice", () => {
    expect(shouldRetry(0, new ApiError(404, null))).toBe(false);
    expect(shouldRetry(0, new ApiError(503, null))).toBe(true);
    expect(shouldRetry(0, new TypeError("network"))).toBe(true);
    expect(shouldRetry(2, new TypeError("network"))).toBe(false);
  });
});
