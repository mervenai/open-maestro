"""Deep-review personas run read-only and report their models (MAE-229, qa-003 D-23).

Round 3: ``review.blind-reader`` and ``review.fidelity`` ran with only
``--max-turns 12`` (no tool restrictions at all), and their step rows showed
``models_seen: []``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from claude_result_support import capped_cli_result

from open_maestro.orchestrator.chain import usage_row
from open_maestro.review import blueprint as review_blueprint
from open_maestro.review.blueprint import deep_review
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime

REPORT = "RESULT blockers=0 should_fix=0 contradictions=0 weakened=0"
HAIKU = "claude-haiku-4-5-20251001"


class _Seat(AgentRuntime):
    """A persona seat that reports the model it ran on, like claude-cli does."""

    def __init__(self, replies: list[AgentResult] | None = None) -> None:
        self.configs: list[AgentConfig | None] = []
        self.replies = replies or []

    @property
    def runtime_name(self) -> str:
        return "claude-cli"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.configs.append(config)
        if self.replies:
            return self.replies.pop(0)
        return AgentResult(
            text=REPORT, cost_usd=0.01, input_tokens=3, metadata={"models_seen": [HAIKU]}
        )

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id, prompt, config=None):
        return await self.run(prompt, config)


class _Seats:
    """Every seat ``create_runtime`` made, and canned replies for the next seats."""

    def __init__(self) -> None:
        self.created: list[_Seat] = []
        self.queue: list[list[AgentResult]] = []


@pytest.fixture
def seats(monkeypatch: pytest.MonkeyPatch) -> _Seats:
    import open_maestro.runtime.factory as factory_mod

    state = _Seats()

    def create(runtime_type: str, config: Any = None) -> _Seat:
        seat = _Seat(state.queue.pop(0) if state.queue else None)
        state.created.append(seat)
        return seat

    monkeypatch.setattr(factory_mod, "create_runtime", create)
    return state


def _doc(tmp_path: Path) -> Path:
    doc = tmp_path / "blueprint.md"
    doc.write_text("# doc\n")
    return doc


async def test_persona_calls_are_read_only_without_delegation(
    tmp_path: Path, seats: _Seats
) -> None:
    await deep_review(
        _doc(tmp_path),
        project_path=tmp_path,
        personas=("fidelity",),
        pin=("claude-cli", "claude-haiku"),
    )
    (config,) = seats.created[0].configs
    assert config is not None
    assert config.permission_mode == "read-only"
    assert {"Agent", "Task", "Write", "Edit"} <= set(config.blocked_tools or ())
    args = ClaudeCLIRuntime()._build_args("x", config=config)
    assert args[args.index("--max-turns") + 1] == str(review_blueprint.PERSONA_MAX_TURNS)
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert "Bash" not in args[args.index("--allowedTools") + 1].split(",")
    disallowed = args[args.index("--disallowedTools") + 1].split(",")
    assert {"Agent", "Edit", "Task", "Write"} <= set(disallowed)


async def test_the_bigger_budget_retry_is_read_only_too(tmp_path: Path, seats: _Seats) -> None:
    seats.queue.append([capped_cli_result(review_blueprint.PERSONA_MAX_TURNS + 1)])
    await deep_review(
        _doc(tmp_path),
        project_path=tmp_path,
        personas=("fidelity",),
        pin=("claude-cli", "claude-haiku"),
    )
    configs = seats.created[0].configs
    assert [c.max_turns for c in configs if c] == [
        review_blueprint.PERSONA_MAX_TURNS,
        review_blueprint.PERSONA_MAX_TURNS * 2,
    ]
    assert all(c is not None and c.permission_mode == "read-only" for c in configs)


async def test_caller_supplied_factory_is_restricted_too(tmp_path: Path) -> None:
    seat = _Seat()
    await deep_review(
        _doc(tmp_path),
        project_path=tmp_path,
        personas=("fidelity",),
        runtime_factory=lambda _: seat,
    )
    (config,) = seat.configs
    assert config is not None and config.permission_mode == "read-only"
    assert {"Agent", "Task"} <= set(config.blocked_tools or ())


async def test_persona_usage_and_step_row_carry_models_seen(tmp_path: Path, seats: _Seats) -> None:
    review = await deep_review(
        _doc(tmp_path),
        project_path=tmp_path,
        personas=("fidelity",),
        pin=("claude-cli", "claude-haiku"),
    )
    usage = review.persona_usage["fidelity"]
    assert usage["models_seen"] == [HAIKU]
    row = usage_row(2, "review.fidelity", usage)
    assert row["models_seen"] == [HAIKU]
    assert row["model"] == "claude-haiku" and row["cost"] == 0.01


def test_usage_row_without_a_model_report_is_unchanged() -> None:
    row = usage_row(1, "review.noise", {"runtime": "rt", "cost": 0.1, "input": 1, "output": 2})
    assert "models_seen" not in row and "off_pin_models" not in row


def test_off_pin_report_is_passed_through() -> None:
    usage = {"runtime": "claude-cli", "models_seen": [HAIKU, "claude-sonnet-5-5"]}
    usage["off_pin_models"] = {"claude-sonnet-5-5": 0.05}
    row = usage_row(1, "review.fidelity", usage)
    assert row["off_pin_models"] == {"claude-sonnet-5-5": 0.05}
