import { vi } from "vitest";

type Listener = (ev: MessageEvent<unknown>) => void;

/**
 * Why: jsdom has no EventSource; the live hook is tested against a fake that
 * behaves like the browser's for what we use (named listeners, onmessage,
 * onopen/onerror, readyState, close).
 * What: records every instance; `emit(name, frame, id)` delivers a
 * MessageEvent with JSON data and `lastEventId`; `open()` / `fail()` drive
 * the connection callbacks.
 * Test: used by events.test.tsx and the screen tests that need live state.
 */
export class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static instances: FakeEventSource[] = [];
  readyState = FakeEventSource.CONNECTING;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onmessage: Listener | null = null;
  listeners = new Map<string, Listener[]>();
  close = vi.fn(() => {
    this.readyState = FakeEventSource.CLOSED;
  });

  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }

  addEventListener(type: string, fn: Listener) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }

  open() {
    this.readyState = FakeEventSource.OPEN;
    this.onopen?.();
  }

  emit(type: string, frame: unknown, lastEventId = "") {
    const ev = new MessageEvent(type, { data: JSON.stringify(frame), lastEventId });
    if (type === "message") this.onmessage?.(ev);
    for (const fn of this.listeners.get(type) ?? []) fn(ev);
  }

  /** Why/What: simulates a dropped stream the browser will retry (CONNECTING) or a refusal (CLOSED). */
  fail(state: number) {
    this.readyState = state;
    this.onerror?.();
  }

  static install(): void {
    FakeEventSource.instances = [];
    vi.stubGlobal("EventSource", FakeEventSource);
  }

  static latest(): FakeEventSource {
    const es = FakeEventSource.instances.at(-1);
    if (!es) throw new Error("no EventSource was opened");
    return es;
  }
}
