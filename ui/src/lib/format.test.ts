import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { elapsedSeconds, fmtClock, fmtCost, fmtDur, fmtInt, fmtStamp, fmtTs, fmtWhen, promptTitle, shortId } from "./format";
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

// setup.ts pins TZ=Pacific/Auckland: NZDT, UTC+13, in these fixtures' November/December.
describe("local time (MAE-273, DN-e2.1-3)", () => {
  it("runs in a non-UTC zone", () => {
    expect(new Date("2026-11-30T09:15:00Z").getTimezoneOffset()).toBe(-13 * 60);
  });

  it("shows a UTC Z value as local wall time, never the UTC digits", () => {
    expect(fmtStamp("2026-11-30T09:15:00Z")).toBe("2026-11-30 22:15");
    expect(fmtStamp("2026-11-30T12:00:00Z", true)).toBe("2026-12-01");
    expect(fmtStamp("2026-11-30T09:15:00+00:00")).toBe("2026-11-30 22:15");
    expect(fmtWhen("2026-11-30T09:41:00Z", new Date("2026-11-30T23:00:00"))).toBe("Today 22:41");
    expect(fmtWhen("2026-12-02T20:44:00Z", new Date("2026-12-01T12:00:00"))).toBe("Dec 3 09:44");
    expect(fmtTs("2026-11-30T09:15:07.250Z")).toBe("22:15:07.250");
  });

  it("reads a naive value as local time and rejects junk", () => {
    expect(fmtStamp("2026-11-25T10:00:00")).toBe("2026-11-25 10:00");
    expect(fmtStamp("2026-11-25T10:00:00", true)).toBe("2026-11-25");
    expect(fmtStamp("soon")).toBe("—");
    expect(fmtStamp(null)).toBe("—");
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
