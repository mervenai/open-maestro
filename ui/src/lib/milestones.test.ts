import { describe, expect, it } from "vitest";
import type { Milestone, MilestonePlan } from "../api/types";
import { fixtureMilestones } from "../test/fixtures";
import {
  awaitingItems,
  doneWeight,
  findMilestone,
  focusEpic,
  missingRequiredArtifacts,
  normalizeSummary,
  resolveCurrent,
} from "./milestones";

const clone = (): MilestonePlan => structuredClone(fixtureMilestones);

describe("normalizeSummary", () => {
  it("reads the Slice A contract names", () => {
    const s = normalizeSummary(fixtureMilestones.summary);
    expect(s.overallPct).toBe(26);
    expect(s.currentRef).toBe("claims-intake/design-blueprint");
    expect(s.nextRef).toBe("claims-intake/build-planning");
    expect(s.activeBlockers).toHaveLength(1);
    expect(s.clientReady).toBe(false);
  });

  it("reads the models.py names", () => {
    const s = normalizeSummary({
      overall_completion: 61,
      current_milestone_ids: ["e/a", "e/b"],
      next_milestone_ids: ["e/c"],
      active_blockers: [],
      client_ready: true,
    });
    expect(s).toEqual({ overallPct: 61, currentRef: "e/a", nextRef: "e/c", activeBlockers: [], clientReady: true });
  });

  it("defaults missing fields", () => {
    const s = normalizeSummary({ active_blockers: [], client_ready: false });
    expect(s.overallPct).toBe(0);
    expect(s.currentRef).toBeNull();
    expect(s.nextRef).toBeNull();
  });
});

describe("findMilestone", () => {
  it("resolves epic/milestone refs and bare ids", () => {
    expect(findMilestone(fixtureMilestones, "claims-intake/design-blueprint")?.milestone.name).toBe("Design Blueprint");
    expect(findMilestone(fixtureMilestones, "build-planning")?.epic.id).toBe("claims-intake");
    expect(findMilestone(fixtureMilestones, "nope/missing")).toBeNull();
    expect(findMilestone(fixtureMilestones, null)).toBeNull();
  });
});

describe("resolveCurrent", () => {
  it("uses the summary ref when present", () => {
    expect(resolveCurrent(fixtureMilestones)?.milestone.id).toBe("design-blueprint");
  });

  it("falls back to the first in-progress, then first unfinished milestone", () => {
    const plan = clone();
    plan.summary = { active_blockers: [], client_ready: false };
    expect(resolveCurrent(plan)?.milestone.id).toBe("design-blueprint");
    const m = plan.epics[0]?.milestones[2] as Milestone;
    m.status = "not_started";
    expect(resolveCurrent(plan)?.milestone.id).toBe("design-blueprint");
  });

  it("returns null for an empty plan", () => {
    const plan = clone();
    plan.epics = [];
    plan.summary = { active_blockers: [], client_ready: false };
    expect(resolveCurrent(plan)).toBeNull();
  });
});

describe("artifacts and weights", () => {
  it("lists required, undetected artifacts", () => {
    const cur = resolveCurrent(fixtureMilestones);
    expect(cur).not.toBeNull();
    expect(missingRequiredArtifacts(cur?.milestone as Milestone).map((a) => a.path)).toEqual(["docs/blueprint*.md"]);
  });

  it("sums completed weight and total weight of the focus epic", () => {
    const epic = focusEpic(fixtureMilestones);
    expect(epic?.id).toBe("claims-intake");
    expect(doneWeight(epic?.milestones ?? [])).toEqual({ done: 20, total: 100 });
  });
});

describe("awaitingItems", () => {
  it("lists active blockers then missing artifacts of the current milestone", () => {
    const items = awaitingItems(fixtureMilestones);
    expect(items.map((i) => i.kind)).toEqual(["blocker", "artifact"]);
    expect(items[0]?.text).toBe("Client has not confirmed staging DB access");
    expect(items[0]?.ref).toBe("build-planning");
    expect(items[1]?.text).toBe("design-blueprint: 1 required artifact missing");
  });

  it("reports nothing when the plan is clean", () => {
    const plan = clone();
    plan.summary.active_blockers = [];
    for (const a of plan.epics[0]?.milestones[2]?.artifacts ?? []) a.detected = true;
    expect(awaitingItems(plan)).toEqual([]);
  });
});
