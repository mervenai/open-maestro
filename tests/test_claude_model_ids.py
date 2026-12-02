"""claude-sdk and claude-cli resolve model aliases to the same full id (MAE-224).

The Agent SDK drives the ``claude`` binary, so a claude-sdk pin must hand it the
same model id claude-cli would: the full id on ``--model`` and in the subagent
pin env, and the off-pin check must compare against that same id.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import pytest

from open_maestro.config.models import ModelResolver, ids_backend
from open_maestro.runtime.base import AgentConfig, pinned_turn
from open_maestro.runtime.claude_cli import SUBAGENT_MODEL_ENV, ClaudeCLIRuntime
from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

HAIKU = "claude-haiku-4-5-20251001"


@dataclass
class _Options:
    system_prompt: str = ""
    model: str | None = None
    cwd: str | None = None
    extra_args: dict[str, Any] | None = None
    env: dict[str, str] = field(default_factory=dict)
    max_turns: int | None = None
    disallowed_tools: list[str] | None = None  # MAE-234: every step sends deny rules
    setting_sources: list[str] | None = None  # MAE-241: always sent
    add_dirs: list[str] | None = None  # MAE-241: the project's CLAUDE.md


@pytest.fixture
def sdk() -> Iterator[types.ModuleType]:
    mod = types.ModuleType("claude_agent_sdk")
    mod.ClaudeAgentOptions = _Options  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {"claude_agent_sdk": mod}):
        yield mod


def test_claude_sdk_takes_claude_cli_model_ids() -> None:
    """Why/What: the packaged default_models.yaml maps claude-sdk onto claude-cli ids.
    Test: ids_backend("claude-sdk") == "claude-cli"; other runtimes map to themselves.
    """
    assert ids_backend("claude-sdk") == "claude-cli"
    assert ids_backend("claude-cli") == "claude-cli"
    assert ids_backend("kimi-cli") == "kimi-cli"


@pytest.mark.parametrize(
    "alias", ["claude-haiku", "haiku", "fast", "smart", "default", "claude-opus", "reasoning"]
)
def test_both_runtimes_resolve_an_alias_to_the_same_id(alias: str) -> None:
    resolver = ModelResolver()
    cli = resolver.resolve(alias, "claude-cli")
    assert resolver.resolve(alias, "claude-sdk") == cli
    assert cli is not None and cli != alias  # a full id, not the alias


def test_claude_haiku_is_the_full_id_on_both_runtimes() -> None:
    resolver = ModelResolver()
    assert resolver.resolve("claude-haiku", "claude-sdk") == HAIKU
    assert resolver.resolve("claude-haiku", "claude-cli") == HAIKU


def test_full_id_passes_through_on_claude_sdk() -> None:
    assert ModelResolver().resolve(HAIKU, "claude-sdk") == HAIKU


def test_select_for_task_on_claude_sdk_matches_claude_cli() -> None:
    from open_maestro.config.capabilities import ReasoningLevel, TaskProfile

    profile = TaskProfile(reasoning_depth=ReasoningLevel.LIGHT)
    resolver = ModelResolver()
    assert resolver.select_for_task("claude-sdk", profile) == resolver.select_for_task(
        "claude-cli", profile
    )


def test_sdk_options_carry_the_full_id_on_model_and_pin_env(sdk: types.ModuleType) -> None:
    """Why: MAE-224: the SDK path sent the bare alias as --model and as the pin.
    Test: _build_options for claude-haiku -> model and CLAUDE_CODE_SUBAGENT_MODEL == HAIKU.
    """
    with pinned_turn(True):
        options = ClaudeSDKRuntime()._build_options("hi", AgentConfig(model="claude-haiku"))
    assert options.model == HAIKU
    assert options.env[SUBAGENT_MODEL_ENV] == HAIKU
    cli_args = ClaudeCLIRuntime()._build_args("hi", config=AgentConfig(model="claude-haiku"))
    assert cli_args[cli_args.index("--model") + 1] == options.model


def test_report_model_workaround_is_gone() -> None:
    """The off-pin comparison uses the resolved id itself, not a claude-cli re-resolve."""
    assert not hasattr(ClaudeSDKRuntime, "_report_model")
