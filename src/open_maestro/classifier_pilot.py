"""Two-arm ground-truth pilot for the pre-blueprint classifier (MAE-322, slice C3).

Why: the ratified plan (docs/build-plan-pre-blueprint-classifier.md, X-C4) gates
every wiring slice on MEASURED precision, cost, and wall-clock over two
ground-truth features — never on a vendor's calibration claim. This harness
runs the intake schema over each feature's artifacts (DN-C5 paths), scores the
candidates against the completed registers, and writes the go/no-go report
that opens (or keeps shut) the wiring gate.
What: ground truth quoted from the registers, deterministic statement matching,
per-kind precision/recall, the >=0.9-band reliability, cost from the capability
registry's billed rates, wall-clock, the arm-1-vs-arm-2 comparison when arm 2
is accessible, and the per-arm go/no-go with the wiring-gate decision.
Lineage (DN-C5): both features ran under playbooks whose origin was
M3BudgetUpload-shaped; the pilot claim is a RELATIVE precision signal, and
wired prompts still need the standalone DN-C5 hold-out before enablement.
Test: tests/test_classifier_pilot.py pins the harness end-to-end on a fixture
with stubbed providers on both arms.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from open_maestro.classifier import (
    ClassificationError,
    ClassifierSettings,
    ClassifyProvider,
    IntakeItem,
    OpenAIClassifyProvider,
    route_confidence,
    run_classification,
    segment_markdown,
)
from open_maestro.timeutil import iso_z

# X-C4 bounds.
BAND_PRECISION_MIN = 0.85
COST_PER_INTAKE_MAX_USD = 0.05
WALL_CLOCK_P50_MAX_S = 600.0
BAND_DEFAULT_HIGH = 0.9
BAND_DEFAULT_LOW = 0.6
# Statement matching: deterministic token Jaccard; a candidate "finds" a
# ground-truth row at or above this similarity with agreeing target.
MATCH_THRESHOLD = 0.30

M3B_ROOT = Path("/Users/jj/projects/M3BudgetUpload")
PMS2DR_ROOT = Path("/Users/jj/projects/M3RFP/PMS2DR")


@dataclass(frozen=True)
class GroundTruthRow:
    """One expected finding, quoted from the feature's registers."""

    id: str
    target: str  # ledger | rr | oq
    kind: str  # ledger category; "" for non-ledger rows
    statement: str
    source: str


@dataclass(frozen=True)
class FeatureSpec:
    key: str
    name: str
    root: Path
    artifacts: tuple[Path, ...]  # relative to root; the DN-C5 path list
    ground_truth: tuple[GroundTruthRow, ...]
    lineage: str


M3BUDGETUPLOAD = FeatureSpec(
    key="m3budgetupload",
    name="M3BudgetUpload (Create Financial Plan From Import)",
    root=M3B_ROOT,
    artifacts=(
        Path("requirements/PRD-create-financial-plan-from-import.md"),
        Path("docs/intake/synthesis-2026-06-09.md"),
    ),
    ground_truth=(
        # §5 Risk Register (rr rows carry no kind per DN-C4).
        GroundTruthRow(
            "M3B-R1",
            "rr",
            "",
            "Driver back-calculation complexity: two-pass import algorithm with topological driver back-calculation is the most technically complex piece with high correctness risk",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 1",
        ),
        GroundTruthRow(
            "M3B-R2",
            "rr",
            "",
            "Frontend-backend integration gaps: SignalR notification failure and frontend backend enum alignment across two separate repos",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 2",
        ),
        GroundTruthRow(
            "M3B-R3",
            "rr",
            "",
            "Idempotency under retry conditions: a duplicate confirmation request must not create a second plan",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 3",
        ),
        GroundTruthRow(
            "M3B-R4",
            "rr",
            "",
            "Template design correctness and user confusion increases the first-upload failure rate",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 4",
        ),
        GroundTruthRow(
            "M3B-R5",
            "rr",
            "",
            "Scope creep from driver or stat account inclusion would invalidate the back-calculation design",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 5",
        ),
        GroundTruthRow(
            "M3B-R6",
            "rr",
            "",
            "Partial intermediate SignalR events could expose incomplete plan state to the user before recalculation settles",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 6",
        ),
        GroundTruthRow(
            "M3B-R7",
            "rr",
            "",
            "Two-week timeline breadth across ten engineering gaps creates release risk",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 7",
        ),
        GroundTruthRow(
            "M3B-R8",
            "rr",
            "",
            "MongoDB versus Azure SQL platform mismatch: ProfitStrategyService uses MongoDB as a per-service exception to the platform norm",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 8",
        ),
        # §6 Open Questions.
        GroundTruthRow(
            "M3B-OQ1",
            "oq",
            "",
            "Where exactly does file parsing happen — Angular client-side or backend",
            "docs/intake/synthesis-2026-06-09.md §6 OQ-1",
        ),
        GroundTruthRow(
            "M3B-OQ2",
            "oq",
            "",
            "What is the source and format of the idempotency token DataImportId",
            "docs/intake/synthesis-2026-06-09.md §6 OQ-2",
        ),
        GroundTruthRow(
            "M3B-OQ3",
            "oq",
            "",
            "Does the platform Audit Service handle FinancialPlanAuditLogs or is it a separate MongoDB collection owned by ProfitStrategyService",
            "docs/intake/synthesis-2026-06-09.md §6 OQ-3",
        ),
        GroundTruthRow(
            "M3B-OQ4",
            "oq",
            "",
            "Is there an existing DataImportId or upload session concept in ProfitStrategyService today",
            "docs/intake/synthesis-2026-06-09.md §6 OQ-4",
        ),
        GroundTruthRow(
            "M3B-OQ5",
            "oq",
            "",
            "What is the exact API endpoint ownership — ProfitStrategyService or a dedicated import controller",
            "docs/intake/synthesis-2026-06-09.md §6 OQ-5",
        ),
        GroundTruthRow(
            "M3B-OQ6",
            "oq",
            "",
            "What entity-specific variation exists in fiscal period count P12 versus P13 and what is the source of truth",
            "docs/intake/synthesis-2026-06-09.md §6 OQ-6",
        ),
        GroundTruthRow(
            "M3B-OQ7",
            "oq",
            "",
            "What does partial upload behavior look like and should the UI communicate accounts defaulted to zero",
            "docs/intake/synthesis-2026-06-09.md §6 OQ-7",
        ),
        GroundTruthRow(
            "M3B-OQ8",
            "oq",
            "",
            "Is Casey Harrison's Excel template design available and should it be used as the source of truth for template layout",
            "docs/intake/synthesis-2026-06-09.md §6 OQ-8",
        ),
        # Verify-X statements (the ledger candidates this feature should surface).
        GroundTruthRow(
            "M3B-V1",
            "ledger",
            "state-sync",
            "Confirm only the final FinancialPlanNotificationIntegrationEvent is published after the full recalculation so no partial plan state reaches the user",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 6 mitigation",
        ),
        GroundTruthRow(
            "M3B-V2",
            "ledger",
            "transaction",
            "Verify the all-or-nothing import guarantee: zero partial plan records on any failure",
            "docs/intake/synthesis-2026-06-09.md §2 Hard Constraints NFR-DI-1",
        ),
        GroundTruthRow(
            "M3B-V3",
            "ledger",
            "other",
            "Confirm at sprint kickoff that the team has MongoDB developer access and TenantMongoRepository registration is documented",
            "docs/intake/synthesis-2026-06-09.md §5 Risk 8 mitigation",
        ),
    ),
    lineage="M3BudgetUpload ran under the origin playbook; in-pilot ground truth (DN-C5).",
)

PMS2DR = FeatureSpec(
    key="pms2dr",
    name="PMS2DR (AI Automapping: PMS to Daily Report Mapping)",
    root=PMS2DR_ROOT,
    artifacts=(
        Path("Requirements/PRD-ai-automapping-pms-to-daily-report-v1.6.md"),
        Path("docs/intake/synthesis-2026-09-17.md"),
        Path("docs/intake/risk-register.md"),
        Path("docs/intake/reuse-assessment.md"),
        Path("docs/intake/artifact-consistency-review.md"),
        Path("docs/intake/epics.md"),
    ),
    ground_truth=(
        # risk-register.md §3 summary view (statuses vary; every row is a
        # register row the classifier could surface — resolved rows match too).
        GroundTruthRow(
            "RR-01",
            "rr",
            "",
            "Contract version 1 residuals: PRD section 9.2 documentation fixes, contract-version header enforcement, and the never-mapped-code flag",
            "docs/intake/risk-register.md §3 RR-01",
        ),
        GroundTruthRow(
            "RR-02",
            "rr",
            "",
            "Mock service slips past Sprint 1 start, blocking all AI-dependent outsourced work",
            "docs/intake/risk-register.md §3 RR-02",
        ),
        GroundTruthRow(
            "RR-03",
            "rr",
            "",
            "Mock and live behavioral divergence produces parity defects that pass acceptance and fail in production",
            "docs/intake/risk-register.md §3 RR-03",
        ),
        GroundTruthRow(
            "RR-04",
            "rr",
            "",
            "Volume ceiling answered at 1500 codes but sizing work remains to hit the 10 second P95 target",
            "docs/intake/risk-register.md §3 RR-04",
        ),
        GroundTruthRow(
            "RR-05",
            "rr",
            "",
            "Feature-toggle implementation on AppConfiguration is net-new implementation work in Sprint 1 scope",
            "docs/intake/risk-register.md §3 RR-05",
        ),
        GroundTruthRow(
            "RR-06",
            "rr",
            "",
            "OQ-03 feature-toggle scope: permission and subscription-based control with a pipeline variable",
            "docs/intake/risk-register.md §3 RR-06",
        ),
        GroundTruthRow(
            "RR-07",
            "rr",
            "",
            "A late-arriving AI response overwrites user input, violating the no-overwrite guarantee",
            "docs/intake/risk-register.md §3 RR-07",
        ),
        GroundTruthRow(
            "RR-08",
            "rr",
            "",
            "Save-path atomicity and the duplicate-validation gap on the mapping save route",
            "docs/intake/risk-register.md §3 RR-08",
        ),
        GroundTruthRow(
            "RR-09",
            "rr",
            "",
            "Training record diverges from what the user actually saw, training the model on the wrong signal",
            "docs/intake/risk-register.md §3 RR-09",
        ),
        GroundTruthRow(
            "RR-10",
            "rr",
            "",
            "Audit action misclassification across Assigned Edited and Skipped corrupts the controls audit trail",
            "docs/intake/risk-register.md §3 RR-10",
        ),
        GroundTruthRow(
            "RR-11",
            "rr",
            "",
            "Change history view has no proven data source among the existing audit-log services",
            "docs/intake/risk-register.md §3 RR-11",
        ),
        GroundTruthRow(
            "RR-12",
            "rr",
            "",
            "Regression in existing Daily Revenue workflows from removing the Validate and Balance entry point",
            "docs/intake/risk-register.md §3 RR-12",
        ),
        GroundTruthRow(
            "RR-13",
            "rr",
            "",
            "Drawer-to-modal conversion exceeds a pure relocation and may require a bespoke unsaved-changes path",
            "docs/intake/risk-register.md §3 RR-13",
        ),
        GroundTruthRow(
            "RR-14",
            "rr",
            "",
            "Training-record delivery mechanism and cadence to M3 DnA",
            "docs/intake/risk-register.md §3 RR-14",
        ),
        GroundTruthRow(
            "RR-15",
            "rr",
            "",
            "The UI mockup is a one-page image-based PDF with no extractable text layer and cannot be machine-reviewed",
            "docs/intake/risk-register.md §3 RR-15",
        ),
        GroundTruthRow(
            "RR-16",
            "rr",
            "",
            "Reuse assessment artifact was missing from the intake bundle",
            "docs/intake/risk-register.md §3 RR-16",
        ),
        GroundTruthRow(
            "RR-17",
            "rr",
            "",
            "Confidence scale mismatch between the COA precedent at 0-1 and the PMS contract at 0-100",
            "docs/intake/risk-register.md §3 RR-17",
        ),
        GroundTruthRow(
            "RR-18",
            "rr",
            "",
            "Default roles may lack the Reload permission causing a 403 on the raw-data GET",
            "docs/intake/risk-register.md §3 RR-18",
        ),
        GroundTruthRow(
            "RR-19",
            "rr",
            "",
            "Reload-only toggle propagation needs Product sign-off on the TTL-bounded behavior",
            "docs/intake/risk-register.md §3 RR-19",
        ),
        GroundTruthRow(
            "RR-20",
            "rr",
            "",
            "Prototype confidence bands conflict with the ratified FR-12 fixed bands including both hex values",
            "docs/intake/risk-register.md §3 RR-20",
        ),
        GroundTruthRow(
            "RR-21",
            "rr",
            "",
            "Prototype copy fidelity: unverified exact-copy strings and leftover COA copy in the prototype",
            "docs/intake/risk-register.md §3 RR-21",
        ),
        # synthesis §4 open questions.
        GroundTruthRow(
            "OQ-01",
            "oq",
            "",
            "Mechanism and cadence for delivering training records to M3 DnA",
            "docs/intake/synthesis-2026-09-17.md §4 OQ-01",
        ),
        GroundTruthRow(
            "OQ-02",
            "oq",
            "",
            "Where does the change history view live — inside the modal, a separate modal, or on the page",
            "docs/intake/synthesis-2026-09-17.md §4 OQ-02",
        ),
        GroundTruthRow(
            "OQ-03",
            "oq",
            "",
            "Feature toggle scope: system-wide, per customer, or per entity",
            "docs/intake/synthesis-2026-09-17.md §4 OQ-03",
        ),
        GroundTruthRow(
            "OQ-04",
            "oq",
            "",
            "Maximum expected unmapped code count per Daily Report date, especially new-entity onboarding",
            "docs/intake/synthesis-2026-09-17.md §4 OQ-04",
        ),
        GroundTruthRow(
            "OQ-05",
            "oq",
            "",
            "Should the AI endpoint receive already-mapped codes for context, or strictly unmapped-only",
            "docs/intake/synthesis-2026-09-17.md §4 OQ-05",
        ),
        GroundTruthRow(
            "OQ-D1",
            "oq",
            "",
            "Contract version 1 must be ratified by both teams before Sprint 1: who ratifies and by when",
            "docs/intake/synthesis-2026-09-17.md §4 derived",
        ),
        # Verify-X statements the registers themselves carry.
        GroundTruthRow(
            "PMS-V1",
            "ledger",
            "transaction",
            "Verify the existing PUT EntityLineItemMapping route is atomic; if it is row-by-row the all-or-nothing guarantee needs a new transactional path",
            "docs/intake/synthesis-2026-09-17.md §5 + risk-register RR-08",
        ),
        GroundTruthRow(
            "PMS-V2",
            "ledger",
            "contract",
            "Runtime role verification for the raw-data GET permission remains a separate pre-release check",
            "docs/intake/risk-register.md RR-18 residual",
        ),
        GroundTruthRow(
            "PMS-V3",
            "ledger",
            "other",
            "Enumerate which other PMS mapping screens write mapping audit records today and whether their formats match the FR-30 fields",
            "docs/intake/synthesis-2026-09-17.md §5 FR-34",
        ),
    ),
    lineage="PMS2DR is M3-accepted (December 2026, pre-release), frozen at acceptance; second in-pilot ground truth (DN-C5).",
)

FEATURES = (M3BUDGETUPLOAD, PMS2DR)


@dataclass
class ClassifiedItem:
    item: IntakeItem
    anchor: str
    route: str


@dataclass
class ArmFeatureResult:
    arm: str
    feature: str
    error: str = ""
    items: list[ClassifiedItem] = field(default_factory=list)
    none_count: int = 0  # v0.3.1: segments the provider abstained on (target none)
    usage: dict[str, int] = field(
        default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0}
    )
    duration_s: float = 0.0
    cost_usd: float | None = None
    segments: int = 0
    # metrics
    band_total: int = 0
    band_correct: int = 0
    ledger_band_total: int = 0
    ledger_band_correct: int = 0
    precision_per_kind: dict[str, tuple[int, int]] = field(
        default_factory=dict
    )  # kind -> (correct, total)
    recall_per_kind: dict[str, tuple[int, int]] = field(
        default_factory=dict
    )  # kind -> (found, total)
    target_confusion: dict[str, dict[str, int]] = field(
        default_factory=dict
    )  # actual -> predicted -> n
    kind_confusion: dict[str, dict[str, int]] = field(
        default_factory=dict
    )  # actual -> predicted -> n
    band_mean_confidence: float = 0.0
    found_gt: set[str] = field(default_factory=set)

    @property
    def band_precision(self) -> float | None:
        if not self.band_total:
            return None
        return self.band_correct / self.band_total

    @property
    def ledger_band_precision(self) -> float | None:
        if not self.ledger_band_total:
            return None
        return self.ledger_band_correct / self.ledger_band_total


@dataclass
class PilotReport:
    results: list[ArmFeatureResult]
    arm2_status: str
    arm2_reason: str
    generated_at: str
    report_path: Path | None = None
    features: tuple[FeatureSpec, ...] = FEATURES

    def results_for(self, arm: str) -> list[ArmFeatureResult]:
        return [r for r in self.results if r.arm == arm]


_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "must",
        "should",
        "what",
        "does",
        "from",
        "into",
        "per",
        "are",
        "was",
        "were",
        "been",
        "have",
        "has",
        "had",
        "not",
        "but",
        "can",
        "will",
        "would",
        "could",
        "when",
        "where",
        "which",
        "who",
        "how",
        "why",
        "all",
        "any",
        "each",
        "only",
        "still",
        "today",
        "existing",
        "need",
        "needs",
        "work",
        "works",
    }
)


def _tokens(text: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-z0-9]+", text.lower())
        if len(word) > 2 and word not in _STOPWORDS
    }


def statement_similarity(a: str, b: str) -> float:
    """Deterministic token-Jaccard with containment shortcut."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    if ta <= tb or tb <= ta:
        return 1.0
    return len(ta & tb) / len(ta | tb)


def best_match(
    statement: str, rows: tuple[GroundTruthRow, ...]
) -> tuple[GroundTruthRow | None, float]:
    best: GroundTruthRow | None = None
    best_score = 0.0
    for row in rows:
        score = statement_similarity(statement, row.statement)
        if score > best_score:
            best, best_score = row, score
    if best is not None and best_score >= MATCH_THRESHOLD:
        return best, best_score
    return None, best_score


def _feature_segments(feature: FeatureSpec) -> list[Any]:
    segments: list[Any] = []
    for rel in feature.artifacts:
        path = feature.root / rel
        text = path.read_text(encoding="utf-8")
        segments.extend(segment_markdown(rel, text))
    return segments


def _arm_cost(arm: str, provider: ClassifyProvider, usage: dict[str, int]) -> float | None:
    """USD cost from the capability registry's billed rates; None when unknown."""
    if not isinstance(provider, OpenAIClassifyProvider):
        return None
    from open_maestro.config.capabilities import CapabilityRegistry

    registry, _ = CapabilityRegistry.load_checked()
    resolved = provider.resolved_model
    entry = registry.model_for_identifier("openai-sdk", resolved or "") if resolved else None
    caps = entry.capabilities if entry is not None else None
    if caps is None or (
        caps.price_input_per_million is None and caps.price_output_per_million is None
    ):
        return None
    cost = 0.0
    if caps.price_input_per_million is not None:
        cost += usage["prompt_tokens"] / 1_000_000 * caps.price_input_per_million
    if caps.price_output_per_million is not None:
        cost += usage["completion_tokens"] / 1_000_000 * caps.price_output_per_million
    return round(cost, 6)


def run_arm_over_feature(
    arm: str, provider: ClassifyProvider, feature: FeatureSpec
) -> ArmFeatureResult:
    """Classify one feature's artifacts and score against its ground truth."""
    result = ArmFeatureResult(arm=arm, feature=feature.key)
    segments = _feature_segments(feature)
    result.segments = len(segments)
    items = [f"Anchor: {s.anchor}\n\n{s.body}" for s in segments]
    try:
        validated = run_classification(provider, IntakeItem, items)
    except ClassificationError as exc:
        result.error = str(exc)
        return result
    classified = [
        item.model_copy(update={"anchor": item.anchor or segment.anchor})
        for item, segment in zip(validated, segments, strict=True)
    ]
    # v0.3.1: band precision and all scoring are computed over candidates
    # only — classify-time `none` results are filtered before scoring (X-C4).
    candidates = [item for item in classified if item.target != "none"]
    result.none_count = len(classified) - len(candidates)
    result.items = [
        ClassifiedItem(
            item=item,
            anchor=item.anchor,
            route=route_confidence(item.confidence, PILOT_SETTINGS),
        )
        for item in candidates
    ]
    result.usage = dict(getattr(provider, "last_usage", result.usage))
    result.duration_s = float(getattr(provider, "last_duration_s", 0.0))
    result.cost_usd = _arm_cost(arm, provider, result.usage)
    if result.cost_usd is None:
        # Non-registry arms that meter their own cost (clef input tokens).
        result.cost_usd = getattr(provider, "last_cost_usd", None)
    _score(result, feature)
    return result


# Routing is scored against the DN-C2 defaults — the pilot measures the defaults.
PILOT_SETTINGS = ClassifierSettings()


def _score(result: ArmFeatureResult, feature: FeatureSpec) -> None:
    rows = feature.ground_truth
    found: set[str] = set()
    kind_stats: dict[str, list[int]] = {}
    target_confusion: dict[str, dict[str, int]] = {}
    kind_confusion: dict[str, dict[str, int]] = {}
    band_total = band_correct = 0
    ledger_band_total = ledger_band_correct = 0
    band_conf_sum = 0.0

    for classified in result.items:
        item = classified.item
        row, _ = best_match(item.statement, rows)
        in_band = item.confidence >= BAND_DEFAULT_HIGH
        if in_band:
            band_total += 1
            band_conf_sum += item.confidence
        if item.target == "ledger":
            stats = kind_stats.setdefault(item.kind, [0, 0])
            stats[1] += 1
            if in_band:
                ledger_band_total += 1
        correct = False
        if row is not None:
            actual_target = row.target
            target_confusion.setdefault(actual_target, {}).setdefault(item.target, 0)
            target_confusion[actual_target][item.target] += 1
            if item.target == row.target:
                found.add(row.id)
                correct = True
                if item.target == "ledger":
                    actual_kind = row.kind
                    kind_confusion.setdefault(actual_kind, {}).setdefault(item.kind, 0)
                    kind_confusion[actual_kind][item.kind] += 1
                    if item.kind != row.kind:
                        correct = False
        if correct and in_band:
            band_correct += 1
        if item.target == "ledger":
            stats = kind_stats[item.kind]
            if correct:
                stats[0] += 1
            if in_band and item.target == "ledger" and correct:
                ledger_band_correct += 1

    result.band_total = band_total
    result.band_correct = band_correct
    result.ledger_band_total = ledger_band_total
    result.ledger_band_correct = ledger_band_correct
    result.band_mean_confidence = band_conf_sum / band_total if band_total else 0.0
    result.precision_per_kind = {k: (v[0], v[1]) for k, v in sorted(kind_stats.items())}
    result.target_confusion = target_confusion
    result.kind_confusion = kind_confusion
    result.found_gt = found
    recall: dict[str, list[int]] = {}
    for row in rows:
        if row.target == "ledger" and row.kind:
            stats = recall.setdefault(row.kind, [0, 0])
            stats[1] += 1
            if row.id in found:
                stats[0] += 1
    result.recall_per_kind = {k: (v[0], v[1]) for k, v in sorted(recall.items())}


def go_no_go(arm_results: list[ArmFeatureResult]) -> tuple[str, list[str]]:
    """Per-arm verdict from the X-C4 bounds.

    GO: every ran feature passes (band precision >= 0.85, cost < $0.05,
    wall-clock p50 <= 10 min). ADJUST: weakest band precision in [0.70, 0.85)
    or cost overage without a precision failure — thresholds or provider
    choice move, then re-pilot. STOP: precision below 0.70, or the arm could
    not run at all.

    v0.3.1: with the abstention channel, a calibrated arm may produce zero
    >=0.9-band candidates on a feature. The precision bound is undecidable
    there (vacuously true over the empty band), recorded as such, and does
    not gate the arm; if NO ran feature has a measurable band, the arm's
    precision is undecidable and the verdict is STOP.
    """
    reasons: list[str] = []
    ran = [r for r in arm_results if not r.error]
    if not ran:
        return "STOP", ["the arm produced no measurable result on any feature"]
    measurable = [r for r in ran if r.band_total > 0]
    if not measurable:
        return "STOP", reasons + [
            "no >=0.9-band candidates on any feature — band precision undecidable"
        ]
    worst_precision = 1.0
    for r in ran:
        label = f"{r.feature}: "
        if r.band_total == 0:
            reasons.append(
                label + "no candidates in the >=0.9 band — precision undecidable (vacuous)"
            )
            continue
        precision = r.band_precision
        worst_precision = min(worst_precision, precision)  # type: ignore[arg-type]
        cost_text = f"cost ${r.cost_usd:.4f}" if r.cost_usd is not None else "cost n/a"
        reasons.append(
            f"{label}band precision {precision:.2f} over {r.band_total} candidate(s), {cost_text}"
        )
        if r.cost_usd is not None and r.cost_usd >= COST_PER_INTAKE_MAX_USD:
            reasons.append(label + f"cost ${r.cost_usd:.4f} exceeds the $0.05 bound")
    durations = sorted(r.duration_s for r in ran)
    p50 = (
        durations[len(durations) // 2]
        if len(durations) % 2 == 1
        else (durations[len(durations) // 2 - 1] + durations[len(durations) // 2]) / 2
    )
    if p50 > WALL_CLOCK_P50_MAX_S:
        reasons.append(f"classify wall-clock p50 {p50:.0f}s exceeds the 600s bound")
    if worst_precision < 0.70:
        return "STOP", reasons
    if worst_precision < BAND_PRECISION_MIN:
        return "ADJUST", reasons
    if any("exceeds" in reason for reason in reasons):
        return "ADJUST", reasons
    return "GO", reasons


def suggested_route_high(
    arm_results: list[ArmFeatureResult], features: tuple[FeatureSpec, ...] = FEATURES
) -> float | None:
    """Lowest confidence inside the largest top-confidence set that stays >=85% correct.

    Equivalently: the highest route_high the data supports — every candidate
    at or above it is correct at least 85% of the time. None when even the
    single most confident candidate is wrong.
    """
    pairs: list[tuple[float, bool]] = []
    for r in arm_results:
        if r.error:
            continue
        rows = next(f for f in features if f.key == r.feature).ground_truth
        for classified in r.items:
            item = classified.item
            row, _ = best_match(item.statement, rows)
            correct = row is not None and item.target == row.target
            if correct and item.target == "ledger" and row is not None:
                correct = item.kind == row.kind
            pairs.append((item.confidence, correct))
    if not pairs:
        return None
    ordered = sorted(pairs, key=lambda pair: pair[0], reverse=True)
    for take in range(len(ordered), 0, -1):
        prefix = ordered[:take]
        precision = sum(ok for _, ok in prefix) / take
        if precision >= BAND_PRECISION_MIN:
            return round(min(conf for conf, _ in prefix), 2)
    return None


def _fmt_ratio(pair: tuple[int, int]) -> str:
    correct, total = pair
    return f"{correct}/{total} ({(correct / total if total else 0.0):.2f})"


def render_report(report: PilotReport) -> str:
    arms = sorted({r.arm for r in report.results})
    lines: list[str] = [
        "# Classifier pilot report — two-arm ground-truth comparison",
        "",
        f"Generated: {report.generated_at} (UTC) — MAE-322 harness, slice C3 of the pre-blueprint "
        "classifier plan; this run is the MAE-323 re-pilot of the v0.3.1 amendment (plan v0.3.6, "
        "in force 2026-01-01): arm 1 classifies with the `none` abstention target, arm 2 runs the "
        "selected `@cf/cloudflare/clef-flash` adapter, and the >=0.9 band is scored over candidates only.",
        "",
        "## Method",
        "",
        "- Intake schema `{target, kind, statement, severity, blocking, anchor, confidence}` run over each feature's DN-C5 artifacts, segmented per markdown heading.",
        f"- Statement matching: deterministic token-Jaccard (containment counts as a match) at threshold {MATCH_THRESHOLD}; a candidate counts as correct when its target agrees with the matched register row and, for `ledger` candidates, its kind agrees too. Unmatched candidates count against precision; unmatched register rows count against recall.",
        f"- Bands scored are the DN-C2 defaults (route_high {BAND_DEFAULT_HIGH}, route_low {BAND_DEFAULT_LOW}).",
        "- Cost is usage x the capability registry's billed rates for the arm's model (`None` = no price on record). Wall-clock is the classify call per feature; the p50 is the median of the per-feature durations (two features: the midpoint).",
        "- Lineage (DN-C5): both features ran under playbooks whose origin was M3BudgetUpload-shaped, so these numbers are a relative precision signal, not an absolute calibration; wiring stays inert until the standalone DN-C5 hold-out confirms.",
        "",
        "## Arms",
        "",
    ]
    if report.arm2_status == "deferred":
        lines.append(f"- Arm 2 (decision-model class member): **DEFERRED** — {report.arm2_reason}")
        lines.append(
            "- Per DN-C3 the arm-1 go/no-go is independent of arm 2; a measured arm-1-vs-arm-2 comparison is now a precondition for adopting any arm-2 provider later."
        )
    for arm in arms:
        lines.append(f"- {arm}: see per-feature results below.")
    lines.append("")

    for arm in arms:
        lines.append(f"## {arm}")
        lines.append("")
        arm_results = report.results_for(arm)
        verdict, reasons = go_no_go(arm_results)
        lines.append(f"**Go/no-go: {verdict}.**")
        for reason in reasons:
            lines.append(f"- {reason}")
        suggestion = suggested_route_high(arm_results, report.features)
        if suggestion is not None and suggestion != BAND_DEFAULT_HIGH:
            lines.append(
                f"- Measured thresholds vs DN-C2 defaults: the observed candidates stay >=0.85 correct down to confidence {suggestion:.2f}; the default route_high 0.9 "
                + (
                    "is conservative."
                    if suggestion < BAND_DEFAULT_HIGH
                    else "is looser than the data supports."
                )
            )
        lines.append("")
        for r in arm_results:
            lines.append(f"### {r.feature}")
            lines.append("")
            if r.error:
                lines.append(f"ERROR: {r.error}")
                lines.append("")
                continue
            lines.append(
                f"- segments classified: {r.segments}; candidates: {len(r.items)}; "
                f"abstained (none): {r.none_count}"
            )
            usage_line = (
                f"- usage: {r.usage['prompt_tokens']} prompt / "
                f"{r.usage['completion_tokens']} completion tokens; "
            )
            usage_line += (
                f"cost: ${r.cost_usd:.4f}"
                if r.cost_usd is not None
                else "cost: n/a (no billed price on record)"
            )
            lines.append(usage_line)
            lines.append(f"- classify wall-clock: {r.duration_s:.1f}s")
            if r.band_precision is not None:
                lines.append(
                    f"- >=0.9 band precision: {r.band_precision:.2f} ({r.band_correct}/{r.band_total}); "
                    f"ledger-only band precision: "
                    + (
                        f"{r.ledger_band_precision:.2f} ({r.ledger_band_correct}/{r.ledger_band_total})"
                        if r.ledger_band_total
                        else "n/a (no ledger candidates in band)"
                    )
                )
            else:
                lines.append(
                    "- >=0.9 band precision: n/a (no candidates in band); "
                    "ledger-only band precision: n/a"
                )
            lines.append(
                f"- band mean reported confidence: {r.band_mean_confidence:.2f} "
                f"(overconfidence gap vs band precision: {r.band_mean_confidence - (r.band_precision or 0):+.2f})"
            )
            lines.append(
                f"- precision per kind: {', '.join(f'{k} {_fmt_ratio(v)}' for k, v in r.precision_per_kind.items()) or 'n/a'}"
            )
            lines.append(
                f"- recall per kind: {', '.join(f'{k} {_fmt_ratio(v)}' for k, v in r.recall_per_kind.items()) or 'n/a'}"
            )
            lines.append("- target confusion (actual -> predicted):")
            for actual, preds in sorted(r.target_confusion.items()):
                lines.append(
                    f"  - {actual}: {', '.join(f'{p}={n}' for p, n in sorted(preds.items()))}"
                )
            if r.kind_confusion:
                lines.append("- kind confusion, ledger candidates (actual -> predicted):")
                for actual, preds in sorted(r.kind_confusion.items()):
                    lines.append(
                        f"  - {actual}: {', '.join(f'{p}={n}' for p, n in sorted(preds.items()))}"
                    )
            lines.append("")
    lines.append("## Wiring-gate decision (X-C4)")
    lines.append("")
    go_arms = [arm for arm in arms if go_no_go(report.results_for(arm))[0] == "GO"]
    if go_arms:
        lines.append(
            "The wiring gate OPENS: "
            + ", ".join(go_arms)
            + " passed every bound. Wiring (slices C2/C4) may proceed on the GO arm(s) only, landing as inert drafts; enablement still requires the standalone DN-C5 hold-out run."
        )
    else:
        lines.append(
            "The wiring gate stays SHUT: no arm passed every bound. Slices C2/C4 remain unopened; the next pilot run decides."
        )
    lines.append("")
    return "\n".join(lines)


def run_pilot(
    arms: dict[str, ClassifyProvider],
    out_path: Path | None = None,
    features: tuple[FeatureSpec, ...] = FEATURES,
    arm2_status: str = "deferred",
    arm2_reason: str = "",
) -> PilotReport:
    results: list[ArmFeatureResult] = []
    for arm, provider in arms.items():
        for feature in features:
            results.append(run_arm_over_feature(arm, provider, feature))
    report = PilotReport(
        results=results,
        arm2_status=arm2_status,
        arm2_reason=arm2_reason,
        generated_at=iso_z(),
        report_path=out_path,
        features=features,
    )
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(render_report(report), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the C3 two-arm classifier pilot (MAE-322).")
    parser.add_argument(
        "--arm1-model",
        default="deepseek-flash",
        help="Capability-registry model for arm 1 (default: deepseek-flash)",
    )
    parser.add_argument(
        "--arm2",
        default="none",
        choices=["none", "systemone", "clef"],
        help="Arm 2 provider; 'none' records arm 2 deferred (DN-C3 fallback)",
    )
    parser.add_argument(
        "--arm2-base-url", default=None, help="Base URL of the arm-2 systemone member"
    )
    parser.add_argument(
        "--arm2-api-key-env",
        default=None,
        help="Env var holding the arm-2 API key (clef arm: defaults to CF_API_KEY)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Report output path (default: docs/qa/classifier-pilot-<date>.md)",
    )
    args = parser.parse_args(argv)

    from open_maestro.classifier import (
        ClefClassifyProvider,
        SystemOneClassifyProvider,
        build_classify_provider,
    )

    arms: dict[str, ClassifyProvider] = {}
    arm2_status, arm2_reason = "deferred", ""

    arm1 = build_classify_provider(args.arm1_model)
    if not isinstance(arm1, OpenAIClassifyProvider) or not arm1._runtime.is_available():
        arm2_reason = (
            f"arm 1 provider unavailable: set the credential for model '{args.arm1_model}' "
            "or pick a model with a configured endpoint"
        )
        print(f"Error: {arm2_reason}", file=sys.stderr)
        return 2
    arms[f"arm 1 ({args.arm1_model} via openai-sdk strict structured outputs)"] = arm1

    if args.arm2 == "systemone":
        api_key = ""
        if args.arm2_api_key_env:
            import os

            api_key = os.environ.get(args.arm2_api_key_env, "")
        if not args.arm2_base_url or not api_key:
            print(
                "Error: --arm2 systemone requires --arm2-base-url and --arm2-api-key-env",
                file=sys.stderr,
            )
            return 2
        arms["arm 2 (decision-model class member via /v1/systemone adapter)"] = (
            SystemOneClassifyProvider(args.arm2_base_url, api_key)
        )
        arm2_status = "ran"
    elif args.arm2 == "clef":
        import os

        account = os.environ.get("CF_ACCOUNT_ID", "")
        email = os.environ.get("CF_EMAIL", "")
        key_env = args.arm2_api_key_env or "CF_API_KEY"
        api_key = os.environ.get(key_env, "")
        if not (account and email and api_key):
            print(
                "Error: --arm2 clef requires CF_ACCOUNT_ID, CF_EMAIL and "
                f"{key_env} set in the environment",
                file=sys.stderr,
            )
            return 2
        arms["arm 2 (@cf/cloudflare/clef-flash on Workers AI)"] = ClefClassifyProvider(
            account, email, api_key
        )
        arm2_status = "ran"
    else:
        arm2_reason = (
            "no decision-model class member is accessible from this environment at C3 start "
            "(DN-C3 selection order checked: Clef-Flash on Workers AI needs a Cloudflare token — none set; "
            "Clef-Flash self-host has no Ollama library image; pplx-decider via OpenRouter needs "
            "OPENROUTER_API_KEY — not set; Laya self-host not provisioned; Jev hosted requires a "
            "trial signup). Adapter built and recorded-stub tested; a measured arm-2 run is a "
            "precondition for adopting any arm-2 provider later."
        )

    today = date.today().isoformat()
    out_path = Path(args.out) if args.out else Path(f"docs/qa/classifier-pilot-{today}.md")
    report = run_pilot(arms, out_path=out_path, arm2_status=arm2_status, arm2_reason=arm2_reason)
    for arm in arms:
        verdict, _ = go_no_go(report.results_for(arm))
        print(f"{arm}: go/no-go = {verdict}")
    print(f"report: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
