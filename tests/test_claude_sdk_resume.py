"""claude-sdk resume failures are classified (MAE-203).

The SDK drives the same ``claude`` binary as the claude-cli runtime. A resume
of an unknown session either ends in an error ResultMessage or makes the CLI
exit non-zero, which the SDK raises as a ProcessError whose message lacks the
reason (claude prints it to stderr). Both shapes must carry
``SESSION_NOT_FOUND`` so the turn layer can start a fresh session.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import patch

import pytest

from open_maestro.runtime.base import SESSION_NOT_FOUND
from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

DEAD = "401e2bea-1c0f-4920-921e-d8c3d0265376"
NOT_FOUND = f"No conversation found with session ID: {DEAD}"


@dataclass
class _Options:
    system_prompt: str = ""
    model: str | None = None
    max_turns: int | None = None
    resume: str | None = None
    fork_session: Any = None
    cwd: str | None = None
    extra_args: dict[str, Any] | None = None
    stderr: Callable[[str], None] | None = None
    disallowed_tools: list[str] | None = None  # MAE-234: every step sends deny rules
    setting_sources: list[str] | None = None  # MAE-241: always sent
    add_dirs: list[str] | None = None  # MAE-241: the project's CLAUDE.md
    env: dict[str, str] | None = None  # MAE-241: the CLAUDE.md switch


@dataclass
class _Result:
    is_error: bool
    num_turns: int
    session_id: str = "new"
    result: str | None = None
    errors: list[str] | None = None


class _ProcessError(Exception):
    pass


@pytest.fixture
def sdk() -> Iterator[types.ModuleType]:
    mod = types.ModuleType("claude_agent_sdk")
    mod.ClaudeAgentOptions = _Options  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {"claude_agent_sdk": mod}):
        yield mod


async def test_process_error_with_stderr_reason_is_flagged(sdk: types.ModuleType) -> None:
    async def query(*, prompt: str, options: _Options) -> Any:
        assert options.stderr is not None
        options.stderr(NOT_FOUND)
        raise _ProcessError("Command failed with exit code 1")
        yield  # pragma: no cover

    sdk.query = query  # type: ignore[attr-defined]
    result = await ClaudeSDKRuntime().resume(DEAD, "continue")
    assert result.is_error
    assert result.metadata[SESSION_NOT_FOUND] == DEAD


async def test_error_result_message_without_turns_is_flagged(sdk: types.ModuleType) -> None:
    async def query(*, prompt: str, options: _Options) -> Any:
        yield _Result(is_error=True, num_turns=0, errors=[NOT_FOUND])

    sdk.query = query  # type: ignore[attr-defined]
    result = await ClaudeSDKRuntime().resume(DEAD, "continue")
    assert result.is_error
    assert result.metadata[SESSION_NOT_FOUND] == DEAD


async def test_error_after_turns_ran_is_not_flagged(sdk: types.ModuleType) -> None:
    async def query(*, prompt: str, options: _Options) -> Any:
        yield _Result(is_error=True, num_turns=3, result=NOT_FOUND)

    sdk.query = query  # type: ignore[attr-defined]
    result = await ClaudeSDKRuntime().resume(DEAD, "continue")
    assert result.is_error
    assert SESSION_NOT_FOUND not in result.metadata


async def test_other_sdk_errors_are_not_flagged(sdk: types.ModuleType) -> None:
    async def query(*, prompt: str, options: _Options) -> Any:
        raise _ProcessError("Command failed with exit code 1")
        yield  # pragma: no cover

    sdk.query = query  # type: ignore[attr-defined]
    result = await ClaudeSDKRuntime().resume(DEAD, "continue")
    assert result.is_error
    assert SESSION_NOT_FOUND not in result.metadata


async def test_fresh_run_is_never_flagged(sdk: types.ModuleType) -> None:
    async def query(*, prompt: str, options: _Options) -> Any:
        assert options.stderr is None  # stderr is captured only on resume
        yield _Result(is_error=True, num_turns=0, errors=[NOT_FOUND])

    sdk.query = query  # type: ignore[attr-defined]
    result = await ClaudeSDKRuntime().run("hi")
    assert SESSION_NOT_FOUND not in result.metadata
