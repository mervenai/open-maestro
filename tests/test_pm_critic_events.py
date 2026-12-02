"""The ProjectManager's critic passes emit ``chain.critic_gate`` (e2 slice B1.2).

DN-e2-5: the single-agent code critic and the artifact critic emit the same
event as the chain (``scope: turn``); DN-e2-16: in chain mode the artifact
critic runs once after the final step (``scope: chain``, advisory) and is a
counted ``chain.artifact-critic`` usage row. The terminal text is unchanged.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from test_chain import EchoRuntime
from test_pm import ArtifactCriticFakeRuntime, CriticFakeRuntime, _critic_registry

import open_maestro.review.blueprint as review_bp
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator import critic as critic_mod
from open_maestro.orchestrator.pm import ProjectManager


@pytest.fixture
def gates() -> Iterator[list[dict]]:
    """Every ``chain.critic_gate`` payload emitted on the bus during the test."""
    seen: list[dict] = []

    def handler(_name: str, payload: dict) -> None:
        seen.append(dict(payload))

    bus = EventBus()
    bus.on("chain.critic_gate", handler)
    try:
        yield seen
    finally:
        bus.off("chain.critic_gate", handler)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Run in a temp dir (the artifact gate writes docs/reviews/), gate on, no deep review."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MAESTRO_CRITIC_GATE", "on")
    monkeypatch.delenv("MAESTRO_ARTIFACT_CRITIC", raising=False)
    monkeypatch.setattr(critic_mod, "snapshot_head", lambda p: "abc123")
    monkeypatch.setattr(review_bp, "auto_review_enabled", lambda: False)


def _changes(monkeypatch: pytest.MonkeyPatch, *, source=(), artifacts=()) -> None:
    monkeypatch.setattr(critic_mod, "detect_source_changes", lambda p, ref: list(source))
    monkeypatch.setattr(critic_mod, "detect_artifact_changes", lambda p, ref: list(artifacts))


async def test_turn_code_critic_emits_a_gate(monkeypatch, gates) -> None:
    _changes(monkeypatch, source=[("src/app.py", 60)])
    pm = ProjectManager(runtime=CriticFakeRuntime(), registry=_critic_registry())

    result = await pm.handle("implement the budget import endpoint", agent_id="engineer")

    assert gates == [
        {
            "verdict": "BLOCK",
            "critic": "code-critic",
            "scope": "turn",
            "mode": "advisory",
            "step_agent": "engineer",
            "files": ["src/app.py"],
            "findings": [
                {"loc": "src/app.py:42", "text": "CRITICAL — SQL injection — parameterize"}
            ],
        }
    ]
    # Terminal text unchanged: the same summary lines as before B1.2.
    assert "Code review (code-critic): BLOCK" in result.text
    assert result.metadata["critic_verdict"] == "BLOCK"


async def test_turn_artifact_critic_emits_a_gate(monkeypatch, gates) -> None:
    _changes(monkeypatch, artifacts=["docs/api/contract.md"])
    pm = ProjectManager(runtime=ArtifactCriticFakeRuntime(), registry=_critic_registry())

    result = await pm.handle("draft the data contract", agent_id="engineer")

    (gate,) = gates
    assert gate["critic"] == "artifact-critic"
    assert (gate["verdict"], gate["scope"], gate["mode"]) == ("WARN", "turn", "advisory")
    assert gate["files"] == ["docs/api/contract.md"]
    assert gate["findings"] == [
        {
            "loc": "docs/api/contract.md:12",
            "text": "P1 — citation does not prove claim — re-verify",
        }
    ]
    assert gate["review_path"].startswith("docs/reviews/artifact-critic-")
    assert result.metadata["artifact_critic_review_path"].endswith(gate["review_path"])
    assert "Artifact review (code-critic): WARN" in result.text


async def _chain_turn(runtime) -> object:
    pm = ProjectManager(runtime=runtime, registry=_critic_registry())
    with (
        patch(
            "open_maestro.runtime.factory.select_runtime_for_task",
            return_value=("echo", "model-x"),
        ),
        patch("open_maestro.runtime.factory.create_runtime", return_value=EchoRuntime("step")),
    ):
        return await pm.handle("draft the data contract", agent_id="engineer", chain=True)


async def test_chain_runs_the_artifact_critic_once_after_the_final_step(monkeypatch, gates) -> None:
    _changes(monkeypatch, artifacts=["docs/api/contract.md"])
    runtime = ArtifactCriticFakeRuntime()

    result = await _chain_turn(runtime)

    assert result.metadata["chain"] is True
    reviews = [g for g in gates if g["critic"] == "artifact-critic"]
    assert len(reviews) == 1
    assert (reviews[0]["scope"], reviews[0]["mode"], reviews[0]["verdict"]) == (
        "chain",
        "advisory",
        "WARN",
    )
    assert gates[-1] == reviews[0]  # after every chain gate
    # Counted in the usage rows (DN-e2-16), not marked partial.
    rows = result.metadata["steps"]
    assert rows[-1]["agent"] == "chain.artifact-critic"
    assert rows[-1]["verdict"] == "WARN"
    assert result.metadata["critic_verdict"] == "WARN"
    assert "Artifact review (code-critic): WARN" in result.text


async def test_chain_without_artifact_changes_runs_no_artifact_critic(monkeypatch, gates) -> None:
    _changes(monkeypatch)
    runtime = ArtifactCriticFakeRuntime()

    result = await _chain_turn(runtime)

    assert gates == []
    assert all(r["agent"] != "chain.artifact-critic" for r in result.metadata["steps"])
    assert "Artifact review" not in result.text


async def test_chain_artifact_critic_respects_the_kill_switch(monkeypatch, gates) -> None:
    _changes(monkeypatch, artifacts=["docs/api/contract.md"])
    monkeypatch.setenv("MAESTRO_ARTIFACT_CRITIC", "off")

    result = await _chain_turn(ArtifactCriticFakeRuntime())

    assert gates == []
    assert "Artifact review" not in result.text
