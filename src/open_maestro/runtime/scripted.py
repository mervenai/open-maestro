"""Scripted runtime: replays a YAML event script with no network and no tokens.

Why: demo mode (``maestro --ui --demo``, Phase 1) and headless tests need a
backend that behaves like a real agent turn on the EventBus and on disk, but is
deterministic, free and offline (design doc §9, MAE-130).

Selection: only when asked for explicitly, with ``--runtime scripted``,
``OPEN_MAESTRO_RUNTIME=scripted`` or ``create_runtime("scripted")``. It has no
entry in the capability registry, so cost-based selection
(``select_runtime_for_task``) never picks it, and ``_auto_detect_runtime``
never considers it.

Configuration:

- ``OPEN_MAESTRO_SCRIPT=<path to yaml>`` or ``ScriptedRuntime(script_path=...)``
  (or ``AgentConfig.extra["script_path"]``) names the script. A missing path or
  file raises :class:`ScriptError`, and ``is_available()`` is False.
- ``OPEN_MAESTRO_SCRIPT_FAST=1`` zeroes every ``delay_ms`` (used by tests).

Script schema (example: ``tests/fixtures/scripted/minimal.yaml``)::

    turns:                      # at least one
      - events:                 # optional; published on the EventBus in order
          - delay_ms: 40        # optional, default 0; asyncio.sleep before emitting
            type: tool.call     # tool.call | tool.result | runtime.text | chain.critic_gate
            payload: {tool_name: Read, tool_input: {file_path: docs/brief.md}}
        write_files:            # optional; paths relative to the project root
          - {path: docs/out.md, content: "..."}
        awaiting_input:         # optional; written via awaiting_input.write
          source: demo          # optional, default "scripted"
          questions:            # AwaitedQuestion fields: id (required), audience,
            - {id: Q1, question: "Approve?"}   # question, recommendation, blocks, options
        result:                 # optional; becomes the AgentResult
          text: "..."
          tokens_in: 1200
          tokens_out: 340
          cost: 0.0116          # USD
          metadata: {critic_verdict: WARN}

Payloads are published unchanged, untagged, the way the SDK runtimes publish
theirs (``await EventBus().emit(type, payload)``), so consumers cannot tell a
replay from a live SDK turn. ``tool.call`` events are also listed in
``AgentResult.tool_calls`` as ``{name, input}``. Tools are replayed, not
executed, so ``tool_guard`` and ``blocked_tools`` are not consulted.

Each ``run()``/``resume()``/``fork()`` call consumes the next turn, in order.
After the last turn the last turn repeats (it does not wrap around), so a
one-turn script answers every prompt the same way.

Turn ids (DN-11): a turn may carry ``id: <name>`` (unique per script), and
``ScriptedRuntime(turn_id=...)`` (or the ``turn_id`` attribute) selects it
instead of the sequential cursor. A string must name a turn (else
:class:`ScriptError`); a list picks the first id the script defines and falls
back to sequential replay when none matches. The console sets the list from
the request: the playbook ``prompt_id``, else ``rulings`` for a synthesized
follow-up, else ``ask`` (``ui/runs.py``). An id-selected turn has side
effects (events, file writes, the awaiting-input marker) only on the first call
of a runtime instance; later calls on the same instance return its result
alone, with zero usage (the record sums every call, MAE-225), because one
console turn may call the runtime more than once (the PM's read-only analysis
pass hands off to a writer pass, MAE-130). Within a turn the order is:
events, then file writes, then the awaiting-input marker (last, as the
playbook protocol requires), then the result. The project root is
``config.cwd`` when given, else the current directory.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from open_maestro import awaiting_input
from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.stream_parse import TOOL_CALL

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Sequence

RUNTIME_NAME = "scripted"
SCRIPT_ENV = "OPEN_MAESTRO_SCRIPT"
FAST_ENV = "OPEN_MAESTRO_SCRIPT_FAST"
_TRUTHY = {"1", "true", "yes", "on"}

#: Event types a script may replay: the bus events SDK/CLI runtimes publish
#: (``stream_parse.TOOL_CALL``/``TOOL_RESULT``/``RUNTIME_TEXT``) plus the chain
#: critic verdict. Anything else is a script typo and fails validation.
EventType = Literal["tool.call", "tool.result", "runtime.text", "chain.critic_gate"]


class ScriptError(ValueError):
    """A scripted-runtime script is missing, unreadable or invalid.

    Why: a misconfigured demo or test should name what to fix.
    What: raised by :func:`load_script` and ``ScriptedRuntime.run``.
    Test: run a ScriptedRuntime with no script; assert this names OPEN_MAESTRO_SCRIPT.
    """


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScriptEvent(_Strict):
    """One timed bus event. Test: ``ScriptEvent(type="tool.bogus")`` fails validation."""

    type: EventType
    delay_ms: int = Field(default=0, ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)


class ScriptFile(_Strict):
    """One file the turn writes under the project root."""

    path: str
    content: str = ""


class ScriptQuestion(_Strict):
    """One awaiting-input question; mirrors :class:`awaiting_input.AwaitedQuestion`."""

    id: str
    audience: str = "lead"
    question: str = ""
    recommendation: str = ""
    blocks: str = ""
    options: list[str] = Field(default_factory=list)


class ScriptAwaitingInput(_Strict):
    """The awaiting-input batch a turn leaves behind."""

    source: str = RUNTIME_NAME
    questions: list[ScriptQuestion] = Field(min_length=1)


class ScriptResult(_Strict):
    """The canned AgentResult for a turn."""

    text: str = ""
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost: float | None = None
    is_error: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


def _no_usage(spec: ScriptResult) -> ScriptResult:
    """Why/What: ``spec`` with every reported usage figure set to 0 (unreported
    ones stay None), for a repeat call that replays nothing (MAE-225).
    Test: ScriptResult(tokens_in=10, cost=0.3) -> tokens_in 0, cost 0.0."""
    return spec.model_copy(
        update={
            "tokens_in": None if spec.tokens_in is None else 0,
            "tokens_out": None if spec.tokens_out is None else 0,
            "cost": None if spec.cost is None else 0.0,
        }
    )


class ScriptTurn(_Strict):
    """Everything one ``run()`` call replays; ``id`` names it for turn selection (DN-11)."""

    id: str | None = None
    events: list[ScriptEvent] = Field(default_factory=list)
    write_files: list[ScriptFile] = Field(default_factory=list)
    awaiting_input: ScriptAwaitingInput | None = None
    result: ScriptResult = Field(default_factory=ScriptResult)


class Script(_Strict):
    """A whole script. Test: ``Script(turns=[])`` fails (at least one turn)."""

    turns: list[ScriptTurn] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> Script:
        ids = [turn.id for turn in self.turns if turn.id is not None]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate turn id(s): {', '.join(duplicates)}")
        return self

    def index_of(self, turn_id: str) -> int | None:
        """Why/What: position of the turn named ``turn_id``, or None.
        Test: a script with turns [design, rulings] -> index_of("rulings") == 1."""
        return next((i for i, turn in enumerate(self.turns) if turn.id == turn_id), None)


def load_script(path: Path) -> Script:
    """Read and validate the script at *path*.

    Why: validate once, up front, so a typo fails before any event is replayed.
    What: returns a :class:`Script`; raises :class:`ScriptError` for a missing
    file, bad YAML, or a schema violation (the message names the field).
    Test: load ``tests/fixtures/scripted/minimal.yaml``; assert one turn.
    """
    if not path.is_file():
        raise ScriptError(f"Scripted runtime: script not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ScriptError(f"Scripted runtime: cannot read script {path}: {exc}") from exc
    try:
        return Script.model_validate(raw)
    except ValidationError as exc:
        detail = _validation_detail(exc)
        raise ScriptError(f"Scripted runtime: invalid script {path}: {detail}") from exc


def _validation_detail(exc: ValidationError) -> str:
    """Why: pydantic's default message is long; one line per error reads better.
    What: ``loc: message (input)`` for each error, joined with ``; ``.
    Test: an empty ``turns`` list yields a message containing "at least 1 item".
    """
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"])
        hint = " (a script needs at least one turn)" if loc == "turns" else ""
        parts.append(f"{loc}: {err['msg']} (got {err.get('input')!r}){hint}")
    return "; ".join(parts)


def _resolve_inside(root: Path, relative: str) -> Path:
    """Why: a script must not write outside the project it is replayed in.
    What: returns ``root/relative``; raises ScriptError for absolute paths or escapes.
    Test: ``../x`` and ``/x`` raise; ``docs/x.md`` resolves under root.
    """
    if Path(relative).is_absolute():
        raise ScriptError(f"Scripted runtime: write_files path must be relative: {relative}")
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ScriptError(
            f"Scripted runtime: write_files path must stay inside the project root: {relative}"
        )
    return target


class ScriptedRuntime(AgentRuntime):
    """Runtime that replays a YAML script of timed events (see module docstring).

    Why: token-free, offline, deterministic agent turns for demo mode and tests.
    What: each run() publishes the next turn's events, writes its files and
    awaiting-input marker, and returns its canned result.
    Test: run it on minimal.yaml with OPEN_MAESTRO_SCRIPT_FAST=1; assert the bus
    saw tool.call, tool.result, runtime.text and the result carries WARN.
    """

    def __init__(
        self,
        script_path: str | Path | None = None,
        event_bus: EventBus | None = None,
        turn_id: str | Sequence[str] | None = None,
    ) -> None:
        self._explicit_path = Path(script_path) if script_path else None
        self._event_bus = event_bus or EventBus()
        self._script: Script | None = None
        self._next_turn = 0
        #: Indexes of id-selected turns already replayed by this instance.
        self._replayed: set[int] = set()
        #: DN-11 turn selection; see :meth:`_take_turn`. Settable after creation
        #: (the console's runtime factory sets it per request).
        self.turn_id = turn_id

    @classmethod
    def from_config(cls, config: AgentConfig) -> ScriptedRuntime:
        """Why: create_runtime builds runtimes from an AgentConfig.
        What: takes the script path from ``config.extra["script_path"]`` if set.
        Test: ``from_config(AgentConfig(extra={"script_path": p})).script_path == p``.
        """
        return cls(script_path=config.extra.get("script_path"))

    @property
    def runtime_name(self) -> str:
        return RUNTIME_NAME

    @property
    def script_path(self) -> Path | None:
        """The configured script: the constructor argument, else ``OPEN_MAESTRO_SCRIPT``."""
        if self._explicit_path is not None:
            return self._explicit_path
        env = os.environ.get(SCRIPT_ENV, "").strip()
        return Path(env) if env else None

    def is_available(self) -> bool:
        path = self.script_path
        return path is not None and path.is_file()

    def _load(self) -> Script:
        if self._script is None:
            path = self.script_path
            if path is None:
                raise ScriptError(
                    f"Scripted runtime needs a script: set {SCRIPT_ENV}=<path to a YAML "
                    "event script> or pass script_path."
                )
            self._script = load_script(path)
        return self._script

    def _selected_turn(self, script: Script) -> int | None:
        """Why: DN-11; a runtime rebuilt every turn must replay the turn meant
        for it, not turn 0 again.
        What: ``turn_id`` as a string must name a turn (ScriptError otherwise);
        as a sequence, the first id the script defines wins, and none -> None
        (sequential replay). Test: turn_id="rulings" -> that turn's index.
        """
        if self.turn_id is None:
            return None
        if isinstance(self.turn_id, str):
            index = script.index_of(self.turn_id)
            if index is None:
                raise ScriptError(
                    f"Scripted runtime: script {self.script_path} has no turn with id "
                    f"{self.turn_id!r}"
                )
            return index
        for candidate in self.turn_id:
            index = script.index_of(candidate)
            if index is not None:
                return index
        return None

    def _take_turn(self) -> tuple[int, ScriptTurn, bool]:
        """Why/What: the turn to replay as ``(index, turn, replay_effects)``;
        ``replay_effects`` is False for an id-selected turn this instance has
        already replayed. Test: two run() calls with turn_id=["x"] -> True, False."""
        script = self._load()
        selected = self._selected_turn(script)
        if selected is not None:
            first = selected not in self._replayed
            self._replayed.add(selected)
            return selected, script.turns[selected], first
        turns = script.turns
        index = min(self._next_turn, len(turns) - 1)
        self._next_turn += 1
        return index, turns[index], True

    async def _replay(self, config: AgentConfig | None) -> AgentResult:
        start = time.monotonic()
        index, turn, replay_effects = self._take_turn()
        root = Path(config.cwd) if config is not None and config.cwd else Path.cwd()
        targets = [(_resolve_inside(root, f.path), f.content) for f in turn.write_files]
        fast = os.environ.get(FAST_ENV, "").strip().lower() in _TRUTHY
        tool_calls = [
            {"name": e.payload.get("tool_name"), "input": e.payload.get("tool_input")}
            for e in turn.events
            if e.type == TOOL_CALL
        ]
        if not replay_effects:
            # MAE-225: the record now sums every call; a repeat replays nothing
            # and so spends nothing (the turn's usage counts once).
            return self._result(index, _no_usage(turn.result), tool_calls, start)

        for event in turn.events:
            if event.delay_ms and not fast:
                await asyncio.sleep(event.delay_ms / 1000)
            await self._event_bus.emit(event.type, dict(event.payload))

        for target, content in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

        if turn.awaiting_input is not None:
            awaiting_input.write(root, _batch(turn.awaiting_input))

        return self._result(index, turn.result, tool_calls, start)

    def _result(
        self,
        index: int,
        spec: ScriptResult,
        tool_calls: list[dict[str, Any]],
        start: float,
    ) -> AgentResult:
        tokens = None
        if spec.tokens_in is not None or spec.tokens_out is not None:
            tokens = (spec.tokens_in or 0) + (spec.tokens_out or 0)
        path = self.script_path
        return AgentResult(
            text=spec.text,
            session_id=f"scripted-{path.stem if path else 'script'}",
            tool_calls=tool_calls,
            cost_usd=spec.cost,
            num_turns=1,
            duration_ms=int((time.monotonic() - start) * 1000),
            input_tokens=spec.tokens_in,
            output_tokens=spec.tokens_out,
            tokens_used=tokens,
            is_error=spec.is_error,
            metadata={**spec.metadata, "scripted_turn": index},
        )

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return await self._replay(config)

    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard: Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]] | None = None,
        blocked_tools: set[str] | None = None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        # Tools are replayed, not executed: there is nothing for a guard to stop.
        return await self._replay(config)

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return await self._replay(config)

    async def fork(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return await self._replay(config)


def _batch(spec: ScriptAwaitingInput) -> awaiting_input.AwaitingInputBatch:
    """Why: the marker must use the real schema the REPL loads.
    What: converts the script block into an AwaitingInputBatch (created_at stamped on write).
    Test: covered by the awaiting-input round-trip test in test_scripted_runtime.py.
    """
    return awaiting_input.AwaitingInputBatch(
        source=spec.source,
        questions=[awaiting_input.AwaitedQuestion(**q.model_dump()) for q in spec.questions],
    )
