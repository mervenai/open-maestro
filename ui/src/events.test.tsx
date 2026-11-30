import { QueryClientProvider } from "@tanstack/react-query";
import { act, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createQueryClient } from "./api/queries";
import { EVENTS_URL, useEventStream } from "./events";
import { useConsoleStore } from "./state/store";

class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static instances: FakeEventSource[] = [];
  readyState = FakeEventSource.CONNECTING;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners = new Map<string, (ev: MessageEvent) => void>();
  close = vi.fn(() => {
    this.readyState = FakeEventSource.CLOSED;
  });
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, fn: (ev: MessageEvent) => void) {
    this.listeners.set(type, fn);
  }
  emit(type: string, data: unknown) {
    this.listeners.get(type)?.(new MessageEvent(type, { data: JSON.stringify(data) }));
  }
}

function Probe() {
  useEventStream();
  return null;
}

function mount() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <Probe />
    </QueryClientProvider>,
  );
}

describe("useEventStream", () => {
  it("is a no-op where EventSource does not exist", () => {
    vi.stubGlobal("EventSource", undefined);
    mount();
    expect(useConsoleStore.getState().streamStatus).toBe("idle");
  });

  it("marks the stream unavailable on a refused connection (404 before Slice B) without retrying", () => {
    FakeEventSource.instances = [];
    vi.stubGlobal("EventSource", FakeEventSource);
    mount();
    const es = FakeEventSource.instances[0];
    expect(es?.url).toBe(EVENTS_URL);
    expect(useConsoleStore.getState().streamStatus).toBe("connecting");

    act(() => {
      if (!es) return;
      es.readyState = FakeEventSource.CLOSED;
      es.onerror?.();
    });
    expect(useConsoleStore.getState().streamStatus).toBe("unavailable");
    expect(FakeEventSource.instances).toHaveLength(1);
  });

  it("tracks run.started / run.completed and interaction counts", () => {
    FakeEventSource.instances = [];
    vi.stubGlobal("EventSource", FakeEventSource);
    const view = mount();
    const es = FakeEventSource.instances[0] as FakeEventSource;

    act(() => {
      es.onopen?.();
      es.emit("run.started", { seq: 1, type: "run.started", payload: { run_id: "01JE", prompt_id: "design-001" } });
      es.emit("interaction.requested", {});
      es.emit("interaction.requested", {});
      es.emit("interaction.resolved", {});
    });
    const s = useConsoleStore.getState();
    expect(s.streamStatus).toBe("open");
    expect(s.activeRun).toMatchObject({ runId: "01JE", promptId: "design-001" });
    expect(s.pendingInteractions).toBe(1);

    act(() => {
      es.emit("run.completed", { payload: { run_id: "01JE" } });
    });
    expect(useConsoleStore.getState().activeRun).toBeNull();

    view.unmount();
    expect(es.close).toHaveBeenCalled();
  });
});
