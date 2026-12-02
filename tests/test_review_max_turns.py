"""MAE-249: a persona cut off by its turn cap is retried at double budget.

MAE-161 run 3: claude-cli ends a capped session with a result event whose
``subtype`` is ``error_max_turns`` and whose ``result`` is null or absent
(``tests/fixtures/stream/claude-edge-cases.ndjson:12``). The parser dropped the
subtype, so ``_is_max_turns_error`` (which read only the text) never fired, the
retry never ran and fidelity was recorded as errored with an empty reason.
These tests feed the real event shape, not a fabricated error string.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import claude_result_support as support
import pytest

from open_maestro.review import blueprint as review_blueprint
from open_maestro.review import run_record
from open_maestro.review.blueprint import DeepReviewResult, deep_review
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime
from open_maestro.turns.records import RunStatus

FIXTURE = support.EDGE_CASES
REPORT = "RESULT blockers=0 should_fix=0 contradictions=0 weakened=0"
HAIKU = "claude-haiku-4-5-20251001"
CAP = review_blueprint.PERSONA_MAX_TURNS


def capped_cli_result(num_turns: int = CAP + 1) -> AgentResult:
    return support.capped_cli_result(num_turns)


# --- claude-cli parser -------------------------------------------------------


def test_cli_result_keeps_the_subtype_and_marks_the_text() -> None:
    out = ClaudeCLIRuntime._result_from_dict(support.max_turns_event())
    assert out.is_error
    assert out.num_turns == 2
    assert out.metadata["subtype"] == "error_max_turns"
    assert out.text == "[claude-cli: error_max_turns]"


def test_cli_null_result_is_not_the_string_none() -> None:
    event = {**support.max_turns_event(), "result": None, "terminal_reason": "max_turns"}
    out = ClaudeCLIRuntime._result_from_dict(event)
    assert out.text == "[claude-cli: error_max_turns]"
    assert out.metadata["terminal_reason"] == "max_turns"


def test_cli_success_keeps_its_text_and_subtype() -> None:
    out = ClaudeCLIRuntime._result_from_dict(
        {"type": "result", "subtype": "success", "result": "done", "stop_reason": "end_turn"}
    )
    assert out.text == "done"
    assert out.metadata["subtype"] == "success"
    assert out.metadata["stop_reason"] == "end_turn"


def test_cli_stream_parse_of_the_fixture_ends_on_the_marker() -> None:
    out = ClaudeCLIRuntime._parse_stream_output(FIXTURE.read_text())
    assert out.metadata["subtype"] == "error_max_turns"
    assert out.text == "[claude-cli: error_max_turns]"


# --- deep_review retry -------------------------------------------------------


class _Seat(AgentRuntime):
    """A persona seat replaying canned results, then a passing report."""

    def __init__(self, replies: list[AgentResult], name: str = "claude-cli") -> None:
        self.replies = replies
        self.configs: list[AgentConfig | None] = []
        self._name = name

    @property
    def runtime_name(self) -> str:
        return self._name

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.configs.append(config)
        if self.replies:
            return self.replies.pop(0)
        return AgentResult(
            text=REPORT, num_turns=19, cost_usd=0.02, metadata={"models_seen": [HAIKU]}
        )

    async def run_with_hooks(
        self, prompt: str, tool_guard: Any = None, blocked_tools: Any = None, config: Any = None
    ) -> AgentResult:
        return await self.run(prompt, config)

    async def resume(self, session_id: str, prompt: str, config: Any = None) -> AgentResult:
        return await self.run(prompt, config)


def _seat(monkeypatch: pytest.MonkeyPatch, seat: _Seat) -> None:
    monkeypatch.setattr(
        review_blueprint, "_seat_persona_runtime", lambda used, excl, pin=None: (seat, "haiku")
    )


def _doc(tmp_path: Path) -> Path:
    doc = tmp_path / "blueprint.md"
    doc.write_text("# doc\n")
    return doc


async def test_real_cli_turn_cap_is_retried_at_double_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seat = _Seat([capped_cli_result()])
    _seat(monkeypatch, seat)

    review = await deep_review(_doc(tmp_path), project_path=tmp_path, personas=("fidelity",))

    assert [c.max_turns for c in seat.configs if c] == [CAP, CAP * 2]
    assert review.passed and not review.errors
    row = review.persona_usage["fidelity"]
    assert row["num_turns"] == 19
    assert row["turn_cap_retry"] == {"num_turns": CAP + 1, "max_turns": CAP * 2}


async def test_real_cli_turn_cap_retry_is_bounded_and_names_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seat = _Seat([capped_cli_result(), capped_cli_result(CAP * 2 + 1)])
    _seat(monkeypatch, seat)

    review = await deep_review(_doc(tmp_path), project_path=tmp_path, personas=("fidelity",))

    assert len(seat.configs) == 2
    assert review.errors["fidelity"] == (
        f"turn cap (num_turns={CAP * 2 + 1}, max_turns={CAP * 2}): [claude-cli: error_max_turns]"
    )


@dataclass
class _ResultMessage:
    """Duck-typed SDK ResultMessage (``is_error`` + ``num_turns`` + ``subtype``)."""

    is_error: bool
    num_turns: int
    subtype: str
    session_id: str = "s-sdk"
    result: str | None = None
    errors: list[str] | None = None
    stop_reason: str | None = None


@dataclass
class _Options:
    system_prompt: str = ""
    model: str | None = None
    max_turns: int | None = None
    resume: str | None = None
    fork_session: Any = None
    cwd: str | None = None
    extra_args: dict[str, Any] | None = None
    stderr: Any = None
    disallowed_tools: list[str] | None = None
    setting_sources: list[str] | None = None
    add_dirs: list[str] | None = None
    env: dict[str, str] | None = None


@pytest.fixture
def sdk() -> Iterator[types.ModuleType]:
    mod = types.ModuleType("claude_agent_sdk")
    mod.ClaudeAgentOptions = _Options  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {"claude_agent_sdk": mod}):
        yield mod


async def _sdk_capped(sdk: types.ModuleType, num_turns: int = CAP + 1) -> AgentResult:
    async def query(*, prompt: str, options: _Options) -> Any:
        yield _ResultMessage(is_error=True, num_turns=num_turns, subtype="error_max_turns")

    sdk.query = query  # type: ignore[attr-defined]
    return await ClaudeSDKRuntime().run("audit")


async def test_sdk_result_keeps_the_subtype_and_marks_the_text(sdk: types.ModuleType) -> None:
    out = await _sdk_capped(sdk)
    assert out.is_error
    assert out.metadata["subtype"] == "error_max_turns"
    assert out.text == "[claude-sdk: error_max_turns]"


async def test_sdk_turn_cap_is_retried_at_double_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sdk: types.ModuleType
) -> None:
    seat = _Seat([await _sdk_capped(sdk)], name="claude-sdk")
    _seat(monkeypatch, seat)

    review = await deep_review(_doc(tmp_path), project_path=tmp_path, personas=("fidelity",))

    assert [c.max_turns for c in seat.configs if c] == [CAP, CAP * 2]
    assert review.passed


def test_text_only_markers_still_count() -> None:
    """Runtimes that report no subtype (kimi) keep the text fallback; another
    error subtype is not a turn cap."""
    assert review_blueprint._is_max_turns_error(AgentResult(text="Max turns reached"))
    assert review_blueprint._is_max_turns_error(
        AgentResult(text="", metadata={"terminal_reason": "max_turns"})
    )
    assert not review_blueprint._is_max_turns_error(
        AgentResult(text="boom", metadata={"subtype": "error_during_execution"})
    )


# --- run record ---------------------------------------------------------------


def _review(**kw: Any) -> DeepReviewResult:
    review = DeepReviewResult(doc=Path("d.md"))
    for key, value in kw.items():
        setattr(review, key, value)
    return review


def _row(**kw: Any) -> dict[str, Any]:
    return {"runtime": "claude-cli", "model": "claude-haiku", "cost": 0.1, **kw}


def _complete(review: DeepReviewResult, gate_passed: bool) -> Any:
    rec = run_record.open_record("A", "d.md", None)
    run_record.complete_record(rec, review, gate_passed=gate_passed)
    return rec


def test_record_fails_when_a_persona_errored() -> None:
    review = _review(
        persona_usage={"fidelity": _row(is_error=True)},
        errors={"fidelity": "turn cap (num_turns=25, max_turns=24)"},
    )
    assert _complete(review, gate_passed=False).status is RunStatus.FAILED


def test_record_fails_when_the_gate_fails() -> None:
    review = _review(persona_usage={"fidelity": _row()})
    assert _complete(review, gate_passed=False).status is RunStatus.FAILED


def test_record_completes_when_the_gate_passes() -> None:
    review = _review(persona_usage={"fidelity": _row()})
    assert _complete(review, gate_passed=True).status is RunStatus.COMPLETED


def test_record_models_seen_is_the_union_of_the_steps() -> None:
    review = _review(
        persona_usage={
            "blind-reader": _row(models_seen=[HAIKU]),
            "fidelity": _row(models_seen=[HAIKU, "claude-sonnet-4-5"]),
        }
    )
    assert _complete(review, gate_passed=True).models_seen == [HAIKU, "claude-sonnet-4-5"]


def test_record_notes_the_turn_cap_retry() -> None:
    review = _review(
        persona_usage={
            "fidelity": _row(num_turns=19, turn_cap_retry={"num_turns": 13, "max_turns": 24})
        }
    )
    assert _complete(review, gate_passed=True).notices == [
        "fidelity: turns: 13 → retried at 24 (finished in 19)"
    ]
