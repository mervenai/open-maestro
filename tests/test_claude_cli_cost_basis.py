"""claude-cli says how each call's cost was obtained (e3 S4, MAE-295, DN-e3.6).

``notional``: the child ran under a subscription (claude.ai) login, so
``total_cost_usd`` is what the call would have cost, not a bill; ``reported``:
the child's env holds an API key or auth token, or selects Bedrock, Vertex or
Foundry, or its init frame's ``apiKeySource`` names a key source.

The three ``claude-init-*`` fixtures are scrubbed ``system/init`` frames
captured from claude 2.1.292 at zero token cost (S4 step 0): the child was
pointed at a closed local port (``ANTHROPIC_BASE_URL=http://127.0.0.1:9``), so
no request reached the API. Captures: a login (``apiKeySource: "none"``),
``ANTHROPIC_API_KEY=<fake>`` (``"ANTHROPIC_API_KEY"``) and
``ANTHROPIC_AUTH_TOKEN=<fake>`` (``"none"``: the frame alone cannot tell a
token from a login, hence the env check).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import COST_BASIS_KEY, AgentConfig
from open_maestro.runtime.claude_cli import (
    BILLED_KEY_ENV,
    BILLED_PROVIDER_ENV,
    ClaudeCLIRuntime,
    claude_cost_basis,
)

FIXTURES = Path(__file__).parent / "fixtures" / "stream"
LOGIN = FIXTURES / "claude-init-login.ndjson"
API_KEY = FIXTURES / "claude-init-api-key.ndjson"
AUTH_TOKEN = FIXTURES / "claude-init-auth-token.ndjson"
RESULT = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "ok",
    "session_id": "00000000-0000-4000-8000-000000000001",
    "total_cost_usd": 0.0123,
    "usage": {"input_tokens": 3, "output_tokens": 1},
}


@pytest.fixture(autouse=True)
def fresh_bus():
    EventBus._instance = None
    yield
    EventBus._instance = None


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """No billing env leaks in from the machine running the tests."""
    for name in (*BILLED_KEY_ENV, *BILLED_PROVIDER_ENV):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _stream(init: Path | None) -> str:
    head = init.read_text(encoding="utf-8") if init else ""
    return head + json.dumps(RESULT) + "\n"


def test_captured_frames_say_what_the_mapping_assumes() -> None:
    """The mapping is derived from these captures, not from guesses."""

    def source(path: Path) -> str:
        return json.loads(path.read_text(encoding="utf-8"))["apiKeySource"]

    assert source(LOGIN) == "none"
    assert source(API_KEY) == "ANTHROPIC_API_KEY"
    assert source(AUTH_TOKEN) == "none"


@pytest.mark.parametrize(
    ("env", "init", "expected"),
    [
        ({}, LOGIN, "notional"),
        ({"PATH": "/bin"}, None, "notional"),  # no init frame: the env decides
        ({}, API_KEY, "reported"),
        ({"ANTHROPIC_API_KEY": "sk-x"}, LOGIN, "reported"),
        ({"ANTHROPIC_API_KEY": "  "}, LOGIN, "notional"),  # blank is unset
        ({"ANTHROPIC_AUTH_TOKEN": "t"}, AUTH_TOKEN, "reported"),
        ({"CLAUDE_CODE_USE_BEDROCK": "1"}, LOGIN, "reported"),
        ({"CLAUDE_CODE_USE_VERTEX": "true"}, LOGIN, "reported"),
        ({"CLAUDE_CODE_USE_FOUNDRY": "1"}, LOGIN, "reported"),
        ({"CLAUDE_CODE_USE_BEDROCK": "0"}, LOGIN, "notional"),
        # Only 1/true/yes/on turn a provider on (critique LOW 6).
        ({"CLAUDE_CODE_USE_BEDROCK": "no"}, LOGIN, "notional"),
        ({"CLAUDE_CODE_USE_BEDROCK": "off"}, LOGIN, "notional"),
        ({"CLAUDE_CODE_USE_VERTEX": "maybe"}, LOGIN, "notional"),
        ({"CLAUDE_CODE_USE_BEDROCK": " Yes "}, LOGIN, "reported"),
        ({"CLAUDE_CODE_USE_FOUNDRY": "ON"}, LOGIN, "reported"),
    ],
)
def test_cost_basis_from_env_and_init_frame(
    env: dict[str, str], init: Path | None, expected: str
) -> None:
    assert claude_cost_basis(env, _stream(init)) == expected


def test_project_settings_make_a_login_unknown_not_notional() -> None:
    """LOW 7: the project's own settings ``env`` may pick a billed provider we cannot see."""
    assert claude_cost_basis({}, _stream(LOGIN), project_settings=True) is None
    # What the env or frame proves billed stays reported.
    keyed = {"ANTHROPIC_API_KEY": "sk-x"}
    assert claude_cost_basis(keyed, _stream(LOGIN), project_settings=True) == "reported"
    assert claude_cost_basis({}, _stream(API_KEY), project_settings=True) == "reported"


def _fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, init: Path) -> None:
    """A ``claude`` on PATH that prints ``init`` then a priced result frame."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    out = tmp_path / "stream.ndjson"
    out.write_text(_stream(init), encoding="utf-8")
    script = bin_dir / "claude"
    script.write_text(f'#!/bin/sh\ncat "{out}"\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


async def test_login_call_is_notional_end_to_end(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    _fake_claude(tmp_path, clean_env, LOGIN)
    result = await ClaudeCLIRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.cost_usd == pytest.approx(0.0123)
    assert result.metadata[COST_BASIS_KEY] == "notional"


async def test_api_key_in_the_child_env_is_reported_end_to_end(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    _fake_claude(tmp_path, clean_env, LOGIN)
    clean_env.setenv("ANTHROPIC_API_KEY", "sk-ant-not-real")
    result = await ClaudeCLIRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.metadata[COST_BASIS_KEY] == "reported"


async def test_init_frame_naming_a_key_is_reported_end_to_end(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    _fake_claude(tmp_path, clean_env, API_KEY)
    result = await ClaudeCLIRuntime().run("hi", AgentConfig(model="claude-haiku"))
    assert result.metadata[COST_BASIS_KEY] == "reported"


async def test_project_settings_opt_in_is_unknown_end_to_end(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    """``settings_sources: [project]`` reaches the basis through the call's scope."""
    _fake_claude(tmp_path, clean_env, LOGIN)
    project = tmp_path / "proj"
    (project / ".open-maestro").mkdir(parents=True)
    (project / ".open-maestro" / "config.yaml").write_text(
        "settings_sources: [project]\n", encoding="utf-8"
    )
    config = AgentConfig(model="claude-haiku", cwd=str(project))
    result = await ClaudeCLIRuntime().run("hi", config)
    assert result.cost_usd == pytest.approx(0.0123)
    assert result.metadata[COST_BASIS_KEY] is None
