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
    the ledger categories at promotion time (DN-C4).
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target: Literal["ledger", "rr", "oq"]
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
    "'ledger'), a project risk (target 'rr'), or an open question for the "
    "blueprint contract (target 'oq'). For 'ledger', 'kind' must be one of: "
    "contract, other, perf, state-sync, timezone, transaction, ui. 'severity' "
    "is high, medium, or low. 'statement' is one sentence. 'blocking' is true "
    "only when the segment says an unresolved point blocks downstream work. "
    "Answer for every segment, in order, as JSON only. 'confidence' is your "
    "probability that the target and kind are right, between 0 and 1 — report "
    "it honestly; the registers that ratify your drafts are measured against "
    "it."
)


def _envelope_schema(item_schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"results": {"type": "array", "items": item_schema}},
        "required": ["results"],
        "additionalProperties": False,
    }


class OpenAIClassifyProvider:
    """Arm-1 provider: batched structured-output call over ``OpenAISDKRuntime``.

    One request classifies every segment; the JSON envelope carries one result
    per item in order. The call is synchronous to the caller — the provider
    owns its own event loop — so it must be invoked from synchronous code
    (the ``maestro classify`` CLI path), never inside a running loop.
    """

    label = "openai-sdk (arm 1)"

    def __init__(self, runtime: OpenAISDKRuntime) -> None:
        self._runtime = runtime

    def classify(self, schema: type[BaseModel], items: list[str]) -> list[dict[str, Any]]:
        if not self._runtime.is_available():
            raise ClassificationError(
                "no OpenAI-compatible provider is available for the classifier "
                "(set OPENAI_API_KEY/OPENAI_BASE_URL or start a local Ollama)"
            )
        item_schema = schema.model_json_schema()
        prompt = "Classify these segments. Return only the JSON object.\n\n" + "\n\n".join(
            f"Segment {i}:\n{item}" for i, item in enumerate(items)
        )
        parsed: Any
        try:
            parsed = asyncio.run(
                self._runtime.structured_completion(
                    prompt,
                    _envelope_schema(item_schema),
                    temperature=0.0,
                )
            )
        except Exception as exc:
            raise ClassificationError(f"classification request failed: {exc}") from exc
        if not isinstance(parsed, dict) or not isinstance(parsed.get("results"), list):
            raise ClassificationError("classifier response is not a {'results': [...]} object")
        return [r for r in parsed["results"] if isinstance(r, dict)]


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
    routed = [(route_confidence(item.confidence, settings), item) for item in classified]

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
        f"{summary.agent_adjudication} agent adjudication, {summary.human} human. "
        f"Run log: {summary.run_log}; candidates: {summary.sidecar}"
    )
    return 0
