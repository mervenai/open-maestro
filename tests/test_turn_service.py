"""Headless TurnService tests (MAE-110).

Runs playbook and free-form turns through ``TurnService.run()`` with a fake
runtime, a stub ``OperatorIO`` and a stub renderer, with no terminal involved. Fixture layout
follows ``tests/test_interactive_golden.py`` (same playbook and agents).
"""

from __future__ import annotations

import asyncio
import inspect
import os
import time
from argparse import Namespace
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_interactive_golden import AGENTS, PLAYBOOK_YAML

from open_maestro.agents.loader import AgentLoader
from open_maestro.awaiting_input import AwaitingInputBatch, marker_path
from open_maestro.cli import _build_parser
from open_maestro.context.budget import ContextBudget
from open_maestro.events.bus import EventBus
from open_maestro.milestones import MilestoneStatus, MilestoneStore
from open_maestro.orchestrator.gate_hook import CriticGateAnswer, CriticGateInfo
from open_maestro.runtime.base import SESSION_NOT_FOUND, AgentConfig, AgentResult, AgentRuntime
from open_maestro.session.store import SessionStore
from open_maestro.turns import (
    ConversationState,
    TurnRequest,
    TurnSettings,
    run_id,
)
from open_maestro.turns import service as service_mod
from open_maestro.turns.blocking import gate_message, io_gate_hook, resolve_gate_hook
from open_maestro.turns.context import new_run_id
from open_maestro.turns.io import (
    AWAITING_RULINGS,
    CRITIC_GATE,
    ESCALATION_CONFIRM,
    Choice,
    HeadlessIO,
    NotifyLevel,
    OperatorCancelled,
    OperatorIO,
    playbook_input_key,
)
from open_maestro.turns.service import HeadlessRenderer, TurnService, _normalize_session_id
from open_maestro.turns.terminal_io import TerminalIO

MARKER_YAML = """\
source: analyst
questions:
  - id: Q1
    question: Ship on Friday?
    recommendation: yes
"""


OnCall = Callable[[], Awaitable[None] | None]


class RecordingRuntime(AgentRuntime):
    """Why: assert what the turn asked the backend for, with no network.
    What: records (method, config, prompt, run_id) per call, runs an optional
    ``on_call`` hook (sync or async: write a marker, raise, block), returns
    fixed text. ``available=False`` simulates a missing backend.
    Test: two calls -> two ``calls`` rows, texts "reply #1" / "reply #2".
    """

    def __init__(
        self, calls: list[dict[str, Any]], on_call: OnCall | None, available: bool = True
    ) -> None:
        self.calls = calls
        self.on_call = on_call
        self.available = available

    @property
    def runtime_name(self) -> str:
        return "fake"

    def is_available(self) -> bool:
        return self.available

    async def _result(self, method: str, prompt: str, session_id: str | None, config: Any):
        self.calls.append(
            {"method": method, "config": config, "prompt": prompt, "run_id": run_id.get()}
        )
        if self.on_call is not None and inspect.isawaitable(pending := self.on_call()):
            await pending
        return AgentResult(
            text=f"reply #{len(self.calls)}",
            session_id=session_id or "session_123e4567-e89b-12d3-a456-426614174000",
            cost_usd=0.01,
            num_turns=1,
        )

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return await self._result("run", prompt, None, config)

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self._result("run_with_hooks", prompt, None, config)

    async def resume(self, session_id: str, prompt: str, config=None) -> AgentResult:
        return await self._result("resume", prompt, session_id, config)

    async def fork(self, session_id: str, prompt: str, config=None) -> AgentResult:
        return await self._result("fork", prompt, session_id, config)


CLIENT_KEY = playbook_input_key("golden-001", "client")


class StubIO:
    """Why: prove every operator interaction goes through the OperatorIO primitives.
    What: records (method, key, message) per call and each notice; answers from
    ``answers`` by key (an exception class there is raised). Defaults: the
    golden client input -> "Stub Co", escalation -> ``approve``, rest -> None.
    Test: an escalation turn records ("confirm", "escalation.confirm", ...).
    """

    def __init__(self, answers: dict[str, Any] | None = None, approve: bool = True) -> None:
        self.answers: dict[str, Any] = {CLIENT_KEY: "Stub Co", ESCALATION_CONFIRM: approve}
        self.answers.update(answers or {})
        self.calls: list[tuple[str, str, str]] = []
        self.details: list[dict[str, Any]] = []  # default/choices per call, same order
        self.notices: list[tuple[NotifyLevel, str]] = []

    def _ask(self, method: str, key: str, message: str, **detail: Any) -> Any:
        self.calls.append((method, key, message))
        self.details.append(detail)
        value = self.answers.get(key)
        if isinstance(value, type) and issubclass(value, BaseException):
            raise value
        return value

    @property
    def keys(self) -> list[str]:
        return [key for _method, key, _message in self.calls]

    async def confirm(self, key: str, message: str, default: bool = False) -> bool | None:
        return self._ask("confirm", key, message, default=default)

    async def select(self, key: str, message: str, choices: list[Choice]) -> str | None:
        return self._ask("select", key, message, choices=choices)

    async def checkbox(self, key: str, message: str, choices: list[Choice]) -> list[str] | None:
        return self._ask("checkbox", key, message, choices=choices)

    async def text(
        self, key: str, message: str, default: str = "", multiline: bool = False
    ) -> str | None:
        return self._ask("text", key, message, default=default)

    async def rulings(self, batch: AwaitingInputBatch) -> dict[str, str] | None:
        return self._ask("rulings", AWAITING_RULINGS, f"{len(batch.questions)} question(s)")

    async def notify(self, level: NotifyLevel, message: str) -> None:
        self.notices.append((level, message))


class StubRenderer(HeadlessRenderer):
    """Why/What: records (result text, history length) at ``present`` time, to
    prove the result is shown before the history append and memory write.
    Test: a completed turn records one entry with history length 0."""

    def __init__(self) -> None:
        self.presented: list[tuple[str, int]] = []

    async def present(self, outcome, state) -> None:
        self.presented.append((outcome.result.text, len(state.history)))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: the isolated golden-style project (see ``make_project``)."""
    return make_project(tmp_path, monkeypatch)


def make_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why: same isolated project as the golden test (playbook, agents, plan).
    What: tmp project with the fixture playbook and default milestones; cwd set.
    Test: MilestoneStore(project).load() has default/intake-discovery not_started.
    """
    root = tmp_path / "project"
    (root / ".open-maestro").mkdir(parents=True)
    (root / ".open-maestro" / "playbook.yaml").write_text(PLAYBOOK_YAML, encoding="utf-8")
    agents = tmp_path / "agents"
    agents.mkdir()
    for agent_id, body in AGENTS.items():
        (agents / f"{agent_id}.md").write_text(body, encoding="utf-8")
    (tmp_path / "no-bundled").mkdir()
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    monkeypatch.chdir(root)
    store = MilestoneStore(root)
    store.save(store.load())
    return root


def _service(
    root: Path,
    calls: list[dict[str, Any]],
    io: OperatorIO | None = None,
    on_call: OnCall | None = None,
    renderer: HeadlessRenderer | None = None,
    available: bool = True,
    **settings: Any,
) -> TurnService:
    """Why/What: a TurnService wired like the REPL, with the recording runtime.
    Test: _service(root, calls).run(TurnRequest("x"), state) records one call."""
    registry = AgentLoader.load_tiered_dirs(
        root.parent / "agents", None, root.parent / "no-bundled"
    )

    def factory(name: str, config: AgentConfig | None = None) -> AgentRuntime:
        assert name == "fake"
        return RecordingRuntime(calls, on_call, available)

    return TurnService(
        root,
        TurnSettings(no_llm_route=True, no_memory=True, **settings),
        registry,
        None,
        SessionStore(base_dirs=[root / ".open-maestro" / "sessions"]),
        None,
        ContextBudget(),
        EventBus(),
        io=io,
        renderer=renderer,
        runtime_factory=factory,
    )


def _playbook_request(**overrides: Any) -> TurnRequest:
    """Why/What: the golden's /next request (golden-001), pinned to the fake runtime.
    Test: _playbook_request().prompt_id == "golden-001"."""
    fields: dict[str, Any] = {
        "text": (
            "Summarize the client brief for {client} in five bullet points.\n"
            "Write the output to docs/intake/golden-summary.md."
        ),
        "prompt_id": "golden-001",
        "prompt_title": "Summarize the brief",
        "read_only": True,
        "runtime": "fake",
        "model": "fake-model",
        "chain": False,
        "from_playbook": True,
    }
    return TurnRequest(**{**fields, **overrides})


def _playbook_state() -> ConversationState:
    return ConversationState(current_epic_id="default", current_milestone_id="intake-discovery")


async def test_playbook_turn_routes_hint_records_history_and_advances(project: Path) -> None:
    """Why: the playbook path is the REPL's main flow (golden turn 1).
    What: agent_hint picks the analyst, pre-supplied inputs skip the ask, prompt
    history and milestone advance land, state and run_id are set.
    Test: this test.
    """
    calls: list[dict[str, Any]] = []
    io, renderer = StubIO(), StubRenderer()
    state = _playbook_state()
    req = _playbook_request(input_answers={"client": "Acme Corp"})

    outcome = await _service(project, calls, io=io, renderer=renderer).run(req, state)

    assert outcome.error is None and not outcome.cancelled and outcome.executed
    assert outcome.result is not None
    # agent_hint routing: the first (read-only handoff) call runs the analyst.
    assert "You analyze project briefs." in (calls[0]["config"].system_prompt or "")
    assert "Acme Corp" in calls[0]["prompt"]
    assert io.calls == []  # inputs pre-supplied; a non-code playbook prompt needs no repo
    # Session id normalisation (session_<uuid> -> <uuid>) and state updates.
    assert outcome.session_id == "123e4567-e89b-12d3-a456-426614174000"
    assert state.session_id == outcome.session_id and state.session_runtime == "fake"
    assert state.turn == 1 and [h["role"] for h in state.history] == ["user", "assistant"]
    assert state.prior_turn_output == outcome.result.text
    # renderer.present ran once, before the history append (and the memory write).
    assert renderer.presented == [(outcome.result.text, 0)]
    # Prompt history recorded with the request's title.
    history = yaml.safe_load(
        (project / ".open-maestro" / "prompt_history.yaml").read_text(encoding="utf-8")
    )
    assert [(r["prompt_id"], r["prompt_title"]) for r in history["runs"]] == [
        ("golden-001", "Summarize the brief")
    ]
    # Milestone advanced.
    assert outcome.milestone_update and "in_progress" in outcome.milestone_update
    milestone = MilestoneStore(project).load().get_milestone("default", "intake-discovery")
    assert milestone is not None and milestone.status.value == "in_progress"
    # run_id set for the duration of the run, cleared after.
    assert {c["run_id"] for c in calls} == {outcome.run_id}
    assert run_id.get() is None


async def test_playbook_inputs_asked_through_io_when_not_supplied(project: Path) -> None:
    """Why: the REPL asks playbook inputs mid-turn via io (MAE-111 seam).
    What: with input_answers=None the stub's answer reaches the runtime prompt.
    Test: this test.
    """
    calls: list[dict[str, Any]] = []
    io = StubIO()
    await _service(project, calls, io=io).run(_playbook_request(), _playbook_state())
    assert io.calls == [("text", CLIENT_KEY, "Which client is this for?")]
    assert "Stub Co" in calls[0]["prompt"]


async def test_unknown_agent_hint_notifies_and_routes_normally(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why/What: a hint naming a missing agent is announced, not fatal.
    Test: the stub receives the "not in registry" notice and the turn completes."""
    monkeypatch.setattr(service_mod, "_playbook_agent_hint", lambda _pid, _root: "ghost")
    io = StubIO()
    outcome = await _service(project, [], io=io).run(
        _playbook_request(input_answers={"client": "x"}), _playbook_state()
    )
    assert outcome.result is not None
    assert ("info", "→ Playbook agent hint 'ghost' not in registry; routing normally") in io.notices


def _no_local_selector(seen: list[bool]) -> Callable[..., tuple[str, str]]:
    """Why/What: select_runtime_for_task stand-in: no local model; frontier = fake.
    Test: prefer_local=True raises RuntimeError; False returns ("fake", "frontier-model")."""

    def select(profile: Any, **kwargs: Any) -> tuple[str, str]:
        seen.append(kwargs["prefer_local"])
        if kwargs["prefer_local"]:
            raise RuntimeError("no local model")
        return "fake", "frontier-model"

    return select


async def test_free_form_turn_escalates_through_io_and_applies_permission_mode(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: the escalation confirm is an operator interaction inside the turn,
    and TurnRequest.permission_mode is the per-turn override (design §4).
    What: prefer-local miss -> io.confirm("escalation.confirm") -> frontier runtime/model;
    the request's permission mode reaches AgentConfig.permission_mode.
    Test: this test.
    """
    seen: list[bool] = []
    monkeypatch.setattr(service_mod, "select_runtime_for_task", _no_local_selector(seen))
    calls: list[dict[str, Any]] = []
    io = StubIO(approve=True)
    state = ConversationState()
    # A writer agent: a read-only one (the fixture's research-role analyst, which
    # this text would route to) runs read-only whatever the request asks (MAE-228).
    req = TurnRequest(
        text="List three next steps.",
        agent_id="engineer",
        prefer_local=True,
        chain=False,
        permission_mode="auto",
    )

    outcome = await _service(project, calls, io=io, permission_mode="allow").run(req, state)

    assert seen == [True, False]
    assert io.calls == [
        (
            "confirm",
            ESCALATION_CONFIRM,
            "No capable local model found. Escalate to fake/frontier-model?",
        )
    ]
    assert io.details == [{"default": True}]  # Enter escalates, as in the REPL
    assert ("info", "Escalating to fake/frontier-model.") in io.notices
    assert (outcome.runtime, outcome.model) == ("fake", "frontier-model")
    assert outcome.result is not None
    assert calls[0]["config"].permission_mode == "auto"
    assert outcome.milestone_update is None  # free-form: no prompt history
    assert not (project / ".open-maestro" / "prompt_history.yaml").exists()


async def test_settings_permission_mode_applies_without_request_override(project: Path) -> None:
    """Why/What: the process-wide flag still reaches AgentConfig (unchanged path).
    Test: settings permission_mode="read-only" -> config.permission_mode == "read-only"."""
    calls: list[dict[str, Any]] = []
    req = TurnRequest(text="hello", runtime="fake", model="fake-model", chain=False)
    await _service(project, calls, permission_mode="read-only").run(req, ConversationState())
    assert calls[0]["config"].permission_mode == "read-only"


@pytest.mark.parametrize("io", [StubIO(approve=False), None])
async def test_declined_escalation_aborts_before_runtime(
    project: Path, monkeypatch: pytest.MonkeyPatch, io: OperatorIO | None
) -> None:
    """Why: declining (or headless, which never escalates) must not run anything.
    What: error outcome, executed False, no runtime call, turn counter bumped.
    Test: this test, with the stub and with the default HeadlessIO.
    """
    monkeypatch.setattr(service_mod, "select_runtime_for_task", _no_local_selector([]))
    calls: list[dict[str, Any]] = []
    state = ConversationState()
    outcome = await _service(project, calls, io=io).run(
        TurnRequest(text="x", prefer_local=True), state
    )
    assert outcome.error == "Escalation declined. Keeping the previous state."
    assert not outcome.executed and outcome.result is None and calls == []
    assert state.turn == 1 and state.history == []


async def test_awaiting_batch_returned_and_postponed_keeps_marker(project: Path) -> None:
    """Why: the batch is always returned; an operator who postpones (Esc)
    must find the marker still there.
    What: a marker written during the turn -> outcome.awaiting; rulings asked
    once, answered None; marker kept, nothing queued.
    Test: this test.
    """
    marker = marker_path(project)
    io, state = StubIO(), ConversationState()
    outcome = await _service(
        project, [], io=io, on_call=lambda: marker.write_text(MARKER_YAML, encoding="utf-8")
    ).run(TurnRequest(text="hello", runtime="fake", chain=False), state)
    assert outcome.awaiting is not None
    assert [q.id for q in outcome.awaiting.questions] == ["Q1"]
    assert io.keys == [AWAITING_RULINGS]
    assert marker.exists() and state.pending_user_message is None


async def test_stale_awaiting_marker_ignored(project: Path) -> None:
    """Why/What: a marker older than the turn start is a leftover, not this turn's ask.
    Test: marker mtime an hour back -> outcome.awaiting is None."""
    marker = marker_path(project)
    marker.write_text(MARKER_YAML, encoding="utf-8")
    old = time.time() - 3600
    os.utime(marker, (old, old))
    outcome = await _service(project, []).run(
        TurnRequest(text="hello", runtime="fake", chain=False), ConversationState()
    )
    assert outcome.result is not None and outcome.awaiting is None


async def test_cancellation_yields_cancelled_and_saves_no_session(project: Path) -> None:
    """Why: Esc Esc (or an API cancel) must leave the conversation untouched.
    What: CancelledError from the runtime -> cancelled=True, no session file,
    no state change beyond the turn counter, run_id cleared.
    Test: this test.
    """

    def cancel() -> None:
        raise asyncio.CancelledError

    state = ConversationState(session_id=None)
    outcome = await _service(project, [], on_call=cancel).run(
        TurnRequest(text="hello", runtime="fake", chain=False), state
    )
    assert outcome.cancelled and outcome.executed and outcome.result is None
    assert outcome.error is None
    assert list((project / ".open-maestro" / "sessions").glob("*.yaml")) == []
    assert state.session_id is None and state.history == [] and state.turn == 1
    assert run_id.get() is None


async def test_outer_cancellation_propagates(project: Path) -> None:
    """Why: cancelling the caller's task (Ctrl+C, server shutdown) while the
    agent runs must not be swallowed as a cancelled turn.
    What: cancel the task running TurnService.run inside pm.handle -> CancelledError.
    Test: this test.
    """
    started = asyncio.Event()

    async def block() -> None:
        started.set()
        await asyncio.Event().wait()  # never set: the runtime hangs until cancelled

    task = asyncio.create_task(
        _service(project, [], on_call=block).run(
            TurnRequest(text="hello", runtime="fake", chain=False), ConversationState()
        )
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert run_id.get() is None


async def test_runtime_error_yields_error_outcome(project: Path) -> None:
    """Why/What: a failing agent run is an executed turn with an error, no state change.
    Test: the runtime raises -> error text, executed, no history, no session file."""

    def boom() -> None:
        raise RuntimeError("backend exploded")

    state = ConversationState()
    outcome = await _service(project, [], on_call=boom).run(
        TurnRequest(text="hello", runtime="fake", chain=False), state
    )
    assert outcome.executed and outcome.result is None and not outcome.cancelled
    assert outcome.error is not None and "backend exploded" in outcome.error
    assert state.history == [] and state.session_id is None


async def test_unavailable_runtime_aborts_unless_dry_run(project: Path) -> None:
    """Why/What: an unavailable backend stops the turn before pm.handle, except
    for a dry run, which only plans. Test: this test."""
    io = StubIO()
    outcome = await _service(project, [], io=io, available=False).run(
        TurnRequest(text="hello", runtime="fake", chain=False), ConversationState()
    )
    assert outcome.error == "Runtime 'fake' is not available" and not outcome.executed
    assert io.notices == [("error", "Runtime 'fake' is not available")]

    dry = await _service(project, [], available=False).run(
        TurnRequest(text="hello", runtime="fake", chain=False, dry_run=True),
        ConversationState(),
    )
    assert dry.executed and dry.error is None


async def test_dry_run_skips_side_effects(project: Path) -> None:
    """Why: /dry must not touch sessions, prompt history, milestones or the inbox.
    What: dry playbook turn -> no session id, no history file, no awaiting batch,
    milestone unchanged, prior_turn_output unset.
    Test: this test.
    """
    # Fresh marker (inside load()'s 1 s slack), so only the dry-run check hides it.
    marker_path(project).write_text(MARKER_YAML, encoding="utf-8")
    state = _playbook_state()
    outcome = await _service(project, []).run(
        _playbook_request(input_answers={"client": "x"}, dry_run=True), state
    )
    assert outcome.executed and outcome.result is not None
    assert outcome.session_id is None and state.session_id is None
    assert state.prior_turn_output is None
    assert outcome.awaiting is None and outcome.milestone_update is None
    assert not (project / ".open-maestro" / "prompt_history.yaml").exists()
    milestone = MilestoneStore(project).load().get_milestone("default", "intake-discovery")
    assert milestone is not None and milestone.status.value == "not_started"


def test_turn_settings_fields_exist_on_cli_args() -> None:
    """Why: from_args silently skips missing attributes; a renamed CLI flag
    would quietly fall back to a default.
    What: every TurnSettings field except mcp_servers and the non-flag
    chain_transcript_turns (MAE-227 review cap) is a parsed CLI attribute.
    Test: this test.
    """
    args = _build_parser().parse_args(["--interactive"])
    not_flags = {"mcp_servers", "chain_transcript_turns"}
    missing = [
        name
        for name in TurnSettings.__dataclass_fields__
        if name not in not_flags and not hasattr(args, name)
    ]
    assert missing == []
    assert TurnSettings.from_args(args, max_turns=7).max_turns == 7


def test_run_ids_are_ulids_and_session_ids_normalise() -> None:
    """Why/What: run ids sort by time and are unique; session_<uuid> is stripped.
    Test: this test."""
    first = new_run_id()
    time.sleep(0.002)
    second = new_run_id()
    assert len(first) == 26 and first != second and first < second
    uuid = "123e4567-e89b-12d3-a456-426614174000"
    assert _normalize_session_id(f"session_{uuid}") == uuid
    assert _normalize_session_id("session_abc") == "session_abc"
    assert _normalize_session_id("golden-session-1") == "golden-session-1"


# --- MAE-164: the surface a turn declares ---------------------------------------


def _record_of(root: Path, rid: str) -> dict[str, Any]:
    path = root / ".open-maestro" / "runs" / f"{rid}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


async def test_headless_turn_records_surface_headless(project: Path) -> None:
    """Why: MAE-164 AC: a caller that sets no surface is recorded as
    ``headless``, never ``repl`` (DN-13).
    What: a HeadlessIO turn with the default TurnRequest.surface.
    Test: this test."""
    req = TurnRequest(text="hello", runtime="fake", chain=False)
    assert req.surface == "headless"
    outcome = await _service(project, [], io=HeadlessIO()).run(req, ConversationState())
    assert _record_of(project, outcome.run_id)["surface"] == "headless"


@pytest.mark.parametrize("surface", ["repl", "cli", "ui", "headless"])
async def test_declared_surface_is_recorded(project: Path, surface: str) -> None:
    req = TurnRequest(text="hello", runtime="fake", chain=False, surface=surface)
    outcome = await _service(project, [], io=HeadlessIO()).run(req, ConversationState())
    assert _record_of(project, outcome.run_id)["surface"] == surface


@pytest.mark.parametrize("bad", ["web", "REPL", "", "api"])
def test_invalid_surface_is_rejected(bad: str) -> None:
    with pytest.raises(ValueError, match="surface"):
        TurnRequest(text="x", surface=bad)  # type: ignore[arg-type]


async def test_given_run_id_and_on_started_hook(project: Path) -> None:
    """Why: the console answers 202 with the run id before the turn runs, and
    emits run.started once the record is open (build plan B2, MAE-126).
    What: run(..., run_id=X, on_started=hook) uses X for the outcome, the
    contextvar and the record; the hook sees X with the record already written.
    Test: this test."""
    given = "01GIVENRUNID0000000000000A"
    seen: list[tuple[str, str | None, bool]] = []

    async def started(rid: str) -> None:
        opened = (project / ".open-maestro" / "runs" / f"{rid}.yaml").exists()
        seen.append((rid, run_id.get(), opened))

    req = TurnRequest(text="hello", runtime="fake", chain=False, surface="ui")
    outcome = await _service(project, []).run(
        req, ConversationState(), run_id=given, on_started=started
    )
    assert outcome.run_id == given
    assert seen == [(given, given, True)]
    assert _record_of(project, given)["surface"] == "ui"


@pytest.mark.parametrize("surface", ["ui", "repl"])
async def test_git_head_is_on_disk_while_the_run_is_running(project: Path, surface: str) -> None:
    """Why: DN-e2-6 / critique M3: a run killed mid-turn must keep its diff
    base, and "Diff since this run" must work while it runs; the REPL records
    it through the same TurnService (critique L6).
    What: in a git project, ``on_started`` (the turn body has not run) reads
    ``runs/<id>.yaml`` from disk.
    Test: the YAML is ``running`` with ``git_head`` == ``git rev-parse HEAD``."""
    from test_artifact_diff import commit, git, write

    git(project, "init", "-q")
    write(project, "README.md", "x\n")
    head = commit(project, "baseline")
    seen: list[dict[str, object]] = []

    async def started(rid: str) -> None:
        path = project / ".open-maestro" / "runs" / f"{rid}.yaml"
        seen.append(yaml.safe_load(path.read_text(encoding="utf-8")))

    req = TurnRequest(text="hello", runtime="fake", chain=False, surface=surface)
    await _service(project, []).run(req, ConversationState(), on_started=started)
    assert [(r["status"], r["git_head"]) for r in seen] == [("running", head)]


def test_remember_prompt_inputs_merges_and_keeps_stored_answers(project: Path) -> None:
    """Why: R-2: the console's Launch form and the REPL both write
    prompt_inputs.yaml; neither may lose the other's answers.
    What: blank answers fall back to stored ones without a write; a new answer
    is merged into the store as re-read (another prompt's answers survive).
    Test: this test."""
    from open_maestro.turns.flows import load_prompt_inputs, remember_prompt_inputs

    inputs = [{"name": "client"}, {"name": "region"}]
    store_file = project / ".open-maestro" / "prompt_inputs.yaml"
    store_file.write_text(
        yaml.safe_dump({"golden-001": {"client": "Acme"}, "other": {"x": "1"}}), encoding="utf-8"
    )
    before = store_file.stat().st_mtime_ns
    assert remember_prompt_inputs(project, "golden-001", inputs, {}) == {
        "client": "Acme",
        "region": "",
    }
    assert store_file.stat().st_mtime_ns == before  # nothing new: no write
    effective = remember_prompt_inputs(
        project, "golden-001", inputs, {"region": "EU", "bogus": "y"}
    )
    assert effective == {"client": "Acme", "region": "EU"}
    assert load_prompt_inputs(project) == {
        "golden-001": {"client": "Acme", "region": "EU"},
        "other": {"x": "1"},
    }
    assert not list(store_file.parent.glob(".prompt_inputs.*"))


# -- MAE-203: chained runs and unresumable sessions ----------------------------

DEAD_SESSION = "401e2bea-1c0f-4920-921e-d8c3d0265376"


class ScriptedResultRuntime(RecordingRuntime):
    """Why: drive the turn layer with the result shapes a chain or a dead
    resume produce, without a planner or a real CLI.
    What: ``results`` maps a method name ("run", "resume", ...) to the
    AgentResult it returns; other methods behave like RecordingRuntime.
    Test: resume -> the scripted error result, run -> "reply #n".
    """

    def __init__(self, calls: list[dict[str, Any]], results: dict[str, AgentResult]) -> None:
        super().__init__(calls, None)
        self.results = results

    async def _result(self, method: str, prompt: str, session_id: str | None, config: Any):
        default = await super()._result(method, prompt, session_id, config)
        scripted = self.results.get(method)
        if scripted is None:
            return default
        return AgentResult(
            text=scripted.text,
            session_id=scripted.session_id,
            is_error=scripted.is_error,
            metadata=dict(scripted.metadata),
        )


def _scripted_service(
    root: Path, calls: list[dict[str, Any]], results: dict[str, AgentResult], io: StubIO
) -> TurnService:
    service = _service(root, calls, io=io)
    service.runtime_factory = lambda name, config=None: ScriptedResultRuntime(calls, results)
    return service


@pytest.mark.parametrize("kind", ["chain", "swarm"])
async def test_chained_outcome_leaves_no_resumable_session(project: Path, kind: str) -> None:
    """Why: D-3; a chain's session id belongs to its last step (another
    runtime or agent), so the console resumed a session claude did not know.
    What: a chain/swarm result clears the conversation's session id (the
    previous one too: it no longer holds the latest turn) and the next turn
    runs fresh with the transcript injected.
    Test: this test.
    """
    calls: list[dict[str, Any]] = []
    chained = AgentResult(
        text="# Chain result (3 step(s))",
        session_id="step-session-on-kimi",
        metadata={kind: True},
    )
    io = StubIO()
    state = ConversationState(session_id="older-session", session_runtime="fake")
    service = _scripted_service(project, calls, {"resume": chained, "run": chained}, io)

    outcome = await service.run(TurnRequest(text="hello", runtime="fake", chain=False), state)

    assert outcome.error is None and outcome.result is not None
    assert outcome.session_id is None
    assert state.session_id is None and state.session_runtime is None

    service.runtime_factory = lambda name, config=None: RecordingRuntime(calls, None)
    await service.run(TurnRequest(text="next", runtime="fake", chain=False), state)
    assert calls[-1]["method"] != "resume"
    assert "Conversation so far:" in calls[-1]["prompt"]


async def test_failed_resume_retries_once_as_fresh_session(project: Path) -> None:
    """Why: D-3; a resume the runtime rejects ("No conversation found") must
    not leave the console failing every turn until a terminal restart.
    What: the session is cleared, a warning notice names it, and the turn is
    retried once without resume and with the transcript; the new session
    replaces the dead one.
    Test: this test.
    """
    calls: list[dict[str, Any]] = []
    dead = AgentResult(
        text=f"No conversation found with session ID: {DEAD_SESSION}",
        is_error=True,
        metadata={SESSION_NOT_FOUND: DEAD_SESSION},
    )
    io = StubIO()
    state = ConversationState(
        session_id=DEAD_SESSION,
        session_runtime="fake",
        history=[
            {"role": "user", "content": "earlier question"},
            {"role": "assistant", "content": "earlier answer"},
        ],
    )

    outcome = await _scripted_service(project, calls, {"resume": dead}, io).run(
        TurnRequest(text="copy the synthesis", runtime="fake", chain=False), state
    )

    assert [c["method"] for c in calls][:1] == ["resume"] and len(calls) == 2
    assert calls[1]["method"] in {"run", "run_with_hooks"}  # fresh, not a second resume
    assert "earlier question" not in calls[0]["prompt"]  # resume carries it natively
    assert "earlier question" in calls[1]["prompt"]  # the fresh retry needs the transcript
    assert (
        "warning",
        f"session {DEAD_SESSION} could not be resumed; started a new session",
    ) in io.notices
    assert outcome.error is None and outcome.result is not None
    assert not outcome.result.is_error
    assert state.session_id == "123e4567-e89b-12d3-a456-426614174000"
    assert state.session_id != DEAD_SESSION and state.session_runtime == "fake"
    # The rejected session is never re-saved (the REPL would restore it again);
    # the record keeps the runtime's raw session_<uuid> id, state the normalised one.
    store = SessionStore(base_dirs=[project / ".open-maestro" / "sessions"])
    saved = [r.session_id for r in store.list_recent(limit=5)]
    assert saved == ["session_123e4567-e89b-12d3-a456-426614174000"]


async def test_rejected_resume_emits_no_session_saved(project: Path) -> None:
    """Why/What: the dead session is not persisted, so no ``session.saved``
    may name it either; only the fresh retry's session is announced (MAE-203).
    Test: this test."""
    saved: list[Any] = []

    async def on_saved(_event: str, payload: dict[str, Any]) -> None:
        saved.append(payload.get("session_id"))

    dead = AgentResult(text="gone", is_error=True, metadata={SESSION_NOT_FOUND: DEAD_SESSION})
    state = ConversationState(session_id=DEAD_SESSION, session_runtime="fake")
    service = _scripted_service(project, [], {"resume": dead}, StubIO())
    service.bus.on("session.saved", on_saved)
    try:
        await service.run(TurnRequest(text="hello", runtime="fake", chain=False), state)
    finally:
        service.bus.off("session.saved", on_saved)
    assert DEAD_SESSION not in saved
    assert saved == ["session_123e4567-e89b-12d3-a456-426614174000"]


async def test_other_resume_errors_are_not_retried(project: Path) -> None:
    """Why/What: only an unknown-session error is recoverable by starting
    fresh; any other error is reported once, the session kept. Test: this test."""
    calls: list[dict[str, Any]] = []
    overloaded = AgentResult(text="API Error: 529 overloaded", is_error=True)
    io = StubIO()
    state = ConversationState(session_id=DEAD_SESSION, session_runtime="fake")

    outcome = await _scripted_service(project, calls, {"resume": overloaded}, io).run(
        TurnRequest(text="hello", runtime="fake", chain=False), state
    )

    assert [c["method"] for c in calls] == ["resume"]
    assert outcome.result is not None and outcome.result.is_error
    assert not any("could not be resumed" in m for _lvl, m in io.notices)


# -- MAE-205: console turns never auto-populate work epics ---------------------


@pytest.mark.parametrize(("surface", "populated"), [("ui", False), ("repl", True)])
async def test_milestone_advance_auto_populates_only_outside_the_console(
    project: Path, surface: str, populated: bool
) -> None:
    """Why: a console Launch advances its milestone through store.update, which
    generated epics from the synthesis once Intake was complete (D-5).
    What: with Intake completed and a synthesis listing epics, a "ui" playbook
    turn advances Execution Planning without touching the epics; the REPL keeps
    its auto-population. Test: this test.
    """
    store = MilestoneStore(project)
    plan = store.load()
    plan.epics[0].milestones[0].status = MilestoneStatus.COMPLETED
    plan._recompute_summary()
    store.save(plan)
    intake = project / "docs" / "intake"
    intake.mkdir(parents=True)
    (intake / "synthesis-2026-12-01.md").write_text(
        "## Epics\n\n### Export engine\n", encoding="utf-8"
    )
    state = ConversationState(current_epic_id="default", current_milestone_id="execution-planning")

    outcome = await _service(project, []).run(
        _playbook_request(input_answers={"client": "x"}, surface=surface), state
    )

    assert outcome.milestone_update and "in_progress" in outcome.milestone_update
    epics = MilestoneStore(project).load().epics
    assert (len(epics) > 1) is populated
    assert (intake / "epics.md").exists() is populated


async def test_explicit_runtime_pin_reaches_pm_but_escalation_is_not_a_pin(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: MAE-191: a pinned turn binds its chain steps to the pin; a turn
    whose runtime was chosen by the router (or a prefer-local escalation)
    keeps per-step selection.
    What: pm.handle gets pin_runtime=True for runtime=/model= pins and False
    for an escalated turn.
    Test: this test.
    """
    from open_maestro.orchestrator.pm import ProjectManager

    seen: list[bool] = []
    pins: list[bool] = []

    async def fake_handle(self: ProjectManager, prompt: str, **kwargs: Any) -> AgentResult:
        pins.append(kwargs["pin_runtime"])
        return AgentResult(text="ok")

    monkeypatch.setattr(ProjectManager, "handle", fake_handle)
    monkeypatch.setattr(service_mod, "select_runtime_for_task", _no_local_selector(seen))
    calls: list[dict[str, Any]] = []
    service = _service(project, calls, io=StubIO(approve=True))
    await service.run(TurnRequest(text="x", runtime="fake", model="m"), ConversationState())
    await service.run(TurnRequest(text="x", runtime="fake"), ConversationState())
    await service.run(TurnRequest(text="x", prefer_local=True), ConversationState())
    assert pins == [True, True, False]


async def test_quota_swap_is_reported_in_outcome_and_record(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: MAE-191 review (HIGH-1): after a quota swap the outcome and the run
    record must show the replacement, not the dead pinned model (D-1 again).
    What: pm.handle reports a same-runtime ``model_fallback``; outcome.model
    and the record's model follow it and ``model_swapped`` is set.
    Test: this test.
    """
    from open_maestro.orchestrator.pm import ProjectManager

    async def fake_handle(self: ProjectManager, prompt: str, **kwargs: Any) -> AgentResult:
        assert kwargs["pin_runtime"] is True
        return AgentResult(
            text="ok",
            metadata={"model_fallback": {"from": "m", "runtime": "fake", "model": "m2"}},
        )

    monkeypatch.setattr(ProjectManager, "handle", fake_handle)
    service = _service(project, [], io=StubIO(approve=True))
    outcome = await service.run(
        TurnRequest(text="x", runtime="fake", model="m"), ConversationState()
    )

    assert (outcome.runtime, outcome.model) == ("fake", "m2")
    (path,) = (project / ".open-maestro" / "runs").glob("*.yaml")
    record = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert (record["runtime"], record["model"], record["model_swapped"]) == ("fake", "m2", True)


async def test_retried_turn_keeps_the_pin(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: MAE-191 x MAE-203: the SESSION_NOT_FOUND retry is a second
    pm.handle call; it must stay pinned like the first.
    What: both attempts get pin_runtime=True; the retry does not resume.
    Test: this test.
    """
    from open_maestro.orchestrator.pm import ProjectManager

    attempts: list[tuple[bool, bool]] = []

    async def fake_handle(self: ProjectManager, prompt: str, **kwargs: Any) -> AgentResult:
        attempts.append((kwargs["pin_runtime"], kwargs["resume"]))
        if kwargs["resume"]:
            return AgentResult(
                text="gone", is_error=True, metadata={SESSION_NOT_FOUND: DEAD_SESSION}
            )
        return AgentResult(text="ok")

    monkeypatch.setattr(ProjectManager, "handle", fake_handle)
    state = ConversationState(session_id=DEAD_SESSION, session_runtime="fake")
    outcome = await _service(project, [], io=StubIO()).run(
        TurnRequest(text="hello", runtime="fake", model="m", chain=False), state
    )

    assert attempts == [(True, True), (True, False)]
    assert outcome.result is not None and not outcome.result.is_error


SAME_RUNTIME_SESSION = "7d0c7a52-3b1e-4c55-9d7c-2f3c1a9e8b10"


@pytest.mark.parametrize(
    ("step_runtimes", "kept"),
    [(["fake", "fake", "fake"], True), (["fake", "kimi-cli"], False)],
)
async def test_chain_entirely_on_the_turn_runtime_keeps_its_session(
    project: Path, step_runtimes: list[str], kept: bool
) -> None:
    """Why: MAE-191 x MAE-203: with the pin enforced, a chain whose every step
    ran on the turn's runtime returns a session that runtime can resume.
    What: kept (state and outcome) when all steps ran on "fake"; discarded
    as before when any step ran elsewhere.
    Test: this test.
    """
    chained = AgentResult(
        text="# Chain result",
        session_id=SAME_RUNTIME_SESSION,
        metadata={
            "chain": True,
            "steps": [
                {"index": i, "agent": "a", "runtime": rt, "model": "m"}
                for i, rt in enumerate(step_runtimes, start=1)
            ],
        },
    )
    state = ConversationState()
    service = _scripted_service(project, [], {"run": chained, "run_with_hooks": chained}, StubIO())

    outcome = await service.run(TurnRequest(text="hello", runtime="fake", chain=False), state)

    if kept:
        assert state.session_id == SAME_RUNTIME_SESSION and state.session_runtime == "fake"
        assert outcome.session_id == SAME_RUNTIME_SESSION
    else:
        assert state.session_id is None and outcome.session_id is None


# -- e2 B1.4: the critic gate hook (spec docs/spec-critic-blocking.md §4.1, §8) --

GATE_INFO = CriticGateInfo(
    gate=2,
    step=1,
    total=3,
    agent_id="engineer",
    verdict="BLOCK",
    files=["src/a.py", "src/b.py"],
    findings=[{"loc": "src/a.py:1", "text": "x"}, {"text": "y"}],
)


def _terminal_io() -> TerminalIO:
    async def read_line(prompt: str) -> str:
        return ""

    async def ask_rulings(batch: AwaitingInputBatch) -> dict[str, str] | None:
        return None

    return TerminalIO(read_line=read_line, read_simple=lambda p: "", ask_rulings=ask_rulings)


class TestCriticGateHook:
    """DN-e2-3 precedence (explicit > io-derived > None, never TerminalIO) and
    the DN-e2-2 / R2 answer mapping."""

    async def test_explicit_hook_wins_over_the_io(self, project: Path) -> None:
        async def explicit(info: CriticGateInfo) -> CriticGateAnswer:
            return CriticGateAnswer("approve", "operator")

        derived = _service(project, [], io=HeadlessIO(), critic_blocking=True)
        assert derived.critic_gate_hook is not None  # io-derived
        service = TurnService(
            project,
            TurnSettings(critic_blocking=True),
            derived.registry,
            None,
            derived.session_store,
            None,
            ContextBudget(),
            EventBus(),
            io=HeadlessIO(),
            critic_gate_hook=explicit,
        )
        assert service.critic_gate_hook is explicit

    def test_terminal_io_never_yields_a_hook(self) -> None:
        """§7 golden-safety condition: no hook is ever derived from TerminalIO."""
        io = _terminal_io()
        assert resolve_gate_hook(None, blocking=True, io=io) is None
        assert resolve_gate_hook(None, blocking=False, io=io) is None

    def test_terminal_io_turn_service_has_no_hook(self, project: Path) -> None:
        service = _service(project, [], io=_terminal_io(), critic_blocking=True)
        assert service.critic_gate_hook is None

    def test_flag_off_means_no_hook(self, project: Path) -> None:
        assert _service(project, [], io=HeadlessIO()).critic_gate_hook is None
        assert resolve_gate_hook(None, blocking=False, io=HeadlessIO()) is None

    async def test_unseeded_headless_rejects_auto(self) -> None:
        io = HeadlessIO()
        answer = await io_gate_hook(io)(GATE_INFO)
        assert answer == CriticGateAnswer("reject", "auto")
        assert io.asked == [CRITIC_GATE]

    @pytest.mark.parametrize(
        ("seeded", "expected"),
        [
            (True, CriticGateAnswer("approve", "operator")),
            (False, CriticGateAnswer("reject", "operator")),
        ],
    )
    async def test_seeded_headless_is_the_operators_answer(
        self, seeded: bool, expected: CriticGateAnswer
    ) -> None:
        answer = await io_gate_hook(HeadlessIO({CRITIC_GATE: seeded}))(GATE_INFO)
        assert answer == expected

    @pytest.mark.parametrize("value", [None, OperatorCancelled])
    async def test_none_and_operator_cancelled_reject_auto(self, value: Any) -> None:
        """Spec §8 case 4: Esc / a timeout (None) and OperatorCancelled fail closed."""
        io = StubIO({CRITIC_GATE: value})
        answer = await io_gate_hook(io)(GATE_INFO)
        assert answer == CriticGateAnswer("reject", "auto")
        assert io.calls[0][:2] == ("confirm", CRITIC_GATE)
        assert io.details[0] == {"default": False}

    def test_message_carries_the_gate_details_and_deadline(self) -> None:
        """CB-1: the confirm message names gate, step, agent, findings, files, deadline."""
        assert gate_message(GATE_INFO, 1800) == (
            "Critic BLOCK (gate 2) after step 1/3 (engineer): 2 findings in src/a.py, "
            "src/b.py. Approve (Yes) to continue with step 2; reject (No) stops the chain. "
            "No answer in 30 minutes = reject."
        )
        # An IO without a timeout omits the last sentence.
        assert gate_message(GATE_INFO, None).endswith("reject (No) stops the chain.")

    def test_message_names_at_most_five_files(self) -> None:
        """Review: a wide step must not bury the deadline; it stays last."""
        files = [f"src/m{i}.py" for i in range(1, 8)]
        message = gate_message(replace(GATE_INFO, files=files), 1800)
        assert "in src/m1.py, src/m2.py, src/m3.py, src/m4.py, src/m5.py and 2 more. " in message
        assert "src/m6.py" not in message
        assert message.endswith("No answer in 30 minutes = reject.")
        six = gate_message(replace(GATE_INFO, files=files[:6]), None)
        assert "src/m5.py and 1 more. Approve" in six

    def test_repl_gate_hook_is_fail_closed_only_with_the_flag(self) -> None:
        from open_maestro.interactive import _repl_gate_hook

        assert _repl_gate_hook(Namespace(critic_blocking=False)) is None
        assert _repl_gate_hook(Namespace()) is None
        assert _repl_gate_hook(Namespace(critic_blocking=True)) is not None

    async def test_repl_gate_hook_rejects_without_prompting(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from open_maestro.interactive import _repl_gate_hook

        hook = _repl_gate_hook(Namespace(critic_blocking=True))
        assert hook is not None
        assert await hook(GATE_INFO) == CriticGateAnswer("reject", "auto")
        err = capsys.readouterr().err
        assert "Chain stopped after step 1/3: critic BLOCK (--critic-blocking)" in err

    async def test_repl_gate_hook_prints_through_the_spinner_and_records_a_notice(
        self,
    ) -> None:
        """Review: the notice must not interleave with the spinner frame, and
        the run record keeps it (``notices``)."""
        from open_maestro.interactive import _repl_gate_hook

        printed: list[str] = []
        emitted: list[tuple[str, dict[str, Any]]] = []

        class Indicator:
            async def print_line(self, text: str) -> None:
                printed.append(text)

        class Bus:
            async def emit(self, event_type: str, payload: dict[str, Any]) -> None:
                emitted.append((event_type, payload))

        hook = _repl_gate_hook(Namespace(critic_blocking=True), Indicator(), Bus())  # type: ignore[arg-type]
        assert hook is not None
        await hook(GATE_INFO)
        message = "Chain stopped after step 1/3: critic BLOCK (--critic-blocking)"
        assert printed == [message]
        assert emitted == [("notice", {"level": "warning", "message": message})]


async def test_rejected_playbook_turn_skips_history_and_milestone(project: Path) -> None:
    """Spec §8 case 8 / §4.2 step 10: a turn whose chain stopped at a rejected
    gate is not marked as run and does not advance the milestone; the record
    ends ``failed`` / ``critic_rejected``."""
    calls: list[dict[str, Any]] = []
    rejected = AgentResult(
        text="# Chain result (1 step(s))\n\nstep output",
        is_error=True,
        metadata={"chain": True, "error": "critic_rejected"},
    )
    io = StubIO()
    results = {m: rejected for m in ("run", "run_with_hooks", "resume")}
    service = _scripted_service(project, calls, results, io)
    req = _playbook_request(input_answers={"client": "Acme Corp"})

    outcome = await service.run(req, _playbook_state())

    assert outcome.result is not None and outcome.result.is_error
    assert outcome.milestone_update is None
    assert not (project / ".open-maestro" / "prompt_history.yaml").exists()
    milestone = MilestoneStore(project).load().get_milestone("default", "intake-discovery")
    assert milestone is not None and milestone.status.value == "not_started"
    record = _record_of(project, outcome.run_id)
    assert (record["status"], record["error"]) == ("failed", "critic_rejected")
