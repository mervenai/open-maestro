"""Per-turn run records (MAE-113, design §7.9 and Appendix B).

Every ``TurnService.run`` writes, under ``.open-maestro/runs/``:

- ``<id>.yaml``: the ``RunRecord`` (written ``running`` when the turn opens,
  rewritten with the final status when it ends);
- ``<id>.ndjson``: every bus event tagged with this run's ``run_id``, one
  ``events.stream.ndjson_line`` per event;
- ``<id>.md``: the full result text (only when the turn produced one).

All three are redacted (MAE-167, ``events.redact``): event payloads through
``ndjson_line``, the result and the YAML record through ``redact``; ``prompt``
is redacted before it is capped, so a cut never leaves half a key behind.

``<id>`` is the turn's ``run_id`` (a ULID, so file names sort by start time).
Records are pruned to the newest 200 after each finalize. Recording never
breaks a turn: write failures are logged and the turn carries on.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import tempfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, TypeVar, get_args

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from open_maestro.events.bus import EventBus
from open_maestro.events.context import RUN_ID_KEY
from open_maestro.events.redact import redact, redact_text
from open_maestro.events.stream import ndjson_line
from open_maestro.runtime.base import COST_BASIS_KEY, RUNTIME_INTERRUPTED
from open_maestro.runtime.stream_parse import summarize_tool_input
from open_maestro.timeutil import utc_now
from open_maestro.turns.critic_gates import (
    CRITIC_DECISION_EVENT,
    CRITIC_GATE_EVENT,
    CriticDecision,
    CriticGate,
    Verdict,
    normalize_verdict,
    worst_verdict,
)
from open_maestro.turns.lock import RunLock
from open_maestro.turns.models import ConversationState, Surface, TurnOutcome, TurnRequest
from open_maestro.turns.recovery import PROCESS_DIED, recovered_end, usage_from_events

try:  # POSIX; elsewhere ``amend`` is best-effort without a cross-process lock.
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

#: Events whose payload carries one runtime call's usage (MAE-219).
_USAGE_EVENTS = frozenset({"runtime.completed", RUNTIME_INTERRUPTED})

RUNS_DIRNAME = "runs"
DEFAULT_KEEP = 200
PROMPT_MAX_BYTES = 2048
RESULT_EXCERPT_CHARS = 500
#: Sidecar lock file serialising ``RunRecordStore.amend`` across processes.
AMEND_LOCK_NAME = ".amend.lock"
#: A ``maestro --review`` record holds no run lock; console-start recovery
#: leaves it alone this long after it started (e2.1 S3 critique, HIGH 1).
REVIEW_GRACE = timedelta(hours=1)

#: e3 S4 (DN-e3.6, MAE-295): how a step's cost was obtained. ``reported``: the
#: runtime billed it to an API key or cloud account; ``notional``: claude-cli
#: under a subscription login reports a cost nobody is billed per call;
#: ``estimated``: tokens times registry prices (openai-sdk); ``scripted``:
#: fixture numbers.
CostBasis = Literal["reported", "estimated", "notional", "scripted"]
COST_BASES: tuple[str, ...] = get_args(CostBasis)
#: A record's basis: its steps' single basis, ``mixed`` when they differ, and
#: ``unknown`` for a record written before S4 or a run with no known basis.
RecordCostBasis = Literal["reported", "estimated", "notional", "scripted", "mixed", "unknown"]
UNKNOWN_BASIS = "unknown"
MIXED_BASIS = "mixed"
#: The basis a runtime's cost always has; claude-cli says its own per call
#: (``AgentResult.metadata["cost_basis"]``, from the child's env and init frame).
_RUNTIME_BASIS: dict[str, CostBasis] = {"scripted": "scripted", "openai-sdk": "estimated"}


def cost_basis_of(runtime: str | None, reported: Any, cost: float | None) -> CostBasis | None:
    """Why: DN-e3.6: rollups must not read notional subscription costs or
    fixture numbers as billed spend.
    What: the basis of one call or step: ``reported`` (the runtime's own
    ``metadata["cost_basis"]``) when it is a known basis, else the fixed basis
    of ``runtime`` (scripted, openai-sdk), else None; always None when the
    call has no ``cost``.
    Test: cost_basis_of("scripted", None, 0.1) == "scripted";
    cost_basis_of("claude-cli", "notional", 0.1) == "notional";
    cost_basis_of("claude-cli", None, 0.1) is None; cost_basis_of("openai-sdk", None, None) is None.
    """
    if cost is None:
        return None
    if reported in COST_BASES:
        return reported  # type: ignore[no-any-return]
    return _RUNTIME_BASIS.get(runtime or "")


#: e3 S4 fields sent on every response but not *required* by the schema, so
#: records, fixtures and SPA mocks written before S4 stay valid (plan §3.2).
_S4_OPTIONAL = frozenset({"cost_basis", "attributed_from"})


def _s4_optional(schema: dict[str, Any]) -> None:
    """Why/What: ``json_schema_extra`` hook dropping ``_S4_OPTIONAL`` from a
    schema's ``required`` list (``json_schema_serialization_defaults_required``
    would list them). Test: tests/test_api_contract_e2.py (old fixtures validate)."""
    if "required" in schema:
        schema["required"] = [n for n in schema["required"] if n not in _S4_OPTIONAL]


def record_cost_basis(bases: list[str | None]) -> str:
    """Why/What: a record's ``cost_basis`` from its priced steps' bases: the
    single value, ``mixed`` when they differ (an unknown step among known
    ones counts as different), ``unknown`` when none is known.
    Test: ["notional", "notional"] -> "notional"; ["notional", "estimated"]
    -> "mixed"; ["scripted", None] -> "mixed"; [None] and [] -> "unknown".
    """
    distinct = {b or UNKNOWN_BASIS for b in bases}
    if len(distinct) > 1:
        return MIXED_BASIS
    return distinct.pop() if distinct else UNKNOWN_BASIS


class RunStatus(StrEnum):
    """Why: the UI and the REPL must agree on one run lifecycle vocabulary.
    What: Appendix B's status enum. ``queued`` is reserved for RunManager (MAE-116+).
    Test: RunStatus("awaiting_input") is RunStatus.AWAITING_INPUT.
    """

    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_INPUT = "awaiting_input"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


#: A record in one of these states has been finalized: no recorder will rewrite
#: it, so ``RunRecordStore.amend`` may (DN-e2-4). ``awaiting_input`` counts: the
#: turn ended with questions for the operator.
TERMINAL_STATUSES: frozenset[RunStatus] = frozenset(
    {RunStatus.AWAITING_INPUT, RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}
)


class RunNotFound(LookupError):  # noqa: N818 - reads as a status
    """``amend`` on a run id with no readable record."""


class RunNotTerminal(RuntimeError):  # noqa: N818 - reads as a status
    """Why/What: ``amend`` refused: the record is still ``queued``/``running``,
    so its recorder will rewrite it at finalize (``status`` says which).
    Test: amend on an opened record raises RunNotTerminal with status running."""

    def __init__(self, run_id: str, status: RunStatus) -> None:
        super().__init__(f"Run {run_id!r} is {status.value}; it has not ended.")
        self.run_id = run_id
        self.status = status


class TokenUsage(BaseModel):
    """Why/What: input/output token counts as the runtime reported them (None = unknown).
    Test: TokenUsage(input=1, output=2).model_dump() == {"input": 1, "output": 2}."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    input: int | None = None
    output: int | None = None


class PermissionDenial(BaseModel):
    """Why/What: one tool call the backend refused, as the Run detail screen shows it.
    Test: PermissionDenial(tool="Bash", input_summary="git push").tool == "Bash"."""

    #: Response schema (console contract, DN-e2-10): defaulted fields are always sent.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    tool: str
    input_summary: str = ""


class RunStep(BaseModel):
    """Why: MAE-200: a chained or swarm run must say what each step ran on and
    spent, so a Launch on kimi-cli does not read ``claude-cli / claude-haiku,
    cost: null`` (qa-003 D-1, D-7).
    What: one chain step, swarm worker (a re-seated worker's failed attempt
    is its own ``is_error`` row) or orchestration pass (``agent`` is
    ``planner``, ``swarm.leader``, ``swarm.aggregate-critic``,
    ``swarm.consistency`` or ``chain.artifact-critic``): 1-based ``index``, ``agent``, the
    ``runtime``/``model`` it actually ran on, its ``tokens``/``cost`` (a chain
    step's critic pass included) and the critic ``verdict`` if any. Unknown
    keys (``pin_override`` in early MAE-200 records) are ignored.
    Test: RunStep.model_validate({"index": 1, "agent": "qa"}).runtime is None.
    """

    model_config = ConfigDict(
        extra="ignore",
        protected_namespaces=(),
        json_schema_serialization_defaults_required=True,
        json_schema_extra=_s4_optional,
    )

    index: int
    agent: str | None = None
    runtime: str | None = None
    model: str | None = None
    tokens: TokenUsage | None = None
    cost: float | None = None
    # PASS | WARN | BLOCK: the critic's APPROVE is normalised on read (DN-e2-5).
    verdict: Verdict | None = None
    is_error: bool = False
    # MAE-217: every model this step spent on (Claude Code subagents included).
    models_seen: list[str] = Field(default_factory=list)
    # MAE-225: the read-only agent's analysis call that handed off to the writer
    # (the next row); its spend counts in the record's totals.
    handoff: bool = False
    # e3 S4 (MAE-295): how ``cost`` was obtained; null when the step has no
    # cost or its runtime did not say (``cost_basis_of``).
    cost_basis: CostBasis | None = None

    @field_validator("verdict", mode="before")
    @classmethod
    def _normalise_verdict(cls, value: Any) -> Verdict | None:
        return normalize_verdict(value)


def _now() -> datetime:
    return datetime.now(UTC)


def _truncate_bytes(text: str, limit: int = PROMPT_MAX_BYTES) -> str:
    """Why: a pasted brief must not bloat every record; 2 KB is enough to recognise it.
    What: cuts ``text`` to at most ``limit`` UTF-8 bytes without splitting a character.
    Test: _truncate_bytes("é" * 2000) encodes to <= 2048 bytes and decodes cleanly.
    """
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", errors="ignore")


class RunRecord(BaseModel):
    """Why: one durable, surface-independent record per turn so the UI can list
    REPL and UI runs alike and usage can be rolled up from them (MAE-129, MAE-136).
    What: Appendix B's fields; ``prompt`` is redacted, then capped at 2 KB, on assignment.
    Test: RunRecord(id="x", started=now, prompt="a" * 5000).prompt has 2048 bytes.
    """

    model_config = ConfigDict(
        validate_assignment=True,
        json_schema_serialization_defaults_required=True,
        json_schema_extra=_s4_optional,
    )

    id: str
    surface: Surface = "headless"
    # DN-12: dry runs keep a record (no session, prompt history or model call).
    dry_run: bool = False
    status: RunStatus = RunStatus.RUNNING
    started: datetime = Field(default_factory=_now)
    ended: datetime | None = None
    prompt: str = ""
    prompt_id: str | None = None
    epic_id: str | None = None
    milestone_id: str | None = None
    agent: str | None = None
    runtime: str | None = None
    model: str | None = None
    session_id: str | None = None
    tokens: TokenUsage | None = None
    cost: float | None = None
    # PASS | WARN | BLOCK | null (DN-e2-5): the worst of ``critic_gates``, else
    # the result metadata's verdict; a stored APPROVE reads as PASS.
    critic_verdict: Verdict | None = None
    permission_denials: list[PermissionDenial] = Field(default_factory=list)
    artifact_warning: str | None = None
    awaiting: int = 0
    error: str | None = None
    result_excerpt: str | None = None
    # MAE-200 (additive: records written before it load with the defaults).
    # Per-step runtime/model/usage of a chained or swarm run, or one row per
    # call of a handoff or reviewed single-agent run (MAE-225); else empty.
    steps: list[RunStep] = Field(default_factory=list)
    # MAE-227: the turn ran as a chain or swarm (Run detail: "Chain steps"
    # rather than "Calls").
    chained: bool = False
    # Pinned turn only: some step ran on a runtime (or, with a pinned model,
    # a model) other than the pin. Should not happen since a pin is enforced
    # (MAE-191); kept as the loud alarm if it ever does.
    runtime_mismatch: bool = False
    # Unpinned turn whose steps ran on more than one runtime (cost selection):
    # expected, informational; the top level keeps the turn's runtime.
    mixed_runtimes: bool = False
    # A quota fallback replaced the turn's model mid-turn (for a pinned turn,
    # always on the pinned runtime); runtime/model are the replacement's.
    model_swapped: bool = False
    # Some counted call reported no usage, so tokens/cost are a lower bound.
    usage_partial: bool = False
    # Text of every ``notice`` event the turn emitted, oldest first.
    notices: list[str] = Field(default_factory=list)
    # MAE-217: every model the turn spent on, as the runtime reported it
    # (claude-cli: the result's ``modelUsage``, assistant messages and
    # subagent results). Empty when the runtime does not report models.
    models_seen: list[str] = Field(default_factory=list)
    # "unknown" when a Claude Code subagent ran but its model could not be
    # told from the stream (usage_partial is then also set); else None.
    subagent_models: str | None = None
    # e2 B1.2 (DN-e2-4, additive): one row per ``chain.critic_gate`` event of
    # the run, in order (``n`` is 1-based), collected by ``RunRecorder``.
    critic_gates: list[CriticGate] = Field(default_factory=list)
    # The project's HEAD when the run opened (the artifact diff base, DN-e2-6):
    # ``TurnService.run`` and the one-shot CLI read it at open (e2 B1.6); null
    # outside git or on an unborn HEAD. Untrusted on read (records are writable).
    git_head: str | None = None
    # ``cli-review`` only (PR #103 fix pass, additive): the reviewed doc's
    # project-relative POSIX path and its sha16 when the review opened, so the
    # reviews listing links a review to its run exactly (else null; null for
    # a doc outside the project). Untrusted on read (records are writable).
    review_doc: str | None = None
    review_sha: str | None = None
    # e2.1 S3 (DN-e2.1-5, MAE-272; additive): set on the source run when the
    # follow-up answering its questions starts: that run's id, when, and how
    # many questions it answered (``awaiting`` is then 0). Null/0 otherwise.
    answered_by: str | None = None
    answered_at: datetime | None = None
    answered_count: int = 0
    # e3 S4 (DN-e3.6, MAE-295; additive): ``record_cost_basis`` of the steps
    # (or of the single call); ``unknown`` on records written before it.
    cost_basis: RecordCostBasis = UNKNOWN_BASIS
    # The run a follow-up continues (Run detail or Inbox); its epic/milestone
    # were copied from that run. Null for every other run.
    attributed_from: str | None = None

    @field_validator("prompt")
    @classmethod
    def _cap_prompt(cls, value: str) -> str:
        return _truncate_bytes(redact_text(value, max_bytes=None))

    @field_validator("critic_verdict", mode="before")
    @classmethod
    def _normalise_verdict(cls, value: Any) -> Verdict | None:
        # Records written before e2 may hold the critic's raw APPROVE: read as PASS.
        return normalize_verdict(value)

    @field_validator("started", "ended", "answered_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        # A hand-edited or foreign record may hold a naive time: read it as UTC
        # (what ``_now`` writes), so sorting and comparing never raise (e2 B1.3).
        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def _atomic_write(path: Path, text: str) -> None:
    """Why: a reader (the UI, a second process) must never see a half-written record.
    What: writes to a hidden temp file in the same directory, then renames over ``path``.
    Test: after a write, the directory holds ``path`` and no ``.*.tmp`` file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        prefix=f".{path.name}-",
        suffix=".tmp",
        dir=path.parent,
        delete=False,
        encoding="utf-8",
    ) as handle:
        handle.write(text)
        temp_path = Path(handle.name)
    try:
        temp_path.replace(path)
    except OSError:
        temp_path.unlink(missing_ok=True)
        raise


class RunRecordStore:
    """Why: one place owning the ``.open-maestro/runs/`` layout and its retention.
    What: open/finalize/get/list_recent/prune for records plus the event-log append.
    Test: tests/test_run_records.py.
    """

    def __init__(self, project_root: Path) -> None:
        self.runs_dir = Path(project_root) / ".open-maestro" / RUNS_DIRNAME

    def path(self, run_id: str, suffix: str = ".yaml") -> Path:
        """Why/What: the file for ``run_id`` with ``suffix`` (.yaml, .ndjson, .md).
        Test: path("A", ".md").name == "A.md"; path("../x") raises ValueError."""
        if run_id in ("", ".", "..") or Path(run_id).name != run_id:
            raise ValueError(f"Invalid run id {run_id!r}: must be a single file name")
        return self.runs_dir / f"{run_id}{suffix}"

    def _write(self, record: RunRecord, path: Path | None = None) -> Path:
        path = path or self.path(record.id)
        # Also redacts error, artifact_warning and denial summaries (MAE-167).
        data = redact(record.model_dump(mode="json"), max_bytes=None)
        body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
        _atomic_write(path, body)
        return path

    def open(self, record: RunRecord) -> Path:
        """Why: a run must be visible as soon as it starts, not only when it ends.
        What: sets status ``running`` and writes ``<id>.yaml``.
        Test: open(RunRecord(id="A")) -> A.yaml with status running and no ended.
        """
        record.status = RunStatus.RUNNING
        return self._write(record)

    def finalize(self, record: RunRecord, result_text: str | None = None) -> Path:
        """Why: the record's final status/usage replace the ``running`` snapshot.
        What: sets ``ended`` (if unset), rewrites ``<id>.yaml``, writes the full
        (redacted, untruncated) result to ``<id>.md`` when given, then prunes to
        the newest 200.
        Test: finalize(record, "full text") -> A.md == "full text", ended set.
        """
        if record.ended is None:
            record.ended = _now()
        path = self._write(record)
        if result_text:
            _atomic_write(self.path(record.id, ".md"), redact_text(result_text, max_bytes=None))
        self.prune()
        return path

    def append_event(self, run_id: str, event_type: str, payload: dict[str, Any]) -> None:
        """Why/What: append one event to ``<id>.ndjson`` in the ``--stream``
        format, redacted (``ndjson_line`` redacts by default, MAE-167).
        Test: two appends -> two JSON lines with matching ``event`` names."""
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        with self.path(run_id, ".ndjson").open("a", encoding="utf-8") as handle:
            handle.write(ndjson_line(event_type, payload))

    @contextlib.contextmanager
    def _amend_lock(self) -> Iterator[None]:
        """Why: two amends (two console tabs, a console and a script) must not
        both read the same record and each write back only its own change.
        What: an exclusive ``flock`` on ``runs/.amend.lock`` for the block; it
        holds across processes, not just threads (DN-e2-4: REPL runs finalize
        in another process). Without ``fcntl`` (Windows) it does not lock.
        Test: tests/test_ui_gates.py::test_concurrent_amends_lose_nothing.
        """
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        with open(self.runs_dir / AMEND_LOCK_NAME, "a", encoding="utf-8") as lock:
            if fcntl is not None:
                fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    def amend(self, run_id: str, fn: Callable[[RunRecord], _T]) -> tuple[RunRecord, _T]:
        """Why: a post-hoc critic decision is appended to an ended run's record
        (e2 B1.3, DN-e2-4). ``finalize`` rewrites the YAML from the recorder's
        in-memory record, so an amend of a running record would be lost; and a
        REPL run finalizes in another process, so an in-process lock cannot help.
        What: under the cross-process amend lock: re-reads ``<id>.yaml``, raises
        ``RunNotFound`` (missing or unreadable; ``ValueError`` for an invalid
        id) or ``RunNotTerminal`` (status not in ``TERMINAL_STATUSES``), calls
        ``fn(record)`` (which mutates it; raise to abort without writing), then
        rewrites the record atomically. Returns the record and ``fn``'s value.
        Test: tests/test_ui_gates.py (two amends in sequence keep both; threads
        racing keep every change; a running record raises RunNotTerminal).
        """
        path = self.path(run_id)
        with self._amend_lock():
            # ``prune`` takes the same lock, so a record read here is not
            # deleted before the write below.
            record = self._load(path)
            if record is None:
                raise RunNotFound(run_id)
            if record.status not in TERMINAL_STATUSES:
                raise RunNotTerminal(run_id, record.status)
            result = fn(record)
            # To the file it was read from, never the YAML ``id`` (a cloned
            # repo can ship ``id: ../../x``, as ``prune`` notes).
            self._write(record, path)
        return record, result

    def recover_orphans(self, lock: RunLock) -> list[RunRecord]:
        """Why: MAE-192: a run whose process died (``kill -9``) stays
        ``running`` forever, and the next console shows a false "Running" pill.
        What: removes a stale ``run.lock`` (dead pid), then finalises every
        ``running``/``queued`` record whose id is not the live lock holder's
        run: ``failed``, ``error: process died``, ``ended`` and usage from its
        ``.ndjson`` (``turns.recovery``; none -> ``tokens: null``), always
        ``usage_partial``. Under the amend lock, re-read first, so a record
        finalised meanwhile is left alone; the holder is read after each
        record, so a run that took the lock during the scan is left alone
        too, and the record is re-read after that check, so one that finished
        meanwhile is left alone. A ``cli-review`` record (``maestro --review``)
        holds no lock, so it is skipped while younger than ``REVIEW_GRACE``
        and only an older one is finalised (its own ``finalize`` would still
        rewrite it). Each record is guarded: one that fails to recover is
        logged and left as it is, and the scan goes on (MAE-280). Returns the
        recovered records.
        Test: tests/test_run_recovery.py.
        """
        lock.reclaim_stale()
        if not self.runs_dir.exists():
            return []
        recovered: list[RunRecord] = []
        with self._amend_lock():
            for path in sorted(self.runs_dir.glob("*.yaml")):
                try:
                    record = self._recover_one(path, lock)
                except Exception as exc:
                    logger.warning("Could not recover run record %s: %s", path.name, exc)
                    continue
                if record is not None:
                    recovered.append(record)
        return recovered

    def _recover_one(self, path: Path, lock: RunLock) -> RunRecord | None:
        """Why/What: one step of ``recover_orphans`` (see there): the
        finalised record, or None when it is not an orphan.
        Test: tests/test_run_recovery.py."""
        record = self._load(path)
        if record is None or record.status in TERMINAL_STATUSES:
            return None
        if record.surface == "cli-review" and utc_now() - record.started < REVIEW_GRACE:
            return None
        # Per record, after reading it: a turn takes the lock before it
        # opens its record, so a live run is always the holder here,
        # even one that started after ``reclaim_stale``.
        holder = lock.holder()
        if holder is not None and holder.run_id == record.id:
            return None
        # The run may have finished between the load and the holder check.
        record = self._load(path)
        if record is None or record.status in TERMINAL_STATUSES:
            return None
        usage = usage_from_events(path.with_suffix(".ndjson"))
        logger.warning(
            "Run %s was left %s by a dead process; marked failed.",
            record.id,
            record.status.value,
        )
        record.status = RunStatus.FAILED
        record.error = PROCESS_DIED
        record.ended = recovered_end(usage.last_ts, record.started)
        if usage.tokens_in is not None or usage.tokens_out is not None:
            record.tokens = TokenUsage(input=usage.tokens_in, output=usage.tokens_out)
        record.cost = usage.cost if usage.cost is not None else record.cost
        record.usage_partial = True
        self._write(record, path)
        return record

    def get(self, run_id: str) -> RunRecord | None:
        """Why/What: load one record, or None when missing or unreadable.
        Test: get("missing") is None."""
        return self._load(self.path(run_id))

    @staticmethod
    def _load(path: Path) -> RunRecord | None:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return RunRecord.model_validate(data)
        except FileNotFoundError:
            return None
        except Exception as exc:
            logger.warning("Skipping unreadable run record %s: %s", path, exc)
            return None

    def list_recent(self, limit: int = 20) -> list[RunRecord]:
        """Why: the Runs screen and pruning both need newest-first records.
        What: every readable ``*.yaml`` sorted by ``started`` (then id) descending.
        Test: records started at t1 < t2 < t3 list as [t3, t2, t1].
        """
        if not self.runs_dir.exists():
            return []
        records = [r for p in self.runs_dir.glob("*.yaml") if (r := self._load(p)) is not None]
        records.sort(key=lambda r: (r.started, r.id), reverse=True)
        return records[: max(limit, 0)]

    def prune(self, keep: int = DEFAULT_KEEP) -> list[Path]:
        """Why: run records accumulate one per turn; keep the newest ``keep`` (design §7.9).
        What: mirrors ``SessionStore.prune``: removes ``<id>.yaml`` and its
        ``.ndjson``/``.md`` siblings for every record outside the newest ``keep``.
        Returns the removed paths. Unreadable YAML files are left alone.
        Test: 205 records, prune(keep=200) -> the 5 oldest ids are gone.
        """
        if not self.runs_dir.exists():
            return []
        paths = list(self.runs_dir.glob("*.yaml"))
        if len(paths) <= keep:
            return []
        keep_ids = {r.id for r in self.list_recent(limit=keep)}
        removed: list[Path] = []
        # Under the amend lock, so an amend never rewrites a record pruned
        # between its read and its write (e2 B1.3).
        with self._amend_lock():
            self._unlink_outside(paths, keep_ids, removed)
        return removed

    def _unlink_outside(self, paths: list[Path], keep_ids: set[str], removed: list[Path]) -> None:
        for path in paths:
            record = self._load(path)
            if record is None or record.id in keep_ids:
                continue
            for suffix in (".yaml", ".ndjson", ".md"):
                # From the file's own name, never the YAML ``id``: a cloned repo can
                # ship ``id: ../../README`` (CWE-22, impl-005 scan 2026-11-30).
                sibling = path.with_suffix(suffix)
                try:
                    sibling.unlink()
                    removed.append(sibling)
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    logger.warning("Failed to prune run file %s: %s", sibling, exc)


def _denials(raw: Any) -> list[PermissionDenial]:
    """Why/What: claude-cli's raw ``permission_denials`` -> ``PermissionDenial`` list.
    Test: [{"tool_name": "Bash", "tool_input": {"command": "rm"}}] -> [tool="Bash"]."""
    out: list[PermissionDenial] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            out.append(
                PermissionDenial(
                    tool=str(item.get("tool_name") or "tool"),
                    input_summary=summarize_tool_input(item.get("tool_input") or {}),
                )
            )
    return out


class RunRecorder:
    """Why: keeps ``TurnService.run`` to a single ``with`` block for MAE-113.
    What: on enter, writes the ``running`` record and subscribes to the bus for
    this run's events (appended to ``<id>.ndjson``); on exit, unsubscribes,
    maps the outcome or exception to a final status and finalizes. Never raises.
    Set ``outcome`` before leaving the block.
    Test: tests/test_run_records.py (completed/cancelled/failed/awaiting).
    """

    def __init__(self, store: RunRecordStore, bus: EventBus, record: RunRecord) -> None:
        self.store = store
        self.bus = bus
        self.record = record
        self.outcome: TurnOutcome | None = None
        self._agent: str | None = None
        self._denials: list[PermissionDenial] = []
        # MAE-219: usage of every runtime call this turn finished or had
        # interrupted, in order; totals a run that ends without a result.
        self._calls: list[dict[str, Any]] = []
        # e2 B1.2 (DN-e2-4): every critic gate of this run, written at finalize.
        self._gates: list[CriticGate] = []
        # The turn's pins as opened (``for_turn``: the request's runtime/model).
        self._pin_runtime = record.runtime
        self._pin_model = record.model
        # e3 S4: the single call's ``metadata["cost_basis"]`` (no steps).
        self._call_basis: Any = None

    @classmethod
    def for_turn(
        cls,
        project_root: Path,
        bus: EventBus,
        run_id: str,
        req: TurnRequest,
        state: ConversationState,
        *,
        dry_run: bool = False,
    ) -> RunRecorder:
        """Why/What: the opening record for one ``TurnService.run`` call. Epic and
        milestone come from ``req.attribution`` for a follow-up (e3 S4, which
        also sets ``attributed_from``), else from ``state`` only for playbook
        prompts (as prompt history); ``dry_run`` is the turn's effective
        dry-run/show-plan flag (DN-12).
        Test: a free-form request yields epic_id None even with state context;
        tests/test_run_records.py TestAttribution."""
        playbook = req.prompt_id is not None
        source = req.attribution
        record = RunRecord(
            id=run_id,
            surface=req.surface,
            dry_run=dry_run,
            prompt=req.text,
            prompt_id=req.prompt_id,
            epic_id=source.epic_id if source else state.current_epic_id if playbook else None,
            milestone_id=(
                source.milestone_id if source else state.current_milestone_id if playbook else None
            ),
            attributed_from=source.source_run_id if source else None,
            agent=req.agent_id,
            runtime=req.runtime,
            model=req.model,
        )
        return cls(RunRecordStore(project_root), bus, record)

    def __enter__(self) -> RunRecorder:
        try:
            self.store.open(self.record)
        except Exception as exc:
            logger.warning("Failed to open run record %s: %s", self.record.id, exc)
        self.bus.on("*", self._on_event)
        return self

    def _on_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if payload.get(RUN_ID_KEY) != self.record.id:
            return
        if event_type == "agent.selected" and payload.get("agent_id"):
            self._agent = str(payload["agent_id"])
        elif event_type == "notice" and payload.get("message"):
            self.record.notices.append(str(payload["message"]))
        elif event_type in _USAGE_EVENTS and ("cost" in payload or "input_tokens" in payload):
            self._calls.append(dict(payload, interrupted=event_type == RUNTIME_INTERRUPTED))
        elif event_type == "runtime.permission_denied":
            self._denials.append(
                PermissionDenial(
                    tool=str(payload.get("tool_name") or "tool"),
                    input_summary=str(payload.get("input_summary") or ""),
                )
            )
        elif event_type == CRITIC_GATE_EVENT:
            # Gate ``n`` is the recorder's count of this run's gate events; the
            # emitters' ``GateCounter`` must agree, so a scripted runtime must not
            # emit ``chain.critic_gate`` itself under a gate hook (its docstring).
            gate = CriticGate.from_event(len(self._gates) + 1, payload)
            if gate is not None:
                self._gates.append(gate)
                self._flush_gates()
        elif event_type == CRITIC_DECISION_EVENT:
            self._apply_live_decision(payload)
        try:
            self.store.append_event(self.record.id, event_type, payload)
        except Exception as exc:
            logger.warning("Failed to log event for run %s: %s", self.record.id, exc)

    def _flush_gates(self) -> None:
        """Why: a ``--critic-blocking`` gate can pause a run for minutes; a crash
        mid-pause must leave a record that already shows the gate.
        What: copies the collected gates onto the still-``running`` record and
        rewrites ``<id>.yaml`` (``open``); ``amend`` refuses a running record and
        ``finalize`` rewrites it, so nothing else races this write.
        Test: tests/test_ui_critic_gate.py::test_override_waits_for_the_live_gate_then_follows_it.
        """
        self.record.critic_gates = list(self._gates)
        try:
            self.store.open(self.record)
        except Exception as exc:
            logger.warning("Failed to flush critic gates of run %s: %s", self.record.id, exc)

    def _apply_live_decision(self, payload: dict[str, Any]) -> None:
        """Why: spec §5.3: a live approve/reject (e2 B1.4) belongs on its gate's
        ``decisions``, as a post-hoc one does (B1.3).
        What: appends ``{decision, decided_by, note, at: now, surface: the
        run's surface}`` to the gate numbered ``payload["n"]`` (a
        ``GateCounter`` number, equal to this recorder's count by that class's
        invariant); an unknown gate or a malformed payload is logged and skipped.
        Test: tests/test_ui_critic_gate.py (the record carries the decision).
        """
        n = payload.get("n")
        gate = next((g for g in self._gates if g.n == n), None)
        if gate is None:
            logger.warning("critic.decision for unknown gate %r in run %s", n, self.record.id)
            return
        try:
            decision = CriticDecision(
                decision=payload.get("decision"),
                decided_by=payload.get("decided_by") or "auto",
                note=payload.get("note"),
                at=_now(),
                surface=self.record.surface,
            )
        except ValueError as exc:
            logger.warning("Skipping malformed critic.decision %r: %s", payload, exc)
            return
        gate.decisions.append(decision)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> Literal[False]:
        self.bus.off("*", self._on_event)
        result_text: str | None = None
        try:
            if exc is not None:
                self._apply_exception(exc)
            elif self.outcome is not None:
                result_text = self._apply_outcome(self.outcome)
            self._apply_gates()
            self._apply_observed_usage()
            self._apply_cost_basis()
            self.store.finalize(self.record, result_text)
        except Exception as write_exc:
            logger.warning("Failed to finalize run record %s: %s", self.record.id, write_exc)
        return False

    def _apply_exception(self, exc: BaseException) -> None:
        if isinstance(exc, asyncio.CancelledError | KeyboardInterrupt):
            self.record.status = RunStatus.CANCELLED
        else:
            self.record.status = RunStatus.FAILED
            self.record.error = f"{type(exc).__name__}: {exc}"

    def _apply_outcome(self, outcome: TurnOutcome) -> str | None:
        """Why/What: copy usage and status from ``outcome``; returns the full result text.
        Test: an outcome with awaiting (2 questions) -> awaiting_input, awaiting == 2."""
        rec = self.record
        rec.runtime = outcome.runtime or rec.runtime
        rec.model = outcome.model or rec.model
        rec.artifact_warning = outcome.artifact_warning
        rec.awaiting = len(outcome.awaiting.questions) if outcome.awaiting else 0
        rec.agent = self._agent or rec.agent
        rec.permission_denials = self._denials
        result = outcome.result
        if result is not None:
            meta = result.metadata
            rec.agent = meta.get("selected_agent") or rec.agent
            rec.session_id = outcome.session_id or result.session_id
            if result.input_tokens is not None or result.output_tokens is not None:
                rec.tokens = TokenUsage(input=result.input_tokens, output=result.output_tokens)
            rec.cost = result.cost_usd
            self._call_basis = meta.get(COST_BASIS_KEY)
            rec.critic_verdict = meta.get("critic_verdict")
            rec.usage_partial = bool(meta.get("usage_partial"))
            rec.chained = bool(meta.get("chain") or meta.get("swarm"))
            self._apply_fallback(meta.get("model_fallback"))
            rec.permission_denials = _denials(meta.get("permission_denials")) or self._denials
            self._apply_steps(meta.get("steps") or meta.get("workers"))
            self._apply_model_report(meta)
            # Redact the whole text before cutting, so no partial key survives.
            excerpt = redact_text(result.text, max_bytes=None)[:RESULT_EXCERPT_CHARS]
            rec.result_excerpt = excerpt or None
        rec.status = self._status(outcome)
        return result.text if result is not None else None

    def _apply_gates(self) -> None:
        """Why: MAE-204/DN-e2-5: a run whose critic said BLOCK must not record
        ``critic_verdict: null``; the Gates screen lists every gate (DN-e2-4).
        What: stores the gates collected from ``chain.critic_gate`` events
        (whatever the run's outcome) and sets ``critic_verdict`` to their worst
        verdict; with no gate, the result metadata's verdict (already set by
        ``_apply_outcome``, normalised) is kept, as for the demo's ``rulings``
        turn. The metadata verdict also takes part when gates exist, so a
        critic verdict that had no gate event (a swarm worker that is the
        code critic) can never be outranked by a milder gate.
        Test: tests/test_run_records.py TestCriticGates.
        """
        rec = self.record
        rec.critic_gates = list(self._gates)
        worst = worst_verdict([g.verdict for g in self._gates] + [rec.critic_verdict])
        if worst is not None:
            rec.critic_verdict = worst

    def _apply_fallback(self, fallback: Any) -> None:
        """Why: a quota fallback swapped the model; the record must say so and
        judge the steps against the replacement, not the dead model.
        What: sets ``model_swapped`` and moves a pinned model to the replacement
        (a pinned runtime never changes, MAE-191).
        Test: test_run_records.py test_model_swap_on_pinned_runtime_is_recorded.
        """
        if not isinstance(fallback, dict):
            return
        self.record.model_swapped = True
        if self._pin_model is not None and fallback.get("model"):
            self._pin_model = str(fallback["model"])

    def _apply_steps(self, raw: Any) -> None:
        """Why: MAE-200: the top-level runtime/model must reflect what ran.
        What: fills ``steps`` from the result's step entries. When every step
        ran on one runtime/model that agrees with the pins, the top level takes
        those values; otherwise it keeps the pinned (else the turn's) values.
        A pinned turn whose steps left the pin sets ``runtime_mismatch``; an
        unpinned turn whose steps used several runtimes sets ``mixed_runtimes``.
        Steps that never started ("unknown") are ignored for the comparison.
        Test: tests/test_run_records.py chained-run cases.
        """
        steps: list[RunStep] = []
        for item in raw if isinstance(raw, list) else []:
            if isinstance(item, dict):
                try:
                    steps.append(RunStep.model_validate(item))
                except Exception as exc:  # never break the record on a bad entry
                    logger.debug("Skipping malformed run step %r: %s", item, exc)
        rec = self.record
        rec.steps = steps
        ran = [s for s in steps if s.runtime and s.runtime != "unknown"]
        if not ran:
            return
        runtimes = {s.runtime for s in ran}
        models = {s.model for s in ran}
        pin_rt, pin_model = self._pin_runtime, self._pin_model
        uniform = len(runtimes) == 1 and len(models) == 1
        if (
            uniform
            and (pin_rt is None or pin_rt in runtimes)
            and (pin_model is None or pin_model in models)
        ):
            rec.runtime, rec.model = ran[0].runtime, ran[0].model
            return
        rec.runtime = pin_rt or rec.runtime
        rec.model = pin_model or rec.model
        if pin_rt is None and pin_model is None:
            rec.mixed_runtimes = len(runtimes) > 1
            return
        rec.runtime_mismatch = any(s.runtime != rec.runtime for s in ran) or (
            pin_model is not None and any(s.model != pin_model for s in ran)
        )

    def _apply_observed_usage(self) -> None:
        """Why: MAE-219 (qa-003 D-15): a cancelled plan-001 spent about $1.46
        and recorded ``tokens: null, cost: null, steps: []``; cancel is the
        operator's way to stop runaway spend and must not hide it.
        What: for a ``cancelled`` or ``failed`` run with no usage of its own,
        fills ``steps`` with one row per runtime call observed this turn
        (``runtime.completed`` rows, then any ``runtime.interrupted`` row for
        the call in flight, labelled ``<agent> (interrupted)``), sums their
        tokens and known costs, and sets ``usage_partial`` (an interrupted
        call's cost is never reported). The model report (MAE-217) is applied
        to the rows too.
        Test: tests/test_cancelled_usage.py.
        """
        rec = self.record
        if rec.status not in (RunStatus.CANCELLED, RunStatus.FAILED) or not self._calls:
            return
        if rec.cost is not None or rec.tokens is not None or rec.steps:
            return
        rows: list[dict[str, Any]] = []
        for index, call in enumerate(self._calls, start=1):
            agent = call.get("agent_id") or self._agent or "runtime"
            tin, tout = call.get("input_tokens"), call.get("output_tokens")
            rows.append(
                {
                    **call,
                    "index": index,
                    "agent": f"{agent} (interrupted)" if call.get("interrupted") else agent,
                    "tokens": None
                    if tin is None and tout is None
                    else {"input": tin, "output": tout},
                }
            )
        steps: list[RunStep] = []
        for row in rows:
            try:
                steps.append(RunStep.model_validate(row))
            except Exception as exc:  # never break the record on a bad event
                logger.debug("Skipping malformed usage row %r: %s", row, exc)
        rec.steps = steps
        tin = [s.tokens.input for s in rec.steps if s.tokens and s.tokens.input is not None]
        tout = [s.tokens.output for s in rec.steps if s.tokens and s.tokens.output is not None]
        if tin or tout:
            rec.tokens = TokenUsage(
                input=sum(tin) if tin else None, output=sum(tout) if tout else None
            )
        costs = [s.cost for s in rec.steps if s.cost is not None]
        rec.cost = sum(costs) if costs else None
        rec.usage_partial = True
        self._apply_model_report({"steps": rows})

    def _apply_cost_basis(self) -> None:
        """Why: DN-e3.6 (MAE-295): every new record says how its spend was
        obtained, per step, so rollups can split billed from notional spend.
        What: fills each priced step's ``cost_basis`` (``cost_basis_of``: the
        runtime's own value, else its runtime's fixed basis) and sets the
        record's ``cost_basis`` from the priced steps, or from the single
        call when there are no steps (``record_cost_basis``).
        Test: tests/test_run_records.py TestCostBasis.
        """
        rec = self.record
        for step in rec.steps:
            step.cost_basis = cost_basis_of(step.runtime, step.cost_basis, step.cost)
        if rec.steps:
            bases = [s.cost_basis for s in rec.steps if s.cost is not None]
        elif rec.cost is not None:
            bases = [cost_basis_of(rec.runtime, self._call_basis, rec.cost)]
        else:
            bases = []
        rec.cost_basis = record_cost_basis(bases)  # type: ignore[assignment]

    def _apply_model_report(self, meta: dict[str, Any]) -> None:
        """Why: MAE-217 (qa-003 D-13): a Haiku-pinned run spent 51% on Opus and
        Sonnet through Claude Code subagents while the record said haiku.
        Policy: the record never hides spend.
        What: reads the runtime's model report (``models_seen``,
        ``off_pin_models``, ``subagent_models_unknown``) from the step rows
        when there are any (each row is one runtime call), else from ``meta``
        (a single-agent turn). Sets ``models_seen``; ``subagent_models:
        unknown`` plus ``usage_partial`` when a subagent's model could not be
        told; for spend on other models, a notice naming each model and its
        cost, and ``runtime_mismatch`` when the turn was pinned.
        Test: tests/test_run_records.py TestSubagentModelReport.
        """
        raw = meta.get("steps") or meta.get("workers")
        sources = [s for s in raw if isinstance(s, dict)] if isinstance(raw, list) else []
        sources = sources or [meta]
        rec = self.record
        seen: dict[str, None] = {}
        off: dict[str, float | None] = {}
        for src in sources:
            for model in src.get("models_seen") or []:
                seen.setdefault(str(model), None)
            for model, cost in (src.get("off_pin_models") or {}).items():
                prior = off.get(model)
                known = [c for c in (prior, cost) if isinstance(c, int | float)]
                off[str(model)] = sum(known) if known else None
            if src.get("subagent_models_unknown"):
                rec.subagent_models = "unknown"
                rec.usage_partial = True
        rec.models_seen = list(seen)
        if not off:
            return
        pinned = self._pin_runtime is not None or self._pin_model is not None
        if pinned:
            rec.runtime_mismatch = True
        spent = ", ".join(
            f"{model} {'cost unknown' if cost is None else f'${cost:.4f}'}"
            for model, cost in off.items()
        )
        target = (
            f"the pinned model {self._pin_model}"
            if self._pin_model
            else f"the model each step was given ({rec.model})"
        )
        notice = f"Spend outside {target}: {spent} (nested agents, e.g. Claude Code subagents)."
        if notice not in rec.notices:
            rec.notices.append(notice)

    def _status(self, outcome: TurnOutcome) -> RunStatus:
        if outcome.cancelled:
            return RunStatus.CANCELLED
        if outcome.error is not None:
            self.record.error = outcome.error
            return RunStatus.FAILED
        if outcome.result is not None and outcome.result.is_error:
            # A specific reason (e.g. a pinned runtime with no usable model)
            # beats the excerpt.
            reason = outcome.result.metadata.get("error")
            self.record.error = (
                str(reason) if reason else self.record.result_excerpt or "runtime reported an error"
            )
            return RunStatus.FAILED
        if self.record.awaiting:
            return RunStatus.AWAITING_INPUT
        return RunStatus.COMPLETED
