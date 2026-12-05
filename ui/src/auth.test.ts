import { describe, expect, it } from "vitest";
import { bootstrapAuth, readFragmentToken } from "./auth";
import { useConsoleStore } from "./state/store";
import { mockFetch } from "./test/render";
import "./App"; // installs the global 401 handler

describe("readFragmentToken", () => {
  it("reads t= from the fragment", () => {
    expect(readFragmentToken("#t=abc123")).toBe("abc123");
    expect(readFragmentToken("#x=1&t=zz")).toBe("zz");
    expect(readFragmentToken("#x=1")).toBeNull();
    expect(readFragmentToken("#t=")).toBeNull();
    expect(readFragmentToken("")).toBeNull();
  });
});

describe("bootstrapAuth", () => {
  it("posts the fragment token and strips the fragment, keeping path and query", async () => {
    const fetchSpy = mockFetch({ "POST /api/auth": { status: 204 } });
    window.history.replaceState(null, "", "/milestones?view=board#t=s3cret");

    await expect(bootstrapAuth()).resolves.toBe("exchanged");

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] ?? [];
    expect(url).toBe("/api/auth");
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(JSON.parse(init?.body as string)).toEqual({ token: "s3cret" });
    expect(window.location.hash).toBe("");
    expect(window.location.pathname + window.location.search).toBe("/milestones?view=board");
    expect(window.location.href).not.toContain("s3cret");
  });

  it("does nothing without a fragment token", async () => {
    const fetchSpy = mockFetch({});
    window.history.replaceState(null, "", "/");
    await expect(bootstrapAuth()).resolves.toBe("no-token");
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("opens normally with a spent token when the session cookie is still valid (MAE-274)", async () => {
    const fetchSpy = mockFetch({
      "POST /api/auth": { status: 401, body: { error: "bad_token" } },
      "GET /api/project": { status: 200, body: { name: "acme" } },
    });
    window.history.replaceState(null, "", "/runs#t=spent");

    await expect(bootstrapAuth()).resolves.toBe("cookie");
    expect(fetchSpy.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${url as string}`)).toEqual(["POST /api/auth", "GET /api/project"]);
    expect(window.location.hash).toBe("");
    expect(useConsoleStore.getState().sessionExpired).toBe(false);
  });

  it("strips the fragment and expires the session when the token is spent and there is no cookie", async () => {
    mockFetch({
      "POST /api/auth": { status: 401, body: { error: "bad_token" } },
      "GET /api/project": { status: 401, body: { error: "unauthorized" } },
    });
    window.history.replaceState(null, "", "/#t=stale");

    await expect(bootstrapAuth()).resolves.toBe("failed");
    expect(window.location.hash).toBe("");
    expect(useConsoleStore.getState().sessionExpired).toBe(true);
  });

  it("does not probe the cookie when the exchange fails for another reason", async () => {
    const fetchSpy = mockFetch({ "POST /api/auth": { status: 500 } });
    window.history.replaceState(null, "", "/#t=abc");

    await expect(bootstrapAuth()).resolves.toBe("failed");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(useConsoleStore.getState().sessionExpired).toBe(false);
  });
});
