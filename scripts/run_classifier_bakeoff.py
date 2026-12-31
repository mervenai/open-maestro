"""Pre-build bake-off runner: clef-flash vs the production `smart` LLMs (2026-12-29).

Evaluation-only harness for docs/qa/classifier-incumbent-bakeoff-plan-2026-12-29.md.
Imports the C3 pilot's segments/ground truth/scoring from open_maestro.classifier_pilot
(the harness module is not edited) and adds three eval-only provider arms:

- D  @cf/cloudflare/clef-flash on Workers AI (one request per segment)
- L1 kimi-code/k3 via `kimi -p` (batched, prompt-embedded schema)
- L2 claude-sonnet-5-5 via `claude -p --json-schema` (batched, native schema)

Every raw call is written under tests/fixtures/classifier-bakeoff-2026-12-29/ so the
scoring re-runs offline via --replay. No product code: nothing here is imported by
the package.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from open_maestro.classifier import ClassificationError, route_confidence, run_classification
from open_maestro.classifier_pilot import (
    FEATURES,
    PILOT_SETTINGS,
    ArmFeatureResult,
    ClassifiedItem,
    FeatureSpec,
    GroundTruthRow,
    _feature_segments,
    _score,
)

AM_ROOT = Path("/Users/jj/projects/M3RFP/ActivityMonitor")
IIC_ROOT = Path("/Users/jj/projects/M3RFP/IntelInvoiceCoding")

# Amendment 2026-12-31: two more features with register-grade ground truth.
# Rows are quoted as-of each document's last-updated date (living documents,
# unlike PMS2DR's frozen-at-acceptance registers — disclosed in the plan).
ACTIVITYMONITOR = FeatureSpec(
    key="activitymonitor",
    name="ActivityMonitor (Sentry — Activity Monitoring)",
    root=AM_ROOT,
    artifacts=(
        Path("PRD/PRD-sentry-activity-monitoring.md"),
        Path("docs/intake/synthesis-2026-09-01.md"),
        Path("docs/intake/risk-register.md"),
        Path("docs/intake/reuse-assessment.md"),
        Path("docs/intake/prototype-evaluation-2026-09-19.md"),
        Path("docs/intake/epics.md"),
    ),
    ground_truth=(
        GroundTruthRow(
            "AM-R01",
            "rr",
            "",
            "#243064 audit enrichment slips or under-delivers: the AuditLog schema stores only action, message, user, date, and module codes — no before/after values, field name, or amount — and about 5 of 7 tripwires depend on the enrichment, which is not yet in code",
            "docs/intake/risk-register.md R-01",
        ),
        GroundTruthRow(
            "AM-R02",
            "rr",
            "",
            "SoD rule ships incomplete: FR-07 requires detecting create-and-approve pairs but #243064 covered updates and voids only",
            "docs/intake/risk-register.md R-02",
        ),
        GroundTruthRow(
            "AM-R03",
            "rr",
            "",
            "Reporting Hub 15-min freshness SLA infeasible: Azure SQL Data Sync is batch with a 5-minute minimum interval and known to lag under load, and no watermark or incremental bookkeeping exists",
            "docs/intake/risk-register.md R-03",
        ),
        GroundTruthRow(
            "AM-R04",
            "rr",
            "",
            "No sign-in or device signal for the New-Device rule: no login event exists anywhere on the bus and the Okta System Log is not ingested",
            "docs/intake/risk-register.md R-04",
        ),
        GroundTruthRow(
            "AM-R05",
            "rr",
            "",
            "After-hours rule timezone and DST errors produce false positives and negatives across property-local windows",
            "docs/intake/synthesis-2026-09-01.md §4 Risk 8",
        ),
        GroundTruthRow(
            "AM-R06",
            "rr",
            "",
            "Server-side authorization gaps expose audit data: UI-only gating would expose cross-tenant audit data or watch-admin controls",
            "docs/intake/risk-register.md R-06",
        ),
        GroundTruthRow(
            "AM-R07",
            "rr",
            "",
            "Alert noise and fatigue undermines the ≥75% precision target: zero-config on-by-default rules at portfolio scale risk reviewers learning to ignore alerts",
            "docs/intake/risk-register.md R-07",
        ),
        GroundTruthRow(
            "AM-R08",
            "rr",
            "",
            "Detection evaluation degrades source transactions or misses the 5-minute latency requirement at production audit event rates",
            "docs/intake/risk-register.md R-08",
        ),
        GroundTruthRow(
            "AM-R09",
            "rr",
            "",
            "Email delivery failures silently lose alerts: the existing consumer discards messages on invalid addresses, so a malformed per-property recipient list would silently black-hole alerts",
            "docs/intake/risk-register.md R-09",
        ),
        GroundTruthRow(
            "AM-R10",
            "rr",
            "",
            "Dedup and digest semantics undefined: the FR-03 dedup key and time window and the FR-13 non-Critical digest cadence are undefined in the PRD",
            "docs/intake/risk-register.md R-10",
        ),
        GroundTruthRow(
            "AM-R11",
            "rr",
            "",
            "Activity grid performance at portfolio scale: the reusable grid is client-side paginated at 25 rows and the controller returns unpaged rows",
            "docs/intake/risk-register.md R-11",
        ),
        GroundTruthRow(
            "AM-R12",
            "rr",
            "",
            "Audit data governance for the reportable dataset: retention and access policy for PII (user identity, sign-in location/device) is undefined",
            "docs/intake/risk-register.md R-12",
        ),
        GroundTruthRow(
            "AM-R13",
            "rr",
            "",
            "Large-value threshold mismatch: the PRD specifies a $1,000 flat MVP threshold while the prototype flags and displays $5,000",
            "docs/intake/risk-register.md R-13",
        ),
        GroundTruthRow(
            "AM-R14",
            "rr",
            "",
            "MVP wave split contradicts the all-7-rules Phase-1 MVP: the prototype splits the 7 detection rules into Launch and Fast-follow waves while the PRD defines all 7 rules as P0",
            "docs/intake/risk-register.md R-14",
        ),
        GroundTruthRow(
            "AM-R15",
            "rr",
            "",
            "Escalation and recipient model diverges from the PRD: the prototype assigns escalation to named admins including an external CPA while FR-17 states no role-based routing in MVP",
            "docs/intake/risk-register.md R-15",
        ),
        GroundTruthRow(
            "AM-R16",
            "rr",
            "",
            "Hosting direction conflicts with the standalone detection-engine decision: M3 Engineering Leadership directs the Sentry endpoint into the Audit Service, contradicting the pre-ratification standalone-service decision",
            "docs/intake/risk-register.md R-16",
        ),
        GroundTruthRow(
            "AM-OQ01",
            "oq",
            "",
            "Will #243064 capture Financial Plans activity, or is a separate capture path needed",
            "docs/intake/synthesis-2026-09-01.md §3 OQ-01",
        ),
        GroundTruthRow(
            "AM-OQ02",
            "oq",
            "",
            "How and when is the create action captured — #243064 covers updates and voids only, and the SoD rule needs create-and-approve pairing",
            "docs/intake/synthesis-2026-09-01.md §3 OQ-02",
        ),
        GroundTruthRow(
            "AM-OQ03",
            "oq",
            "",
            "Is the ~15-minute Reporting Hub freshness SLA achievable with Azure SQL Data Sync batch cadence at audit volume",
            "docs/intake/synthesis-2026-09-01.md §3 OQ-03",
        ),
        GroundTruthRow(
            "AM-OQ04",
            "oq",
            "",
            "Which auth signal feeds the New-Device rule, and is device or location context available",
            "docs/intake/synthesis-2026-09-01.md §3 OQ-04",
        ),
        GroundTruthRow(
            "AM-OQ05",
            "oq",
            "",
            "Where does the detection engine run — a new consumer service on AuditLogCreatedIntegrationEvent or inside AuditService — not decided in the PRD",
            "docs/intake/synthesis-2026-09-01.md §3 #5",
        ),
        GroundTruthRow(
            "AM-OQ06",
            "oq",
            "",
            "Dedup and grouping semantics: what key and time window define a repeat firing on the same record under FR-03",
            "docs/intake/synthesis-2026-09-01.md §3 OQ-06",
        ),
        GroundTruthRow(
            "AM-OQ07",
            "oq",
            "",
            "Digest policy for non-Critical emails: cadence, grouping, and recipient behavior are undefined",
            "docs/intake/synthesis-2026-09-01.md §3 OQ-07",
        ),
        GroundTruthRow(
            "AM-OQ08",
            "oq",
            "",
            "Data governance for the reportable audit dataset: retention and PII (user identity, sign-in location/device) handling in Reporting Hub",
            "docs/intake/synthesis-2026-09-01.md §3 OQ-08",
        ),
    ),
    lineage="Registers quoted as-of risk-register last update 2026-10-09 (living document — revision history in the artifact; disclosed in the plan amendment).",
)

INTELINVOICECODING = FeatureSpec(
    key="intelinvoicecoding",
    name="IntelInvoiceCoding (Intelligent Invoice Coding)",
    root=IIC_ROOT,
    artifacts=(
        Path("PRD/OriginalPRD/PRD-intelligent-invoice-coding.md"),
        Path("docs/intake/synthesis-2026-08-30.md"),
        Path("docs/intake/risk-register.md"),
        Path("docs/intake/reuse-assessment.md"),
        Path("docs/research/prototype-evaluation-2026-09-19.md"),
    ),
    ground_truth=(
        GroundTruthRow(
            "IIC-R01",
            "rr",
            "",
            "Silent-degradation regression: a visible error indicator on coding-service failure violates FR-07/NFR-R-1, the single most important reliability requirement",
            "docs/intake/risk-register.md R-01",
        ),
        GroundTruthRow(
            "IIC-R02",
            "rr",
            "",
            "Suggestion overwrites user-confirmed coding: a late-arriving suggestion response races the user and clobbers their decision, violating FR-05/NFR-DI-1",
            "docs/intake/risk-register.md R-02",
        ),
        GroundTruthRow(
            "IIC-R03",
            "rr",
            "",
            "Outcome reports lost on browser close or crash: fire-and-forget with an in-memory retry queue risks losing outcomes when the clerk closes the tab, threatening the 99% outcome-capture target",
            "docs/intake/risk-register.md R-03",
        ),
        GroundTruthRow(
            "IIC-R04",
            "rr",
            "",
            "Outcome reporting accidentally routed through M3.Events instead of the HTTP DnA endpoint required by FR-24",
            "docs/intake/risk-register.md R-04",
        ),
        GroundTruthRow(
            "IIC-R05",
            "rr",
            "",
            "Mock/live service contract drift: a behavior that works against the mock fails against the live service, violating the NFR-R-4 config-only cutover",
            "docs/intake/risk-register.md R-05",
        ),
        GroundTruthRow(
            "IIC-R06",
            "rr",
            "",
            "DnA mock endpoint not delivered before outsourced Sprint 1, collapsing the parallel-delivery model the whole plan depends on",
            "docs/intake/risk-register.md R-06",
        ),
        GroundTruthRow(
            "IIC-R07",
            "rr",
            "",
            "Contract v1 (PRD §9.2) not published and agreed between the two teams",
            "docs/intake/risk-register.md R-07",
        ),
        GroundTruthRow(
            "IIC-R08",
            "rr",
            "",
            "ng-ui consumption and hosting model unresolved — project scaffolding, CI, and dependency direction cannot start (IQ-01)",
            "docs/intake/risk-register.md R-08",
        ),
        GroundTruthRow(
            "IIC-R09",
            "rr",
            "",
            "Physical code location and ownership unresolved: new repo, new service inside M3PMS2Daily, or extensions to an existing service (IQ-02)",
            "docs/intake/risk-register.md R-09",
        ),
        GroundTruthRow(
            "IIC-R10",
            "rr",
            "",
            "Permission codes unnamed for coding edit and Central Admin: the read-only branch and the M3-admin-only gate cannot be implemented without concrete codes (IQ-03)",
            "docs/intake/risk-register.md R-10",
        ),
        GroundTruthRow(
            "IIC-R11",
            "rr",
            "",
            "Multi-segment/split-target display undecided: the display design differs materially between single-account and multi-segment/split coding targets (OQ-02)",
            "docs/intake/risk-register.md R-11",
        ),
        GroundTruthRow(
            "IIC-R12",
            "rr",
            "",
            "Global-mapping field metadata schema unfinalized, blocking the metadata-driven Central Admin form (OQ-03)",
            "docs/intake/risk-register.md R-12",
        ),
        GroundTruthRow(
            "IIC-R13",
            "rr",
            "",
            "Suggestion latency exceeds budget, making the feature effectively invisible (NFR-P-1..P-4)",
            "docs/intake/risk-register.md R-13",
        ),
        GroundTruthRow(
            "IIC-R14",
            "rr",
            "",
            "Suggestion payloads persisted in browser storage, breaching NFR-S-7",
            "docs/intake/risk-register.md R-14",
        ),
        GroundTruthRow(
            "IIC-R15",
            "rr",
            "",
            "data-automation-id gaps erode E2E and walk-me coverage as new interactive elements ship without stable IDs (FR-19, FR-42)",
            "docs/intake/risk-register.md R-15",
        ),
        GroundTruthRow(
            "IIC-R16",
            "rr",
            "",
            "Scope creep from deferred capabilities: auto-apply enablement and customer mapping admin",
            "docs/intake/risk-register.md R-16",
        ),
        GroundTruthRow(
            "IIC-R17",
            "rr",
            "",
            "Team-ownership confusion between the internal MappingService and the DnA coding service",
            "docs/intake/risk-register.md R-17",
        ),
        GroundTruthRow(
            "IIC-R18",
            "rr",
            "",
            "Prototype vision artifact: the clickable prototype models upload, OCR, and auto-code workflows that exist nowhere in FR-01..FR-42, risking un-storied scope creep into E1",
            "docs/intake/risk-register.md R-18",
        ),
        GroundTruthRow(
            "IIC-R19",
            "rr",
            "",
            "Prototype displays raw confidence percentages and color bands while FR-12 states confidence is logged and reported, never displayed",
            "docs/intake/risk-register.md R-19",
        ),
        GroundTruthRow(
            "IIC-OQ01",
            "oq",
            "",
            "Is invoice GL coding a single account or multi-segment, and can a single line split across more than one target with an allocation",
            "docs/intake/synthesis-2026-08-30.md §3 OQ-02",
        ),
        GroundTruthRow(
            "IIC-OQ02",
            "oq",
            "",
            "What is the final field set for a global coding mapping, and what are the import file columns",
            "docs/intake/synthesis-2026-08-30.md §3 OQ-03",
        ),
        GroundTruthRow(
            "IIC-OQ03",
            "oq",
            "",
            "Does Core own the customer-level enablement setting while DnA owns confidence thresholds and the auto-apply switch",
            "docs/intake/synthesis-2026-08-30.md §3 OQ-01",
        ),
        GroundTruthRow(
            "IIC-OQ04",
            "oq",
            "",
            "Is the plain-language source description authored by DnA and returned in the response, or composed client-side from sourceCode",
            "docs/intake/synthesis-2026-08-30.md §3 OQ-04",
        ),
        GroundTruthRow(
            "IIC-OQ05",
            "oq",
            "",
            "Is auto-apply in scope for Phase 1 delivery at all, given it is gated on DnA accuracy measurement completing after outsourced delivery",
            "docs/intake/synthesis-2026-08-30.md §3 OQ-05",
        ),
        GroundTruthRow(
            "IIC-IQ01",
            "oq",
            "",
            "What is the ng-ui consumption model — new screens inside an existing Angular host app, a new host, or ng-ui consumed as a published npm package",
            "docs/intake/synthesis-2026-08-30.md §3 IQ-01",
        ),
        GroundTruthRow(
            "IIC-IQ02",
            "oq",
            "",
            "Where does the outsourced team's code live physically — a new repo, a new service inside M3PMS2Daily, or extensions to an existing service",
            "docs/intake/synthesis-2026-08-30.md §3 IQ-02",
        ),
        GroundTruthRow(
            "IIC-IQ03",
            "oq",
            "",
            "What is the exact permission code or role for invoice coding edit, and does an equivalent M3-administrator scope exist for Central Admin",
            "docs/intake/synthesis-2026-08-30.md §3 IQ-03",
        ),
    ),
    lineage="Registers quoted as-of risk-register last update 2026-09-25 (living document — disclosed in the plan amendment); PRD artifact is the Draft v1.0 original the synthesis and register were built from.",
)

EXTENDED_FEATURES = FEATURES + (ACTIVITYMONITOR, INTELINVOICECODING)
FEATURE_KEYS = {f.key: f for f in EXTENDED_FEATURES}

CLEF_PRICE_INPUT_PER_MILLION = 0.038  # catalog-verified 2026-12-28
CLEF_MODEL = "@cf/cloudflare/clef-flash"
CLEF_URL = (
    "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/cloudflare/clef-flash"
)
BATCH_SIZE = 25

SYSTEM_PROMPT = (
    "You are a pre-blueprint intake classifier for a software consulting "
    "engagement. For each numbered segment you classify whether it states a "
    "verification risk that belongs in the verification ledger (target "
    "'ledger'), a project risk (target 'rr'), an open question for the "
    "blueprint contract (target 'oq'), or none of these (target 'none' — the "
    "segment states no risk and no open question worth a register row; use it "
    "honestly, most segments are none). For 'ledger', 'kind' must be one of: "
    "contract, other, perf, state-sync, timezone, transaction, ui. For any "
    "non-ledger target, set 'kind' to 'none'. 'severity' is high, medium, or "
    "low. 'statement' is one sentence. 'blocking' is true only when the "
    "segment says an unresolved point blocks downstream work. Answer for "
    "every segment, in order, as JSON only. 'confidence' is your probability "
    "that the target and kind are right, between 0 and 1 — report it "
    "honestly; the registers that ratify your drafts are measured against it."
)

CLEF_QUESTIONS: dict[str, Any] = {
    "target": {
        "type": "choice",
        "instructions": (
            "Does this segment state a verification risk for the verification "
            "ledger (ledger), a project risk (rr), or an open question for the "
            "blueprint contract (oq)? Choose none if the segment states no "
            "risk or open question."
        ),
        "criteria": {
            "ledger": (
                "The segment states something that must be verified before or "
                "during build (a verify-X risk)"
            ),
            "rr": (
                "The segment states a project risk (schedule, integration, "
                "scope, platform, data integrity)"
            ),
            "oq": "The segment states an open question that needs a human decision",
            "none": "The segment states no risk and no open question",
        },
    },
    "kind": {
        "type": "choice",
        "instructions": "If the segment states a verify-X risk, classify its kind.",
        "criteria": {
            "transaction": "Atomicity, partial saves, idempotency, data integrity of writes",
            "state-sync": "Notification, event, or state propagation correctness",
            "timezone": "Time zone or locale grouping behavior",
            "perf": "Performance or latency budgets",
            "contract": "API or contract conformance",
            "ui": "User interface fidelity or behavior",
            "other": "Any other verification risk",
            "not-applicable": "The segment is not a verify-X risk",
        },
    },
}


class BakeoffItem(BaseModel):
    """The v0.3.1 classification schema (target gains 'none'), shared by all arms."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target: str  # ledger | rr | oq | none — validated downstream per arm vocabulary
    kind: str = ""
    statement: str = Field(min_length=1)
    severity: str = "medium"
    blocking: bool = False
    anchor: str = ""
    confidence: float = Field(ge=0.0, le=1.0)


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    results: list[BakeoffItem]


def _item_schema(count: int) -> dict[str, Any]:
    item = BakeoffItem.model_json_schema()
    item["additionalProperties"] = False
    return {
        "type": "object",
        "properties": {
            "results": {"type": "array", "items": item, "minItems": count, "maxItems": count}
        },
        "required": ["results"],
        "additionalProperties": False,
    }


def _excerpt(item: str, limit: int = 240) -> str:
    body = item.split("\n\n", 1)[-1].strip()
    if len(body) <= limit:
        return body
    cut = body[:limit]
    return cut[: cut.rfind(" ")].rstrip() + "…"


def _extract_json_object(text: str) -> dict[str, Any]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ClassificationError("no JSON object in CLI output")
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ClassificationError(f"CLI output is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ClassificationError("CLI output JSON is not an object")
    return parsed


RESULT_KEYS = ("target", "kind", "statement", "severity", "blocking", "anchor", "confidence")


def _clean_results(results: list[Any]) -> list[dict[str, Any]]:
    """Strip transport-added helper keys (e.g. kimi's per-row 'segment' index)
    so strict schema validation downstream matches the native-schema arms."""
    return [
        {k: v for k, v in r.items() if k in RESULT_KEYS} for r in results if isinstance(r, dict)
    ]


@dataclass
class RawCall:
    request: dict[str, Any]
    response: dict[str, Any]
    duration_s: float
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float | None = None


class ClefFlashProvider:
    """Arm D: @cf/cloudflare/clef-flash, one request per segment (its interface)."""

    label = "clef-flash (arm D)"

    def __init__(self, account: str, email: str, api_key: str, transport: Any = None) -> None:
        self._account, self._email, self._key = account, email, api_key
        self._transport = transport or self._http
        self.last_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
        self.last_duration_s = 0.0
        self.raw_calls: list[RawCall] = []

    def _http(self, request: dict[str, Any]) -> dict[str, Any]:
        import httpx

        with httpx.Client(timeout=120.0) as client:
            response = client.post(
                CLEF_URL.format(account=self._account),
                json=request,
                headers={"X-Auth-Email": self._email, "X-Auth-Key": self._key},
            )
            response.raise_for_status()
            data: Any = response.json()
        if not isinstance(data, dict):
            raise ClassificationError("clef response is not a JSON object")
        return data

    def classify(self, schema: type[BaseModel], items: list[str]) -> list[dict[str, Any]]:
        del schema  # clef's question model is pinned by the probe fixture
        start_all = time.monotonic()
        results: list[dict[str, Any] | None] = [None] * len(items)

        def one(index: int, item: str) -> tuple[int, dict[str, Any], RawCall]:
            request = {"model": "clef-flash", "state": item, "questions": CLEF_QUESTIONS}
            start = time.monotonic()
            response = self._transport(request)
            duration = time.monotonic() - start
            body = response.get("result") if isinstance(response, dict) else None
            if not isinstance(body, dict) or not isinstance(body.get("answers"), dict):
                raise ClassificationError("clef response has no result.answers")
            answers = body["answers"]
            target = answers.get("target") or {}
            kind = answers.get("kind") or {}
            choice = target.get("choice")
            if choice not in ("ledger", "rr", "oq", "none"):
                raise ClassificationError(f"clef target choice {choice!r} is out of vocabulary")
            confidence = target.get("confidence")
            try:
                confidence = float(confidence)
            except (TypeError, ValueError) as exc:
                raise ClassificationError("clef target answer has no numeric confidence") from exc
            usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
            result = {
                "target": choice,
                "kind": kind.get("choice") if choice == "ledger" else "none",
                "statement": _excerpt(item),
                "severity": "medium",
                "blocking": False,
                "confidence": confidence,
            }
            call = RawCall(
                request=request,
                response=response,
                duration_s=duration,
                usage={
                    "prompt_tokens": int(usage.get("input_tokens", 0)),
                    "completion_tokens": int(usage.get("output_tokens", 0)),
                },
            )
            return index, result, call

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(one, i, item) for i, item in enumerate(items)]
            for future in concurrent.futures.as_completed(futures):
                index, result, call = future.result()
                results[index] = result
                self.raw_calls.append(call)
        self.last_usage = {
            "prompt_tokens": sum(c.usage["prompt_tokens"] for c in self.raw_calls),
            "completion_tokens": sum(c.usage["completion_tokens"] for c in self.raw_calls),
        }
        self.last_duration_s = time.monotonic() - start_all
        return [r for r in results if r is not None]


class CliLlmProvider:
    """Arms L1/L2: a production `smart` model behind its authenticated CLI.

    Batched (25/call) with the arm-1 envelope shape; the schema is embedded
    in the prompt for kimi (text mode) and passed natively for claude
    (--json-schema). Neither CLI exposes temperature — disclosed limitation.
    """

    def __init__(self, kind: str, model: str) -> None:
        assert kind in ("kimi", "claude")
        self.kind, self.model = kind, model
        self.label = f"{model} (arm {'L1' if kind == 'kimi' else 'L2'})"
        self.last_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
        self.last_duration_s = 0.0
        self.last_cost_usd: float | None = None
        self.raw_calls: list[RawCall] = []

    def _run_batch(self, batch: list[str]) -> tuple[list[dict[str, Any]], RawCall]:
        numbered = "\n\n".join(f"Segment {i}:\n{item}" for i, item in enumerate(batch))
        user = (
            "Classify these segments. Return only the JSON object "
            '{"results": [<one result object per segment, in order>]}.\n\n' + numbered
        )
        schema = _item_schema(len(batch))
        start = time.monotonic()
        if self.kind == "claude":
            cmd = [
                "claude",
                "-p",
                "--model",
                self.model,
                "--max-turns",
                "1",
                "--output-format",
                "json",
                "--json-schema",
                json.dumps(schema),
                "--append-system-prompt",
                SYSTEM_PROMPT,
                user,
            ]
        else:
            cmd = ["kimi", "-m", self.model, "-p", f"{SYSTEM_PROMPT}\n\n{user}"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        duration = time.monotonic() - start
        if proc.returncode != 0:
            raise ClassificationError(
                f"{self.kind} CLI exited {proc.returncode}: {proc.stderr.strip()[:300]}"
            )
        usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
        cost_usd: float | None = None
        if self.kind == "claude":
            outer = _extract_json_object(proc.stdout)
            raw_usage = outer.get("usage") if isinstance(outer.get("usage"), dict) else {}
            usage = {
                "prompt_tokens": int(raw_usage.get("input_tokens", 0)),
                "completion_tokens": int(raw_usage.get("output_tokens", 0)),
            }
            try:
                cost_usd = float(outer["total_cost_usd"])
            except (KeyError, TypeError, ValueError):
                cost_usd = None
            payload = outer.get("result")
            if isinstance(payload, str):
                payload = _extract_json_object(payload)
            if not isinstance(payload, dict):
                raise ClassificationError("claude response has no structured result object")
        else:
            payload = _extract_json_object(proc.stdout)
        results = payload.get("results")
        # Free-text transports sometimes rename the envelope key despite
        # the instruction; accept the observed alias.
        if not isinstance(results, list):
            results = payload.get("segments")
        if not isinstance(results, list) or len(results) != len(batch):
            raise ClassificationError(
                f"{self.kind} returned "
                f"{len(results) if isinstance(results, list) else 'no'} result(s) "
                f"for {len(batch)} segment(s)"
            )
        # Free-text transports add helper keys (e.g. a per-row "segment"
        # index); strip to the schema field set so the strict validation
        # downstream matches the native-schema arms.
        cleaned = _clean_results(results)
        call = RawCall(
            request={
                "command": cmd[:-1] if self.kind == "claude" else cmd,
                "prompt": user,
                "schema": schema,
            },
            response=payload
            if self.kind == "kimi"
            else {"result": payload, "usage": usage, "total_cost_usd": cost_usd},
            duration_s=duration,
            usage=usage,
            cost_usd=cost_usd,
        )
        return cleaned, call

    def classify(self, schema: type[BaseModel], items: list[str]) -> list[dict[str, Any]]:
        del schema
        if not items:
            return []
        start_all = time.monotonic()
        all_results: list[dict[str, Any]] = []
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0}
        total_cost = 0.0
        cost_known = True
        for start in range(0, len(items), BATCH_SIZE):
            batch = items[start : start + BATCH_SIZE]
            last_error = ""
            for _attempt in range(3):
                try:
                    results, call = self._run_batch(batch)
                    break
                except (ClassificationError, subprocess.TimeoutExpired) as exc:
                    last_error = str(exc)
            else:
                raise ClassificationError(f"{self.kind} batch failed: {last_error}")
            all_results.extend(results)
            self.raw_calls.append(call)
            total_usage["prompt_tokens"] += call.usage["prompt_tokens"]
            total_usage["completion_tokens"] += call.usage["completion_tokens"]
            if call.cost_usd is None:
                cost_known = False
            else:
                total_cost += call.cost_usd
        self.last_usage = total_usage
        self.last_duration_s = time.monotonic() - start_all
        self.last_cost_usd = total_cost if cost_known else None
        return all_results


@dataclass
class BakeoffArmResult:
    inner: ArmFeatureResult
    none_count: int = 0
    raw_cost_usd: float | None = None  # provider-reported (claude); None for kimi


def run_feature(
    arm: str,
    provider: Any,
    feature: Any,
    items_override: list[str] | None = None,
) -> BakeoffArmResult:
    """Classify one feature and score it, post-filtering `none` rows (v0.3.1 rule)."""
    result = ArmFeatureResult(arm=arm, feature=feature.key)
    segments = _feature_segments(feature)
    result.segments = len(segments)
    items = items_override or [f"Anchor: {s.anchor}\n\n{s.body}" for s in segments]
    out = BakeoffArmResult(inner=result)
    try:
        validated = run_classification(provider, BakeoffItem, items)
    except ClassificationError as exc:
        result.error = str(exc)
        return out
    classified = [
        item.model_copy(update={"anchor": item.anchor or segment.anchor})
        for item, segment in zip(validated, segments[: len(items)], strict=True)
    ]
    candidates = [item for item in classified if item.target != "none"]
    out.none_count = len(classified) - len(candidates)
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
    out.raw_cost_usd = getattr(provider, "last_cost_usd", None)
    _score(result, feature)
    return out


def _write_fixtures(
    fixture_dir: Path, arm_key: str, feature_key: str, calls: list[RawCall]
) -> None:
    fixture_dir.mkdir(parents=True, exist_ok=True)
    for idx, call in enumerate(calls):
        path = fixture_dir / f"{arm_key}__{feature_key}__{idx:03d}.json"
        path.write_text(
            json.dumps(
                {
                    "request": call.request,
                    "response": call.response,
                    "duration_s": round(call.duration_s, 3),
                    "usage": call.usage,
                    "cost_usd": call.cost_usd,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )


def _load_fixtures(fixture_dir: Path, arm_key: str, feature_key: str) -> list[dict[str, Any]]:
    calls = []
    for path in sorted(fixture_dir.glob(f"{arm_key}__{feature_key}__*.json")):
        calls.append(json.loads(path.read_text(encoding="utf-8")))
    if not calls:
        raise ClassificationError(
            f"no replay fixtures for {arm_key}/{feature_key} in {fixture_dir}"
        )
    return calls


class ReplayClefTransport:
    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self._calls = calls

    def __call__(self, request: dict[str, Any]) -> dict[str, Any]:
        for call in self._calls:
            if call["request"].get("state") == request.get("state"):
                return call["response"]
        raise ClassificationError("replay fixture missing for segment state")


class ReplayProvider:
    """Replays recorded CLI-arm results in fixture order; no live calls."""

    def __init__(self, label: str, calls: list[dict[str, Any]]) -> None:
        self.label = label
        self._calls = calls
        self.last_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
        self.last_duration_s = 0.0
        self.last_cost_usd: float | None = None
        self.raw_calls: list[RawCall] = []

    def classify(self, schema: type[BaseModel], items: list[str]) -> list[dict[str, Any]]:
        del schema
        recorded: list[dict[str, Any]] = []
        for call in self._calls:
            response = call["response"]
            payload = response["result"] if isinstance(response.get("result"), dict) else response
            results = payload.get("results")
            if not isinstance(results, list):
                results = payload.get("segments")
            if not isinstance(results, list):
                raise ClassificationError("replay fixture response has no results list")
            recorded.extend(_clean_results(results))
        self.last_usage = {
            "prompt_tokens": sum(int(c["usage"].get("prompt_tokens", 0)) for c in self._calls),
            "completion_tokens": sum(
                int(c["usage"].get("completion_tokens", 0)) for c in self._calls
            ),
        }
        self.last_duration_s = sum(float(c["duration_s"]) for c in self._calls)
        costs = [c.get("cost_usd") for c in self._calls]
        self.last_cost_usd = (
            sum(c for c in costs if c is not None) if all(c is not None for c in costs) else None
        )
        if len(recorded) != len(items):
            raise ClassificationError(
                f"replay has {len(recorded)} result(s) for {len(items)} segment(s) "
                "(fixtures were recorded with different inputs)"
            )
        return recorded


def build_arm(arm_key: str, replay: bool, fixture_dir: Path, feature: Any) -> Any:
    if arm_key == "D":
        if replay:
            calls = _load_fixtures(fixture_dir, "D", feature.key)
            return ClefFlashProvider("", "", "", transport=ReplayClefTransport(calls))
        account = os.environ.get("CF_ACCOUNT_ID", "")
        email = os.environ.get("CF_EMAIL", "")
        key = os.environ.get("CF_API_KEY", "")
        if not (account and email and key):
            raise SystemExit("arm D needs CF_ACCOUNT_ID, CF_EMAIL, CF_API_KEY in env")
        return ClefFlashProvider(account, email, key)
    if arm_key == "L1":
        label, model = "kimi-code/k3 (arm L1)", "kimi-code/k3"
    elif arm_key == "L2":
        label, model = "claude-sonnet-5-5 (arm L2)", "claude-sonnet-5-5"
    elif arm_key == "L3":
        label, model = "claude-opus-5-5 (arm L3)", "claude-opus-5-5"
    else:
        raise SystemExit(f"unknown arm {arm_key}")
    if replay:
        calls = _load_fixtures(fixture_dir, arm_key, feature.key)
        return ReplayProvider(label, calls)
    return CliLlmProvider("kimi" if arm_key == "L1" else "claude", model)


def calibration_error(result: ArmFeatureResult) -> float | None:
    if result.band_precision is None:
        return None
    return abs(result.band_mean_confidence - result.band_precision)


def pooled(results: list[ArmFeatureResult]) -> dict[str, Any]:
    band_total = sum(r.band_total for r in results)
    band_correct = sum(r.band_correct for r in results)
    conf_sum = sum(r.band_mean_confidence * r.band_total for r in results)
    return {
        "band_total": band_total,
        "band_precision": (band_correct / band_total) if band_total else None,
        "band_mean_confidence": (conf_sum / band_total) if band_total else None,
    }


def render_report(
    arms: dict[str, list[BakeoffArmResult]],
    generated_at: str,
    replay: bool,
) -> str:
    day = generated_at[:10]
    lines = [
        "# Pre-Build Bake-Off: clef-flash vs the production `smart` LLMs",
        "",
        f"- **Date:** {day} (run at {generated_at})",
        "- **Run mode:** " + ("replay from committed fixtures" if replay else "live calls"),
        "- **Plan:** `docs/qa/classifier-incumbent-bakeoff-plan-2026-12-29.md` "
        "(its pre-registered decision rule is applied verbatim below)",
        "- **Schema:** v0.3.1 shape — `target: ledger|rr|oq|none`; `none` rows "
        "filtered before scoring (candidates only) in every arm",
        "- **Quota note:** incumbent arms consume membership/subscription quota; "
        "claude reports API-equivalent `total_cost_usd` per call (CLI-reported).",
        "- **Limitations:** CLI arms have no temperature flag (determinism by "
        "instruction only); clef item confidence is the target answer's decoder "
        "`confidence` (disclosed mapping).",
        "",
        "## Per-arm, per-feature results",
        "",
    ]
    arm_names = {
        "D": "clef-flash",
        "L1": "kimi-code/k3",
        "L2": "claude-sonnet-5-5",
        "L3": "claude-opus-5-5",
    }
    pooled_metrics: dict[str, dict[str, Any]] = {}
    for arm_key, per_feature in arms.items():
        inner = [r.inner for r in per_feature]
        pooled_metrics[arm_key] = pooled(inner)
    for arm_key, per_feature in arms.items():
        lines.append(f"### Arm {arm_key} — {arm_names[arm_key]}")
        lines.append("")
        for r in per_feature:
            result = r.inner
            if result.error:
                lines.append(f"- **{result.feature}: ERROR — {result.error}**")
                continue
            cal = calibration_error(result)
            if arm_key == "D":
                usd = CLEF_PRICE_INPUT_PER_MILLION * result.usage["prompt_tokens"] / 1e6
                cost_txt = f"${usd:.4f} (metered, input-only @ $0.038/M)"
            elif arm_key == "L1":
                cost_txt = "n/a (membership quota)"
            else:
                cost_txt = (
                    f"${r.raw_cost_usd:.4f} (CLI-reported total_cost_usd)"
                    if r.raw_cost_usd is not None
                    else "n/a"
                )
            lines.append(f"#### {result.feature}")
            lines.append("")
            lines.append(
                f"- segments: {result.segments}; candidates (post-`none`): "
                f"{len(result.items)}; `none` rows: {r.none_count}"
            )
            if result.band_precision is not None:
                lines.append(
                    f"- ≥0.9 band: {result.band_correct}/{result.band_total} correct "
                    f"→ precision {result.band_precision:.3f}"
                )
            else:
                lines.append("- ≥0.9 band: no candidates")
            if cal is not None:
                lines.append(
                    f"- calibration error in-band: |{result.band_mean_confidence:.3f} "
                    f"− {result.band_precision:.3f}| = {cal:.3f}"
                )
            lines.append(f"- cost per intake: {cost_txt}")
            lines.append(f"- wall-clock: {result.duration_s:.1f}s; usage: {result.usage}")
            lines.append(
                "- recall per kind: "
                + ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in result.recall_per_kind.items())
            )
            lines.append("")
    n_features = max(len(v) for v in arms.values())
    lines.append(f"## Pooled ({n_features} features) and the decision rule")
    lines.append("")
    lines.append(
        "| arm | band precision | mean conf in-band | calibration error "
        f"| candidates | cost per {n_features} intakes |"
    )
    lines.append("|---|---|---|---|---|---|")
    for arm_key in arms:
        pm = pooled_metrics[arm_key]
        per_feature = arms[arm_key]
        n_cand = sum(len(r.inner.items) for r in per_feature)
        if arm_key == "D":
            tokens = sum(r.inner.usage["prompt_tokens"] for r in per_feature)
            cost = f"${CLEF_PRICE_INPUT_PER_MILLION * tokens / 1e6:.4f} (metered)"
        elif arm_key == "L1":
            cost = "quota"
        else:
            total = sum(r.raw_cost_usd or 0.0 for r in per_feature)
            known = all(r.raw_cost_usd is not None for r in per_feature)
            cost = f"${total:.4f} (CLI-reported)" if known else "n/a"
        prec = f"{pm['band_precision']:.3f}" if pm["band_precision"] is not None else "n/a"
        conf = (
            f"{pm['band_mean_confidence']:.3f}" if pm["band_mean_confidence"] is not None else "n/a"
        )
        cal = ""
        if pm["band_precision"] is not None and pm["band_mean_confidence"] is not None:
            cal = f"{abs(pm['band_mean_confidence'] - pm['band_precision']):.3f}"
        lines.append(f"| {arm_names[arm_key]} | {prec} | {conf} | {cal} | {n_cand} | {cost} |")
    lines.append("")
    missing = [k for k in ("D", "L1", "L2", "L3") if k not in arms]
    if missing:
        lines.append(
            f"**VERDICT: INCOMPLETE** — arm(s) {', '.join(missing)} did not run; "
            "the pre-registered rule cannot be applied."
        )
        lines.append("")
        lines.append(
            "Raw calls: `tests/fixtures/classifier-bakeoff-2026-12-29/`. Re-derive "
            "this report offline: `uv run python scripts/run_classifier_bakeoff.py "
            "--replay`."
        )
        lines.append("")
        return "\n".join(lines)
    d = pooled_metrics["D"]
    rule_lines = []
    ok = True
    incumbents = [k for k in ("L1", "L2", "L3") if k in arms]
    for arm_key in incumbents:
        inc = pooled_metrics[arm_key]
        if d["band_precision"] is None or inc["band_precision"] is None:
            rule_lines.append(
                f"- **{arm_names[arm_key]}: UNDECIDABLE** — missing band precision on one side"
            )
            ok = False
            continue
        delta = abs(d["band_precision"] - inc["band_precision"])
        prec_ok = delta <= 0.05
        d_cal = abs(d["band_mean_confidence"] - d["band_precision"])
        i_cal = abs(inc["band_mean_confidence"] - inc["band_precision"])
        cal_ok = d_cal <= i_cal
        ok = ok and (prec_ok and cal_ok)
        rule_lines.append(
            f"- vs **{arm_names[arm_key]}:** Δ band precision {delta:.3f} "
            f"(bound 0.05 → {'PASS' if prec_ok else 'FAIL'}); calibration "
            f"error {d_cal:.3f} vs {i_cal:.3f} ({'PASS' if cal_ok else 'FAIL'})"
        )
    d_cost = sum(r.inner.usage["prompt_tokens"] for r in arms["D"])
    d_cost_usd = CLEF_PRICE_INPUT_PER_MILLION * d_cost / 1e6
    # Cost clause: evaluated against the most expensive claude incumbent
    # (plan amendment 2026-01-01).
    claude_totals: dict[str, float] = {}
    for arm_key in ("L2", "L3"):
        if arm_key not in arms:
            continue
        costs = [r.raw_cost_usd for r in arms[arm_key]]
        if all(c is not None for c in costs):
            claude_totals[arm_key] = sum(costs)
    if claude_totals:
        ref_key = max(claude_totals, key=claude_totals.get)
        ref_total = claude_totals[ref_key]
        cost_ok = d_cost_usd * 10 <= ref_total
        rule_lines.append(
            f"- cost: clef ${d_cost_usd:.4f} vs {arm_names[ref_key]} "
            f"${ref_total:.4f} per {n_features} intakes (the more expensive "
            f"claude incumbent) — ≥10× lower → {'PASS' if cost_ok else 'FAIL'}"
        )
        ok = ok and cost_ok
    else:
        rule_lines.append(
            "- cost: n/a (no claude incumbent cost available) — cost clause UNDECIDABLE"
        )
        ok = False
    rule_lines.append(
        "- kimi-code/k3 consumes membership quota: the quality clauses above carry its comparison."
    )
    lines.extend(rule_lines)
    lines.append("")
    verdict = "PASS — the v0.3.1 build proceeds" if ok else "FAIL — no build"
    lines.append(f"**VERDICT: {verdict}** per the pre-registered rule.")
    lines.append("")
    lines.append(
        "Raw calls: `tests/fixtures/classifier-bakeoff-2026-12-29/`. Re-derive "
        "this report offline: `uv run python scripts/run_classifier_bakeoff.py "
        "--replay`."
    )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--arms", default="D,L1,L2", help="comma list: D,L1,L2")
    parser.add_argument(
        "--features",
        default=None,
        help="comma list of feature keys (default: all four — the two pilot "
        "features plus activitymonitor,intelinvoicecoding)",
    )
    parser.add_argument("--out", default="docs/qa/classifier-bakeoff-2026-12-29.md")
    parser.add_argument("--fixture-dir", default="tests/fixtures/classifier-bakeoff-2026-12-29")
    parser.add_argument("--replay", action="store_true", help="score from committed fixtures")
    parser.add_argument("--smoke", action="store_true", help="first 3 segments per feature only")
    args = parser.parse_args(argv)

    fixture_dir = Path(args.fixture_dir)
    arm_keys = [a.strip() for a in args.arms.split(",") if a.strip()]
    if args.features:
        selected = []
        for key in [f.strip() for f in args.features.split(",") if f.strip()]:
            if key not in FEATURE_KEYS:
                raise SystemExit(f"unknown feature {key!r}; choices: {sorted(FEATURE_KEYS)}")
            selected.append(FEATURE_KEYS[key])
    else:
        selected = list(EXTENDED_FEATURES)
    arms: dict[str, list[BakeoffArmResult]] = {k: [] for k in arm_keys}

    # Pre-materialize segments once so smoke mode and arm wiring share them.
    feature_items: dict[str, list[str]] = {}
    for feature in selected:
        segments = _feature_segments(feature)
        items = [f"Anchor: {s.anchor}\n\n{s.body}" for s in segments]
        feature_items[feature.key] = items[:3] if args.smoke else items

    for arm_key in arm_keys:
        for feature in selected:
            items = feature_items[feature.key]
            provider = build_arm(arm_key, args.replay, fixture_dir, feature)
            result = run_feature(f"arm {arm_key}", provider, feature, items_override=items)
            if not args.replay and not args.smoke:
                _write_fixtures(fixture_dir, arm_key, feature.key, provider.raw_calls)
            arms[arm_key].append(result)
            status = (
                "ERROR: " + result.inner.error
                if result.inner.error
                else (
                    f"band {result.inner.band_correct}/{result.inner.band_total}, "
                    f"none {result.none_count}/{result.inner.segments}"
                )
            )
            print(f"[{arm_key}/{feature.key}] {status}", flush=True)

    from open_maestro.timeutil import iso_z

    report = render_report(arms, iso_z(), args.replay)
    out = Path(args.out)
    if args.smoke:
        out = out.with_suffix(".smoke.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    print(f"report: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
