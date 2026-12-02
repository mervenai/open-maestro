"""Tests for Maestro -> Claude permission-mode mapping (MAE-141)."""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest

from open_maestro.runtime.base import AgentConfig
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime
from open_maestro.runtime.permissions import (
    CLAUDE_PERMISSION_MODES,
    MAESTRO_PERMISSION_MODES,
    to_claude_cli_mode,
)

EXPECTED = {
    "allow": "acceptEdits",
    "auto": "auto",
    "yolo": "bypassPermissions",
    "read-only": "dontAsk",
}


@pytest.mark.parametrize(("maestro_mode", "claude_mode"), sorted(EXPECTED.items()))
def test_each_maestro_mode_maps_to_claude_value(maestro_mode: str, claude_mode: str) -> None:
    assert to_claude_cli_mode(maestro_mode) == claude_mode
    assert claude_mode in CLAUDE_PERMISSION_MODES


def test_mapping_covers_full_public_vocabulary() -> None:
    assert set(MAESTRO_PERMISSION_MODES) == set(EXPECTED)


def test_mapping_is_case_insensitive() -> None:
    assert to_claude_cli_mode("Read-Only") == "dontAsk"


@pytest.mark.parametrize("bad", ["", "bypassPermissions", "readonly", "manual"])
def test_invalid_mode_raises_naming_valid_set(bad: str) -> None:
    with pytest.raises(ValueError) as excinfo:
        to_claude_cli_mode(bad)
    message = str(excinfo.value)
    for valid in MAESTRO_PERMISSION_MODES:
        assert valid in message


@pytest.mark.parametrize(("maestro_mode", "claude_mode"), sorted(EXPECTED.items()))
def test_claude_cli_argv_uses_mapped_value(maestro_mode: str, claude_mode: str) -> None:
    args = ClaudeCLIRuntime()._build_args("do it", config=AgentConfig(permission_mode=maestro_mode))
    assert args[args.index("--permission-mode") + 1] == claude_mode


def test_claude_cli_omits_flag_when_mode_unset() -> None:
    args = ClaudeCLIRuntime()._build_args("do it", config=AgentConfig())
    assert "--permission-mode" not in args


def test_claude_cli_invalid_mode_fails_loudly() -> None:
    with pytest.raises(ValueError, match="permission mode"):
        ClaudeCLIRuntime()._build_args("do it", config=AgentConfig(permission_mode="nope"))


async def test_claude_cli_subprocess_receives_mapped_value(tmp_path: Path) -> None:
    captured: list[tuple[str, ...]] = []

    class _FakeProcess:
        returncode = 0
        stdout = None
        stderr = None

        async def wait(self) -> int:
            return 0

    async def fake_exec(*args: str, **_kwargs: object) -> _FakeProcess:
        captured.append(args)
        return _FakeProcess()

    async def fake_pump(_stream: object, _printer: object, **_kwargs: object) -> str:
        return '{"type":"result","result":"ok","session_id":"s1"}\n'

    runtime = ClaudeCLIRuntime(cwd=str(tmp_path))
    config = AgentConfig(permission_mode="yolo", cwd=str(tmp_path))
    with (
        patch("asyncio.create_subprocess_exec", fake_exec),
        patch("open_maestro.runtime.claude_cli.pump_stream", fake_pump),
    ):
        await runtime._invoke("hi", config=config)

    assert captured, "subprocess was not spawned"
    argv = list(captured[0])
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"


@dataclass
class _FakeOptions:
    system_prompt: str = ""
    cwd: str | None = None
    extra_args: dict[str, object] | None = None
    permission_mode: str | None = None
    model: str | None = None
    # MAE-228: a read-only step also gets scoped read-only Bash rules and
    # disallows the edit/delegation tools.
    allowed_tools: list[str] | None = None
    disallowed_tools: list[str] | None = None
    # MAE-241: every call drops the operator's settings, keeps CLAUDE.md.
    setting_sources: list[str] | None = None
    add_dirs: list[str] | None = None
    env: dict[str, str] | None = None


@pytest.mark.parametrize(("maestro_mode", "claude_mode"), sorted(EXPECTED.items()))
def test_claude_sdk_options_use_mapped_value(
    tmp_path: Path, maestro_mode: str, claude_mode: str
) -> None:
    mod = types.ModuleType("claude_agent_sdk")
    mod.ClaudeAgentOptions = _FakeOptions  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {"claude_agent_sdk": mod}):
        options = ClaudeSDKRuntime(cwd=str(tmp_path))._build_options(
            "hi", AgentConfig(permission_mode=maestro_mode)
        )
    assert options.permission_mode == claude_mode
