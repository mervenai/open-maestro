import { afterEach, describe, expect, it, vi } from "vitest";
import { apiFetch, SESSION_HEADER, SESSION_SECRET_KEY, sessionSecret, setSessionSecret } from "./api/client";
import { answerPeers, askPeers, bootstrapAuth, PEER_CHANNEL, readFragmentToken } from "./auth";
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

const channels: BroadcastChannel[] = [];
afterEach(() => {
  for (const c of channels.splice(0)) c.close();
});

/** A sibling console tab already signed in: answers "ask" with its secret. */
function siblingTab(secret: string): void {
  const sibling = new BroadcastChannel(PEER_CHANNEL);
  sibling.onmessage = (ev: MessageEvent<unknown>) => {
    if (ev.data === "ask") sibling.postMessage({ secret });
  };
  channels.push(sibling);
}

const sentSecret = (spy: ReturnType<typeof mockFetch>, i: number) => new Headers(spy.mock.calls[i]?.[1]?.headers).get(SESSION_HEADER);

describe("bootstrapAuth", () => {
  it("posts the fragment token, keeps the returned secret for this tab and strips the fragment", async () => {
    const fetchSpy = mockFetch({ "POST /api/auth": { status: 200, body: { session_secret: "tab-secret" } } });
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
    // MAE-179: per tab and per origin (sessionStorage), never localStorage.
    expect(window.sessionStorage.getItem(SESSION_SECRET_KEY)).toBe("tab-secret");
    expect(window.localStorage.length).toBe(0);
  });

  it("does nothing without a fragment token", async () => {
    const fetchSpy = mockFetch({});
    window.history.replaceState(null, "", "/");
    await expect(bootstrapAuth()).resolves.toBe("no-token");
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("opens normally with a spent token when this tab still has its session (MAE-274)", async () => {
    setSessionSecret("tab-secret");
    const fetchSpy = mockFetch({
      "POST /api/auth": { status: 401, body: { error: "bad_token" } },
      "GET /api/project": { status: 200, body: { name: "acme" } },
    });
    window.history.replaceState(null, "", "/runs#t=spent");

    await expect(bootstrapAuth()).resolves.toBe("cookie");
    expect(fetchSpy.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${url as string}`)).toEqual(["POST /api/auth", "GET /api/project"]);
    expect(sentSecret(fetchSpy, 1)).toBe("tab-secret");
    expect(window.location.hash).toBe("");
    expect(useConsoleStore.getState().sessionExpired).toBe(false);
  });

  it("a second tab borrows the secret from a signed-in sibling tab, without the token (MAE-179)", async () => {
    siblingTab("sibling-secret");
    const fetchSpy = mockFetch({
      "POST /api/auth": { status: 401, body: { error: "bad_token" } },
      "GET /api/project": { status: 200, body: { name: "acme" } },
    });
    window.history.replaceState(null, "", "/runs#t=spent");

    await expect(bootstrapAuth()).resolves.toBe("cookie");
    expect(sentSecret(fetchSpy, 1)).toBe("sibling-secret");
    expect(sessionSecret()).toBe("sibling-secret");
    expect(useConsoleStore.getState().sessionExpired).toBe(false);
  });

  it("a tab opened without a token borrows the secret too and makes no request", async () => {
    siblingTab("sibling-secret");
    const fetchSpy = mockFetch({});
    await expect(bootstrapAuth()).resolves.toBe("no-token");
    expect(sessionSecret()).toBe("sibling-secret");
    expect(fetchSpy).not.toHaveBeenCalled();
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

describe("peer tabs (MAE-179)", () => {
  it("askPeers resolves false when no tab answers", async () => {
    await expect(askPeers(20)).resolves.toBe(false);
    expect(sessionSecret()).toBeNull();
  });

  it("answerPeers shares only a secret the server has accepted (critique L-2)", async () => {
    const responder = answerPeers();
    expect(responder).not.toBeNull();
    if (responder) channels.push(responder);
    await expect(askPeers(50)).resolves.toBe(false);
    setSessionSecret("mine"); // jsdom: one sessionStorage for both ends, so this is the answer
    await expect(askPeers(50)).resolves.toBe(false); // not confirmed yet
    mockFetch({ "GET /api/project": { status: 200, body: { name: "acme" } } });
    await apiFetch("/api/project"); // a 2xx with the header confirms it
    await expect(askPeers(200)).resolves.toBe(true);
    expect(sessionSecret()).toBe("mine");
  });
});

/** A fetch mock for `/api/project` that accepts only `good` as the secret. */
function serverAccepting(good: string) {
  const spy = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
    const ok = new Headers(init?.headers).get(SESSION_HEADER) === good;
    const body = ok ? { name: "acme" } : { error: "session_mismatch", detail: "x" };
    return Promise.resolve(new Response(JSON.stringify(body), { status: ok ? 200 : 401 }));
  });
  vi.stubGlobal("fetch", spy);
  return spy;
}

describe("a secret the server rejects (critique L-2)", () => {
  it("is cleared, a sibling is asked once and the call is retried with its secret", async () => {
    setSessionSecret("dead");
    siblingTab("good");
    const spy = serverAccepting("good");

    await expect(apiFetch("/api/project")).resolves.toEqual({ name: "acme" });
    expect(spy.mock.calls.map((_, i) => sentSecret(spy, i))).toEqual(["dead", "good"]);
    expect(sessionSecret()).toBe("good");
    expect(useConsoleStore.getState().sessionExpired).toBe(false);
  });

  it("is cleared and no longer offered to siblings; Session expired when no sibling helps", async () => {
    setSessionSecret("dead");
    const responder = answerPeers();
    if (responder) channels.push(responder);
    const spy = serverAccepting("good");

    await expect(apiFetch("/api/project")).rejects.toMatchObject({
      status: 401,
    });
    expect(spy).toHaveBeenCalledTimes(1);
    expect(sessionSecret()).toBeNull();
    expect(window.sessionStorage.getItem(SESSION_SECRET_KEY)).toBeNull();
    expect(useConsoleStore.getState().sessionExpired).toBe(true);
    setSessionSecret("dead"); // even if it came back, it was never confirmed
    await expect(askPeers(50)).resolves.toBe(false);
  });

  it("asks only once: a sibling's secret that also fails expires the session", async () => {
    setSessionSecret("dead");
    siblingTab("also-dead");
    const spy = serverAccepting("good");

    await expect(apiFetch("/api/project")).rejects.toMatchObject({
      status: 401,
    });
    expect(spy).toHaveBeenCalledTimes(2);
    expect(useConsoleStore.getState().sessionExpired).toBe(true);
  });

  it("does not ask siblings on 401 unauthorized (no cookie): a secret cannot help", async () => {
    setSessionSecret("tab-secret");
    siblingTab("good");
    const spy = mockFetch({
      "GET /api/project": { status: 401, body: { error: "unauthorized" } },
    });

    await expect(apiFetch("/api/project")).rejects.toMatchObject({
      status: 401,
    });
    expect(spy).toHaveBeenCalledTimes(1);
    expect(sessionSecret()).toBe("tab-secret");
    expect(useConsoleStore.getState().sessionExpired).toBe(true);
  });
});
