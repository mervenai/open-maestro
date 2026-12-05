import { describe, expect, it } from "vitest";
import type { Artifact, Milestone, MilestonePlan } from "../api/types";
import { ApiError } from "../api/client";
import { fixtureMilestones } from "../test/fixtures";
import {
  awaitingItems,
  describeMutationError,
  doneWeight,
  findMilestone,
  focusEpic,
  isArtifactDetected,
  launchHref,
  missingRequiredArtifacts,
  normalizeSummary,
  planWeight,
  requiredMissing,
  resolveCurrent,
  resolveCurrentOrLast,
  resolveNext,
  unverifiedLine,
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

describe("resolveNext", () => {
  it("uses the summary ref when it differs from current", () => {
    expect(resolveNext(fixtureMilestones)?.milestone.id).toBe("build-planning");
  });

  it("skips past current when nothing is in progress (summary next == current)", () => {
    const plan = clone();
    (plan.epics[0]?.milestones[2] as Milestone).status = "completed";
    plan.summary = {
      current_milestone_ids: [],
      next_milestone_ids: ["claims-intake/build-planning"],
      active_blockers: [],
      client_ready: false,
    };
    expect(resolveCurrent(plan)?.milestone.id).toBe("build-planning");
    expect(resolveNext(plan)?.milestone.id).toBe("implementation");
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

  it("planWeight prefers the summary's weights, else spans every epic (MAE-205)", () => {
    const withSummary = { ...fixtureMilestones, summary: { ...fixtureMilestones.summary, completed_weight: 10, total_weight: 340 } };
    expect(planWeight(withSummary)).toEqual({ done: 10, total: 340 });
    expect(planWeight(fixtureMilestones)).toEqual(doneWeight(fixtureMilestones.epics.flatMap((e) => e.milestones)));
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

describe("requiredMissing / isArtifactDetected", () => {
  const blueprint = (plan: MilestonePlan): Milestone => {
    const m = plan.epics[0]?.milestones.find((x) => x.id === "design-blueprint");
    if (!m) throw new Error("fixture");
    return m;
  };
  const artifact = (m: Milestone, i: number): Artifact => {
    const a = m.artifacts[i];
    if (!a) throw new Error("fixture");
    return a;
  };

  it("falls back to the plan's detected flags without a server check", () => {
    const m = blueprint(clone());
    expect(requiredMissing(m)).toEqual(["docs/blueprint*.md"]);
    expect(isArtifactDetected(artifact(m, 0), m)).toBe(false);
  });

  it("prefers the server's live artifact_check", () => {
    const m = blueprint(clone());
    m.artifact_check = { required_missing: [], detected: ["docs/blueprint.md"], producers: {} };
    expect(requiredMissing(m)).toEqual([]);
    expect(isArtifactDetected(artifact(m, 0), m)).toBe(true);
    m.artifact_check = { required_missing: ["docs/*spec*.md"], detected: [], producers: {} };
    expect(isArtifactDetected(artifact(m, 1), m)).toBe(false);
  });
});

describe("describeMutationError", () => {
  it("makes artifact and review refusals forceable with their items", () => {
    const art = describeMutationError(new ApiError(409, { error: "artifact_check_failed", required_missing: ["a/*"] }));
    expect(art).toEqual({ message: "Required artifacts are missing.", items: ["a/*"], forceable: true });
    const review = describeMutationError(new ApiError(409, { error: "review_gate_failed", problems: ["p"] }));
    expect(review.forceable).toBe(true);
    expect(review.items).toEqual(["p"]);
  });

  it("explains drift without offering force", () => {
    const drift = describeMutationError(new ApiError(409, { error: "drift", detail: "x" }));
    expect(drift.forceable).toBe(false);
    expect(drift.message).toContain("milestones.yaml changed on disk");
  });

  it("passes other errors through", () => {
    const invalid = describeMutationError(new ApiError(422, { error: "invalid_status", detail: "Invalid status" }));
    expect(invalid.message).toBe("Invalid status");
    expect(describeMutationError(new TypeError("Failed to fetch")).message).toBe("Failed to fetch");
    expect(describeMutationError("boom").message).toBe("boom");
  });
});

describe("resolveCurrentOrLast", () => {
  it("is the current milestone while one is open", () => {
    expect(resolveCurrentOrLast(fixtureMilestones)?.milestone.id).toBe("design-blueprint");
  });

  it("falls back to the last milestone when every one is completed or skipped", () => {
    const plan = clone();
    plan.summary = { ...plan.summary, current_milestone_ids: [], next_milestone_ids: [] };
    for (const e of plan.epics) for (const m of e.milestones) m.status = m.order % 2 ? "completed" : "skipped";
    expect(resolveCurrent(plan)).toBeNull();
    const last = plan.epics.at(-1)?.milestones.reduce((a, b) => (b.order > a.order ? b : a));
    expect(resolveCurrentOrLast(plan)?.milestone.id).toBe(last?.id);
  });
});

describe("unverifiedLine (DN-e2.1-2)", () => {
  it("counts the unticked criteria; null when all are ticked or none defined", () => {
    const m = clone().epics[0]?.milestones.find((x) => x.id === "design-blueprint");
    if (!m) throw new Error("fixture");
    expect(unverifiedLine(m)).toBe("3 of 3 exit criteria not verified");
    m.exit_criteria_met = ["UX/template/spec artifacts approved"];
    expect(unverifiedLine(m)).toBe("2 of 3 exit criteria not verified");
    m.exit_criteria_met = [...m.exit_criteria];
    expect(unverifiedLine(m)).toBeNull();
    expect(unverifiedLine({ ...m, exit_criteria: [], exit_criteria_met: [] })).toBeNull();
  });
});

describe("launchHref (MAE-242, H-6)", () => {
  it("encodes the milestone ref and the prompt id", () => {
    expect(launchHref("default", "design-blueprint", "design-001")).toBe("/launch?milestone=default%2Fdesign-blueprint&prompt=design-001");
  });
});
