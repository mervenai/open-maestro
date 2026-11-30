import { describe, expect, it } from "vitest";
import { catalogOf } from "../api/normalize";
import type { ConsoleDefault, ModelInfo, Prompt } from "../api/runTypes";
import { chainDefault, enforcedPin } from "./runs";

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
