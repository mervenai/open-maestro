import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { toLogLine, type EventFrame } from "../lib/events";
import { isNearBottom } from "../lib/scroll";
import { LogStream } from "./LogStream";

const frame = (seq: number, name: string, payload: Record<string, unknown>): EventFrame => ({ seq, runId: "R", ts: "2026-11-30T10:00:00.250Z", name, payload });

const sample = [
  toLogLine(frame(1, "tool.call", { tool_name: "Read", input_summary: '{"file_path": "a.md"}' })),
  toLogLine(frame(2, "runtime.text", { delta: "Drafting…" })),
  toLogLine(
    frame(3, "chain.critic_gate", {
      critic: "artifact-critic",
      verdict: "WARN",
      mode: "advisory",
      findings: [
        { loc: "docs/b.md:13", text: "Mechanism mismatch." },
        { loc: "docs/b.md:21", text: "Enum discrepancy." },
      ],
    }),
  ),
  toLogLine(frame(4, "run.completed", { status: "completed" })),
  toLogLine(frame(5, "run.completed", { status: "cancelled" })),
];

/** jsdom has no layout: give the log element fixed scroll metrics. */
function setScroll(el: HTMLElement, m: { scrollTop: number; clientHeight: number; scrollHeight: number }) {
  Object.defineProperty(el, "clientHeight", { configurable: true, value: m.clientHeight });
  Object.defineProperty(el, "scrollHeight", { configurable: true, value: m.scrollHeight });
  el.scrollTop = m.scrollTop;
}

describe("LogStream", () => {
  it("is an accessible, focusable polite log", () => {
    render(<LogStream lines={[]} label="Run event log" />);
    const log = screen.getByRole("log", { name: "Run event log" });
    expect(log).toHaveAttribute("aria-live", "polite");
    expect(log).toHaveAttribute("tabindex", "0");
    expect(log).toHaveTextContent("waiting for first event…");
  });

  it("renders ts / type / msg columns with a class per kind and critic findings as sub-lines", () => {
    render(<LogStream lines={sample} label="log" />);
    const log = screen.getByRole("log");
    const rows = [...log.querySelectorAll(".log-line")];
    expect(rows.map((r) => r.className.replace(" is-new", ""))).toEqual([
      "log-line log-line--tool",
      "log-line log-line--text",
      "log-line log-line--warn",
      "log-line log-line--warn log-line--sub",
      "log-line log-line--warn log-line--sub",
      "log-line log-line--done",
      "log-line log-line--crit",
    ]);
    expect(rows[0]?.querySelector(".ty")).toHaveTextContent("tool.call");
    expect(rows[0]?.querySelector(".msg")).toHaveTextContent('Read · {"file_path": "a.md"}');
    expect(rows[0]?.querySelector(".ts")?.textContent).toMatch(/^\d\d:\d\d:\d\d\.250$/);
    expect(rows[2]?.querySelector(".msg")).toHaveTextContent("WARN · artifact-critic · 2 findings · advisory");
    expect(rows[3]?.querySelector(".msg")).toHaveTextContent("docs/b.md:13 · Mechanism mismatch.");
    expect(rows[6]?.querySelector(".msg")).toHaveTextContent("status=cancelled");
  });

  it("follows the tail when the reader is at the bottom", () => {
    const { rerender } = render(<LogStream lines={sample.slice(0, 2)} label="log" />);
    const log = screen.getByRole("log");
    setScroll(log, { scrollTop: 600, clientHeight: 380, scrollHeight: 1000 });
    log.dispatchEvent(new Event("scroll"));
    Object.defineProperty(log, "scrollHeight", { configurable: true, value: 1200 });
    rerender(<LogStream lines={sample.slice(0, 3)} label="log" />);
    expect(log.scrollTop).toBe(1200);
  });

  it("does not yank the reader down after they scroll up", () => {
    const { rerender } = render(<LogStream lines={sample.slice(0, 2)} label="log" />);
    const log = screen.getByRole("log");
    setScroll(log, { scrollTop: 100, clientHeight: 380, scrollHeight: 1000 });
    log.dispatchEvent(new Event("scroll"));
    Object.defineProperty(log, "scrollHeight", { configurable: true, value: 1200 });
    rerender(<LogStream lines={sample.slice(0, 3)} label="log" />);
    expect(log.scrollTop).toBe(100);
  });

  it("fades in only lines appended after mount, and none under reduced motion", () => {
    const { rerender, unmount } = render(<LogStream lines={sample.slice(0, 1)} label="log" />);
    rerender(<LogStream lines={sample.slice(0, 2)} label="log" />);
    let rows = [...screen.getByRole("log").querySelectorAll(".log-line")];
    expect(rows[0]).not.toHaveClass("is-new");
    expect(rows[1]).toHaveClass("is-new");
    unmount();

    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    const second = render(<LogStream lines={sample.slice(0, 1)} label="log" />);
    second.rerender(<LogStream lines={sample.slice(0, 2)} label="log" />);
    rows = [...screen.getByRole("log").querySelectorAll(".log-line")];
    expect(rows.some((r) => r.classList.contains("is-new"))).toBe(false);
  });
});

describe("isNearBottom", () => {
  it("treats the last 30 px as the bottom", () => {
    expect(isNearBottom({ scrollTop: 600, clientHeight: 380, scrollHeight: 1000 })).toBe(true);
    expect(isNearBottom({ scrollTop: 591, clientHeight: 380, scrollHeight: 1000 })).toBe(true);
    expect(isNearBottom({ scrollTop: 100, clientHeight: 380, scrollHeight: 1000 })).toBe(false);
  });
});
