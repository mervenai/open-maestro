"""The console's committed REST contract (DN-e2-10, e2 slice B1.0).

Why: e1's contract was a table in a doc, and event names and fields drifted
between the backend and the SPA (e1 retro §3 row 6). Every ``/api/*`` route
now declares one of these models as its ``response_model`` (and its request
body as one of the ``*Body`` models), so ``create_app().openapi()`` is the
contract. ``scripts/dump_openapi.py`` writes it to ``docs/api/openapi.json``;
``npm run gen:api`` turns that into ``ui/src/api/schema.d.ts``; CI fails when
either is stale (``docs/api/console-contract-e2.md``).

What: request bodies, response envelopes and the UI-only view models. Models
the domain already owns are **imported and re-exported**, never redefined:
``RunRecord``/``RunStep``/``TokenUsage``/``PermissionDenial`` from
``turns.records``, ``MilestonePlan``/``Milestone``/``Blocker``/``Summary`` from
``milestones.models``, the artifact diff models from ``milestones.artifact_diff``,
``ProjectEntry`` from ``ui.registry``, ``LiveServer`` from ``ui.consoles``.
The dependency only points this way: ``turns/`` and
``milestones/`` never import ``open_maestro.ui`` (the ``[ui]`` extra is optional).

Contract models forbid unknown keys (``extra="forbid"``), so a handler that
starts returning a key the contract does not declare fails its tests instead
of having the key silently dropped. Only the run-event frame is open (each
event type carries its own payload keys). Fields with a default are still
*required* in the response schema (``json_schema_serialization_defaults_required``)
because the server always sends them.

This module imports pydantic only (no FastAPI), like the domain models.

Test: tests/test_api_contract_e2.py validates tests/fixtures/api/*.json and
live responses against these models.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from open_maestro.milestones.artifact_diff import (
    ArtifactDiff,
    ArtifactFile,
    ArtifactFileDiff,
    ArtifactList,
    DiffBase,
)
from open_maestro.milestones.models import (
    Artifact,
    Blocker,
    Epic,
    Milestone,
    MilestonePlan,
    MilestoneStatus,
    Summary,
)
from open_maestro.todos.models import TodoItem, TodoStatus
from open_maestro.turns.critic_gates import (
    CRITIC_DECISION_EVENT,
    CRITIC_GATE_EVENT,
    POST_HOC_DECISIONS,
    CriticDecision,
    CriticFinding,
    CriticGate,
    CriticGatePayload,
    CriticModeSetting,
    DecidedBy,
    DecisionWord,
)
from open_maestro.turns.records import (
    PermissionDenial,
    RunRecord,
    RunStatus,
    RunStep,
    TokenUsage,
)
from open_maestro.turns.usage_rollup import GroupBy
from open_maestro.ui.consoles import LiveServer
from open_maestro.ui.registry import ProjectEntry, ProjectSummary

__all__ = [
    "AgentInfo",
    "AgentList",
    "CapabilityConfigError",
    "AnswerBody",
    "ApiError",
    "Artifact",
    "ArtifactCheck",
    "ArtifactDiff",
    "ArtifactFile",
    "ArtifactFileDiff",
    "ArtifactList",
    "AwaitingBatch",
    "AwaitingInput",
    "AwaitingQuestion",
    "Blocker",
    "BlockerAdded",
    "BlockerResolution",
    "BlockerResolved",
    "CancelAccepted",
    "ConsoleDefault",
    "CostTier",
    "CriterionChange",
    "CriterionChangeResult",
    "CriticDecision",
    "CriticDecisionBody",
    "CriticDecisionEvent",
    "CriticDecisionResult",
    "CriticFinding",
    "CriticGate",
    "CriticGateEvent",
    "DataHandling",
    "DiffBase",
    "Epic",
    "EpicView",
    "ERROR_RESPONSES",
    "FieldError",
    "FollowUpAccepted",
    "FollowUpBody",
    "GateDoc",
    "GateDocList",
    "GateRow",
    "GateStatus",
    "Health",
    "InitSuggestion",
    "InvalidRequest",
    "Interaction",
    "InteractionChoice",
    "InteractionList",
    "LiveServer",
    "LockStatus",
    "MemoryNote",
    "MemoryNoteCreate",
    "MemorySearchResult",
    "MemorySearchResults",
    "MemoryStatus",
    "Milestone",
    "MilestonePlan",
    "MilestonePlanView",
    "MilestoneStatus",
    "MilestoneView",
    "ModelCatalog",
    "ModelInfo",
    "NewBlocker",
    "OpenResult",
    "PermissionDenial",
    "PersonaReport",
    "PinRequest",
    "PreviewStep",
    "ProjectEntry",
    "ProjectInfo",
    "ProjectInitResult",
    "ProjectItem",
    "ProjectList",
    "ProjectSummary",
    "PromptCard",
    "PromptHistory",
    "PromptInputField",
    "PromptList",
    "PromptMilestone",
    "REFUSAL_RESPONSES",
    "RulingsBody",
    "RunAccepted",
    "RunBody",
    "RunDetail",
    "RunEvent",
    "RunEventList",
    "RunList",
    "RunRecord",
    "RunStatus",
    "RunStep",
    "SessionReset",
    "StatusChange",
    "StatusChangeResult",
    "Summary",
    "Todo",
    "TodoCreate",
    "TodoList",
    "TodoPatch",
    "TodoResult",
    "TodoStatus",
    "TodoUpdatedEvent",
    "TokenUsage",
    "TurnPreview",
    "VALIDATION_RESPONSES",
    "event_payloads",
]

#: Response models: unknown keys are an error, and every field is in ``required``.
_STRICT = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)


class _Contract(BaseModel):
    """Why/What: the base of every response model defined here (see ``_STRICT``).
    Test: Health(status="ok", version="1", x=1) raises ValidationError."""

    model_config = _STRICT


# --------------------------------------------------------------------------
# Errors


class ApiError(BaseModel):
    """Why: every refusal shares one envelope (e1 build plan §4.2).
    What: ``{error, detail, ...}``; routes add context keys (``path``,
    ``holder``, ``required_missing``, ``problems``, ``errors``...), so it is open.
    Test: ApiError.model_validate({"error": "drift", "detail": "x", "path": "p"})."""

    model_config = ConfigDict(extra="allow")

    error: str
    detail: str


class FieldError(_Contract):
    """One rejected field of an invalid request (``loc`` as FastAPI reports it)."""

    loc: list[str | int]
    msg: str


class InvalidRequest(_Contract):
    """The 422 body of any request that fails validation (``ui/app.py`` handler)."""

    error: Literal["invalid_request"]
    detail: str
    errors: list[FieldError]


#: MAE-282 (V3-03): length caps on free-text request fields (``invalid_request``
#: above them); a refusal echoes at most ``ECHO_MAX_CHARS`` of a value (MAE-270).
PIN_MAX_CHARS = 128
CRITERION_MAX_CHARS = 1000
REASON_MAX_CHARS = 500
FOLLOW_UP_MAX_CHARS = 20_000
ECHO_MAX_CHARS = 100

#: Documents the app's 422 envelope on every route instead of FastAPI's default
#: ``HTTPValidationError`` (which this app never sends).
VALIDATION_RESPONSES: dict[int | str, dict[str, object]] = {
    422: {"model": InvalidRequest, "description": "Invalid request."}
}

#: The 422 of a route whose handler also refuses a well-formed value with its
#: own code (``invalid_status``, ``reason_required``, ``unknown_criterion``,
#: ``invalid_blocker``, ``unknown_pin``, ``unknown_agent``,
#: ``invalid_since``, ``unknown_question``, ``invalid_value``, ``invalid_decision``,
#: ``doc_out_of_scope``): either envelope.
REFUSAL_RESPONSES: dict[int | str, dict[str, object]] = {
    422: {
        # Union, not ``|``: FastAPI takes the response model as a runtime type.
        "model": Union[InvalidRequest, ApiError],  # noqa: UP007
        "description": "Invalid request, or a value this route refuses (its own code).",
    }
}

#: Every route's refusals (401, 403, 404, 409, 413, 500, 503...) share ``ApiError``.
ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    "4XX": {"model": ApiError, "description": "Refused: ``{error, detail, ...}``."},
    "5XX": {"model": ApiError, "description": "Failed: ``{error, detail, ...}``."},
}


# --------------------------------------------------------------------------
# Project, health, init


class Health(_Contract):
    """``GET /api/health``."""

    status: Literal["ok"]
    version: str


class LockStatus(_Contract):
    """``GET /api/project`` ``lock``: who holds the project's run slot (never taken)."""

    held: bool
    pid: int | None
    surface: str | None
    run_id: str | None
    started: str | None


class DataHandling(_Contract):
    """``GET /api/project`` ``data_handling`` (MAE-207): where a turn's prompts go."""

    runtime_kind: Literal["local", "paid", "unknown"]
    providers: list[str]
    pinned: bool


class ProjectInfo(_Contract):
    """``GET /api/project``: the served project's identity, lock and trust note."""

    name: str
    path: str
    registry_id: str
    initialized: bool
    version: str
    lock: LockStatus | None
    demo: bool
    data_handling: DataHandling
    #: e2 B1.4 (DN-e2-3): ``off`` with the critic gate disabled (the demo),
    #: ``blocking`` under ``--critic-blocking``, else ``advisory``. Read-only:
    #: no per-run toggle in the console.
    critic_mode: CriticModeSetting
    #: e3 S2 (QA F-1): an invalid capability file, as on ``GET /api/models``.
    config_error: CapabilityConfigError | None = None


class InitSuggestion(_Contract):
    """One detector suggestion in ``POST /api/project/init`` (``detected`` is a count)."""

    epic_id: str
    milestone_id: str
    suggested_status: MilestoneStatus
    confidence: float
    reason: str
    detected: int
    missing_required: list[str]


class ProjectInitResult(_Contract):
    """``POST /api/project/init`` (201 created, 200 already initialised)."""

    initialized: bool
    already_initialized: bool
    project_id: str
    epics: int
    milestones: int
    overall_completion: int
    suggestions: list[InitSuggestion]


# --------------------------------------------------------------------------
# Milestones


class ArtifactCheck(_Contract):
    """Per-milestone live artifact check (MAE-122); ``producers`` maps each
    ``required_missing`` glob to the playbook prompts that write it (MAE-242)."""

    required_missing: list[str]
    detected: list[str]
    producers: dict[str, list[str]]


class MilestoneView(Milestone):
    """A ``Milestone`` as ``GET /api/milestones`` serves it: plus the live
    ``artifact_check`` and the ``gate_advisory`` lines (in-progress milestones only)."""

    model_config = _STRICT

    artifact_check: ArtifactCheck
    gate_advisory: list[str]


class EpicView(Epic):
    """An ``Epic`` whose milestones are ``MilestoneView``."""

    model_config = _STRICT

    milestones: list[MilestoneView] = Field(default_factory=list)


class MilestonePlanView(MilestonePlan):
    """``GET /api/milestones`` (also the 200 body of restore and acknowledge-external):
    the plan plus ``gate_advisory`` text, the ``etag`` to send back with mutations
    and ``warnings`` (``plan_unreadable: ...``, ``plan_externally_modified: ...``)."""

    model_config = _STRICT

    epics: list[EpicView] = Field(default_factory=list)
    gate_advisory: str
    etag: str
    warnings: list[str]


class StatusChange(BaseModel):
    """Body of ``PATCH /api/milestones/{epic}/{ms}``."""

    status: str
    progress: int | None = Field(None, ge=0, le=100)
    force: bool = False
    note: str | None = None
    etag: str | None = None
    #: Required with ``force`` (MAE-242/AC2): recorded on the plan, redacted.
    reason: str | None = Field(None, max_length=REASON_MAX_CHARS)
    #: The Mark complete sheet's ticks, stored with the completion (DN-e2.1-2).
    exit_criteria_met: list[Annotated[str, Field(max_length=CRITERION_MAX_CHARS)]] | None = None


class NewBlocker(BaseModel):
    """Body of ``POST .../blockers``."""

    description: str = Field(..., min_length=1)
    owner: str | None = None
    etag: str | None = None


class BlockerResolution(BaseModel):
    """Optional body of ``DELETE .../blockers/{id}``."""

    resolution: str | None = None
    etag: str | None = None


class StatusChangeResult(_Contract):
    """``PATCH /api/milestones/{epic}/{ms}`` 200."""

    milestone: Milestone
    old_status: MilestoneStatus
    summary: Summary
    etag: str


class BlockerAdded(_Contract):
    """``POST /api/milestones/{epic}/{ms}/blockers`` 201."""

    blocker: Blocker
    milestone_status: MilestoneStatus
    summary: Summary
    etag: str


class BlockerResolved(_Contract):
    """``DELETE /api/milestones/{epic}/{ms}/blockers/{id}`` 200."""

    blocker: Blocker
    summary: Summary
    etag: str


# --- e2.1 S5 (MAE-275, DN-e2.1-2): exit criteria ticked by the operator ------


class CriterionChange(BaseModel):
    """Body of ``PATCH /api/milestones/{epic}/{ms}/criteria``."""

    criterion: str = Field(..., max_length=CRITERION_MAX_CHARS)
    met: bool
    etag: str | None = None


class CriterionChangeResult(_Contract):
    """``PATCH /api/milestones/{epic}/{ms}/criteria`` 200: the milestone with
    its ``exit_criteria_met`` and the new plan ``etag``."""

    milestone: Milestone
    etag: str


# --------------------------------------------------------------------------
# Projects (the picker)


class ProjectItem(ProjectEntry):
    """A registry entry plus the console serving it right now, if any."""

    model_config = _STRICT

    live: LiveServer | None = None


class ProjectList(_Contract):
    """``GET /api/projects`` body."""

    projects: list[ProjectItem]


class PinRequest(BaseModel):
    """``POST /api/projects/{id}/pin`` body."""

    pinned: bool


class OpenResult(_Contract):
    """``POST /api/projects/{id}/open`` body: where to send the browser."""

    url: str
    mode: Literal["existing", "spawned"]
    port: int
    pid: int


# --------------------------------------------------------------------------
# Prompts (Launch)


class PromptMilestone(_Contract):
    """The milestone a ``GET /api/prompts`` answer is for."""

    id: str
    name: str
    epic_id: str


class PromptInputField(_Contract):
    """One declared prompt input as a Launch form field. ``label`` (the input's
    ``question``, else its name) and ``default`` are raw playbook YAML, so any JSON
    value may arrive: the route JSON-encodes them as e1 did (a YAML date becomes
    its ISO string; lists, mappings and numbers stay as they are)."""

    key: str
    label: JsonValue
    default: JsonValue
    remembered: str | None


class PromptHistory(_Contract):
    """When a prompt last ran and how (newest run record with its id)."""

    last_run_at: str | None
    status: str | None
    cost: float | None
    run_count: int


class PromptCard(_Contract):
    """One prompt card on the Launch screen (``after_satisfied`` false = gated)."""

    id: str
    title: str
    agent_hint: str | None
    read_only: bool
    after: str | list[str] | None
    after_satisfied: bool
    tags: list[str]
    artifact_target: str | None
    text: str
    inputs: list[PromptInputField]
    history: PromptHistory | None


class PromptList(_Contract):
    """``GET /api/prompts?milestone=``."""

    milestone: PromptMilestone | None
    prompts: list[PromptCard]


# --------------------------------------------------------------------------
# Runs


class RunBody(BaseModel):
    """Why: the Launch and Ask screens describe one turn (design Appendix C).
    What: ``text`` or ``prompt_id`` (at least one); per-turn pins and toggles.
    ``permission_mode`` may only be ``auto`` (D-6). Unknown keys are ignored.
    Test: {} -> 422; {"text": "x", "permission_mode": "yolo"} -> 422.
    """

    model_config = ConfigDict(extra="ignore", protected_namespaces=())

    text: str | None = None
    prompt_id: str | None = None
    input_answers: dict[str, str] | None = None
    agent_id: str | None = Field(None, max_length=PIN_MAX_CHARS)
    model: str | None = Field(None, max_length=PIN_MAX_CHARS)
    runtime: str | None = Field(None, max_length=PIN_MAX_CHARS)
    # None = the console default (``--chain/--no-chain``, on when unset), off
    # for read-only prompts (MAE-201). TurnRequest.chain keeps its own default.
    chain: bool | None = None
    swarm: bool = False
    dry_run: bool = False
    read_only: bool | None = None
    prefer_local: bool = False
    edited: bool = False
    permission_mode: Literal["auto"] | None = None

    @model_validator(mode="after")
    def _needs_a_task(self) -> RunBody:
        if not (self.text or "").strip() and not (self.prompt_id or "").strip():
            raise ValueError("give 'text' or 'prompt_id'")
        return self


class RunAccepted(_Contract):
    """202 of ``POST /api/runs`` and ``POST /api/awaiting-input``."""

    run_id: str


class RunList(_Contract):
    """``GET /api/runs?limit=``: newest first, REPL/CLI/UI runs alike."""

    runs: list[RunRecord]


class RunDetail(RunRecord):
    """``GET /api/runs/{id}``: the record plus ``result_text`` (``<id>.md``, null when absent)."""

    model_config = ConfigDict(
        validate_assignment=True,
        extra="forbid",
        json_schema_serialization_defaults_required=True,
    )

    result_text: str | None


class RunEvent(BaseModel):
    """One line of ``<id>.ndjson`` with its 1-based ``seq``. The payload keys of
    each event type follow ``event``/``run_id`` at the top level, then ``ts``
    (ISO time), so the frame is open (``additionalProperties``). ``ts`` is not
    declared so that the serialised key order stays exactly the ndjson line's.
    ``event`` and ``run_id`` are optional: a valid-JSON line without them is
    served as it is in the file (the route excludes unset keys)."""

    model_config = ConfigDict(extra="allow")

    seq: int
    event: str | None = None
    run_id: str | None = None


class RunEventList(_Contract):
    """``GET /api/runs/{id}/events``."""

    events: list[RunEvent]


class CancelAccepted(_Contract):
    """``POST /api/runs/{id}/cancel`` 202."""

    run_id: str
    status: Literal["cancelling"]


class CriticGateEvent(CriticGatePayload):
    """``chain.critic_gate`` payload (e2 B1.2, DN-e2-5), on SSE and in
    ``<id>.ndjson`` after the frame keys (``seq``, ``event``, ``run_id``, ``ts``).
    One event per critic pass, every path: ``scope`` is ``chain`` (a chain
    step's code critic, or the artifact critic after the final step; a
    planner-chosen ``code-critic`` step is a step, not a pass, and emits
    none), ``turn`` (single-agent code or artifact critic) or
    ``swarm`` (the aggregate critic). ``verdict`` is ``PASS|WARN|BLOCK``
    (``APPROVE`` normalised). ``step``/``total`` only on chain-step gates,
    ``review_path`` only for the artifact critic. Not a route response, so it
    is added to the OpenAPI components by ``ui/app.py``."""

    model_config = ConfigDict(extra="forbid")


#: Longest note a post-hoc decision may carry (the 64 KiB body cap is the outer bound).
DECISION_NOTE_MAX_CHARS = 2000


class CriticDecisionBody(BaseModel):
    """Why: MAE-132/AC3: acknowledge or override an ended run's critic gate,
    with an optional note (DN-e2-4; spec §5.3).
    What: ``{decision: "acknowledged" | "overridden", note?: str | null}``.
    ``decision`` is any string at parse time, so a word outside the two is the
    route's own ``422 invalid_decision`` (the schema still lists the two); a
    missing ``decision`` or a note over 2000 characters is ``invalid_request``.
    Test: CriticDecisionBody(decision="overridden").note is None."""

    decision: str = Field(json_schema_extra={"enum": list(POST_HOC_DECISIONS)})
    note: str | None = Field(default=None, max_length=DECISION_NOTE_MAX_CHARS)


class CriticDecisionResult(_Contract):
    """``POST /api/runs/{id}/critic-gates/{n}/decision`` 200: the gate with its decisions."""

    gate: CriticGate


class CriticDecisionEvent(BaseModel):
    """``critic.decision`` payload (spec §5.2): one per decision on a gate, on
    SSE and in ``<id>.ndjson``. Post hoc (B1.3) from the decision endpoint
    (``acknowledged``/``overridden``, ``decided_by: operator``); live (B1.4)
    from the chain (``approved``/``rejected``). The record row adds ``at`` and
    ``surface``; on the wire the frame's ``ts`` is the time."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    n: int
    decision: DecisionWord
    note: str | None
    decided_by: DecidedBy


class GateRow(_Contract):
    """One row of ``GET /api/gates?doc=``. ``kind: persona``: a review-ledger
    gate (``gate`` is ``persona:<name>``, ``mode: review``, ``result`` is
    ``pass|fail|skipped|carried|missing``; ``carried_from`` names the sha a
    ``carry()`` moved it from). ``kind: critic``: one critic gate of a retained
    run whose ``files`` include the doc (``gate`` is the critic agent,
    ``result`` its verdict, ``decision`` the latest decision word, ``run_id``
    and ``n`` locate it, ``at`` is when the run ended, ``sha`` is the doc's
    current sha and ``current`` says whether the run ended after the doc's
    last ledger record of those bytes, or after the file's last change when
    they have none). Keys that do not apply are null."""

    gate: str
    kind: Literal["persona", "critic"]
    result: str
    mode: Literal["review", "advisory", "blocking"]
    decision: DecisionWord | None
    run_id: str | None
    n: int | None
    at: str | None
    carried_from: str | None
    sha: str | None
    current: bool | None


class GateStatus(_Contract):
    """``GET /api/gates?doc=``: the ledger's verdict on the doc's current bytes
    (``gate_passed``/``problems`` = ``GateLedger.check(doc, "deep-review")``,
    as ``maestro --review`` reports) and the merged persona and critic rows.
    Critic rows come from retained records only (the newest 200 runs)."""

    doc: str
    sha: str
    profile: str
    gate_passed: bool
    problems: list[str]
    rows: list[GateRow]


class GateDoc(_Contract):
    """One doc of ``GET /api/gates/docs`` (e2 B2, the Gates & Review doc
    picker): a blueprint artifact on disk or an in-scope doc named in a
    retained run's critic gate ``files``. ``reviewed``: the ledger has a row
    for the current ``sha``; ``gate_passed``: ``GateLedger.check(doc,
    "deep-review")`` (true when not ``gated``); ``critic_gates``: gates of
    retained runs that touched it; ``open_blocks``: BLOCK gates without a
    decision."""

    doc: str
    gated: bool
    sha: str
    reviewed: bool
    gate_passed: bool
    critic_gates: int
    open_blocks: int


class GateDocList(_Contract):
    """``GET /api/gates/docs``: open BLOCKs first, then gates not passed, then by path."""

    docs: list[GateDoc]


class PersonaReport(_Contract):
    """``GET /api/gates/report?doc=&persona=`` (e2 B2, MAE-133): the persona's
    report under ``.open-maestro/reviews/<doc-stem>-<sha>/<persona>.md`` for the
    doc's current bytes, or for the ``sha`` a ``carried`` row was moved from.
    ``text`` is model-written markdown, redacted, cut at 256 KiB
    (``truncated``); the console renders it as text, never as HTML."""

    doc: str
    persona: str
    sha: str
    path: str
    text: str
    truncated: bool


class ReviewPersona(_Contract):
    """One persona of a ``ReviewEntry``: its latest ledger row on that sha
    (``result`` ``pass|fail|skipped|carried|missing``; ``carried`` rows name
    ``carried_from``; ``at`` is the ledger's local time, no zone) and whether
    the review dir holds its report (``has_report``)."""

    persona: str
    result: str
    counts: dict[str, int]
    reason: str | None
    carried_from: str | None
    at: str | None
    has_report: bool


class ReviewEntry(_Contract):
    """One stored review of ``GET /api/reviews`` (e2 B1.5, MAE-133): a
    ``.open-maestro/reviews/<stem>-<sha16>/`` dir or a ledger version of a known
    doc's current bytes. ``doc`` is null when no known doc has that stem (or
    several do and none has these bytes); ``current``: the sha is the doc's
    current bytes; ``stale``: the doc has changed since (OQ-e2-4);
    ``gate_passed``: the ledger's deep-review verdict on that sha; ``at``
    (UTC): latest ledger time, else the dir's mtime; ``run_id``: the
    ``cli-review`` run that wrote it, when a retained record matches."""

    id: str
    doc: str | None
    sha: str
    profile: str
    gate_passed: bool
    current: bool
    stale: bool
    at: str | None
    run_id: str | None
    personas: list[ReviewPersona]


class ReviewList(_Contract):
    """``GET /api/reviews?doc=&limit=``: newest first."""

    reviews: list[ReviewEntry]


class ReviewReport(_Contract):
    """``GET /api/reviews/{review_id}/{persona}`` (e2 B1.5): one stored report
    of any listed review, stale ones included; ``text`` redacted and cut at
    256 KiB as in ``PersonaReport``."""

    review_id: str
    persona: str
    sha: str
    path: str
    text: str
    truncated: bool


# --------------------------------------------------------------------------
# Inbox: awaiting input and mid-turn interactions


class AwaitingQuestion(_Contract):
    """One agent question; ``id`` is its 1-based position, ``register_id`` the agent's id."""

    id: str
    register_id: str
    prompt: str
    recommendation: str
    blocks: str
    audience: str
    options: list[str]


class AwaitingBatch(_Contract):
    """The open awaiting-input marker (``id`` = ``created`` = the marker's ``created_at``)."""

    id: str
    created: str
    source: str
    source_run_id: str | None
    questions: list[AwaitingQuestion]


class AwaitingInput(_Contract):
    """``GET /api/awaiting-input``."""

    batch: AwaitingBatch | None


class RulingsBody(BaseModel):
    """Why/What: ``{batch_id, answers: {question id: text | "DEFER"}}``.
    Test: missing batch_id -> 422."""

    batch_id: str
    answers: dict[str, str]


class InteractionChoice(_Contract):
    """A select/checkbox choice."""

    value: str
    label: str


class Interaction(BaseModel):
    """One open WebIO question. ``choices`` is present for select/checkbox only
    (the route serialises with ``exclude_unset``, so a confirm has no such key)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    run_id: str | None
    key: str
    kind: Literal["confirm", "select", "checkbox", "text"]
    message: str
    default: JsonValue
    created: str
    choices: list[InteractionChoice] | None = None


class InteractionList(_Contract):
    """``GET /api/interactions``."""

    pending: list[Interaction]


class AnswerBody(BaseModel):
    """Why/What: ``{"value": ...}``; the key is required, ``null`` means Esc.
    Test: {} -> 422."""

    value: JsonValue


# --------------------------------------------------------------------------
# Catalogue and session


class ModelInfo(_Contract):
    """One catalogue model, listed under the runtime that would serve it."""

    id: str
    name: str
    runtime: str
    tier: str
    cost_level: str
    available: bool


class CostTier(_Contract):
    """A model's capability tier and cost level, as the catalogue rates it (MAE-214)."""

    tier: str
    cost_level: str


class ConsoleDefault(_Contract):
    """The console's ``--runtime``/``--model`` pins (null = the router decides) and
    the chain toggle's default for a non-read-only turn (MAE-201). e2.1 S1:
    ``chain_supported``/``swarm_supported`` say whether this console can chain or
    swarm at all (false on a scripted console, MAE-198) and ``chain_forced_reason``
    says why not; ``cost_tier`` rates the console default (MAE-214; null when the
    router picks per task)."""

    runtime: str | None
    model: str | None
    chain: bool
    chain_supported: bool
    swarm_supported: bool
    chain_forced_reason: str | None
    cost_tier: CostTier | None


class CapabilityConfigError(_Contract):
    """An invalid capability file (e3 S2, DN-e3.3): its path, the 1-based line
    when the parser knows it, and a redacted message. While it is set the
    catalogue is the packaged one."""

    file: str
    line: int | None
    message: str


class ModelCatalog(_Contract):
    """``GET /api/models``; ``config_error`` (e3 S2) names an invalid capability file."""

    models: list[ModelInfo]
    default: ConsoleDefault
    config_error: CapabilityConfigError | None = None


class AgentInfo(_Contract):
    """One agent of the console's tiered registry."""

    id: str
    name: str
    role: str


class AgentList(_Contract):
    """``GET /api/agents``."""

    agents: list[AgentInfo]


class SessionReset(_Contract):
    """``POST /api/session/reset``: the dropped session id, or null."""

    reset: bool
    session_id: str | None


# --------------------------------------------------------------------------
# Todos & Notes (e2 B3, MAE-135; DN-e2-8, DN-e2-9)

#: The ``note_type`` values the console's "Remember" form offers (DN-e2-8).
MemoryNoteType = Literal["note", "decision", "gotcha", "milestone"]


class Todo(TodoItem):
    """One todo from ``.open-maestro/todos.json`` (the domain ``TodoItem``,
    strict). ``updated_at`` is the item's version: send it back as
    ``If-Match: "<updated_at>"`` on PATCH and DELETE (DN-e2-9)."""

    model_config = _STRICT


class TodoList(_Contract):
    """``GET /api/todos``: open todos (pending, in progress, blocked) unless ``all``."""

    todos: list[Todo]


class TodoResult(_Contract):
    """``POST /api/todos`` (201) and ``PATCH /api/todos/{id}`` (200)."""

    todo: Todo


class TodoCreate(BaseModel):
    """Body of ``POST /api/todos``; a blank ``title`` is ``422 invalid_todo``."""

    title: str = Field(..., max_length=500)
    description: str | None = Field(None, max_length=4000)
    tags: list[str] | None = None


class TodoPatch(BaseModel):
    """Body of ``PATCH /api/todos/{id}``: only the keys sent change. ``status`` is
    a ``TodoStatus`` value, else ``422 invalid_status``."""

    title: str | None = Field(None, max_length=500)
    description: str | None = Field(None, max_length=4000)
    status: str | None = None
    tags: list[str] | None = None


class TodoUpdatedEvent(_Contract):
    """``todo.updated`` payload (B3.1): the todo's id and its status after the
    change, ``deleted`` when it was removed."""

    id: str
    status: TodoStatus | Literal["deleted"]


class MemoryStatus(_Contract):
    """``GET /api/memory/status`` (DN-e2-8). ``available`` only for the Basic
    Memory backend outside demo mode; ``reason`` says why not."""

    available: bool
    backend: Literal["basic-memory", "kuzu"] | None
    project: str | None
    reason: str | None


class MemorySearchResult(_Contract):
    """One memory search hit (``BasicMemoryClient.search``)."""

    title: str
    permalink: str
    snippet: str


class MemorySearchResults(_Contract):
    """``GET /api/memory/search?q=&limit=``."""

    results: list[MemorySearchResult]


class MemoryNoteCreate(BaseModel):
    """Body of ``POST /api/memory/notes``. Blank ``content`` is ``422
    empty_note``; content holding a secret is ``422 secret_detected``."""

    content: str = Field(..., max_length=20_000)
    note_type: MemoryNoteType = "note"


class MemoryNote(_Contract):
    """``POST /api/memory/notes``: the stored note (``201``), or the existing one
    with ``duplicate: true`` (``200``) when identical content is already stored."""

    title: str
    permalink: str
    path: str = Field(..., description="Project-relative: ``memory/<slug>.md``.")
    duplicate: bool


# --- e2.1 S2 (MAE-195): live usage events ------------------------------------


class RuntimeUsageEvent(BaseModel):
    """``runtime.usage`` payload (e2.1 S2): one runtime call's streamed usage so
    far, published when a claude-cli assistant message reports ``usage`` (or
    replayed by a demo script). A lower bound until the call's ``result``:
    ``input_tokens`` counts main-thread messages, ``output_tokens`` all
    messages without thinking tokens. ``source`` is ``cli-stream`` when
    bridged from claude-cli. ``call_id`` names the runtime call (concurrent
    swarm workers share a run id); the meter keeps one estimate per call. On
    SSE and in ``<id>.ndjson``."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    input_tokens: int = Field(..., ge=0)
    output_tokens: int = Field(..., ge=0)
    source: Literal["cli-stream"] | None = None
    call_id: str | None = None


class RunUsageEvent(BaseModel):
    """``run.usage`` payload (e2.1 S2, X-3): the run's running totals from the
    per-run meter (``turns/usage_meter.py``), at most one estimate per second:
    completed calls summed plus the call in progress. ``cost_partial`` is true
    while a call is in progress (its output and cost are lower bounds, shown
    with "≥") or when a counted call reported no cost. At each call end the
    call's ``result`` totals replace its estimate; the last frame of a run
    equals its record's ``tokens``/``cost``. Replaces, never adds to, the
    previous frame. On SSE and in ``<id>.ndjson``."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    tokens_in: int | None = Field(..., ge=0)
    tokens_out: int | None = Field(..., ge=0)
    cost: float | None = Field(..., ge=0)
    cost_partial: bool


# --------------------------------------------------------------------------
# Launch preview (e2.1 S1: MAE-201, MAE-199; DN-e2.1-4)


class PreviewStep(_Contract):
    """One agent call the turn will make: ``research`` then ``writer`` for a
    hand-off, ``single`` for one agent. A chain lists no step: the planner
    picks them when the run starts (DN-e2.1-4)."""

    agent: str
    role: Literal["research", "writer", "single"]
    runtime: str | None
    model: str | None


class TurnPreview(_Contract):
    """``POST /api/runs/preview``: the free, rule-based answer to "what will this
    launch run?" (no model call). ``chain`` is the effective setting;
    ``chain_forced_off``/``chain_forced_reason`` say why a chain cannot run
    here; ``steps`` is empty for a chain (the planner decides at run time);
    ``planner_estimate`` is the planner cost (USD) of the last chained run, null
    when none is recorded; ``expected`` marks a preview that is only what the
    rules expect (an Ask turn, or no pinned agent: a router may pick another),
    M-8."""

    mode: Literal["single", "handoff", "chain"]
    chain: bool
    chain_forced_off: bool
    chain_forced_reason: str | None
    steps: list[PreviewStep]
    planner_estimate: float | None
    expected: bool


# --- e2.1 S3 (MAE-213): the Run detail follow-up ------------------------------


class FollowUpBody(BaseModel):
    """Why/What: ``POST /api/runs/{id}/follow-up``: ``{text}``, the follow-up
    request (blank or over 20,000 characters -> 422). Unknown keys are ignored.
    Test: {"text": "  "} -> 422."""

    model_config = ConfigDict(extra="ignore")

    text: str = Field(..., min_length=1, max_length=FOLLOW_UP_MAX_CHARS)

    @model_validator(mode="after")
    def _not_blank(self) -> FollowUpBody:
        if not self.text.strip():
            raise ValueError("'text' is blank")
        return self


class FollowUpAccepted(_Contract):
    """202 of ``POST /api/runs/{id}/follow-up``: the new run, and whether it is
    a fresh turn seeded from the source's result excerpt and artifact paths
    (``seeded: true``, OQ-e2.1-5: the source had no session this console can
    resume) rather than a resume of the source's session."""

    run_id: str
    seeded: bool


# e3 Admin sentinel sections (S0, MAE-288; plan §3.2). Each slice adds its
# models, examples and events inside its own section only, so S1-S4 merge
# without touching each other's lines; the dicts are spread once below.

# --- e3-S1 --- console default model (MAE-290); owner S1.


class ConsoleSettings(_Contract):
    """``GET``/``PATCH /api/console/settings`` (DN-e3.1): the console's default
    model (a catalogue id that pins every step; null = the router chooses), the
    runtime that would serve it (derived, never written), where it came from
    (``cli`` = ``--model``, which wins and cannot be changed here; ``file`` =
    ``console.yaml``; ``none``), the project-relative file and its sha256
    ``etag`` (send it back as ``If-Match``; also the ``ETag`` header).
    ``file_default`` is the file's ``default_model`` as start-up would accept
    it (null when absent or refused); ``stale`` is true when it differs from
    ``default_model`` on a console not pinned by ``--model`` (the file was
    edited on disk; a save then needs ``confirm_overwrite``); ``file_state``
    is ``invalid`` when the file is not a YAML mapping (a save then needs
    ``confirm_replace``)."""

    default_model: str | None
    derived_runtime: str | None
    source: Literal["cli", "file", "none"]
    file: str
    etag: str
    file_default: str | None
    file_state: Literal["ok", "invalid", "missing"]
    stale: bool


class ConsoleSettingsBody(BaseModel):
    """Why: Admin › Models saves the console's default model (MAE-290).
    What: ``default_model`` (a catalogue id, stripped, or null to clear;
    required), ``confirm_tracked`` (overwrite a committed ``console.yaml``),
    ``confirm_overwrite`` (overwrite a file edited on disk, ``stale``) and
    ``confirm_replace`` (replace a file that is not a YAML mapping).
    Test: {} -> 422; {"default_model": null} is valid; " x " -> "x".
    """

    model_config = ConfigDict(extra="forbid", protected_namespaces=(), str_strip_whitespace=True)

    default_model: str | None = Field(..., min_length=1, max_length=PIN_MAX_CHARS)
    confirm_tracked: bool = False
    confirm_overwrite: bool = False
    confirm_replace: bool = False


_E3_S1_EXAMPLES: dict[str, type[BaseModel]] = {
    "console-settings": ConsoleSettings,
}
_E3_S1_EVENTS: dict[str, type[BaseModel]] = {}
# --- end e3-S1 ---

# --- e3-S2 --- Admin > Models (MAE-291/292); owner S2.


class AdminApiKeyEnv(_Contract):
    """``api_key_env`` as a name and whether it is set; never the value (DN-e3.10)."""

    name: str
    set: bool


class AdminEndpoint(_Contract):
    """A model's own OpenAI-compatible endpoint; ``base_url`` masked to scheme://host/path."""

    runtime: str
    base_url: str
    api_key_env: AdminApiKeyEnv


class AdminRuntime(_Contract):
    """One runtime that serves the model and the model's identifier there."""

    runtime: str
    identifier: str


class AdminQuota(_Contract):
    """Quota state of this console process only (``runtime/quota.py``, DN-e3.5)."""

    exhausted: bool
    scope: str


class AdminModelRow(_Contract):
    """One catalogue model for Admin > Models (MAE-291). ``relative_cost`` is the
    router's primary sort key ("Routing order"); prices are editable only where
    ``prices_editable`` (openai-sdk rows); ``overridden_fields`` are the
    capability keys the project file sets; ``tokens_per_second`` comes from
    ``latency.yaml`` under ``latency_key`` (the id first, then an identifier)."""

    id: str
    name: str
    provider: str
    runtimes: list[AdminRuntime]
    tier: str
    cost_level: str
    relative_cost: float
    price_input_per_million: float | None
    price_output_per_million: float | None
    prices_editable: bool
    available: bool
    unavailable_reason: str | None
    quota: AdminQuota
    tokens_per_second: float | None
    latency_key: str | None
    overridden_fields: list[str]
    #: The variable the row needs (its endpoint's, else ``OPENAI_API_KEY`` for
    #: a cloud openai-sdk model), masked; None for CLI and local models (QA F-7).
    api_key_env: AdminApiKeyEnv | None = None
    endpoint: AdminEndpoint | None


class AdminLatency(_Contract):
    """A ``latency.yaml`` measurement that matches no catalogue model."""

    key: str
    tokens_per_second: float | None


class AdminProjectFile(_Contract):
    """The project ``.open-maestro/capabilities.yaml``: its sha256 ``etag``
    (send it as ``If-Match``), whether it has comments and is committed."""

    path: str
    exists: bool
    etag: str
    has_comments: bool
    tracked: bool


class AdminModels(_Contract):
    """``GET /api/admin/models`` (MAE-291/292)."""

    rows: list[AdminModelRow]
    other_latency: list[AdminLatency]
    latency_note: str
    quota_since: str
    project_file: AdminProjectFile
    config_error: CapabilityConfigError | None


class CapabilityPatchBody(BaseModel):
    """Why/What: ``PATCH /api/admin/capabilities/{model_id}``: only the keys sent
    change; ``confirm_tracked`` overwrites a committed file. Unknown keys -> 422;
    strict types (critique L6): ``true`` or ``"1e3"`` for a number is 422, not 1.0.
    Test: {"identifiers": {}} -> 422; {"relative_cost": true} -> 422."""

    model_config = ConfigDict(extra="forbid", strict=True)

    relative_cost: float | None = None
    tier: str | None = None
    cost_level: str | None = None
    price_input_per_million: float | None = None
    price_output_per_million: float | None = None
    confirm_tracked: bool = False


class AdminCapabilityResult(_Contract):
    """The edited row, the file's new state, and whether its comments survived."""

    row: AdminModelRow
    project_file: AdminProjectFile
    changed: bool
    comments_preserved: bool


class QuotaCleared(_Contract):
    """``POST /api/admin/quota/clear``: the keys this console no longer skips."""

    cleared: list[str]


_E3_S2_EXAMPLES: dict[str, type[BaseModel]] = {
    "models-config-error": ModelCatalog,
    "admin-models": AdminModels,
    "admin-capability-result": AdminCapabilityResult,
    "admin-quota-cleared": QuotaCleared,
}
_E3_S2_EVENTS: dict[str, type[BaseModel]] = {
    # "event.name": EventModel,
}
# --- end e3-S2 ---

# --- e3-S3 --- agents, sources, skills, MCP (MAE-293/294); owner S3.
#: A source sync's lifecycle (DN-e3.7): ``idle`` until the first Sync now of
#: this console; ``cancelled`` when the console stops mid-sync.
SyncStateName = Literal["idle", "running", "ok", "failed", "timeout", "cancelled"]


class AdminAgent(_Contract):
    """One row of ``GET /api/admin/agents`` (MAE-293). ``origin``: ``bundled``,
    ``home``, ``project`` or ``source:<name>`` (null for a registry built in
    code); ``path`` is relative to that tier's directory. ``declared_model``
    is the agent file's ``model:``, a fallback only (``model_note``, DN-e3.4)."""

    id: str
    name: str
    role: str
    description: str
    origin: str | None
    path: str | None
    declared_model: str
    model_note: str
    skills: list[str]
    tools: list[str]
    read_only: bool


class AdminAgents(_Contract):
    """``GET /api/admin/agents``: the console's agents, sorted by id."""

    agents: list[AdminAgent]


class AdminSyncStatus(_Contract):
    """The last Sync now of one source in this console (in memory; the durable
    ``last_sync``/``last_remote_head`` live in ``~/.open-maestro/sources.yaml``).
    ``message`` is masked (DN-e3.10)."""

    state: SyncStateName
    job_id: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    message: str | None = None
    agents_reloaded: bool = False


class AdminSource(_Contract):
    """One configured source. ``url`` is ``scheme://host[:port]/path`` (no
    userinfo or query, DN-e3.10); ``stale`` past the 24 h sync TTL."""

    name: str
    kind: str
    url: str
    ref: str | None
    subdir: str | None
    last_sync: str | None
    last_remote_head: str | None
    stale: bool
    checked_out: bool
    sync: AdminSyncStatus


class AdminSources(_Contract):
    """``GET /api/admin/sources``. ``sync_enabled`` is false on the demo
    (``sync_disabled_reason`` says why); ``deadline_seconds`` bounds a whole sync.
    ``config_error`` (e3 S6) names ``sources.yaml`` when it could not be loaded
    or some entries were skipped (they stay in the file as written)."""

    sources: list[AdminSource]
    sync_enabled: bool
    sync_disabled_reason: str | None
    deadline_seconds: float
    config_error: CapabilityConfigError | None = None


class AdminSkill(_Contract):
    """One discovered skill and where it was loaded from (as ``AdminAgent.origin``)."""

    id: str
    name: str
    tags: list[str]
    origin: str | None


class AdminSkills(_Contract):
    """``GET /api/admin/skills``: the skills the console's agents can embed, sorted by id."""

    skills: list[AdminSkill]


class AdminMcpServer(_Contract):
    """One MCP server through the allowlist (``ui.masking.mask_mcp_server``):
    names and counts only, never an argument, env or header value; ``url`` is
    ``scheme://host[:port]`` with any path shown as ``/…``. ``invalid`` alone
    when the entry is not a mapping."""

    name: str
    invalid: bool = False
    type: str | None = None
    command: str | None = None
    args_count: int = 0
    flags: list[str] = Field(default_factory=list)
    values_hidden: int = 0
    env_keys: list[str] = Field(default_factory=list)
    header_names: list[str] = Field(default_factory=list)
    url: str | None = None


class AdminMcp(_Contract):
    """``GET /api/admin/mcp`` (DN-e3.8): the MCP file as it reads now (``file``
    with the home directory as ``~``; null when none is found) and whether it
    differs from what the console loaded at start. ``config_error`` (e3 S6)
    says why that file gives no servers (it does not parse or is not a mapping);
    a lower-priority file is then not used."""

    file: str | None
    servers: list[AdminMcpServer]
    differs_from_running: bool
    config_error: CapabilityConfigError | None = None


class SyncAccepted(_Contract):
    """202 of ``POST /api/admin/sources/{kind}/{name}/sync``: the job runs in
    the background; ``admin.sources.synced`` frames report it."""

    job_id: str
    kind: str
    name: str
    state: Literal["running"]


class AdminSourcesSyncedEvent(_Contract):
    """``admin.sources.synced``: a Sync now started (``running``) or ended.
    ``agents_reloaded``: the console's agents were rebuilt in-process."""

    job_id: str
    kind: str
    name: str
    state: SyncStateName
    message: str | None
    agents_reloaded: bool


_E3_S3_EXAMPLES: dict[str, type[BaseModel]] = {
    "admin-agents": AdminAgents,
    "admin-sources": AdminSources,
    "admin-skills": AdminSkills,
    "admin-mcp": AdminMcp,
    "admin-sync-accepted": SyncAccepted,
    "event-admin-sources-synced": AdminSourcesSyncedEvent,
}
_E3_S3_EVENTS: dict[str, type[BaseModel]] = {
    "admin.sources.synced": AdminSourcesSyncedEvent,
}
# --- end e3-S3 ---

# --- e3-S4 --- usage rollups (MAE-295/296); owner S4.


class UsageByBasis(_Contract):
    """Cost (USD) of the counted steps by how it was obtained (DN-e3.6):
    ``reported`` billed to a key or cloud account, ``estimated`` from registry
    prices, ``notional`` claude-cli under a subscription login (not billed per
    call), ``scripted`` fixture numbers, ``unknown`` not recorded (records
    written before e3 S4)."""

    reported: float
    estimated: float
    notional: float
    scripted: float
    unknown: float


class UsageTotals(_Contract):
    """Sums over steps (a record without steps is one step): ``runs`` distinct
    runs contributing, tokens, ``cost`` (null when no step was priced), how
    many steps were ``priced``/``unpriced`` and ``by_basis``."""

    runs: int
    tokens_in: int
    tokens_out: int
    cost: float | None
    priced: int
    unpriced: int
    by_basis: UsageByBasis


class UsageGroup(UsageTotals):
    """One group: ``key`` is namespaced (``ms:<epic>/<milestone>``,
    ``epic:<epic>``, ``unattributed``, ``agent:<id>``, ``model:<id>``,
    ``runtime:<id>``); ``label`` is what the UI shows (``default/design-blueprint``,
    ``Unattributed``)."""

    key: str
    label: str


class UsageCoverage(_Contract):
    """What the rollup covers: ``runs`` counted (after ``since``), the
    ``oldest``/``newest`` start among them, ``keep`` (records are pruned to the
    newest 200), ``truncated`` (the store is at that limit, so older runs may
    be gone), ``unattributed_runs`` (no epic or milestone) and the ``since``
    filter (null = none). Times are ISO-8601 UTC with ``Z``."""

    runs: int
    oldest: str | None
    newest: str | None
    since: str | None
    keep: int
    truncated: bool
    unattributed_runs: int


class UsageRollup(_Contract):
    """``GET /api/usage?group_by=&since=`` (e3 S4, MAE-296): groups newest
    spend first with ``Unattributed`` last, totals, coverage, and the number of
    unreadable record files skipped (``invalid_records``)."""

    group_by: GroupBy  # one source with the route: ``turns/usage_rollup.py``
    groups: list[UsageGroup]
    totals: UsageTotals
    coverage: UsageCoverage
    invalid_records: int


_E3_S4_EXAMPLES: dict[str, type[BaseModel]] = {
    "usage-milestone": UsageRollup,
}
_E3_S4_EVENTS: dict[str, type[BaseModel]] = {
    # "event.name": EventModel,
}
# --- end e3-S4 ---

# --- e3-S7 --- per-session secret and SSE tickets (MAE-179); owner S7.


class AuthSession(_Contract):
    """``POST /api/auth`` (MAE-179): besides the ``HttpOnly`` cookie, the
    per-session secret the SPA keeps in ``sessionStorage`` and sends as
    ``X-Maestro-Session`` on every ``/api/*`` call; the cookie alone answers
    401 ``session_mismatch``."""

    session_secret: str


class EventTicket(_Contract):
    """``POST /api/events/ticket`` (MAE-179): a single-use ticket for
    ``GET /api/events?ticket=`` (``EventSource`` cannot send headers), bound
    to this session and valid for ``expires_in`` seconds."""

    ticket: str
    expires_in: int


_E3_S7_EXAMPLES: dict[str, type[BaseModel]] = {
    "auth-session": AuthSession,
    "event-ticket": EventTicket,
}
_E3_S7_EVENTS: dict[str, type[BaseModel]] = {
    # "event.name": EventModel,
}
# --- end e3-S7 ---


def response_examples() -> dict[str, type[BaseModel]]:
    """Why: the shared example files (``tests/fixtures/api/<name>.json``) are the
    contract's worked examples; both pytest and Vitest load them.
    What: example file stem -> the model it must validate against.
    Test: tests/test_api_contract_e2.py::test_every_example_validates.
    """
    return dict(_EXAMPLES)


def event_payloads() -> dict[str, type[BaseModel]]:
    """Why: event payloads are part of the contract from B1.2 (DN-e2-10) but no
    route returns them, so FastAPI would leave them out of ``openapi.json``.
    What: event name -> payload model; ``ui/app.py`` adds each model to the
    document's ``components.schemas`` (so ``schema.d.ts`` types them).
    Test: tests/test_api_contract_e2.py::test_event_payload_models_are_in_the_document.
    """
    return dict(_EVENT_PAYLOADS)


_EVENT_PAYLOADS: dict[str, type[BaseModel]] = {
    "todo.updated": TodoUpdatedEvent,
    CRITIC_GATE_EVENT: CriticGateEvent,
    CRITIC_DECISION_EVENT: CriticDecisionEvent,
    # e2.1 S2: live usage.
    "runtime.usage": RuntimeUsageEvent,
    "run.usage": RunUsageEvent,
    # e3 Admin (sections above).
    **_E3_S1_EVENTS,
    **_E3_S2_EVENTS,
    **_E3_S3_EVENTS,
    **_E3_S4_EVENTS,
    **_E3_S7_EVENTS,
}

_EXAMPLES: dict[str, type[BaseModel]] = {
    "health": Health,
    "project": ProjectInfo,
    "project-init": ProjectInitResult,
    "milestones": MilestonePlanView,
    "milestone-status-change": StatusChangeResult,
    "blocker-added": BlockerAdded,
    "blocker-resolved": BlockerResolved,
    "projects": ProjectList,
    "project-open": OpenResult,
    "prompts": PromptList,
    "run-accepted": RunAccepted,
    "runs": RunList,
    "run-detail": RunDetail,
    "run-events": RunEventList,
    "run-cancel": CancelAccepted,
    "awaiting-input": AwaitingInput,
    "interactions": InteractionList,
    "models": ModelCatalog,
    "agents": AgentList,
    "session-reset": SessionReset,
    "todos": TodoList,
    "todo": TodoResult,
    "memory-status": MemoryStatus,
    "memory-search": MemorySearchResults,
    "memory-note": MemoryNote,
    "event-todo-updated": TodoUpdatedEvent,
    "error": ApiError,
    "invalid-request": InvalidRequest,
    # Event payloads (from B1.2): ``event-<name with dots as dashes>``.
    "event-chain-critic-gate": CriticGateEvent,
    # e2 B1.3: the decision endpoint, the gates view and the decision event.
    "critic-decision": CriticDecisionResult,
    "gates": GateStatus,
    "event-critic-decision": CriticDecisionEvent,
    # e2 B2: the Gates & Review doc picker and one persona report.
    "gate-docs": GateDocList,
    "gate-report": PersonaReport,
    # e2 B1.5: the persona-review listing and one stored report.
    "reviews": ReviewList,
    "review-report": ReviewReport,
    # e2 B1.6: the milestone artifact list and diff (git and non-git).
    "artifacts": ArtifactList,
    "artifact-diff": ArtifactDiff,
    "artifact-diff-not-git": ArtifactDiff,
    # e2.1 S2: live usage events.
    "event-runtime-usage": RuntimeUsageEvent,
    "event-run-usage": RunUsageEvent,
    # e2.1 S1: the Launch sheet's rule-based preview.
    "run-preview": TurnPreview,
    # e2.1 S3: the Run detail follow-up.
    "follow-up-accepted": FollowUpAccepted,
    # e2.1 S5: tick or untick one exit criterion.
    "milestone-criterion": CriterionChangeResult,
    # e3 Admin (sections above).
    **_E3_S1_EXAMPLES,
    **_E3_S2_EXAMPLES,
    **_E3_S3_EXAMPLES,
    **_E3_S4_EXAMPLES,
    **_E3_S7_EXAMPLES,
}
