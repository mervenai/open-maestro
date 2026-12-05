import { describe, expect, it } from "vitest";
import { catalogOf, NO_CONSOLE_DEFAULT } from "../api/normalize";
import type { ConsoleDefault, ModelInfo, Prompt, TurnPreview } from "../api/runTypes";
import {
  atLeast,
  chainDefault,
  costTierLabel,
  enforcedPin,
  partialUsageReason,
  previewLine,
  resolvedTarget,
  shownUsage,
} from "./runs";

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
const pinned: ConsoleDefault = { ...NO_CONSOLE_DEFAULT, runtime: "claude-cli", model: "claude-haiku" };

describe("chainDefault (MAE-201)", () => {
  it("is off for read-only prompts and the console default otherwise", () => {
    expect(chainDefault({ readOnly: true } as Prompt, pinned)).toBe(false);
    expect(chainDefault({ readOnly: false } as Prompt, pinned)).toBe(true);
    expect(chainDefault(null, { ...pinned, chain: false })).toBe(false);
  });

  it("defaults to on for an older server without default.chain", () => {
    expect(catalogOf({ models: [], default: { runtime: "claude-cli", model: null } }).consoleDefault).toEqual({ ...NO_CONSOLE_DEFAULT, runtime: "claude-cli" });
    expect(catalogOf({ models: [], default: { runtime: null, model: null, chain: false } }).consoleDefault.chain).toBe(false);
  });
});

describe("enforcedPin (MAE-191)", () => {
  it("is the picked model, else the console pins, else nothing", () => {
    expect(enforcedPin(haiku, NO_CONSOLE_DEFAULT)).toEqual({ runtime: "claude-cli", model: "claude-haiku" });
    expect(enforcedPin(null, pinned)).toEqual({ runtime: "claude-cli", model: "claude-haiku" });
    expect(enforcedPin(null, { ...NO_CONSOLE_DEFAULT, model: "claude-haiku" }, [haiku])).toEqual({ runtime: "claude-cli", model: "claude-haiku" });
    expect(enforcedPin(null, NO_CONSOLE_DEFAULT)).toEqual({ runtime: null, model: null });
  });
});

describe("turn preview copy (e2.1 S1, MAE-199/201/214)", () => {
  const step = (agent: string, role: TurnPreview["steps"][number]["role"]) => ({ agent, role, runtime: "claude-cli", model: null });
  const base: TurnPreview = { mode: "single", chain: false, chain_forced_off: false, chain_forced_reason: null, steps: [step("documentation", "single")], planner_estimate: null, expected: false };

  it("names the hand-off writer, the single agent and the planner's last cost", () => {
    expect(previewLine({ ...base, mode: "handoff", steps: [step("research", "research"), step("data-engineer", "writer")] })).toBe("research → writer hand-off (data-engineer)");
    expect(previewLine(base)).toBe("one agent: documentation");
    const chain: TurnPreview = { ...base, mode: "chain", chain: true, steps: [] };
    expect(previewLine({ ...chain, planner_estimate: 0.0123 })).toBe(
      "chain: steps chosen by the planner when the run starts; planner cost ≈ $0.01 (last chained run)",
    );
    expect(previewLine(chain)).toMatch(/planner cost unknown \(last chained run\)$/);
    expect(previewLine({ ...chain, planner_estimate: 0 })).toMatch(/planner cost ≈ \$0\.00 /);
    expect(previewLine({ ...chain, planner_estimate: 0.001 })).toMatch(/planner cost < \$0\.01 /);
  });

  it("rates the picked model, else the console default, else the router", () => {
    expect(costTierLabel(haiku, NO_CONSOLE_DEFAULT)).toBe("fast · cost_level low");
    expect(costTierLabel(null, { ...NO_CONSOLE_DEFAULT, cost_tier: { tier: "scripted", cost_level: "none" } })).toBe("scripted · cost_level none");
    expect(costTierLabel(null, NO_CONSOLE_DEFAULT)).toBe("set per task by the router");
  });

  it("resolves {date} in the artifact target, preferring the server's rendered line", () => {
    const today = new Date(2026, 11, 6);
    expect(resolvedTarget({ target: "docs/plan-{date}.md", text: "Plan it.\nWrite the output to docs/plan-2026-12-05.md.\n" }, today)).toBe("docs/plan-2026-12-05.md");
    expect(resolvedTarget({ target: "docs/plan-{{date}}.md", text: null }, today)).toBe("docs/plan-2026-12-06.md");
    expect(resolvedTarget({ target: null, text: "x" }, today)).toBeNull();
  });
});
