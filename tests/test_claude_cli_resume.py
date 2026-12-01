"""claude-cli resume failures are classified (MAE-203).

A ``claude -p --resume <id>`` for a session the CLI does not know exits with
"No conversation found with session ID: <id>". The runtime flags that result
with ``SESSION_NOT_FOUND`` so the turn layer can start a fresh session instead
of failing every later turn.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from open_maestro.runtime.base import SESSION_NOT_FOUND, AgentResult
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime, is_session_not_found

DEAD = "401e2bea-1c0f-4920-921e-d8c3d0265376"


@pytest.mark.parametrize(
    "text",
    [
        f"No conversation found with session ID: {DEAD}",
        f"[claude] No conversation found with session ID: {DEAD}\n",
        "Error: --resume requires a valid session ID when used with --print",
    ],
)
def test_unknown_session_messages_are_classified(text: str) -> None:
    assert is_session_not_found(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Credit balance is too low",
        "API Error: 529 overloaded",
        "I could not find the conversation you mentioned in the brief.",
        "Claude CLI subprocess timed out",
        # Agent output on an error result must never read as a dead session.
        "tmux session 'main' not found; aborting",
        "The browser session cookie not found, stopping.",
    ],
)
def test_other_errors_are_not_classified(text: str) -> None:
    assert not is_session_not_found(text)


def _fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


async def test_resume_of_unknown_session_is_flagged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real CLI shape: message on stderr, exit 1, nothing on stdout."""
    _fake_claude(
        tmp_path,
        monkeypatch,
        f'echo "No conversation found with session ID: {DEAD}" >&2; exit 1',
    )
    result = await ClaudeCLIRuntime().resume(DEAD, "hello")
    assert result.is_error
    assert result.metadata[SESSION_NOT_FOUND] == DEAD


async def test_resume_error_of_another_kind_is_not_flagged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_claude(tmp_path, monkeypatch, 'echo "API Error: 529 overloaded" >&2; exit 1')
    result = await ClaudeCLIRuntime().resume(DEAD, "hello")
    assert result.is_error
    assert SESSION_NOT_FOUND not in result.metadata


async def test_fresh_run_is_never_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only a resume (or fork) can fail on an unknown session."""

    async def invoke(self, prompt, **kwargs):  # type: ignore[no-untyped-def]
        return AgentResult(text="No conversation found with session ID: x", is_error=True)

    monkeypatch.setattr(ClaudeCLIRuntime, "_invoke", invoke)
    result = await ClaudeCLIRuntime().run("hello")
    assert SESSION_NOT_FOUND not in result.metadata
    forked = await ClaudeCLIRuntime().fork(DEAD, "hello")
    assert forked.metadata[SESSION_NOT_FOUND] == DEAD


async def test_error_after_model_turns_is_never_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    """A retry must not repeat work: claude rejects an unknown session before
    any turn, so a result with turns is some other failure."""

    async def invoke(self, prompt, **kwargs):  # type: ignore[no-untyped-def]
        return AgentResult(
            text="No conversation found with session ID: x", is_error=True, num_turns=3
        )

    monkeypatch.setattr(ClaudeCLIRuntime, "_invoke", invoke)
    result = await ClaudeCLIRuntime().resume(DEAD, "hello")
    assert SESSION_NOT_FOUND not in result.metadata


async def test_dash_prefixed_session_id_never_reaches_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    """argv safety: claude would parse "--x" as an option, not a session."""

    async def invoke(self, prompt, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("claude must not be invoked")

    monkeypatch.setattr(ClaudeCLIRuntime, "_invoke", invoke)
    bad = "--dangerously-skip-permissions"
    result = await ClaudeCLIRuntime().resume(bad, "hello")
    assert result.is_error
    assert result.metadata[SESSION_NOT_FOUND] == bad
    assert (await ClaudeCLIRuntime().fork(bad, "hello")).metadata[SESSION_NOT_FOUND] == bad
