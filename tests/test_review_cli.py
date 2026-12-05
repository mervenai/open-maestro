"""MAE-248: ``maestro --review`` honours the runtime/model pin, prints and
records what the personas spent, and the register counts headed findings."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pytest

import open_maestro.runtime.factory as factory_mod
from open_maestro import cli
from open_maestro.review import blueprint as review_blueprint
from open_maestro.review.blueprint import admission_summary
from open_maestro.review.staging import StagingError
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.turns.records import RunRecordStore, RunStatus

DOC = """# Blueprint: demo

1. FB-1: queue drops messages; if not fixed: retry storm -> duplicate charges.
"""
REPORTS = {
    "blind-reader": "RESULT correct=10/10 reconciles=0 confusions=0 blocking=0",
    "fidelity": "RESULT blockers=0 should_fix=0 contradictions=0 weakened=0",
}
FAIL_FIDELITY = "RESULT blockers=2 should_fix=0 contradictions=0 weakened=0"


@pytest.fixture(autouse=True)
def _one_blind_sample(monkeypatch: pytest.MonkeyPatch) -> None:
    """These seats script one reply per persona; N=2 sampling (MAE-250) and
    its CLI output are pinned in tests/test_review_sampling.py."""
    monkeypatch.setenv("MAESTRO_BLIND_SAMPLES", "1")


class _Seat(AgentRuntime):
    """A persona seat answering with fixed text and optional usage."""

    def __init__(self, name: str, text: str, cost: float | None, tokens: int | None) -> None:
        self._name = name
        self.text = text
        self.cost = cost
        self.tokens = tokens
        self.configs: list[AgentConfig | None] = []

    @property
    def runtime_name(self) -> str:
        return self._name

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.configs.append(config)
        return AgentResult(
            text=self.text,
            cost_usd=self.cost,
            input_tokens=self.tokens,
            output_tokens=None if self.tokens is None else self.tokens // 2,
        )

    async def run_with_hooks(
        self, prompt: str, tool_guard: Any = None, blocked_tools: Any = None, config: Any = None
    ) -> AgentResult:
        return await self.run(prompt, config)

    async def resume(self, session_id: str, prompt: str, config: Any = None) -> AgentResult:
        return await self.run(prompt, config)


def _doc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "docs").mkdir()
    doc = tmp_path / "docs" / "blueprint-x.md"
    doc.write_text(DOC)
    monkeypatch.chdir(tmp_path)
    return doc


def _args(doc: Path, runtime: str | None = None, model: str | None = None) -> argparse.Namespace:
    return argparse.Namespace(review=str(doc), runtime=runtime, model=model)


def _pinned_factory(
    monkeypatch: pytest.MonkeyPatch, usage: list[tuple[float | None, int | None]]
) -> list[_Seat]:
    """Route every seat through the real pin path; forbid the router."""
    created: list[_Seat] = []
    texts = iter(REPORTS.values())
    usages = iter(usage)

    def no_router(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a pinned review must not use the cross-runtime router")

    def create(runtime_type: str, config: Any = None) -> _Seat:
        cost, tokens = next(usages)
        seat = _Seat(runtime_type, next(texts), cost, tokens)
        created.append(seat)
        return seat

    monkeypatch.setattr(factory_mod, "select_runtime_for_task", no_router)
    monkeypatch.setattr(factory_mod, "create_runtime", create)
    return created


async def test_review_pin_seats_every_persona_on_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _doc(tmp_path, monkeypatch)
    created = _pinned_factory(monkeypatch, [(0.02, 100), (0.03, 200)])

    rc = await cli._run_review_command(_args(doc, "claude-cli", "claude-haiku"))

    assert rc == 0
    assert [s.runtime_name for s in created] == ["claude-cli", "claude-cli"]
    assert [s.configs[0].model for s in created] == ["claude-haiku", "claude-haiku"]


async def test_review_model_only_pin_resolves_its_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _doc(tmp_path, monkeypatch)
    pins: list[Any] = []

    def seat(used: set[str], base: Any = None, pin: Any = None) -> tuple[_Seat, str]:
        pins.append(pin)
        return _Seat("claude-cli", list(REPORTS.values())[len(pins) - 1], 0.01, 10), "m"

    monkeypatch.setattr(cli, "runtime_for_model", lambda m: "claude-cli")
    monkeypatch.setattr(review_blueprint, "_seat_persona_runtime", seat)

    assert await cli._run_review_command(_args(doc, model="claude-haiku")) == 0
    assert pins == [("claude-cli", "claude-haiku")] * 2


async def test_review_model_pin_with_no_runtime_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = _doc(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "runtime_for_model", lambda m: None)

    async def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("must not review on an unresolvable pin")

    monkeypatch.setattr(review_blueprint, "deep_review", never)
    assert await cli._run_review_command(_args(doc, model="nope")) == 2
    assert "no runtime serves model 'nope'" in capsys.readouterr().err


async def test_unpinned_review_keeps_the_router_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _doc(tmp_path, monkeypatch)
    pins: list[Any] = []

    def seat(used: set[str], base: Any = None, pin: Any = None) -> tuple[_Seat, str]:
        pins.append(pin)
        return _Seat("kimi-cli", list(REPORTS.values())[len(pins) - 1], None, None), "k3"

    monkeypatch.setattr(review_blueprint, "_seat_persona_runtime", seat)

    # The pre-MAE-248 namespace (no runtime/model attributes) still works.
    assert await cli._run_review_command(argparse.Namespace(review=str(doc))) == 0
    assert pins == [None, None]


async def test_review_prints_persona_usage_after_the_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = _doc(tmp_path, monkeypatch)
    _pinned_factory(monkeypatch, [(0.012, 100), (0.031, 200)])

    assert await cli._run_review_command(_args(doc, "claude-cli", "claude-haiku")) == 0

    out = capsys.readouterr().out
    line = (
        "review: blind-reader claude-cli/claude-haiku $0.012 · "
        "fidelity claude-cli/claude-haiku $0.031 · total $0.043"
    )
    assert line in out.splitlines()
    assert out.index("Gate: PASS") < out.index(line)


async def test_review_writes_a_run_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = _doc(tmp_path, monkeypatch)
    _pinned_factory(monkeypatch, [(0.02, 100), (0.03, 200)])

    assert await cli._run_review_command(_args(doc, "claude-cli", "claude-haiku")) == 0

    [rec] = RunRecordStore(tmp_path).list_recent()
    assert rec.surface == "cli-review"
    assert rec.agent == "review"
    assert rec.prompt == f"--review {doc}"
    assert rec.status is RunStatus.COMPLETED and rec.ended is not None
    assert (rec.runtime, rec.model) == ("claude-cli", "claude-haiku")
    assert rec.critic_verdict == "PASS"
    assert rec.cost == pytest.approx(0.05)
    assert rec.tokens is not None and (rec.tokens.input, rec.tokens.output) == (300, 150)
    assert rec.usage_partial is False
    assert rec.runtime_mismatch is False
    assert [s.agent for s in rec.steps] == ["blind-reader", "fidelity"]
    first = rec.steps[0]
    assert (first.index, first.runtime, first.model, first.cost) == (
        1,
        "claude-cli",
        "claude-haiku",
        0.02,
    )
    assert first.tokens is not None and first.tokens.input == 100
    assert first.verdict == "PASS"


async def test_review_record_marks_missing_usage_and_gate_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = _doc(tmp_path, monkeypatch)
    texts = iter([REPORTS["blind-reader"], FAIL_FIDELITY])
    seats = iter([("kimi-cli", "k3", None, None), ("openai-sdk", "deepseek-flash", 0.004, 50)])

    def seat(used: set[str], base: Any = None, pin: Any = None) -> tuple[_Seat, str]:
        rt, model, cost, tokens = next(seats)
        return _Seat(rt, next(texts), cost, tokens), model

    monkeypatch.setattr(review_blueprint, "_seat_persona_runtime", seat)

    assert await cli._run_review_command(argparse.Namespace(review=str(doc))) == 1

    out = capsys.readouterr().out
    assert (
        "review: blind-reader kimi-cli/k3 $? · fidelity openai-sdk/deepseek-flash $0.004 · "
        "total $0.004 (usage partial)"
    ) in out.splitlines()
    [rec] = RunRecordStore(tmp_path).list_recent()
    assert rec.critic_verdict == "BLOCK"  # the record vocabulary (DN-e2-5)
    assert rec.status is RunStatus.FAILED  # MAE-249: a failed gate is a failed run
    assert rec.usage_partial is True
    assert rec.mixed_runtimes is True
    assert rec.runtime is None
    assert [s.verdict for s in rec.steps] == ["PASS", "BLOCK"]
    assert rec.steps[0].cost is None and rec.steps[0].tokens is None


async def test_review_record_failed_when_staging_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _doc(tmp_path, monkeypatch)

    async def too_large(*_a: Any, **_k: Any) -> Any:
        raise StagingError("project too large to stage for review")

    monkeypatch.setattr(review_blueprint, "deep_review", too_large)
    assert await cli._run_review_command(_args(doc)) == 2
    [rec] = RunRecordStore(tmp_path).list_recent()
    assert rec.status is RunStatus.FAILED
    assert rec.error is not None and "too large" in rec.error


@pytest.mark.parametrize("prefix", ["", "### ", "## ", "- "])
def test_register_counts_headed_findings(prefix: str) -> None:
    report = (
        "Intro paragraph.\n\n"
        f"{prefix}1. Cited path missing; if not fixed: reader trusts a dead link.\n"
        "detail\n\n"
        f"{prefix}2. Wording nit.\n"
    )
    summary = admission_summary(report)
    assert (summary.total, summary.admitted, summary.backlog) == (2, 1, 1)
    assert summary.admitted_evidence == [
        "1. Cited path missing; if not fixed: reader trusts a dead link."
    ]
