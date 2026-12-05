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
                                # | runtime.usage ({input_tokens, output_tokens}: the
                                #   call's running totals, e2.1 S2; the runtime adds
                                #   the call's call_id, also in the result metadata)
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
pass hands off to a writer pass, MAE-130). The writer's call carries
``CallSite(ROLE_HANDOFF, ...)``, and it gets the turn the instance replayed
last in every mode, sequential and plain turns included (MAE-199): one
hand-off, one scripted turn. Within a turn the order is:
events, then file writes, then the awaiting-input marker (last, as the
playbook protocol requires), then the result. The project root is
``config.cwd`` when given, else the current directory.

Chain calls (e2 B1.4a; example: ``tests/fixtures/scripted/critic-block.yaml``).
A chain builds a fresh runtime for every step and every critic pass, so order
alone cannot tell the calls apart. The chain marks each call with
``AgentConfig.call_site`` (``CallSite``: role ``step``/``critic``/``planner``,
the agent id, the 1-based step; a critic pass carries the step it reviews),
and a turn may answer such calls with a ``for`` selector::

    supports_chain: true        # optional; the console then lets this script chain (#53)
    turns:
      - for: {planner: true}                   # the chain planner's one call
      - for: {agent: engineer, step: 1}        # agent: <id> or '*'; step: n
      - for: {critic: true, step: 1}           # the critic pass after step 1

A script is *chain-aware* when it declares ``supports_chain`` or any ``for``;
a legacy script (neither) ignores call sites and replays exactly as above.
In a chain-aware script a call takes, in order: the ``turn_id`` string; the
``for`` turn matching its call site, where the role must match (no
``critic``/``planner`` = a step) and the most specific turn wins (agent and
step set and matching beats one of them, which beats ``'*'``); the first
defined id of a ``turn_id`` list; then the next *plain* turn (no ``for``, no
``id``). Ties between equally specific turns and the plain turns advance one
cursor per script shared by every instance in the process (a tie past its end
repeats its last turn; :func:`reset_cursors` starts over, and the console
calls it at the start of every scripted run). A call nothing answers gets an
error result (``metadata["error"] == "scripted_no_turn"``) naming the ``for``
block to add, never a replay of turn 0. As for an id-selected turn, a
``for``-matched turn replays its side effects only on the first call of a
runtime instance (the chain builds a fresh one per step and critic pass; the
planner's runtime is the turn's own). Parallel swarm workers that tie on a
selector take turns in the order they call, so give each worker an ``agent``
and ``step`` selector.
"""

from __future__ import annotations

import asyncio
import functools
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from open_maestro import awaiting_input
from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import (
    CALL_ID_KEY,
    ROLE_CRITIC,
    ROLE_HANDOFF,
    ROLE_PLANNER,
    ROLE_STEP,
    AgentConfig,
    AgentResult,
    AgentRuntime,
    CallSite,
)
from open_maestro.runtime.stream_parse import RUNTIME_USAGE, TOOL_CALL

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Sequence

RUNTIME_NAME = "scripted"
SCRIPT_ENV = "OPEN_MAESTRO_SCRIPT"
FAST_ENV = "OPEN_MAESTRO_SCRIPT_FAST"
_TRUTHY = {"1", "true", "yes", "on"}
#: ``for: {agent: '*'}``: any agent (the same as leaving ``agent`` out).
ANY_AGENT = "*"
#: ``AgentResult.metadata["error"]`` when no turn answers a call (B1.4a).
NO_TURN_ERROR = "scripted_no_turn"

#: Event types a script may replay: the bus events SDK/CLI runtimes publish
#: (``stream_parse.TOOL_CALL``/``TOOL_RESULT``/``RUNTIME_TEXT``) plus the chain
#: critic verdict. Anything else is a script typo and fails validation.
EventType = Literal[
    "tool.call", "tool.result", "runtime.text", "runtime.usage", "chain.critic_gate"
]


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


class TurnSelector(_Strict):
    """A turn's ``for:`` block: which chain call it answers (e2 B1.4a).

    Why: a chain builds a fresh runtime per step and per critic pass, so turns
    are matched to the call (``AgentConfig.call_site``), not to call order.
    What: ``critic``/``planner`` pick the role (neither = a step); ``agent``
    (an id, or ``'*'``) and ``step`` (1-based) narrow it. :meth:`score` is
    None when the call does not match, else how many of agent/step matched.
    Test: ``TurnSelector(critic=True, planner=True)`` fails validation.
    """

    agent: str | None = None
    critic: bool = False
    planner: bool = False
    step: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _consistent(self) -> TurnSelector:
        if self.critic and self.planner:
            raise ValueError("a selector cannot set both critic and planner")
        if self.planner and (self.agent not in (None, ANY_AGENT) or self.step is not None):
            raise ValueError("a planner turn takes no agent or step (the planner has neither)")
        return self

    @property
    def role(self) -> str:
        """Why/What: the CallSite role this selector answers.
        Test: TurnSelector(critic=True).role == "critic"; TurnSelector().role == "step"."""
        if self.critic:
            return ROLE_CRITIC
        return ROLE_PLANNER if self.planner else ROLE_STEP

    def score(self, site: CallSite) -> int | None:
        """Why: the most specific matching turn wins (B1.4a).
        What: None when the role differs or a set agent/step differs; else
        the number of agent/step constraints that matched (0-2).
        Test: TurnSelector(agent="engineer", step=2) scores 2 for
        CallSite("step", "engineer", 2) and None for step 1."""
        if site.role != self.role:
            return None
        score = 0
        if self.agent not in (None, ANY_AGENT):
            if self.agent != site.agent_id:
                return None
            score += 1
        if self.step is not None:
            if self.step != site.step:
                return None
            score += 1
        return score


def _critic_gap(site: CallSite) -> str:
    """Why: the chain swallows a failed critic pass, so a script missing its
    critic turn would silently show no gate; a notice lands on the run record.
    What: the notice text naming the step and the ``for:`` turn to add.
    Test: CallSite("critic", "code-critic", 2) names step 2 and the critic block."""
    step = "?" if site.step is None else site.step
    return (
        f"scripted: no turn for critic pass on step {step} - "
        "add a `for: {critic: true, step: " + str(step) + "}` turn"
    )


def _describe(site: CallSite | None) -> tuple[str, str]:
    """Why: an unmatched call must say which call it was and how to fix it.
    What: (a description of the call, the ``for:`` block that would match it).
    Test: CallSite("critic", "code-critic", 1) -> ("the critic pass by agent
    'code-critic' at step 1", "for: {critic: true, step: 1}")."""
    if site is None:
        return "a call with no chain call site", "a plain turn (no for, no id)"
    parts = []
    if site.role == ROLE_CRITIC:
        parts.append("critic: true")
    elif site.role == ROLE_PLANNER:
        parts.append("planner: true")
    if site.agent_id is not None and site.role == ROLE_STEP:
        parts.append(f"agent: {site.agent_id}")
    if site.step is not None:
        parts.append(f"step: {site.step}")
    label = {ROLE_CRITIC: "the critic pass", ROLE_PLANNER: "the chain planner"}.get(
        site.role, f"the {site.role} call"
    )
    if site.agent_id is not None:
        label += f" by agent {site.agent_id!r}"
    if site.step is not None:
        label += f" at step {site.step}"
    return label, "for: {" + ", ".join(parts) + "}"


class ScriptTurn(_Strict):
    """Everything one ``run()`` call replays; ``id`` names it for turn selection
    (DN-11) and ``for`` matches it to a chain call (B1.4a)."""

    id: str | None = None
    selector: TurnSelector | None = Field(default=None, alias="for")
    events: list[ScriptEvent] = Field(default_factory=list)
    write_files: list[ScriptFile] = Field(default_factory=list)
    awaiting_input: ScriptAwaitingInput | None = None
    result: ScriptResult = Field(default_factory=ScriptResult)


class Script(_Strict):
    """A whole script. Test: ``Script(turns=[])`` fails (at least one turn)."""

    #: The console may run chains on this script (B1.4a; #53 keeps every
    #: other scripted console chain-free).
    supports_chain: bool = False
    turns: list[ScriptTurn] = Field(min_length=1)

    @property
    def chain_aware(self) -> bool:
        """Why: legacy scripts must replay exactly as before B1.4a.
        What: True when the script declares ``supports_chain`` or any turn has
        a ``for`` selector; only such scripts use selectors and the shared cursor.
        Test: minimal.yaml -> False; critic-block.yaml -> True."""
        return self.supports_chain or any(turn.selector for turn in self.turns)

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


@dataclass
class _Cursor:
    """Replay position of one chain-aware script, shared by every instance."""

    #: Next position in the plain-turn pool (turns with no ``for`` and no ``id``).
    plain: int = 0
    #: Selector-matched turns already handed out (ties advance past them).
    played: set[int] = field(default_factory=set)


#: B1.4a: one cursor per script path for the process; see :func:`reset_cursors`.
_CURSORS: dict[Path, _Cursor] = {}


def reset_cursors() -> None:
    """Why: the shared cursor lives for the process; a fresh replay of a
    chain-aware script (a new test, a new demo session) starts over.
    What: forgets every script's replay position.
    Test: tests/test_scripted_runtime.py::test_cursor_is_shared_across_instances.
    """
    _CURSORS.clear()


def script_supports_chain(path: Path | None = None) -> bool:
    """Why: #53 keeps scripted consoles chain-free unless the script opts in (B1.4a).
    What: ``supports_chain`` of the script at *path* (default:
    ``OPEN_MAESTRO_SCRIPT``); False with no script or one that does not load.
    Test: critic-block.yaml -> True; minimal.yaml -> False; unset env -> False.
    """
    if path is None:
        env = os.environ.get(SCRIPT_ENV, "").strip()
        if not env:
            return False
        path = Path(env)
    try:
        stat = path.stat()
    except OSError:
        return False
    # Read on every launch and every GET /api/models: parse once per version.
    return _supports_chain_cached(str(path), stat.st_mtime_ns, stat.st_size)


@functools.lru_cache(maxsize=16)
def _supports_chain_cached(path: str, _mtime_ns: int, _size: int) -> bool:
    """Why/What: :func:`script_supports_chain` for one version of a file (the
    mtime and size are the cache key only). Test: via script_supports_chain."""
    try:
        return load_script(Path(path)).supports_chain
    except ScriptError:
        return False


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
        #: The turn this instance replayed last (a hand-off writer reuses it).
        self._last_turn: int | None = None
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

    def _selected_turn(self, script: Script, site: CallSite | None) -> int | None:
        """Why: DN-11 and B1.4a; a runtime rebuilt every turn (or every chain
        step and critic pass) must replay the turn meant for it, not turn 0.
        What: ``turn_id`` as a string must name a turn (ScriptError otherwise)
        and wins; then, in a chain-aware script, the ``for`` turn matching the
        call site (:meth:`_matched_turn`); then, for a ``turn_id`` sequence,
        the first id the script defines; else None (sequential replay).
        Test: turn_id="rulings" -> that turn's index.
        """
        if isinstance(self.turn_id, str):
            index = script.index_of(self.turn_id)
            if index is None:
                raise ScriptError(
                    f"Scripted runtime: script {self.script_path} has no turn with id "
                    f"{self.turn_id!r}"
                )
            return index
        if site is not None and script.chain_aware:
            matched = self._matched_turn(script, site)
            if matched is not None:
                return matched
        for candidate in self.turn_id or ():
            index = script.index_of(candidate)
            if index is not None:
                return index
        return None

    def _cursor(self) -> _Cursor:
        path = self.script_path
        key = path.resolve() if path is not None else Path()
        return _CURSORS.setdefault(key, _Cursor())

    def _matched_turn(self, script: Script, site: CallSite) -> int | None:
        """Why/What: B1.4a: the index of the highest-scoring ``for`` turn for
        ``site``; ties go to the first one the shared cursor has not handed
        out yet, and past the last tie that last one repeats; None: no match.
        Test: two ``for: {critic: true}`` turns -> first, second, second."""
        scored = [
            (score, index)
            for index, turn in enumerate(script.turns)
            if turn.selector is not None and (score := turn.selector.score(site)) is not None
        ]
        if not scored:
            return None
        best = max(score for score, _ in scored)
        tied = [index for score, index in scored if score == best]
        cursor = self._cursor()
        chosen = next((index for index in tied if index not in cursor.played), tied[-1])
        cursor.played.add(chosen)
        return chosen

    def _next_plain(self, script: Script) -> int | None:
        """Why/What: B1.4a: in a chain-aware script, the next plain turn (no
        ``for``, no ``id``) on the shared cursor; None once they are used up
        (the call then gets an error turn, never a replay of turn 0).
        Test: plain turns one, two -> "one", "two", then None."""
        pool = [
            index
            for index, turn in enumerate(script.turns)
            if turn.selector is None and turn.id is None
        ]
        cursor = self._cursor()
        if cursor.plain >= len(pool):
            return None
        cursor.plain += 1
        return pool[cursor.plain - 1]

    def _take_turn(self, site: CallSite | None) -> tuple[int, ScriptTurn, bool] | None:
        """Why/What: the turn to replay as ``(index, turn, replay_effects)``;
        ``replay_effects`` is False for a selected turn this instance has
        already replayed; None when a chain-aware script has no turn left for
        the call. A legacy script keeps its per-instance cursor, the last turn
        repeating. A hand-off writer (``ROLE_HANDOFF``) gets the turn this
        instance replayed last, without its side effects (MAE-199).
        Test: two run() calls with turn_id=["x"] -> True, False;
        tests/test_scripted_handoff.py."""
        script = self._load()
        if site is not None and site.role == ROLE_HANDOFF and self._last_turn is not None:
            # MAE-199: the writer of a hand-off finishes the turn the read-only
            # call replayed; it must not consume (or replay) another one.
            return self._last_turn, script.turns[self._last_turn], False
        taken = self._pick_turn(script, site)
        if taken is not None:
            self._last_turn = taken[0]
        return taken

    def _pick_turn(
        self, script: Script, site: CallSite | None
    ) -> tuple[int, ScriptTurn, bool] | None:
        """Why/What: :meth:`_take_turn` for a call that is not a hand-off writer.
        Test: via _take_turn."""
        selected = self._selected_turn(script, site)
        if selected is not None:
            first = selected not in self._replayed
            self._replayed.add(selected)
            return selected, script.turns[selected], first
        if script.chain_aware:
            plain = self._next_plain(script)
            return None if plain is None else (plain, script.turns[plain], True)
        turns = script.turns
        index = min(self._next_turn, len(turns) - 1)
        self._next_turn += 1
        return index, turns[index], True

    def _no_turn(self, site: CallSite | None, start: float) -> AgentResult:
        """Why: B1.4a: a gap in a chain-aware script must fail the call loudly.
        What: an error result naming the call and the ``for:`` block to add;
        nothing is replayed. Test: a critic call with no critic turn ->
        is_error, metadata error ``scripted_no_turn``."""
        label, selector = _describe(site)
        text = (
            f"Scripted runtime: script {self.script_path} has no turn left for {label}; "
            f"add a turn with `{selector}`."
        )
        spec = ScriptResult(text=text, is_error=True, metadata={"error": NO_TURN_ERROR})
        return self._result(None, spec, [], start)

    async def _replay(self, config: AgentConfig | None) -> AgentResult:
        start = time.monotonic()
        site = config.call_site if config is not None else None
        taken = self._take_turn(site)
        if taken is None:
            if site is not None and site.role == ROLE_CRITIC:
                await self._event_bus.emit(
                    "notice", {"level": "warning", "message": _critic_gap(site)}
                )
            return self._no_turn(site, start)
        index, turn, replay_effects = taken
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

        # e2.1 S2: one id per replayed call, on its runtime.usage and its result
        # (so runtime.completed), as claude-cli tags them.
        call_id = uuid.uuid4().hex
        for event in turn.events:
            if event.delay_ms and not fast:
                await asyncio.sleep(event.delay_ms / 1000)
            payload = dict(event.payload)
            if event.type == RUNTIME_USAGE:
                payload.setdefault(CALL_ID_KEY, call_id)
            await self._event_bus.emit(event.type, payload)

        for target, content in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

        if turn.awaiting_input is not None:
            awaiting_input.write(root, _batch(turn.awaiting_input))

        result = self._result(index, turn.result, tool_calls, start)
        result.metadata[CALL_ID_KEY] = call_id
        return result

    def _result(
        self,
        index: int | None,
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
