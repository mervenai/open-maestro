"""The ProjectManager's critic passes emit ``chain.critic_gate`` (e2 slice B1.2).

DN-e2-5: the single-agent code critic and the artifact critic emit the same
event as the chain (``scope: turn``); DN-e2-16: in chain mode the artifact
critic runs once after the final step (``scope: chain``, advisory) and is a
counted ``chain.artifact-critic`` usage row. The terminal text is unchanged.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from test_chain import EchoRuntime
from test_pm import ArtifactCriticFakeRuntime, CriticFakeRuntime, _critic_registry

import open_maestro.review.blueprint as review_bp
from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator import critic as critic_mod
from open_maestro.orchestrator.chain import ChainPlanner, HandoffPlan, HandoffStep
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.runtime.base import AgentResult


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
    monkeypatch.setattr(critic_mod, "change_baseline", lambda p: {})
    monkeypatch.setattr(
        critic_mod, "detect_artifact_changes_since", lambda p, ref, base: list(artifacts)
    )


class FailingCriticRuntime(ArtifactCriticFakeRuntime):
    """Every critic prompt fails (a timeout, a quota error...)."""

    async def run(self, prompt, config=None):
        if "Review the" in prompt:
            self.calls.append(("run", config.model if config else None))
            return AgentResult(text="critic timed out", is_error=True, metadata={})
        return await super().run(prompt, config)


def test_artifact_changes_since_subtracts_the_baseline(monkeypatch) -> None:
    """Docs dirty before the chain are not the chain's work (e2 B1.2 review)."""
    after = [("docs/old.md", 80), ("docs/grown.md", 90), ("docs/new.md", 60), ("src/a.py", 99)]
    monkeypatch.setattr(critic_mod, "_detect_changes", lambda p, ref, **kw: after)
    base = {"docs/old.md": 80, "docs/grown.md": 20}
    assert critic_mod.detect_artifact_changes_since(Path("."), "abc", base) == [
        "docs/grown.md",
        "docs/new.md",
    ]
    monkeypatch.setattr(critic_mod, "_detect_changes", lambda p, ref, **kw: [("docs/x.md", 70)])
    assert critic_mod.change_baseline(Path(".")) == {"docs/x.md": 70}


async def test_a_failed_critic_run_emits_no_gate(monkeypatch, gates) -> None:
    _changes(monkeypatch, source=[("src/app.py", 60)], artifacts=["docs/api/contract.md"])
    pm = ProjectManager(runtime=FailingCriticRuntime(), registry=_critic_registry())

    await pm.handle("implement and document the endpoint", agent_id="engineer")

    assert gates == []


async def test_a_failed_chain_artifact_pass_is_a_counted_row_without_verdict(
    monkeypatch, gates
) -> None:
    _changes(monkeypatch, artifacts=["docs/api/contract.md"])

    result = await _chain_turn(FailingCriticRuntime())

    assert gates == []
    row = result.metadata["steps"][-1]
    assert row["agent"] == "chain.artifact-critic"
    assert row["is_error"] is True and "verdict" not in row


async def test_a_read_only_chain_turn_gets_no_artifact_pass(monkeypatch, gates) -> None:
    _changes(monkeypatch, artifacts=["docs/api/contract.md"])
    pm = ProjectManager(runtime=ArtifactCriticFakeRuntime(), registry=_critic_registry())
    with (
        patch(
            "open_maestro.runtime.factory.select_runtime_for_task",
            return_value=("echo", "model-x"),
        ),
        patch("open_maestro.runtime.factory.create_runtime", return_value=EchoRuntime("step")),
    ):
        result = await pm.handle(
            "summarise the contract", agent_id="engineer", chain=True, read_only=True
        )

    assert gates == []
    assert "Artifact review" not in result.text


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


async def test_a_failed_turn_critic_records_no_verdict(monkeypatch, gates) -> None:
    """A critic run that failed reviewed nothing: no gate, no WARN on the record."""
    _changes(monkeypatch, source=[("src/app.py", 60)])
    pm = ProjectManager(runtime=FailingCriticRuntime(), registry=_critic_registry())

    result = await pm.handle("implement the endpoint", agent_id="engineer")

    assert gates == []
    assert "critic_verdict" not in result.metadata
    assert "Code review (code-critic): WARN" in result.text  # terminal line unchanged


def _two_agent_registry() -> AgentRegistry:
    writer = AgentDefinition(
        id="tech-writer", name="Tech Writer", role="documentation", tools=["Read", "Write"]
    )
    return AgentRegistry({a.id: a for a in [*_critic_registry().list(), writer]})


async def test_chain_artifact_gate_names_the_last_step_agent(monkeypatch, gates) -> None:
    """The docs come from the chain's final step, not the router's first pick."""
    _changes(monkeypatch, artifacts=["docs/api/contract.md"])
    plan = HandoffPlan(
        steps=[
            HandoffStep(agent_id="engineer", purpose="implement"),
            HandoffStep(agent_id="tech-writer", purpose="document"),
        ],
        original_prompt="draft the data contract",
    )
    monkeypatch.setattr(ChainPlanner, "plan", AsyncMock(return_value=plan))
    pm = ProjectManager(runtime=ArtifactCriticFakeRuntime(), registry=_two_agent_registry())
    with (
        patch(
            "open_maestro.runtime.factory.select_runtime_for_task",
            return_value=("echo", "model-x"),
        ),
        patch("open_maestro.runtime.factory.create_runtime", return_value=EchoRuntime("step")),
    ):
        await pm.handle("draft the data contract", agent_id="engineer", chain=True)

    (gate,) = [g for g in gates if g["critic"] == "artifact-critic"]
    assert gate["step_agent"] == "tech-writer"


async def test_pinned_chain_runs_the_artifact_critic_on_the_pin(monkeypatch, gates) -> None:
    _changes(monkeypatch, artifacts=["docs/api/contract.md"])
    runtime = ArtifactCriticFakeRuntime()
    pm = ProjectManager(runtime=runtime, registry=_critic_registry())
    with (
        patch(
            "open_maestro.runtime.factory.select_runtime_for_task",
            return_value=("echo", "model-x"),
        ),
        patch("open_maestro.runtime.factory.create_runtime", return_value=EchoRuntime("step")),
    ):
        result = await pm.handle(
            "draft the data contract",
            agent_id="engineer",
            model="fake-model",
            chain=True,
            pin_runtime=True,
        )

    row = result.metadata["steps"][-1]
    assert row["agent"] == "chain.artifact-critic"
    assert (row["runtime"], row["model"], row["verdict"]) == ("fake", "fake-model", "WARN")
    assert ("run", "fake-model") in runtime.calls
    (gate,) = [g for g in gates if g["critic"] == "artifact-critic"]
    assert gate["scope"] == "chain"


class DocWritingRuntime(EchoRuntime):
    """A chain step that writes an 80-line doc and stages nothing."""

    async def run(self, prompt, config=None):
        doc = Path.cwd() / "docs" / "new.md"
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text("".join(f"line {i}\n" for i in range(80)), encoding="utf-8")
        return await super().run(prompt, config)


async def test_non_git_chain_reviews_the_doc_it_wrote(monkeypatch, gates, tmp_path) -> None:
    """Outside git, the mtime baseline finds the chain's new doc; no crash."""
    assert not critic_mod.in_git_repo(tmp_path)
    old = tmp_path / "docs" / "old.md"
    old.parent.mkdir(parents=True)
    old.write_text("".join(f"old {i}\n" for i in range(80)), encoding="utf-8")
    critic_mod.reset_mtimes_snapshot(tmp_path)
    pm = ProjectManager(runtime=ArtifactCriticFakeRuntime(), registry=_critic_registry())
    try:
        with (
            patch(
                "open_maestro.runtime.factory.select_runtime_for_task",
                return_value=("echo", "model-x"),
            ),
            patch(
                "open_maestro.runtime.factory.create_runtime",
                return_value=DocWritingRuntime("step"),
            ),
        ):
            result = await pm.handle("draft the data contract", agent_id="engineer", chain=True)
    finally:
        critic_mod.reset_mtimes_snapshot(tmp_path)

    (gate,) = [g for g in gates if g["critic"] == "artifact-critic"]
    assert gate["files"] == ["docs/new.md"]  # the pre-existing doc is not the chain's
    assert result.metadata["steps"][-1]["agent"] == "chain.artifact-critic"
