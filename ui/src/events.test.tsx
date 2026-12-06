import { QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createQueryClient, queryKeys } from "./api/queries";
import { runKeys } from "./api/runQueries";
import { gateKeys } from "./api/gateQueries";
import { SESSION_HEADER, setSessionSecret } from "./api/client";
import { EVENTS_TICKET_URL, EVENTS_URL, invalidationsFor, RECONNECT_MS, RETRY_BASE_MS, RETRY_MAX_MS, STABLE_MS, SUBSCRIBED_EVENTS, useEventStream } from "./events";
import { LOG_CAP, useConsoleStore } from "./state/store";
import { FakeEventSource } from "./test/fakeEventSource";
import { record } from "./test/fixturesRuns";
import { mockFetch, renderApp } from "./test/render";
import { baseRoutes } from "./test/routesRuns";

function Probe() {
  useEventStream();
  return null;
}

/** Mounts the hook and waits for its first stream (opened after the ticket request, MAE-179). */
async function mount() {
  const fetchSpy = vi.isMockFunction(globalThis.fetch) ? (globalThis.fetch as ReturnType<typeof mockFetch>) : mockFetch({});
  const client = createQueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const view = render(
    <QueryClientProvider client={client}>
      <Probe />
    </QueryClientProvider>,
  );
  const es = await vi.waitFor(() => FakeEventSource.latest());
  return { view, client, invalidate, es, fetchSpy };
}

const RUN = "01JE1C4M7P2QX8RT5VW9YZ3B6D";
const invalidatedKeys = (spy: { mock: { calls: unknown[][] } }) => spy.mock.calls.map((c) => (c[0] as { queryKey: unknown }).queryKey);

describe("useEventStream", () => {
  it("refetches a run record still loading when run.completed arrives (CI race, PR #101)", async () => {
    // TanStack joins an invalidation onto a first fetch still in flight, so the
    // record read before the run ended would stay on screen for good.
    FakeEventSource.install();
    const { client: qc, es } = await mount();
    let release: (v: string) => void = () => undefined;
    const fetcher = vi.fn(({ signal }: { signal: AbortSignal }) =>
      fetcher.mock.calls.length > 1
        ? Promise.resolve("final")
        : new Promise<string>((resolve, reject) => {
            release = resolve;
            signal.addEventListener("abort", () => {
              reject(new DOMException("aborted", "AbortError"));
            });
          }),
    );
    const stop = new QueryObserver(qc, { queryKey: runKeys.detail(RUN), queryFn: fetcher }).subscribe(() => undefined);

    act(() => {
      es.emit("run.completed", { seq: 7, run_id: RUN, event: "run.completed", status: "completed" });
    });
    release("running");

    await vi.waitFor(() => {
      expect(qc.getQueryData(runKeys.detail(RUN))).toBe("final");
    });
    expect(fetcher).toHaveBeenCalledTimes(2);
    stop();
  });

  it("is a no-op where EventSource does not exist", () => {
    vi.stubGlobal("EventSource", undefined);
    render(
      <QueryClientProvider client={createQueryClient()}>
        <Probe />
      </QueryClientProvider>,
    );
    expect(useConsoleStore.getState().streamStatus).toBe("idle");
  });

  it("does not subscribe to event names the backend never emits", () => {
    for (const name of ["run.notice", "milestone.blocker_added", "milestone.blocker_resolved", "milestone.status_changed"]) {
      expect(SUBSCRIBED_EVENTS).not.toContain(name);
    }
  });

  it("spends a ticket, then opens one stream on /api/events and listens for the named events", async () => {
    FakeEventSource.install();
    setSessionSecret("tab-secret");
    const { es, fetchSpy } = await mount();
    expect(FakeEventSource.instances).toHaveLength(1);
    expect(es.url).toBe(`${EVENTS_URL}?ticket=tk`);
    const [url, init] = fetchSpy.mock.calls[0] ?? [];
    expect(`${init?.method ?? "GET"} ${url as string}`).toBe(`POST ${EVENTS_TICKET_URL}`);
    expect(new Headers(init?.headers).get(SESSION_HEADER)).toBe("tab-secret");
    for (const name of ["tool.call", "tool.result", "runtime.text", "chain.critic_gate", "run.started", "run.completed", "interaction.requested", "interaction.resolved", "awaiting.updated", "milestone.updated", "notice", "blocker.added", "blocker.resolved", "reset"]) {
      expect(SUBSCRIBED_EVENTS).toContain(name);
      expect(es.listeners.has(name)).toBe(true);
    }
  });

  it("marks a refused stream unavailable, then reopens it with backoff, a new ticket and the last seq", async () => {
    vi.useFakeTimers();
    try {
      FakeEventSource.install();
      const { es, fetchSpy } = await mount();
      expect(useConsoleStore.getState().streamStatus).toBe("connecting");
      act(() => {
        es.emit("tool.call", { seq: 41, run_id: RUN, event: "tool.call", tool_name: "Read" });
        es.fail(FakeEventSource.CLOSED);
      });
      expect(es.close).toHaveBeenCalled();
      expect(useConsoleStore.getState().streamStatus).toBe("unavailable");
      expect(FakeEventSource.instances).toHaveLength(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RETRY_BASE_MS - 1);
      });
      expect(FakeEventSource.instances).toHaveLength(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(FakeEventSource.instances).toHaveLength(2);
      expect(FakeEventSource.latest().url).toBe(`${EVENTS_URL}?since=41&ticket=tk`);
      expect(fetchSpy.mock.calls.filter(([u]) => u === EVENTS_TICKET_URL)).toHaveLength(2);
      // A second refusal doubles the delay.
      await act(async () => {
        FakeEventSource.latest().fail(FakeEventSource.CLOSED);
        await vi.advanceTimersByTimeAsync(RETRY_BASE_MS * 2 - 1);
      });
      expect(FakeEventSource.instances).toHaveLength(2);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(FakeEventSource.instances).toHaveLength(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("backs off when the ticket request fails, and a 401 on it expires the session (MAE-179)", async () => {
    vi.useFakeTimers();
    try {
      FakeEventSource.install();
      const routes = { "POST /api/events/ticket": { status: 503, body: { error: "console_unavailable" } } };
      const fetchSpy = mockFetch(routes);
      render(
        <QueryClientProvider client={createQueryClient()}>
          <Probe />
        </QueryClientProvider>,
      );
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(FakeEventSource.instances).toHaveLength(0);
      expect(useConsoleStore.getState().streamStatus).toBe("unavailable");
      routes["POST /api/events/ticket"] = { status: 401, body: { error: "session_mismatch" } };
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RETRY_BASE_MS);
      });
      expect(fetchSpy).toHaveBeenCalledTimes(2);
      expect(FakeEventSource.instances).toHaveLength(0);
      expect(useConsoleStore.getState().sessionExpired).toBe(true);
      // The session is gone: no more ticket requests.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 3);
      });
      expect(fetchSpy).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a stream that drops right after opening backs off instead of reconnecting every second", async () => {
    vi.useFakeTimers();
    try {
      FakeEventSource.install();
      const { es } = await mount();
      act(() => {
        es.open();
        es.fail(FakeEventSource.CONNECTING);
      });
      expect(useConsoleStore.getState().streamStatus).toBe("unavailable");
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RECONNECT_MS);
      });
      expect(FakeEventSource.instances).toHaveLength(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RETRY_BASE_MS - RECONNECT_MS);
      });
      expect(FakeEventSource.instances).toHaveLength(2);
      act(() => {
        FakeEventSource.latest().open();
        FakeEventSource.latest().fail(FakeEventSource.CONNECTING);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RETRY_BASE_MS * 2 - 1);
      });
      expect(FakeEventSource.instances).toHaveLength(2); // the delay doubled
    } finally {
      vi.useRealTimers();
    }
  });

  it("opens nothing when unmounted while the ticket request is in flight", async () => {
    FakeEventSource.install();
    let answer: (r: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => (answer = resolve))));
    const view = render(
      <QueryClientProvider client={createQueryClient()}>
        <Probe />
      </QueryClientProvider>,
    );
    view.unmount();
    answer(new Response(JSON.stringify({ ticket: "late", expires_in: 30 }), { status: 200 }));
    await new Promise((r) => setTimeout(r, 0));
    expect(FakeEventSource.instances).toHaveLength(0);
  });

  it("reduces run.started and tool.call (brief's flat frame) into the store", async () => {
    FakeEventSource.install();
    const { es } = await mount();
    act(() => {
      es.open();
      es.emit("run.started", { seq: 7, run_id: RUN, ts: "2026-11-30T10:00:00Z", event: "run.started", prompt_id: "design-001", agent: "research" }, "7");
      es.emit(
        "tool.call",
        { seq: 8, run_id: RUN, ts: "2026-11-30T10:00:02Z", event: "tool.call", tool_name: "Read", input_summary: '{"file_path": "docs/plan.md"}' },
        "8",
      );
      // e2.1 S2: the strip's usage comes from run.usage (a listened-for event), never from a log line.
      es.emit("run.usage", { seq: 9, run_id: RUN, ts: "2026-11-30T10:00:03Z", event: "run.usage", tokens_in: 8420, tokens_out: 0, cost: null, cost_partial: true }, "9");
    });
    const s = useConsoleStore.getState();
    expect(s.streamStatus).toBe("open");
    expect(s.activeRun).toEqual({ runId: RUN, promptId: "design-001", startedAt: "2026-11-30T10:00:00Z" });
    expect(s.lastSeq).toBe(9);
    const lines = s.runs[RUN]?.lines ?? [];
    expect(lines.map((l) => l.name)).toEqual(["run.started", "tool.call"]);
    expect(lines[1]).toMatchObject({ kind: "tool", msg: 'Read · {"file_path": "docs/plan.md"}', seq: 8 });
    expect(s.runs[RUN]?.usage).toEqual({ tokensIn: 8420, tokensOut: 0, cost: null, partial: true });
  });

  it("accepts the design's wrapped frame {type, payload} too", async () => {
    FakeEventSource.install();
    const { es } = await mount();
    act(() => {
      es.emit("runtime.text", { seq: 3, type: "runtime.text", run_id: RUN, ts: "2026-11-30T10:00:05Z", payload: { delta: "Drafting DTOs…" } });
    });
    expect(useConsoleStore.getState().runs[RUN]?.lines[0]).toMatchObject({ kind: "text", msg: "Drafting DTOs…" });
  });

  it("de-duplicates a replayed seq and caps each run's buffer", async () => {
    FakeEventSource.install();
    const { es } = await mount();
    act(() => {
      const frame = { seq: 1, run_id: RUN, ts: "2026-11-30T10:00:00Z", event: "tool.call", tool_name: "Read" };
      es.emit("tool.call", frame);
      es.emit("tool.call", frame);
    });
    expect(useConsoleStore.getState().runs[RUN]?.lines).toHaveLength(1);
    act(() => {
      for (let seq = 2; seq <= LOG_CAP + 5; seq++) es.emit("tool.result", { seq, run_id: RUN, event: "tool.result", tool_name: "Read" });
    });
    const lines = useConsoleStore.getState().runs[RUN]?.lines ?? [];
    expect(lines).toHaveLength(LOG_CAP);
    expect(lines.at(-1)?.seq).toBe(LOG_CAP + 5);
    expect(lines[0]?.seq).toBe(6);
  });

  it("run.completed clears the active run, records the status and invalidates run, milestone and Inbox queries", async () => {
    FakeEventSource.install();
    const { es, invalidate } = await mount();
    act(() => {
      es.emit("run.started", { seq: 1, run_id: RUN, event: "run.started", prompt_id: "design-001" });
    });
    invalidate.mockClear();
    act(() => {
      es.emit("run.completed", { seq: 2, run_id: RUN, event: "run.completed", status: "awaiting_input", awaiting: 2, tokens: { input: 41210, output: 6893 }, cost: 0.3 });
    });
    const s = useConsoleStore.getState();
    expect(s.activeRun).toBeNull();
    expect(s.runs[RUN]?.status).toBe("awaiting_input");
    expect(s.runs[RUN]?.usage).toEqual({ tokensIn: 41210, tokensOut: 6893, cost: 0.3, partial: false });
    expect(s.inboxCount).toBe(2);
    // After cancelling an in-flight fetch of the run's record (a microtask).
    await vi.waitFor(() => {
      expect(invalidatedKeys(invalidate)).toEqual(expect.arrayContaining([runKeys.runs, queryKeys.milestones, queryKeys.project, runKeys.awaiting, runKeys.prompts]));
    });
  });

  it("interaction.requested adds a pending card and invalidates interactions; resolved removes it", async () => {
    FakeEventSource.install();
    const { es, invalidate } = await mount();
    act(() => {
      es.emit("interaction.requested", { seq: 4, run_id: RUN, event: "interaction.requested", id: "ia-1", key: "escalation", kind: "confirm", prompt: "Escalate to claude-opus-5-5?" });
    });
    expect(useConsoleStore.getState().interactions).toEqual([
      { id: "ia-1", runId: RUN, key: "escalation", kind: "confirm", message: "Escalate to claude-opus-5-5?", choices: [], default: null },
    ]);
    expect(invalidatedKeys(invalidate)).toContainEqual(runKeys.interactions);
    act(() => {
      es.emit("interaction.resolved", { seq: 5, run_id: RUN, event: "interaction.resolved", id: "ia-1", value: false });
    });
    expect(useConsoleStore.getState().interactions).toEqual([]);
  });

  it("reopens a dropped stream with a fresh ticket (never the browser's replay) and refetches, not on the first open", async () => {
    vi.useFakeTimers();
    try {
      FakeEventSource.install();
      const { es, invalidate } = await mount();
      act(() => {
        es.open();
        es.emit("tool.call", { seq: 7, run_id: RUN, event: "tool.call", tool_name: "Read" });
      });
      expect(invalidate).not.toHaveBeenCalled();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(STABLE_MS);
        es.fail(FakeEventSource.CONNECTING); // the browser would retry with the spent ticket
      });
      expect(es.close).toHaveBeenCalled();
      expect(useConsoleStore.getState().streamStatus).toBe("connecting");
      await act(async () => {
        await vi.advanceTimersByTimeAsync(RECONNECT_MS);
      });
      expect(FakeEventSource.instances).toHaveLength(2);
      expect(FakeEventSource.latest().url).toBe(`${EVENTS_URL}?since=7&ticket=tk`);
      act(() => {
        FakeEventSource.latest().open();
      });
      expect(invalidatedKeys(invalidate)).toEqual(expect.arrayContaining([runKeys.runs, runKeys.awaiting, runKeys.interactions]));
    } finally {
      vi.useRealTimers();
    }
  });

  it("tolerates unknown and malformed frames", async () => {
    FakeEventSource.install();
    const { es, invalidate } = await mount();
    act(() => {
      es.emit("message", { seq: 9, run_id: RUN, event: "brand.new_event", detail: "x" });
      es.listeners.get("tool.call")?.forEach((fn) => {
        fn(new MessageEvent("tool.call", { data: "not json" }));
      });
    });
    const lines = useConsoleStore.getState().runs[RUN]?.lines ?? [];
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatchObject({ name: "brand.new_event", msg: "detail=x" });
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("closes the stream on unmount", async () => {
    FakeEventSource.install();
    const { es, view } = await mount();
    view.unmount();
    expect(es.close).toHaveBeenCalled();
  });
});

describe("invalidationsFor", () => {
  it("maps event names to query keys and ignores log-only events", () => {
    expect(invalidationsFor("milestone.updated")).toEqual([queryKeys.milestones, queryKeys.project, runKeys.prompts]);
    expect(invalidationsFor("blocker.added")).toEqual([queryKeys.milestones, queryKeys.project, runKeys.prompts]);
    expect(invalidationsFor("blocker.resolved")).toEqual([queryKeys.milestones, queryKeys.project, runKeys.prompts]);
    expect(invalidationsFor("awaiting.cleared")).toEqual([runKeys.awaiting]);
    // e2.1 S3: a rulings follow-up's run.started follows the amend of its source, whose Gates header must refresh.
    expect(invalidationsFor("run.started")).toEqual([runKeys.runs, queryKeys.project, gateKeys.all]);
    expect(invalidationsFor("tool.call")).toEqual([]);
  });

  it("refreshes the Gates & Review queries on critic frames and run completion (e2 B2)", () => {
    expect(invalidationsFor("critic.decision", "r1")).toEqual([gateKeys.all, runKeys.detail("r1")]);
    expect(invalidationsFor("critic.decision")).toEqual([gateKeys.all]);
    expect(invalidationsFor("chain.critic_gate")).toEqual([gateKeys.all]);
    expect(invalidationsFor("run.completed")).toContainEqual(gateKeys.all);
    expect(SUBSCRIBED_EVENTS).toContain("critic.decision");
  });
});

describe("useLiveSync", () => {
  it("adopts the running record over a newer queued one", async () => {
    const routes = baseRoutes();
    routes["GET /api/runs"] = {
      status: 200,
      body: {
        runs: [
          record({ id: "01JE2QUEUED000000000000000", status: "queued", prompt_id: "design-004", started: "2026-11-30T10:05:00Z", ended: null }),
          record({ id: RUN, status: "running", prompt_id: "design-001", started: "2026-11-30T10:00:00Z", ended: null }),
        ],
      },
    };
    mockFetch(routes);
    renderApp("/runs");
    expect(await screen.findByRole("link", { name: /^Running design-001 · / })).toHaveAttribute("href", `/runs/${RUN}`);
  });

  it("does not re-adopt a run the stream finished when a refetch still says running", async () => {
    FakeEventSource.install();
    const routes = baseRoutes();
    routes["GET /api/runs"] = { status: 200, body: { runs: [record({ id: RUN, status: "running", prompt_id: "design-001", ended: null })] } };
    mockFetch(routes);
    renderApp("/runs");
    await screen.findByRole("link", { name: /^Running design-001 · / });
    // The refetch races the record write: still "running", with newer usage (so the data changes).
    routes["GET /api/runs"] = { status: 200, body: { runs: [record({ id: RUN, status: "running", prompt_id: "design-001", ended: null, tokens: { input: 99_000, output: 1 } })] } };
    act(() => {
      FakeEventSource.latest().emit("run.completed", { seq: 5, run_id: RUN, event: "run.completed", status: "completed" });
    });
    // The invalidated runs query refetches and the (stale) record still says running.
    expect(await screen.findByText("Idle · lock free")).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 50));
    expect(useConsoleStore.getState().activeRun).toBeNull();
    expect(screen.getByText("Idle · lock free")).toBeInTheDocument();
  });
});
