import { ApiError } from "../api/client";
import type { Artifact, Blocker, Epic, Milestone, MilestonePlan, RegistryProject, Summary } from "../api/types";

export interface NormalizedSummary {
  overallPct: number;
  currentRef: string | null;
  nextRef: string | null;
  activeBlockers: Blocker[];
  clientReady: boolean;
}

/**
 * Why: the Slice A brief names summary fields `overall_pct` /
 * `current_milestone` / `next_milestone`, while `models.py` and build plan
 * §4.2 use `overall_completion` / `current_milestone_ids` /
 * `next_milestone_ids`. The UI must render whichever the backend ships.
 * What: maps either spelling to one camelCase shape; contract names win.
 * Test: both spellings yield the same NormalizedSummary; missing → 0/null.
 */
export function normalizeSummary(s: Summary): NormalizedSummary {
  return {
    overallPct: s.overall_pct ?? s.overall_completion ?? 0,
    currentRef: s.current_milestone ?? s.current_milestone_ids?.[0] ?? null,
    nextRef: s.next_milestone ?? s.next_milestone_ids?.[0] ?? null,
    activeBlockers: s.active_blockers,
    clientReady: s.client_ready,
  };
}

export interface MilestoneRef {
  epic: Epic;
  milestone: Milestone;
}

/**
 * Why: summary refs are `"<epic>/<milestone>"` (models.py) but a bare
 * milestone id is also plausible from the API.
 * What: finds the milestone by full ref, or by bare id across epics.
 * Test: "claims-intake/design-blueprint" and "build-planning" both resolve;
 * unknown or null refs return null.
 */
export function findMilestone(plan: MilestonePlan, ref: string | null | undefined): MilestoneRef | null {
  if (!ref) return null;
  const slash = ref.indexOf("/");
  const epicId = slash >= 0 ? ref.slice(0, slash) : null;
  const msId = slash >= 0 ? ref.slice(slash + 1) : ref;
  for (const epic of plan.epics) {
    if (epicId !== null && epic.id !== epicId) continue;
    const milestone = epic.milestones.find((m) => m.id === msId);
    if (milestone) return { epic, milestone };
  }
  return null;
}

const byOrder = <T extends { order: number }>(a: T, b: T): number => a.order - b.order;

function orderedPairs(plan: MilestonePlan): MilestoneRef[] {
  return [...plan.epics]
    .sort(byOrder)
    .flatMap((epic) => [...epic.milestones].sort(byOrder).map((milestone) => ({ epic, milestone })));
}

/**
 * Why: the Dashboard and the board highlight one "current" milestone.
 * What: the summary's current ref; else the first in-progress milestone; else
 * the first not completed/skipped one (by epic then milestone order).
 * Test: fixture → design-blueprint; empty summary → same via fallback; no
 * epics → null.
 */
/**
 * Why: a view that always shows one milestone (the Artifacts view) must not go
 * blank when every milestone is completed or skipped (PR #101 critique M4).
 * What: `resolveCurrent`, else the last milestone in epic and milestone order.
 * Test: milestones.test "falls back to the last milestone".
 */
export function resolveCurrentOrLast(plan: MilestonePlan): MilestoneRef | null {
  return resolveCurrent(plan) ?? orderedPairs(plan).at(-1) ?? null;
}

export function resolveCurrent(plan: MilestonePlan): MilestoneRef | null {
  const fromSummary = findMilestone(plan, normalizeSummary(plan.summary).currentRef);
  if (fromSummary) return fromSummary;
  const pairs = orderedPairs(plan);
  return (
    pairs.find((p) => p.milestone.status === "in_progress") ??
    pairs.find((p) => p.milestone.status !== "completed" && p.milestone.status !== "skipped") ??
    null
  );
}

/**
 * Why/What: the "next" milestone after the current one — the summary's ref,
 * else the first not-started milestone after the current one. With nothing in
 * progress, current falls back to the summary's next, so that ref is skipped.
 * Test: fixture → build-planning; design-blueprint completed → implementation.
 */
export function resolveNext(plan: MilestonePlan): MilestoneRef | null {
  const cur = resolveCurrent(plan);
  const fromSummary = findMilestone(plan, normalizeSummary(plan.summary).nextRef);
  if (fromSummary && fromSummary.milestone !== cur?.milestone) return fromSummary;
  const pairs = orderedPairs(plan);
  const start = cur ? pairs.findIndex((p) => p.milestone === cur.milestone) + 1 : 0;
  return pairs.slice(start).find((p) => p.milestone.status === "not_started") ?? null;
}

/**
 * Why/What: the epic the screens focus on — the current milestone's epic,
 * else the first epic by order. Test: fixture → "claims-intake".
 */
export function focusEpic(plan: MilestonePlan): Epic | null {
  return resolveCurrent(plan)?.epic ?? [...plan.epics].sort(byOrder)[0] ?? null;
}

/** Why/What: required artifacts not yet detected. Test: fixture current → blueprint glob. */
export function missingRequiredArtifacts(m: Milestone): Artifact[] {
  return m.artifacts.filter((a) => a.required && !a.detected);
}

/**
 * Why: the "Mark complete" gate must match the server's `/complete` check,
 * which reads the disk now, not the `detected` flags saved in the YAML.
 * What: the server's live `artifact_check.required_missing` when present,
 * else the required-and-undetected globs from the plan (older servers).
 * Test: with artifact_check → its list; without → missingRequiredArtifacts paths.
 */
export function requiredMissing(m: Milestone): string[] {
  return m.artifact_check?.required_missing ?? missingRequiredArtifacts(m).map((a) => a.path);
}

/**
 * Why/What: the ✓/✕ marks use the live check too: an artifact counts as
 * detected unless its glob is in `required_missing` (required) or it was not
 * flagged detected (optional). Test: covered by Milestones.test (✕ label).
 */
export function isArtifactDetected(a: Artifact, m: Milestone): boolean {
  if (m.artifact_check && a.required) return !m.artifact_check.required_missing.includes(a.path);
  return a.detected;
}

/**
 * Why: DN-e2.1-2: a completed milestone must not claim criteria nobody
 * verified; the board says how many are unticked, as the plan's note does.
 * What: "N of M exit criteria not verified" for N unticked criteria, or null
 * when every criterion is ticked or none is defined.
 * Test: milestones.test "unverifiedLine".
 */
export function unverifiedLine(m: Milestone): string | null {
  const ticked = new Set(m.exit_criteria_met);
  const criteria = new Set(m.exit_criteria); // a duplicated criterion counts once
  const unticked = [...criteria].filter((c) => !ticked.has(c)).length;
  return unticked ? `${unticked} of ${criteria.size} exit criteria not verified` : null;
}

/**
 * Why: MAE-242 / H-6: the gate links each missing artifact to the prompt that
 * writes it; S1's Launch preselects `?prompt=` within `?milestone=`.
 * What: `/launch?milestone=<epic>/<ms>&prompt=<id>` (encoded).
 * Test: GateBox.test asserts the href.
 */
export function launchHref(epicId: string, milestoneId: string, promptId: string): string {
  return `/launch?milestone=${encodeURIComponent(`${epicId}/${milestoneId}`)}&prompt=${encodeURIComponent(promptId)}`;
}

export const MUTATION_ERRORS = {
  DRIFT: "drift",
  ARTIFACT_CHECK_FAILED: "artifact_check_failed",
  REVIEW_GATE_FAILED: "review_gate_failed",
} as const;

export interface MutationProblem {
  message: string;
  items: string[];
  /** True when `force: true` would get past this refusal (the gates, not drift). */
  forceable: boolean;
}

/**
 * Why: a 409 from a board action is a reason the operator must read, not a
 * generic failure; drift and gate refusals need different next steps.
 * What: maps an error (usually `ApiError`) to a message, the listed globs or
 * problems, and whether "Force complete" applies.
 * Test: artifact 409 → forceable with the glob; drift → not forceable with a
 * reload hint; network error → its message.
 */
export function describeMutationError(err: unknown): MutationProblem {
  if (!(err instanceof Error)) return { message: String(err), items: [], forceable: false };
  const body = err instanceof ApiError ? err.body : null;
  const code = err instanceof ApiError ? err.code : null;
  const detail = typeof body?.detail === "string" ? body.detail : err.message;
  if (code === MUTATION_ERRORS.ARTIFACT_CHECK_FAILED) {
    return { message: "Required artifacts are missing.", items: body?.required_missing ?? [], forceable: true };
  }
  if (code === MUTATION_ERRORS.REVIEW_GATE_FAILED) {
    return { message: "The adversarial review gate has not passed.", items: body?.problems ?? [], forceable: true };
  }
  if (code === MUTATION_ERRORS.DRIFT) {
    return { message: "milestones.yaml changed on disk since this board loaded. Nothing was written; the board has been reloaded.", items: [], forceable: false };
  }
  return { message: detail, items: [], forceable: false };
}

/**
 * Why/What: completed vs total weight of non-skipped milestones, for the
 * "20 of 100 weight done" KPI. Test: fixture epic → {done: 20, total: 100}.
 */
export function doneWeight(milestones: Milestone[]): { done: number; total: number } {
  const active = milestones.filter((m) => m.status !== "skipped");
  return {
    done: active.filter((m) => m.status === "completed").reduce((s, m) => s + m.weight, 0),
    total: active.reduce((s, m) => s + m.weight, 0),
  };
}

/**
 * Why: the Dashboard's "N of M weight done" must agree with the overall %,
 * which the server computes over every epic (UAT qa-003 D-5 showed "3%"
 * beside "10 of 100 weight done", the weight taken from the focus epic only).
 * What: the summary's `completed_weight`/`total_weight`; for an older server
 * without them, `doneWeight` over every epic's milestones (the same set).
 * Test: Dashboard.test MAE-205 cases; milestones.test planWeight case.
 */
export function planWeight(plan: MilestonePlan): { done: number; total: number } {
  const { completed_weight: done, total_weight: total } = plan.summary;
  if (typeof done === "number" && typeof total === "number") return { done, total };
  return doneWeight(plan.epics.flatMap((e) => e.milestones));
}

export interface AwaitingItem {
  kind: "blocker" | "artifact";
  key: string;
  text: string;
  ref: string;
  detail?: string[];
}

/**
 * Why: the Dashboard's "Awaiting action" card is derived only from
 * `/api/milestones` in Slice A (Inbox questions arrive in Slice B).
 * What: one item per active blocker, then one item summarizing the current
 * milestone's missing required artifacts (if not completed).
 * Test: fixture → [blocker RR-2, "design-blueprint: 1 required artifact
 * missing"]; clean plan → [].
 */
export function awaitingItems(plan: MilestonePlan): AwaitingItem[] {
  const items: AwaitingItem[] = normalizeSummary(plan.summary).activeBlockers.map((b) => ({
    kind: "blocker",
    key: `blocker:${b.epic_id}:${b.id}`,
    text: b.description,
    ref: b.milestone_id ?? b.epic_id,
  }));
  const cur = resolveCurrent(plan);
  if (cur && cur.milestone.status !== "completed") {
    const missing = missingRequiredArtifacts(cur.milestone);
    if (missing.length > 0) {
      const noun = missing.length === 1 ? "artifact" : "artifacts";
      items.push({
        kind: "artifact",
        key: `artifact:${cur.epic.id}:${cur.milestone.id}`,
        text: `${cur.milestone.id}: ${missing.length} required ${noun} missing`,
        ref: cur.milestone.id,
        detail: missing.map((a) => a.path),
      });
    }
  }
  return items;
}

/** Why/What: "in_progress" → "in progress" for badge labels. Test: trivial. */
export function statusLabel(status: string): string {
  return status.replace(/_/g, " ");
}

/**
 * Why: the registry summary says `overall_completion` and a list of
 * `"<epic>/<milestone>"` refs; the picker shows a percentage and a readable
 * milestone name, and accepts the `overall_pct` spelling too.
 * What: `{pct, current}` where `pct` is null without a summary and `current`
 * is the first ref's milestone id as words ("design-blueprint" → "Design Blueprint").
 * Test: `{overall_completion: 26, current_milestone: ["a/design-blueprint"]}` →
 * `{pct: 26, current: "Design Blueprint"}`; null summary → `{pct: null, current: null}`.
 */
export function normalizeProjectSummary(s: RegistryProject["summary"]): { pct: number | null; current: string | null } {
  if (!s) return { pct: null, current: null };
  const raw = Array.isArray(s.current_milestone) ? s.current_milestone[0] : s.current_milestone;
  const id = raw ? raw.slice(raw.indexOf("/") + 1) : "";
  const current = id
    ? id
        .split("-")
        .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
        .join(" ")
    : null;
  return { pct: s.overall_pct ?? s.overall_completion ?? null, current };
}
