import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { vi } from "vitest";
import { createQueryClient } from "../api/queries";
import { App } from "../App";

export interface MockRoute {
  status: number;
  body?: unknown;
}

export type MockRoutes = Record<string, MockRoute>;

/** Answered unless a test overrides them: the SSE ticket every stream open spends first (MAE-179). */
const DEFAULT_ROUTES: MockRoutes = {
  "POST /api/events/ticket": { status: 200, body: { ticket: "tk", expires_in: 30 } },
};

/**
 * Why: screens are tested through the real fetch wrapper, so the mock sits at
 * the network boundary (`fetch`), not on our own modules.
 * What: stubs global fetch with a "METHOD /path" → {status, body} table
 * ("METHOD /path?query" wins over "METHOD /path"); unknown routes answer 404,
 * except `DEFAULT_ROUTES` (the SSE ticket).
 * Routes may be replaced between calls via the returned `routes` object.
 * Returns the spy for call assertions.
 * Test: used by every screen test.
 */
export function mockFetch(routes: MockRoutes) {
  const spy = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.pathname : input.url;
    const method = (init?.method ?? "GET").toUpperCase();
    const bare = `${method} ${url.split("?")[0] ?? url}`;
    const route = routes[`${method} ${url}`] ?? routes[bare] ?? DEFAULT_ROUTES[bare];
    const status = route?.status ?? 404;
    const body = route?.body === undefined ? null : JSON.stringify(route.body);
    return Promise.resolve(new Response(status === 204 ? null : body, { status, headers: { "Content-Type": "application/json" } }));
  });
  vi.stubGlobal("fetch", spy);
  return spy;
}

/**
 * Why/What: the parsed JSON bodies sent to "METHOD /path" through a
 * `mockFetch` spy, in call order. Test: Launch/Inbox/Ask tests assert bodies.
 */
export function sentBodies(spy: ReturnType<typeof mockFetch>, key: string): unknown[] {
  const [method, path] = key.split(" ");
  return spy.mock.calls
    .filter(([input, init]) => (init?.method ?? "GET").toUpperCase() === method && (typeof input === "string" ? input : input instanceof URL ? input.pathname : input.url) === path)
    .map(([, init]) => (typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined));
}

/** Why/What: renders the full App (router, shell, query client) at `path`. Test: helper. */
export function renderApp(path = "/") {
  window.history.replaceState(null, "", path);
  const client = createQueryClient();
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
}
