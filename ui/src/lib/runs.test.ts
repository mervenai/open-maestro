import { describe, expect, it } from "vitest";
import { catalogOf } from "../api/normalize";
import type { ConsoleDefault, ModelInfo, Prompt } from "../api/runTypes";
import { atLeast, chainDefault, enforcedPin, partialUsageReason, shownUsage } from "./runs";

describe("partial usage (MAE-236)", () => {
  it("prefixes ≥ only on a partial record with a known figure", () => {
    expect(atLeast(true, 25, "25")).toBe("≥ 25");
    expect(atLeast(true, null, "n/a")).toBe("n/a");
    expect(atLeast(false, 25, "25")).toBe("25");
  });

  it("shownUsage says the cost is unknown, not $0.00, while no call has reported one (e2.1 S2)", () => {
    const live = { tokensIn: 8420, tokensOut: 310, cost: null, partial: true };
    expect(shownUsage(undefined, live, true).cost).toBe("≥ …");
    expect(shownUsage(undefined, { ...live, cost: 0.004 }, true).cost).toBe("≥ $0.00");
    expect(shownUsage(undefined, { ...live, partial: false }, true).cost).not.toContain("≥");
  });

  it("names the reason", () => {
    expect(partialUsageReason({ usage_partial: false, status: "cancelled" })).toBeNull();
    expect(partialUsageReason({ usage_partial: true, status: "cancelled" })).toMatch(/cancelled/);
    expect(partialUsageReason({ usage_partial: true, status: "completed", subagent_models: "unknown" })).toMatch(/subagent/);
    expect(partialUsageReason({ usage_partial: true, status: "completed" })).toMatch(/baseline unknown/);
  });
});

const haiku: ModelInfo = { id: "claude-haiku", name: "Claude Haiku", runtime: "claude-cli", tier: "fast", cost_level: "low", available: true };
const pinned: ConsoleDefault = { runtime: "claude-cli", model: "claude-haiku", chain: true };

describe("chainDefault (MAE-201)", () => {
  it("is off for read-only prompts and the console default otherwise", () => {
    expect(chainDefault({ readOnly: true } as Prompt, pinned)).toBe(false);
    expect(chainDefault({ readOnly: false } as Prompt, pinned)).toBe(true);
    expect(chainDefault(null, { ...pinned, chain: false })).toBe(false);
  });

  it("defaults to on for an older server without default.chain", () => {
    expect(catalogOf({ models: [], default: { runtime: "claude-cli", model: null } }).consoleDefault).toEqual({ runtime: "claude-cli", model: null, chain: true });
    expect(catalogOf({ models: [], default: { runtime: null, model: null, chain: false } }).consoleDefault.chain).toBe(false);
  });
});

describe("enforcedPin (MAE-191)", () => {
  it("is the picked model, else the console pins, else nothing", () => {
    expect(enforcedPin(haiku, { runtime: null, model: null, chain: true })).toEqual({ runtime: "claude-cli", model: "claude-haiku" });
    expect(enforcedPin(null, pinned)).toEqual({ runtime: "claude-cli", model: "claude-haiku" });
    expect(enforcedPin(null, { runtime: null, model: "claude-haiku", chain: true }, [haiku])).toEqual({ runtime: "claude-cli", model: "claude-haiku" });
    expect(enforcedPin(null, { runtime: null, model: null, chain: true })).toEqual({ runtime: null, model: null });
  });
});
