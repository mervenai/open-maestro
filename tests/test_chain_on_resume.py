"""'Chain on' is honoured when the console has a session (MAE-227, qa-003 D-21).

Round 3: after intake-001 the console resumed its session on every Launch, and
``ProjectManager._execute_once`` chains only when ``not resume and not fork``,
so plan-001 and design-001 ran as one agent although the confirm sheet said
"Chain on". Nothing in the design (§7.4) needs the resumed session for a
chain: its steps run in fresh sessions anyway. With chain on, a console
(``surface="ui"``) turn now starts fresh and passes the last
``TurnSettings.chain_transcript_turns`` exchanges in as the transcript, each
message cut to a ``_handoff_excerpt``. The REPL and the one-shot CLI keep
native resume (review decision): ``pm.handle`` records the "chain skipped"
notice (record-only, so their output is unchanged).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_turn_service import _service, project  # noqa: F401

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.turns import ConversationState, TurnOutcome, TurnRequest
from open_maestro.turns import service as service_mod
from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore

SESSION = "123e4567-e89b-12d3-a456-426614174000"


def _resumable_state() -> ConversationState:
    state = ConversationState(session_id=SESSION, session_runtime="fake")
    state.history = [
        {"role": "user", "content": "Summarise the intake brief."},
        {"role": "assistant", "content": "The brief asks for a CSV export."},
    ]
    return state


@pytest.fixture
def handle_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """``ProjectManager.handle`` replaced by a recorder (no chain is planned)."""
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_handle(self: ProjectManager, prompt: str, **kwargs: Any) -> AgentResult:
        calls.append((prompt, kwargs))
        return AgentResult(text="done", session_id="s-new")

    monkeypatch.setattr(service_mod.ProjectManager, "handle", fake_handle)
    return calls


async def test_chain_on_with_a_session_runs_fresh_with_the_transcript(
    project: Path,  # noqa: F811
    handle_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    state = _resumable_state()
    await _service(project, []).run(
        TurnRequest(text="Plan the export.", runtime="fake", chain=True, surface="ui"), state
    )
    ((prompt, kwargs),) = handle_calls
    assert kwargs["chain"] is True
    assert kwargs["resume"] is False and kwargs["session_id"] is None
    assert prompt.startswith("Conversation so far:")
    assert "The brief asks for a CSV export." in prompt
    assert prompt.endswith("Current task: Plan the export.")


async def test_chain_off_still_resumes_the_session(
    project: Path,  # noqa: F811
    handle_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    await _service(project, []).run(
        TurnRequest(text="Plan the export.", runtime="fake", chain=False), _resumable_state()
    )
    ((prompt, kwargs),) = handle_calls
    assert kwargs["resume"] is True and kwargs["session_id"] == SESSION
    assert prompt == "Current task: Plan the export."


async def test_restored_session_without_a_transcript_still_resumes(
    project: Path,  # noqa: F811
    handle_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    """The REPL restores its latest session at start-up (MSTRO-111) with no
    history: chaining fresh would drop the conversation, so it resumes and
    pm.handle's "chain skipped" notice says why."""
    state = ConversationState(session_id=SESSION, session_runtime="fake")
    await _service(project, []).run(
        TurnRequest(text="Plan the export.", runtime="fake", chain=True, surface="ui"), state
    )
    ((prompt, kwargs),) = handle_calls
    assert kwargs["chain"] is True
    assert kwargs["resume"] is True and kwargs["session_id"] == SESSION
    assert prompt == "Current task: Plan the export."


@pytest.mark.parametrize("surface", ["repl", "cli", "headless"])
async def test_chain_on_outside_the_console_keeps_native_resume(
    project: Path,  # noqa: F811
    handle_calls: list[tuple[str, dict[str, Any]]],
    surface: str,
) -> None:
    """Review decision: only the console starts a fresh chained turn; the REPL
    and the CLI resume, and pm.handle records the "chain skipped" notice."""
    await _service(project, []).run(
        TurnRequest(text="Plan the export.", runtime="fake", chain=True, surface=surface),
        _resumable_state(),
    )
    ((prompt, kwargs),) = handle_calls
    assert kwargs["chain"] is True
    assert kwargs["resume"] is True and kwargs["session_id"] == SESSION
    assert prompt == "Current task: Plan the export."


async def test_console_chain_transcript_is_capped(
    project: Path,  # noqa: F811
    handle_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    """The injected transcript keeps the last ``chain_transcript_turns``
    exchanges, each message cut to a handoff excerpt (4000 characters)."""
    from open_maestro.turns.models import TurnSettings
    from open_maestro.turns.prompting import _HANDOFF_EXCERPT_CAP

    assert TurnSettings().chain_transcript_turns == 6
    state = ConversationState(session_id=SESSION, session_runtime="fake")
    for i in range(10):
        state.history += [
            {"role": "user", "content": f"question {i}"},
            {"role": "assistant", "content": f"answer {i} " + "x" * 9000 + f" tail {i}"},
        ]
    await _service(project, []).run(
        TurnRequest(text="Plan the export.", runtime="fake", chain=True, surface="ui"), state
    )
    ((prompt, kwargs),) = handle_calls
    assert kwargs["resume"] is False
    assert "question 3" not in prompt and "question 4" in prompt and "question 9" in prompt
    assert "tail 9" in prompt and "answer 9" not in prompt  # tail excerpt of a long answer
    assert prompt.count(" tail ") == 6
    assert "x" * _HANDOFF_EXCERPT_CAP not in prompt
    assert len(prompt) < 6 * (_HANDOFF_EXCERPT_CAP + 200)
    assert prompt.endswith("Current task: Plan the export.")


class _Runtime(AgentRuntime):
    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return AgentResult(text="ok", session_id="s")

    async def run_with_hooks(self, prompt: str, *args: Any, **kwargs: Any) -> AgentResult:
        return await self.run(prompt)

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return AgentResult(text="resumed", session_id=session_id)


async def test_direct_resume_with_chain_says_why_it_did_not_chain(tmp_path: Path) -> None:
    from open_maestro.session.store import SessionStore
    from open_maestro.turns.context import bound_run_id

    bus = EventBus()
    agent = AgentDefinition(id="engineer", name="Engineer", role="engineer", tools=["Read"])
    pm = ProjectManager(
        runtime=_Runtime(),
        registry=AgentRegistry({"engineer": agent}),
        session_store=SessionStore(base_dirs=[tmp_path / "sessions"]),
        event_bus=bus,
        critic_gate=False,
    )
    record = RunRecord(id="R1", runtime="fake")
    with bound_run_id("R1"), RunRecorder(RunRecordStore(tmp_path), bus, record) as recorder:
        result = await pm.handle(
            "Plan the export.",
            agent_id="engineer",
            session_id=SESSION,
            resume=True,
            chain=True,
            use_memory=False,
        )
        recorder.outcome = TurnOutcome(run_id="R1", result=result, executed=True)
    assert result.text.startswith("resumed")
    assert record.notices == [
        f"chain skipped: resuming session {SESSION}; reset the session to chain"
    ]
    assert record.chained is False


def test_record_says_whether_the_run_was_chained(tmp_path: Path) -> None:
    for meta, chained in (({"chain": True}, True), ({"swarm": True}, True), ({}, False)):
        record = RunRecord(id="R", runtime="fake")
        with RunRecorder(RunRecordStore(tmp_path), EventBus(), record) as recorder:
            recorder.outcome = TurnOutcome(
                run_id="R", result=AgentResult(text="x", metadata=dict(meta)), executed=True
            )
        assert record.chained is chained
