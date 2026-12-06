"""claude-sdk results carry cost, tokens and the per-model report (MAE-217 review).

claude-cli hands guarded calls to the Agent SDK, so a pinned turn can run
there. Its record must still say what the turn cost and name every model it
spent on: the SDK's final ``ResultMessage`` carries ``total_cost_usd``,
``usage`` and ``model_usage`` (the CLI's ``modelUsage``, verbatim).
"""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml

from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import AgentConfig
from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime
from open_maestro.turns import TurnOutcome
from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore

HAIKU = "claude-haiku-4-5-20251001"  # what claude-haiku resolves to


@dataclass
class _Options:
    system_prompt: str = ""
    model: str | None = None
    cwd: str | None = None
    extra_args: dict[str, Any] | None = None
    env: dict[str, str] = field(default_factory=dict)
    disallowed_tools: list[str] | None = None  # MAE-234: every step sends deny rules
    setting_sources: list[str] | None = None  # MAE-241: always sent
    add_dirs: list[str] | None = None  # MAE-241: the project's CLAUDE.md


@dataclass
class _ToolUse:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class _Text:
    text: str


@dataclass
class _Assistant:
    content: list[Any]
    model: str
    parent_tool_use_id: str | None = None


@dataclass
class _Result:
    """The fields of claude_agent_sdk.types.ResultMessage this adapter reads."""

    is_error: bool = False
    num_turns: int = 2
    session_id: str = "s1"
    total_cost_usd: float | None = None
    usage: dict[str, Any] | None = None
    model_usage: dict[str, Any] | None = None


def _row(cost: float, tin: int, tout: int) -> dict[str, Any]:
    return {"costUSD": cost, "inputTokens": tin, "outputTokens": tout}


@pytest.fixture(autouse=True)
def fresh_bus() -> Iterator[None]:
    EventBus._instance = None
    yield
    EventBus._instance = None


@pytest.fixture
def sdk() -> Iterator[types.ModuleType]:
    mod = types.ModuleType("claude_agent_sdk")
    mod.ClaudeAgentOptions = _Options  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {"claude_agent_sdk": mod}):
        yield mod


def _stream(sdk: types.ModuleType, events: list[Any]) -> None:
    async def query(*, prompt: str, options: _Options) -> Any:
        for event in events:
            yield event

    sdk.query = query  # type: ignore[attr-defined]


DELEGATES = _Assistant(
    content=[_Text("on it"), _ToolUse("t1", "Agent", {"prompt": "x", "subagent_type": "r"})],
    model=HAIKU,
)


async def test_cost_and_tokens_are_copied(sdk: types.ModuleType) -> None:
    _stream(
        sdk,
        [
            _Assistant(content=[_Text("done")], model=HAIKU),
            _Result(
                total_cost_usd=0.0123,
                usage={"input_tokens": 12, "output_tokens": 345},
                model_usage={"claude-haiku-4-5": _row(0.0123, 12, 345)},
            ),
        ],
    )
    result = await ClaudeSDKRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.cost_usd == pytest.approx(0.0123)
    assert (result.input_tokens, result.output_tokens) == (12, 345)
    assert result.metadata["models_seen"] == ["claude-haiku-4-5"]
    assert "off_pin_models" not in result.metadata
    assert "usage_partial" not in result.metadata


async def test_off_pin_subagent_is_reported(sdk: types.ModuleType) -> None:
    _stream(
        sdk,
        [
            DELEGATES,
            _Assistant(content=[_Text("sub")], model="claude-sonnet-5-5", parent_tool_use_id="t1"),
            _Result(
                total_cost_usd=0.06,
                usage={"input_tokens": 20, "output_tokens": 30},
                model_usage={
                    "claude-haiku-4-5": _row(0.01, 10, 10),
                    "claude-sonnet-5-5": _row(0.05, 10, 20),
                },
            ),
        ],
    )
    result = await ClaudeSDKRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.metadata["models_seen"] == ["claude-haiku-4-5", "claude-sonnet-5-5"]
    assert result.metadata["off_pin_models"] == {"claude-sonnet-5-5": pytest.approx(0.05)}
    assert "subagent_models_unknown" not in result.metadata


async def test_off_pin_sdk_result_is_a_mismatch_with_a_notice(
    sdk: types.ModuleType, tmp_path: Path
) -> None:
    """End to end through the run record: the same notice/mismatch as claude-cli."""
    _stream(
        sdk,
        [
            DELEGATES,
            _Result(
                total_cost_usd=0.06,
                usage={"input_tokens": 20, "output_tokens": 30},
                model_usage={
                    "claude-haiku-4-5": _row(0.01, 10, 10),
                    "claude-opus-5-5": _row(0.05, 10, 20),
                },
            ),
        ],
    )
    result = await ClaudeSDKRuntime().run("hi", AgentConfig(model="claude-haiku"))
    store = RunRecordStore(tmp_path)
    record = RunRecord(id="S1", runtime="claude-cli", model="claude-haiku")
    with RunRecorder(store, EventBus(), record) as recorder:
        recorder.outcome = TurnOutcome(
            run_id="S1", result=result, runtime="claude-cli", model="claude-haiku", executed=True
        )
    data = yaml.safe_load(store.path("S1").read_text(encoding="utf-8"))
    assert data["runtime_mismatch"] is True
    assert data["cost"] == pytest.approx(0.06)
    assert "claude-opus-5-5 $0.0500" in data["notices"][0]


async def test_missing_model_usage_with_agent_call_is_partial(sdk: types.ModuleType) -> None:
    """An SDK/CLI that does not report model_usage: a subagent's model is unknown."""
    _stream(
        sdk,
        [
            DELEGATES,
            _Result(total_cost_usd=0.02, usage={"input_tokens": 1, "output_tokens": 2}),
        ],
    )
    result = await ClaudeSDKRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.cost_usd == pytest.approx(0.02)
    assert result.metadata["subagent_models_unknown"] is True
    assert result.metadata["usage_partial"] is True


async def test_missing_model_usage_without_agent_call_is_not_partial(
    sdk: types.ModuleType,
) -> None:
    _stream(sdk, [_Assistant(content=[_Text("ok")], model=HAIKU), _Result(total_cost_usd=0.01)])
    result = await ClaudeSDKRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.metadata["models_seen"] == [HAIKU]
    assert "usage_partial" not in result.metadata
    assert "subagent_models_unknown" not in result.metadata


def test_installed_sdk_result_message_has_the_fields_read() -> None:
    """Guards the field names against an SDK upgrade."""
    types_mod = pytest.importorskip("claude_agent_sdk.types")
    fields = types_mod.ResultMessage.__dataclass_fields__
    assert {"total_cost_usd", "usage", "model_usage"} <= set(fields)


@pytest.mark.parametrize(("key", "expected"), [(None, "notional"), ("sk-ant-not-real", "reported")])
async def test_sdk_call_says_its_cost_basis(
    sdk: types.ModuleType, monkeypatch: pytest.MonkeyPatch, key: str | None, expected: str
) -> None:
    """e3 S4 (DN-e3.6): the SDK's child bills a key when the env holds one, else the login."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"):
        monkeypatch.delenv(name, raising=False)
    if key:
        monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    _stream(sdk, [_Assistant(content=[_Text("done")], model=HAIKU), _Result(total_cost_usd=0.01)])
    result = await ClaudeSDKRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.metadata["cost_basis"] == expected
