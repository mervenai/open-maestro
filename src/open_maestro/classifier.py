"""Pre-blueprint classifier core (MAE-321, slice C1 of
docs/build-plan-pre-blueprint-classifier.md, ratified v0.3.0).

Why: the intake and design milestones are full of high-volume, schema-shaped,
repetitive judgments — classify this paragraph, does this row agree with that
row. Seated agents currently pay full price for them. This module drafts
*candidates* for those judgments with a confidence and routes them; the
existing registers ratify (DN-C1: advisory only, never auto-commits).
What: Pydantic candidate/result models, the vendor-agnostic provider protocol,
the confidence router, CLI-managed settings, markdown segmentation, the
candidates sidecar, and the arm-1 (chat LLM) provider built on the new
structured-output support in ``runtime/openai_sdk.py``.
Test: tests/test_classifier.py.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from open_maestro.fsutil import atomic_write_text
from open_maestro.project_state import STATE_DIRNAME, ensure_state_gitignore
from open_maestro.timeutil import iso_z
from open_maestro.verification import CATEGORIES

if TYPE_CHECKING:
    from open_maestro.runtime.openai_sdk import OpenAISDKRuntime

DEFAULT_CLASSIFIER_CONFIG_PATH = Path(STATE_DIRNAME) / "classifier.yaml"
CANDIDATES_SIDECAR_PATH = Path("docs/intake/classifier-candidates.yaml")
RUN_LOG_DIR = Path("docs/intake")

ROUTE_PRE_ACCEPTED = "pre_accepted"
ROUTE_AGENT = "agent_adjudication"
ROUTE_HUMAN = "human"
ROUTES = (ROUTE_PRE_ACCEPTED, ROUTE_AGENT, ROUTE_HUMAN)

TARGETS = ("ledger", "rr", "oq")
SEVERITIES = ("high", "medium", "low")


class ClassificationError(ValueError):
    """Raised when classification cannot run or a result breaks the contract."""


class ClassifierSettingsError(ValueError):
    """Raised when ``.open-maestro/classifier.yaml`` is present but invalid."""


class IntakeItem(BaseModel):
    """One classified segment under the ratified intake schema.

    ``kind`` is free text at draft time — the ledger categories cannot express
    register (rr) or open-question (oq) candidates — and is validated against
    the ledger categories at promotion time (DN-C4). ``target`` may be
    ``none`` at classify time for segments that state no risk or open
    question (the v0.3.1 abstention channel); ``classify`` filters ``none``
    rows before the sidecar, whose schema stays ``ledger|rr|oq`` (DN-C4).
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target: Literal["ledger", "rr", "oq", "none"]
    kind: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    severity: Literal["high", "medium", "low"] = "medium"
    blocking: bool = False
    anchor: str = ""
    confidence: float = Field(ge=0.0, le=1.0)


class ClassificationCandidate(BaseModel):
    """One draft candidate row in the sidecar (DN-C4).

    The wrapper fields on top of the intake schema: ``id`` (``CL-n``),
    ``origin`` (always ``classifier`` — the provenance tag that survives
    promotion), and ``promoted_to`` (the ``V-n`` id once the intake-003 agent
    ratifies a ledger candidate; empty until then).
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(pattern=r"^CL-[0-9]+$")
    target: Literal["ledger", "rr", "oq"]
    kind: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    severity: Literal["high", "medium", "low"] = "medium"
    blocking: bool = False
    anchor: str = ""
    confidence: float = Field(ge=0.0, le=1.0)
    origin: Literal["classifier"] = "classifier"
    promoted_to: str = ""


class CandidateFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    candidates: list[ClassificationCandidate] = Field(default_factory=list)


class ClassifierSettings(BaseModel):
    """Confidence routing thresholds (DN-C2), stored in
    ``.open-maestro/classifier.yaml`` and managed only by the CLI."""

    model_config = ConfigDict(extra="forbid")

    version: int = 1
    route_high: float = 0.9
    route_low: float = 0.6

    @model_validator(mode="after")
    def _ordered_bands(self) -> ClassifierSettings:
        if not 0.0 <= self.route_low < self.route_high <= 1.0:
            raise ValueError(
                "expected 0.0 <= route_low < route_high <= 1.0, got "
                f"route_low={self.route_low}, route_high={self.route_high}"
            )
        return self


def load_classifier_settings(project_path: Path) -> ClassifierSettings:
    """Read ``.open-maestro/classifier.yaml``; defaults to 0.9/0.6 when absent.

    Never creates the state directory — a read-only probe must not leave
    state behind (MAE-234).
    """
    path = project_path / DEFAULT_CLASSIFIER_CONFIG_PATH
    if not path.is_file():
        return ClassifierSettings()
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ClassifierSettingsError(f"cannot read {path}: {exc}") from exc
    if raw is None:
        return ClassifierSettings()
    if not isinstance(raw, dict):
        raise ClassifierSettingsError(f"{path}: expected a YAML mapping")
    try:
        return ClassifierSettings.model_validate(raw)
    except ValidationError as exc:
        raise ClassifierSettingsError(f"{path}: {exc}") from exc


def save_classifier_settings(project_path: Path, settings: ClassifierSettings) -> Path:
    """Write the settings atomically under ``.open-maestro/`` (git-ignored)."""
    state_dir = project_path / STATE_DIRNAME
    ensure_state_gitignore(state_dir)
    path = project_path / DEFAULT_CLASSIFIER_CONFIG_PATH
    atomic_write_text(path, yaml.safe_dump(settings.model_dump(), sort_keys=False))
    return path


def format_classifier_settings(project_path: Path, settings: ClassifierSettings) -> str:
    source = project_path / DEFAULT_CLASSIFIER_CONFIG_PATH
    origin = str(source) if source.is_file() else f"{source} (absent — defaults)"
    return f"route_high: {settings.route_high}\nroute_low: {settings.route_low}\nsource: {origin}"


def update_classifier_settings(
    settings: ClassifierSettings,
    *,
    route_high: float | None = None,
    route_low: float | None = None,
) -> ClassifierSettings:
    """Merge operator overrides into *settings*, re-validating the bands.

    ``model_copy(update=...)`` alone would let an inverted band past the model
    validators; this is the validating path the CLI writes through.
    """
    merged = {
        **settings.model_dump(),
        **({"route_high": route_high} if route_high is not None else {}),
        **({"route_low": route_low} if route_low is not None else {}),
    }
    try:
        return ClassifierSettings.model_validate(merged)
    except ValidationError as exc:
        raise ClassifierSettingsError(str(exc)) from exc


@runtime_checkable
class ClassifyProvider(Protocol):
    """Vendor-agnostic classification provider (DN-C3).

    ``schema`` is the Pydantic model whose fields (plus a per-item
    ``confidence`` in [0,1]) each returned dict must carry; ``items`` are the
    text segments to classify, in order. The returned list must align with
    ``items`` one-to-one.
    """

    def classify(self, schema: type[BaseModel], items: list[str]) -> list[dict[str, Any]]:
        """Classify each item; return one ``{fields..., confidence}`` dict per item."""
        ...


def run_classification(
    provider: ClassifyProvider,
    schema: type[BaseModel],
    items: list[str],
) -> list[BaseModel]:
    """Run *provider* over *items* and validate every result (X-C3).

    A provider that cannot return a per-item ``confidence``, returns the wrong
    count, or returns fields outside *schema* is refused — the pilot cannot
    measure calibration of results that do not carry it.
    """
    if not items:
        return []
    raw = provider.classify(schema, items)
    if not isinstance(raw, list):
        raise ClassificationError(f"provider returned {type(raw).__name__}, expected a list")
    if len(raw) != len(items):
        raise ClassificationError(
            f"provider returned {len(raw)} result(s) for {len(items)} item(s)"
        )
    results: list[BaseModel] = []
    for index, fields in enumerate(raw):
        if not isinstance(fields, dict):
            raise ClassificationError(f"provider result {index} is not a mapping")
        if "confidence" not in fields:
            raise ClassificationError(f"provider result {index} is missing per-item confidence")
        try:
            results.append(schema.model_validate(fields))
        except ValidationError as exc:
            raise ClassificationError(f"provider result {index}: {exc}") from exc
    return results


def route_confidence(confidence: float, settings: ClassifierSettings) -> str:
    """Band a confidence into a routing decision (DN-C2).

    >= route_high pre-accepted for promotion (the register's agent still
    ratifies), >= route_low queued for agent adjudication, below route_low to
    the human. Boundaries belong to exactly one band each (0.9 pre-accepts,
    0.6 adjudicates).
    """
    if confidence >= settings.route_high:
        return ROUTE_PRE_ACCEPTED
    if confidence >= settings.route_low:
        return ROUTE_AGENT
    return ROUTE_HUMAN


def promotion_category_error(candidate: ClassificationCandidate) -> str | None:
    """Return an error string when a ledger candidate's ``kind`` cannot promote
    without rewriting it, else None (DN-C4: promotion never rewrites accepted
    values). Non-ledger targets validate at their own register steps."""
    if candidate.target != "ledger":
        return None
    if candidate.kind not in CATEGORIES:
        return (
            f"{candidate.id}: kind {candidate.kind!r} is not a ledger category; "
            f"expected one of {sorted(CATEGORIES)}"
        )
    return None


def load_candidates(path: Path) -> CandidateFile:
    """Load the candidates sidecar; raise ``ClassificationError`` when present
    but invalid. An absent sidecar yields an empty file (``classify`` creates
    it, so intake-001 ordering is safe)."""
    if not path.is_file():
        return CandidateFile()
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ClassificationError(f"cannot read {path}: {exc}") from exc
    if raw is None:
        return CandidateFile()
    if not isinstance(raw, dict):
        raise ClassificationError(f"{path}: expected a YAML mapping")
    try:
        return CandidateFile.model_validate(raw)
    except ValidationError as exc:
        raise ClassificationError(f"{path}: {exc}") from exc


def dump_candidates(file: CandidateFile) -> str:
    """Render *file* as deterministic YAML (round-trip for the sidecar)."""
    return yaml.safe_dump(file.model_dump(), sort_keys=False, allow_unicode=True)


def save_candidates(path: Path, file: CandidateFile) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, dump_candidates(file))


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


@dataclass(frozen=True)
class MarkdownSegment:
    """One heading-delimited chunk of a markdown artifact."""

    source: str
    heading: str
    body: str
    anchor: str


def _anchor_slug(heading: str) -> str:
    slug = heading.strip().lower()
    slug = re.sub(r"[^\w\s-]", "", slug, flags=re.UNICODE)
    return slug.replace(" ", "-")


def segment_markdown(path: Path, text: str) -> list[MarkdownSegment]:
    """Split *text* into segments at ATX headings.

    Each segment carries the heading line plus its body up to the next
    heading; the pre-heading preamble is its own segment under an empty
    heading when non-empty. Empty segments are dropped — there is nothing to
    classify.
    """
    source = path.as_posix()
    segments: list[MarkdownSegment] = []
    current: list[str] = []
    heading = ""

    def flush() -> None:
        body = "\n".join(current).strip()
        if not body:
            return
        # A heading with no body has nothing to classify on its own.
        content = current[1:] if heading else current
        if not any(line.strip() for line in content):
            return
        anchor = f"{source}#{_anchor_slug(heading)}" if heading else source
        segments.append(MarkdownSegment(source=source, heading=heading, body=body, anchor=anchor))

    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            flush()
            current = [line]
            heading = match.group(2)
        else:
            current.append(line)
    flush()
    return segments


def build_classify_provider(model: str | None = None) -> ClassifyProvider:
    """Arm-1 provider: a chat LLM over the OpenAI SDK's structured outputs.

    The confidence is the model's self-report and is uncalibrated until the C3
    pilot measures it (X-C3).
    """
    from open_maestro.runtime.openai_sdk import OpenAISDKRuntime

    return OpenAIClassifyProvider(OpenAISDKRuntime(model=model))


_CLASSIFY_SYSTEM_PROMPT = (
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
    "that the target and kind are right, between 0 and 1 — report it honestly "
    "and give low confidence to segments that make no register-worthy claim; "
    "the registers that ratify your drafts are measured against it."
)


def _envelope_schema(item_schema: dict[str, Any], count: int) -> dict[str, Any]:
    """Batched-results envelope; minItems/maxItems force one answer per segment."""
    return {
        "type": "object",
        "properties": {
            "results": {"type": "array", "items": item_schema, "minItems": count, "maxItems": count}
        },
        "required": ["results"],
        "additionalProperties": False,
    }


class OpenAIClassifyProvider:
    """Arm-1 provider: batched structured-output call over ``OpenAISDKRuntime``.

    One request classifies every segment; the JSON envelope carries one result
    per item in order. The call is synchronous to the caller — the provider
    owns its own event loop — so it must be invoked from synchronous code
    (the ``maestro classify`` CLI path), never inside a running loop.

    ``last_usage``/``last_duration_s`` record the most recent call's token
    counts and wall-clock so the C3 pilot can score cost and latency (X-C4).
    """

    label = "openai-sdk (arm 1)"

    #: Segments per request. A chat LLM asked to answer 70+ segments at once
    #: silently drops items even under a minItems constraint; small batches
    #: keep the result count aligned with the item count.
    BATCH_SIZE = 25

    def __init__(self, runtime: OpenAISDKRuntime) -> None:
        self._runtime = runtime
        self.last_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
        self.last_duration_s: float = 0.0

    def classify(self, schema: type[BaseModel], items: list[str]) -> list[dict[str, Any]]:
        if not self._runtime.is_available():
            raise ClassificationError(
                "no OpenAI-compatible provider is available for the classifier "
                "(set OPENAI_API_KEY/OPENAI_BASE_URL or start a local Ollama)"
            )
        item_schema = schema.model_json_schema()
        all_results: list[dict[str, Any]] = []
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0}
        total_duration = 0.0
        for start in range(0, len(items), self.BATCH_SIZE):
            batch = items[start : start + self.BATCH_SIZE]
            parsed, usage, duration = self._classify_batch(item_schema, batch)
            total_usage["prompt_tokens"] += usage["prompt_tokens"]
            total_usage["completion_tokens"] += usage["completion_tokens"]
            total_duration += duration
            all_results.extend(parsed)
        self.last_usage = total_usage
        self.last_duration_s = total_duration
        return all_results

    def _classify_batch(
        self, item_schema: dict[str, Any], batch: list[str]
    ) -> tuple[list[dict[str, Any]], dict[str, int], float]:
        """One batched request; a short result list is retried once, then refused."""
        prompt = "Classify these segments. Return only the JSON object.\n\n" + "\n\n".join(
            f"Segment {i}:\n{item}" for i, item in enumerate(batch)
        )
        last_error: str = ""
        for _attempt in (1, 2):
            start = time.monotonic()
            try:
                parsed, usage = asyncio.run(
                    self._runtime.structured_completion_with_usage(
                        prompt,
                        _envelope_schema(item_schema, len(batch)),
                        temperature=0.0,
                    )
                )
            except Exception as exc:
                last_error = str(exc)
                continue
            duration = time.monotonic() - start
            if not isinstance(parsed, dict) or not isinstance(parsed.get("results"), list):
                last_error = "classifier response is not a {'results': [...]} object"
                continue
            results = [r for r in parsed["results"] if isinstance(r, dict)]
            if len(results) != len(batch):
                last_error = f"provider returned {len(results)} result(s) for {len(batch)} item(s)"
                continue
            return results, usage, duration
        raise ClassificationError(f"classification request failed: {last_error}")

    @property
    def resolved_model(self) -> str | None:
        return self._runtime._resolve_model(self._runtime._model, profile=None)


#: Recorded-stub fixtures pinning the arm-2 schema->systemone mapping (X-C3).
#: The /v1/systemone wire shape is external and NOT in-clone verified; when a
#: real class member is selected, pin its mapping fixture against these.
SYSTEMONE_STUB_ITEMS = [
    "Anchor: requirements/prd.md#saves\n\nThe save must be atomic across the grid.",
    "Anchor: requirements/prd.md#timezone\n\nShould reports group by tenant timezone?",
]
SYSTEMONE_STUB_REQUEST: dict[str, Any] = {
    "questions": [
        {
            "id": "item0:target",
            "type": "choice",
            "question": (
                "The save must be atomic across the grid.\n\n"
                "Which register does this claim belong to?"
            ),
            "options": ["ledger", "rr", "oq"],
        },
        {
            "id": "item0:kind",
            "type": "choice",
            "question": "Classify the kind of this claim.",
            "options": sorted(CATEGORIES),
        },
        {
            "id": "item0:confidence",
            "type": "score",
            "question": "Probability the target and kind are right (0 to 1).",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "id": "item1:target",
            "type": "choice",
            "question": (
                "Should reports group by tenant timezone?\n\n"
                "Which register does this claim belong to?"
            ),
            "options": ["ledger", "rr", "oq"],
        },
        {
            "id": "item1:kind",
            "type": "choice",
            "question": "Classify the kind of this claim.",
            "options": sorted(CATEGORIES),
        },
        {
            "id": "item1:confidence",
            "type": "score",
            "question": "Probability the target and kind are right (0 to 1).",
            "min": 0.0,
            "max": 1.0,
        },
    ]
}
SYSTEMONE_STUB_RESPONSE: dict[str, Any] = {
    "answers": [
        {"id": "item0:target", "value": "ledger"},
        {"id": "item0:kind", "value": "transaction"},
        {"id": "item0:confidence", "value": 0.93},
        {"id": "item1:target", "value": "oq"},
        {"id": "item1:kind", "value": "timezone"},
        {"id": "item1:confidence", "value": 0.71},
    ]
}


def systemone_question_batch(items: list[str]) -> dict[str, Any]:
    """Map classify() *items* onto a ``/v1/systemone`` question batch.

    Per item: one Choice for the target register, one Choice for the kind
    over the closed ledger-category vocabulary, one Score for the confidence.
    Question ids are ``item<N>:<field>`` so answers reassemble in order.
    """
    questions: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        body = item.split("\n\n", 1)[-1].strip()
        for field, question in (
            ("target", f"{body}\n\nWhich register does this claim belong to?"),
            ("kind", "Classify the kind of this claim."),
            ("confidence", "Probability the target and kind are right (0 to 1)."),
        ):
            entry: dict[str, Any] = {
                "id": f"item{index}:{field}",
                "type": None,
                "question": question,
            }
            if field == "confidence":
                entry["type"] = "score"
                entry["min"] = 0.0
                entry["max"] = 1.0
            elif field == "target":
                entry["type"] = "choice"
                entry["options"] = list(TARGETS)
            else:
                entry["type"] = "choice"
                entry["options"] = sorted(CATEGORIES)
            questions.append(entry)
    return {"questions": questions}


def parse_systemone_answers(response: dict[str, Any], items: list[str]) -> list[dict[str, Any]]:
    """Reassemble a systemone answer dict into classify() result dicts.

    Choice answers may carry the option value or its index; both are
    accepted. Statement/severity/blocking are deterministic defaults — the
    decision-model class classifies and routes, it does not draft prose.
    """
    raw_answers = response.get("answers")
    if not isinstance(raw_answers, list):
        raise ClassificationError("systemone response has no 'answers' list")
    answers: dict[str, Any] = {}
    for entry in raw_answers:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            answers[entry["id"]] = entry.get("value")
    results: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        prefix = f"item{index}:"
        target = answers.get(f"{prefix}target")
        kind = answers.get(f"{prefix}kind")
        confidence = answers.get(f"{prefix}confidence")
        if isinstance(target, int):
            target = list(TARGETS)[target]
        if isinstance(kind, int):
            kind = sorted(CATEGORIES)[kind]
        if target not in TARGETS:
            raise ClassificationError(f"systemone answer {prefix}target is not a target")
        if kind not in CATEGORIES:
            raise ClassificationError(f"systemone answer {prefix}kind is not a ledger category")
        try:
            confidence = float(confidence)
        except (TypeError, ValueError) as exc:
            raise ClassificationError(
                f"systemone answer {prefix}confidence is not numeric"
            ) from exc
        results.append(
            {
                "target": target,
                "kind": kind,
                "statement": _segment_excerpt(item),
                "severity": "medium",
                "blocking": False,
                "anchor": "",
                "confidence": confidence,
            }
        )
    return results


def _segment_excerpt(item: str, limit: int = 240) -> str:
    body = item.split("\n\n", 1)[-1].strip()
    if len(body) <= limit:
        return body
    cut = body[:limit]
    return cut[: cut.rfind(" ")].rstrip() + "…"


def _systemone_http_transport(base_url: str, api_key: str) -> Any:
    """POST a systemone request dict and return the decoded response."""

    def transport(request: dict[str, Any]) -> dict[str, Any]:
        import httpx

        with httpx.Client(timeout=120.0) as client:
            response = client.post(
                f"{base_url.rstrip('/')}/v1/systemone",
                json=request,
                headers={"Authorization": f"Bearer {api_key}"},
            )
            response.raise_for_status()
            data: Any = response.json()
        if not isinstance(data, dict):
            raise ClassificationError("systemone response is not a JSON object")
        return data

    return transport


#: Workers AI metered price for @cf/cloudflare/clef-flash input tokens
#: (catalog-verified 2026-12-28; usage bills input only). The pilot reports
#: this metered cost; the account may in practice run on the Workers AI free
#: tier (observed 2026-01-01 — actual cash $0).
CLEF_PRICE_INPUT_PER_MILLION = 0.038

#: The clef-flash question set, pinned to the recorded live probes
#: (tests/fixtures/classifier-clef-flash-probes.json, DN-C3/X-C3). The target
#: question carries the explicit `none` option — Cloudflare's documented
#: abstention pattern and the v0.3.1 design for this arm.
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


def clef_request(item: str) -> dict[str, Any]:
    """Map one classify() item onto the pinned clef-flash request (DN-C3)."""
    return {"model": "clef-flash", "state": item, "questions": CLEF_QUESTIONS}


def parse_clef_answers(response: dict[str, Any], item: str) -> dict[str, Any]:
    """Map one clef-flash response onto a classify() result dict.

    The item confidence is the target answer's decoder ``confidence`` (it
    falls as the option distribution evens — Cloudflare-documented
    semantics); the calibration comparison must not equate it with arm 1's
    prose self-report (X-C4). Statement/severity/blocking are deterministic
    defaults, as for the systemone mapping.
    """
    body = response.get("result") if isinstance(response, dict) else None
    if not isinstance(body, dict) or not isinstance(body.get("answers"), dict):
        raise ClassificationError("clef response has no result.answers")
    answers = body["answers"]
    target_answer = answers.get("target") if isinstance(answers.get("target"), dict) else {}
    kind_answer = answers.get("kind") if isinstance(answers.get("kind"), dict) else {}
    target = target_answer.get("choice")
    if target not in ("ledger", "rr", "oq", "none"):
        raise ClassificationError(f"clef target choice {target!r} is out of vocabulary")
    try:
        confidence = float(target_answer.get("confidence"))
    except (TypeError, ValueError) as exc:
        raise ClassificationError("clef target answer has no numeric confidence") from exc
    kind = "none"
    if target == "ledger":
        # DN-C4: kind is free text at draft time and is validated against the
        # ledger categories at promotion time — an inconsistent joint answer
        # (ledger + "not-applicable") stays verbatim and is scored/handled
        # downstream, never a whole-run refusal.
        raw_kind = kind_answer.get("choice")
        kind = raw_kind if isinstance(raw_kind, str) and raw_kind else "other"
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    return {
        "target": target,
        "kind": kind,
        "statement": _segment_excerpt(item),
        "severity": "medium",
        "blocking": False,
        "anchor": "",
        "confidence": confidence,
        "_usage": {
            "prompt_tokens": int(usage.get("input_tokens", 0)),
            "completion_tokens": int(usage.get("output_tokens", 0)),
        },
    }


def _clef_http_transport(account_id: str, email: str, api_key: str) -> Any:
    """POST one clef-flash request to Workers AI and return the decoded body."""

    def transport(request: dict[str, Any]) -> dict[str, Any]:
        import httpx

        with httpx.Client(timeout=120.0) as client:
            response = client.post(
                f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
                "/ai/run/@cf/cloudflare/clef-flash",
                json=request,
                headers={"X-Auth-Email": email, "X-Auth-Key": api_key},
            )
            response.raise_for_status()
            data: Any = response.json()
        if not isinstance(data, dict):
            raise ClassificationError("clef response is not a JSON object")
        return data

    return transport


class ClefClassifyProvider:
    """Arm-2 provider: ``@cf/cloudflare/clef-flash`` on Cloudflare Workers AI.

    The decision-model class speaks decision questions, not chat completions:
    one ``{model, state, questions}`` request per segment, answers carrying
    the choice, per-option probabilities, and a decoder confidence (DN-C3).
    The schema→question mapping is pinned by the recorded live probes at
    ``tests/fixtures/classifier-clef-flash-probes.json``; X-C3 requires the
    replay test to pass before the re-pilot.
    """

    label = "clef-flash (arm 2)"

    def __init__(
        self,
        account_id: str,
        email: str,
        api_key: str,
        transport: Any | None = None,
    ) -> None:
        self._transport = transport or _clef_http_transport(account_id, email, api_key)
        self.last_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
        self.last_duration_s: float = 0.0
        self.last_cost_usd: float | None = None

    def classify(self, schema: type[BaseModel], items: list[str]) -> list[dict[str, Any]]:
        del schema  # clef's question model is pinned by the probe fixture
        if not items:
            return []
        start = time.monotonic()
        results: list[dict[str, Any]] = []
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0}
        try:
            for item in items:
                response = self._transport(clef_request(item))
                parsed = parse_clef_answers(response, item)
                usage = parsed.pop("_usage")
                total_usage["prompt_tokens"] += usage["prompt_tokens"]
                total_usage["completion_tokens"] += usage["completion_tokens"]
                results.append(parsed)
        except ClassificationError:
            raise
        except Exception as exc:
            raise ClassificationError(f"clef request failed: {exc}") from exc
        finally:
            self.last_duration_s = time.monotonic() - start
        self.last_usage = total_usage
        self.last_cost_usd = round(
            CLEF_PRICE_INPUT_PER_MILLION * total_usage["prompt_tokens"] / 1_000_000, 6
        )
        return results


class SystemOneClassifyProvider:
    """Arm-2 provider: a decision-model class member speaking ``/v1/systemone``.

    The Jev family (Jev/Clef/Clef-Flash/Laya — DN-C3) exposes decision
    questions (Choice/Score/Noul) rather than chat completions. The wire
    shape here is recorded-stub tested only; treat the first real-member
    response as the verification of the mapping, and pin any divergence as
    a member-specific fixture (X-C3, R10.7).
    """

    label = "systemone (arm 2)"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        transport: Any | None = None,
    ) -> None:
        self._transport = transport or _systemone_http_transport(base_url, api_key)
        self.last_duration_s: float = 0.0

    def classify(self, schema: type[BaseModel], items: list[str]) -> list[dict[str, Any]]:
        if not items:
            return []
        start = time.monotonic()
        try:
            response = self._transport(systemone_question_batch(items))
        except ClassificationError:
            raise
        except Exception as exc:
            raise ClassificationError(f"systemone request failed: {exc}") from exc
        finally:
            self.last_duration_s = time.monotonic() - start
        return parse_systemone_answers(response, items)


@dataclass(frozen=True)
class ClassifyRunSummary:
    run_log: Path
    sidecar: Path
    segments: int
    candidates: int
    pre_accepted: int
    agent_adjudication: int
    human: int


def run_classify(
    project: Path,
    paths: list[Path],
    provider: ClassifyProvider,
    settings: ClassifierSettings | None = None,
    today: date | None = None,
) -> ClassifyRunSummary:
    """Classify *paths* and write the run log + candidates sidecar (DN-C4).

    Everything lands under ``docs/intake/`` — never under ``.open-maestro/``
    (MAE-234; only ``--classifier-config`` writes there).
    """
    if not paths:
        raise ClassificationError("usage: maestro classify <path...>")
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise ClassificationError("artifact(s) not found: " + ", ".join(missing))
    settings = settings or load_classifier_settings(project)
    segments: list[MarkdownSegment] = []
    project_resolved = project.resolve()
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ClassificationError(f"cannot read {path}: {exc}") from exc
        try:
            source = path.resolve().relative_to(project_resolved)
        except ValueError:
            source = path  # outside the project: anchor with the path as given
        segments.extend(segment_markdown(source, text))
    if not segments:
        raise ClassificationError("no classifiable segments (empty artifacts)")

    items = [f"Anchor: {s.anchor}\n\n{s.body}" for s in segments]
    validated = run_classification(provider, IntakeItem, items)
    # The anchor is provenance, not a model judgment: the prompt shows it for
    # context, but the recorded value comes from the segment itself.
    classified = [
        item.model_copy(update={"anchor": item.anchor or segment.anchor})
        for item, segment in zip(validated, segments, strict=True)
    ]
    # v0.3.1 abstention channel: `none` rows are never candidates and never
    # reach the sidecar (DN-C4 — its schema stays ledger|rr|oq); they are
    # counted in the run log only.
    abstained = [item for item in classified if item.target == "none"]
    candidates = [item for item in classified if item.target != "none"]
    routed = [(route_confidence(item.confidence, settings), item) for item in candidates]

    sidecar = project / CANDIDATES_SIDECAR_PATH
    candidate_file = load_candidates(sidecar)
    next_id = 1
    if candidate_file.candidates:
        next_id = max(int(c.id.removeprefix("CL-")) for c in candidate_file.candidates) + 1
    new_candidates: list[ClassificationCandidate] = []
    for route, item in routed:
        new_candidates.append(
            ClassificationCandidate(
                id=f"CL-{next_id}",
                target=item.target,
                kind=item.kind,
                statement=item.statement,
                severity=item.severity,
                blocking=item.blocking,
                anchor=item.anchor or "",
                confidence=item.confidence,
                origin="classifier",
                promoted_to="",
            )
        )
        next_id += 1
    candidate_file.candidates.extend(new_candidates)
    save_candidates(sidecar, candidate_file)

    counts = {route: 0 for route in ROUTES}
    for route, _ in routed:
        counts[route] += 1
    day = today or date.today()
    run_log = project / RUN_LOG_DIR / f"classifier-{day.isoformat()}.md"
    run_log.parent.mkdir(parents=True, exist_ok=True)
    provider_label = getattr(provider, "label", type(provider).__name__)
    lines = [
        f"# Classifier run log — {day.isoformat()}",
        "",
        f"- run at: {iso_z()} (UTC)",
        f"- provider: {provider_label} (advisory pre-pass; registers ratify)",
        f"- artifacts: {len(paths)} file(s): " + ", ".join(str(p) for p in paths),
        f"- segments classified: {len(segments)}",
        f"- segments abstained (target none): {len(abstained)}",
        (
            f"- routing (route_high={settings.route_high}, "
            f"route_low={settings.route_low}): {counts[ROUTE_PRE_ACCEPTED]} pre-accepted, "
            f"{counts[ROUTE_AGENT]} agent adjudication, {counts[ROUTE_HUMAN]} human"
        ),
        "",
        "| id | target | kind | severity | blocking | confidence | route | anchor |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for (route, item), candidate in zip(routed, new_candidates, strict=True):
        lines.append(
            f"| {candidate.id} | {item.target} | {item.kind} | {item.severity} | "
            f"{'yes' if item.blocking else 'no'} | {item.confidence:.2f} | {route} | "
            f"{item.anchor} |"
        )
    lines.append("")
    lines.append(
        "Candidates are drafts tagged `origin: classifier`; intake-003 ratifies "
        "`target: ledger` rows into the verification ledger (`--verify-ledger` "
        "gates every promoted row). See the sidecar for full statements."
    )
    atomic_write_text(run_log, "\n".join(lines) + "\n")

    return ClassifyRunSummary(
        run_log=run_log,
        sidecar=sidecar,
        segments=len(segments),
        candidates=len(new_candidates),
        pre_accepted=counts[ROUTE_PRE_ACCEPTED],
        agent_adjudication=counts[ROUTE_AGENT],
        human=counts[ROUTE_HUMAN],
    )


def classify_paths(
    project: Path,
    paths: list[Path],
    provider: ClassifyProvider | None = None,
    settings: ClassifierSettings | None = None,
) -> int:
    """``maestro classify <path...>`` — returns the process exit code."""
    summary = run_classify(
        project,
        paths,
        provider if provider is not None else build_classify_provider(),
        settings=settings,
    )
    print(
        f"classifier: {summary.candidates} candidate(s) from {summary.segments} "
        f"segment(s) — {summary.pre_accepted} pre-accepted, "
        f"{summary.agent_adjudication} agent adjudication, {summary.human} human; "
        f"{summary.segments - summary.candidates} abstained (target none). "
        f"Run log: {summary.run_log}; candidates: {summary.sidecar}"
    )
    return 0
