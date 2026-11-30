import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { elapsedSeconds, fmtClock, fmtCost, fmtDur, fmtInt, fmtWhen, promptTitle, shortId } from "./format";
import { askBody, holderOf, isLive } from "./runs";

describe("format", () => {
  it("formats numbers, cost and durations like the preview", () => {
    expect(fmtInt(41210)).toBe("41,210");
    expect(fmtInt(null)).toBe("—");
    expect(fmtCost(0.3)).toBe("$0.30");
    expect(fmtCost(null)).toBe("n/a");
    expect(fmtClock(75)).toBe("01:15");
    expect(fmtDur(221)).toBe("3m 41s");
    expect(shortId("01JE1A9R6K2TX5HB8N3VD0QZ7K")).toBe("01JE1A9R6K2T…");
    expect(elapsedSeconds("2026-11-30T10:00:00Z", "2026-11-30T10:00:30Z")).toBe(30);
    expect(elapsedSeconds("bad")).toBe(0);
    expect(promptTitle("\n  First line\nsecond")).toBe("First line");
  });

  it("says Today for today's runs", () => {
    const now = new Date("2026-11-30T15:00:00");
    expect(fmtWhen("2026-11-30T09:41:00", now)).toBe("Today 09:41");
    expect(fmtWhen("2026-11-28T15:12:00", now)).toBe("Nov 28 15:12");
    expect(fmtWhen(null, now)).toBe("—");
  });
});

describe("runs helpers", () => {
  it("isLive covers running and queued only", () => {
    expect(isLive("running") && isLive("queued")).toBe(true);
    expect(isLive("awaiting_input") || isLive("completed")).toBe(false);
  });

  it("reads the lock holder from both 409 shapes", () => {
    const brief = new ApiError(409, { error: "run_in_progress", run_id: "01X", holder: { pid: 42, surface: "ui", started: "2026-11-30T10:00:00Z" } } as never);
    const plan = new ApiError(409, { error: "run_locked", run_id: "01X", pid: 42, surface: "ui", started: "2026-11-30T10:00:00Z" } as never);
    expect(holderOf(brief)).toEqual({ code: "run_in_progress", runId: "01X", pid: 42, surface: "ui", started: "2026-11-30T10:00:00Z" });
    expect(holderOf(plan)).toEqual({ code: "run_locked", runId: "01X", pid: 42, surface: "ui", started: "2026-11-30T10:00:00Z" });
    expect(holderOf(new ApiError(500, null))).toBeNull();
  });

  it("omits agent_id for auto routing", () => {
    expect(askBody({ text: " q ", agent: "auto", model: "", chain: true, swarm: false, dryRun: true }, null)).toEqual({ text: "q", chain: true, swarm: false, dry_run: true });
  });
});
