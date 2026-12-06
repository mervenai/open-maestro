"""MAE-250 / DN-e2.1-6: blind-reader is sampled N times (default 2).

MAE-161 runs 3 and 4: the byte-identical spec on the same model gave
``blocking=0`` and then ``blocking=2``. The gate now passes only when every
sample passes; when the samples disagree it fails with a reconciliation note
listing the differing counts. The samples run one after the other, the usage
line shows what the extra sample cost, and the ledger gets ONE combined
blind-reader row through ``GateLedger.record_counts``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from open_maestro.review import blueprint as review_blueprint
from open_maestro.review import run_record
from open_maestro.review.blueprint import BLIND_READER, deep_review
from open_maestro.review.gate import GateLedger, sha
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime

PASS = "RESULT correct=10 reconciles=0 confusions=0 blocking=0"
FAIL = "RESULT correct=10 reconciles=0 confusions=8 blocking=2"
PASS_NOISY = "RESULT correct=10 reconciles=1 confusions=3 blocking=0"


class _Seat(AgentRuntime):
    """A claude-cli seat replaying one blind-reader report per call."""

    def __init__(self, reports: list[str], cost: float = 0.1) -> None:
        self.reports = list(reports)
        self.cost = cost
        self.prompts: list[str] = []

    @property
    def runtime_name(self) -> str:
        return "claude-cli"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.prompts.append(prompt)
        return AgentResult(text=self.reports.pop(0), cost_usd=self.cost, num_turns=2)

    async def run_with_hooks(self, prompt: str, tool_guard=None, blocked_tools=None, config=None):  # type: ignore[no-untyped-def]
        return await self.run(prompt, config)

    async def resume(self, session_id: str, prompt: str, config=None):  # type: ignore[no-untyped-def]
        return await self.run(prompt, config)


def _review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reports: list[str]
) -> tuple[Any, _Seat, Path]:
    seat = _Seat(reports)
    monkeypatch.setattr(
        review_blueprint,
        "_seat_persona_runtime",
        lambda used, excl, pin=None: (seat, "claude-haiku"),
    )
    doc = tmp_path / "spec.md"
    doc.write_text("# spec\n")
    return doc, seat, tmp_path


async def _run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reports: list[str]
) -> tuple[Any, _Seat, Path]:
    doc, seat, project = _review(tmp_path, monkeypatch, reports)
    review = await deep_review(doc, project_path=project, personas=(BLIND_READER,))
    return review, seat, doc


def _rows(project: Path, doc: Path) -> list[dict[str, Any]]:
    path = project / ".open-maestro" / "gates" / f"{sha(doc)}.json"
    return [r for r in json.loads(path.read_text()) if r["gate"] == BLIND_READER]


async def test_samples_that_agree_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAESTRO_BLIND_SAMPLES", raising=False)
    review, seat, doc = await _run(tmp_path, monkeypatch, [PASS, PASS])

    assert len(seat.prompts) == 2
    assert review.passed
    assert review.persona_verdicts[BLIND_READER] == ("pass", [])
    assert BLIND_READER not in review.reconciliation


async def test_samples_that_disagree_fail_with_a_reconciliation_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    review, _, doc = await _run(tmp_path, monkeypatch, [PASS, FAIL])

    assert not review.passed
    verdict, fails = review.persona_verdicts[BLIND_READER]
    assert verdict == "fail" and "blocking=2 (needs == 0)" in fails
    note = review.reconciliation[BLIND_READER]
    assert "sample 1 pass, sample 2 fail" in note
    assert "blocking 0 vs 2" in note and "confusions 0 vs 8" in note
    assert "correct" not in note  # equal counts are not listed
    assert note in review.register_text()
    report = Path(review.report_paths[BLIND_READER]).read_text()
    assert report.startswith(note) and PASS in report and FAIL in report
    assert (
        GateLedger()
        .for_project(tmp_path)
        .check(doc, profile="brief")[0]
        .startswith("blind-reader: failed")
    )


async def test_a_failing_first_sample_still_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    review, _, _ = await _run(tmp_path, monkeypatch, [FAIL, PASS])
    assert review.persona_verdicts[BLIND_READER][0] == "fail"
    assert "sample 1 fail, sample 2 pass" in review.reconciliation[BLIND_READER]


async def test_one_combined_ledger_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    review, _, doc = await _run(tmp_path, monkeypatch, [PASS, FAIL])

    rows = _rows(tmp_path, doc)
    assert len(rows) == 1
    assert rows[0]["result"] == "fail"
    assert rows[0]["counts"] == {
        "correct": 10,
        "reconciles": 0,
        "confusions": 8,
        "blocking": 2,
        "samples": 2,
    }


async def test_agreeing_samples_with_different_counts_pass_without_a_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    review, _, doc = await _run(tmp_path, monkeypatch, [PASS, PASS_NOISY])
    assert review.passed and BLIND_READER not in review.reconciliation
    assert _rows(tmp_path, doc)[0]["counts"]["samples"] == 2


async def test_usage_line_shows_the_extra_sample_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    review, _, _ = await _run(tmp_path, monkeypatch, [PASS, PASS])

    row = review.persona_usage[BLIND_READER]
    assert row["cost"] == pytest.approx(0.2)
    assert [s["cost"] for s in row["samples"]] == pytest.approx([0.1, 0.1])
    line = run_record.usage_line(review)
    assert line is not None
    assert line.startswith(
        "review: blind-reader ×2 claude-cli/claude-haiku $0.200 (extra sample $0.100, +"
    )
    assert line.endswith("total $0.200")


async def test_one_sample_env_keeps_the_old_behaviour(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAESTRO_BLIND_SAMPLES", "1")
    review, seat, doc = await _run(tmp_path, monkeypatch, [PASS])

    assert len(seat.prompts) == 1
    assert review.passed and not review.reconciliation
    assert "samples" not in review.persona_usage[BLIND_READER]
    assert _rows(tmp_path, doc)[0]["counts"] == {
        "correct": 10,
        "reconciles": 0,
        "confusions": 0,
        "blocking": 0,
    }
    assert run_record.usage_line(review) == (
        "review: blind-reader claude-cli/claude-haiku $0.100 · total $0.100"
    )


@pytest.mark.parametrize(
    ("raw", "expected"), [("", 2), ("3", 3), ("0", 1), ("x", 2), ("5", 5), ("20", 5)]
)
def test_sample_count_from_env(monkeypatch: pytest.MonkeyPatch, raw: str, expected: int) -> None:
    monkeypatch.setenv("MAESTRO_BLIND_SAMPLES", raw)
    assert review_blueprint.blind_samples() == expected


def test_a_sample_count_over_the_cap_warns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Why: MAE-282 (V3-06): a typo (20 for 2) multiplied the deep review's cost
    by ten. What: "20" -> 5 with a warning naming the variable; "5" -> no
    warning. Test: this test."""
    monkeypatch.setenv("MAESTRO_BLIND_SAMPLES", "20")
    with caplog.at_level("WARNING"):
        assert review_blueprint.blind_samples() == 5
    assert "MAESTRO_BLIND_SAMPLES" in caplog.text
    caplog.clear()
    monkeypatch.setenv("MAESTRO_BLIND_SAMPLES", "5")
    with caplog.at_level("WARNING"):
        review_blueprint.blind_samples()
    assert caplog.text == ""


async def test_other_personas_run_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doc, seat, project = _review(
        tmp_path, monkeypatch, ["RESULT blockers=0 should_fix=0 contradictions=0 weakened=0"]
    )
    review = await deep_review(doc, project_path=project, personas=("fidelity",))
    assert len(seat.prompts) == 1 and review.passed


async def test_an_errored_sample_errors_the_persona(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    review, _, doc = await _run(tmp_path, monkeypatch, [PASS, "no result line"])
    assert BLIND_READER in review.errors
    assert BLIND_READER not in review.persona_verdicts


async def test_cli_review_prints_the_reconciliation_and_the_sampled_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The S6b QA check, offline: ``maestro --review`` at the default N=2 runs
    blind-reader twice, prints the reconciliation and the extra cost, fails."""
    import argparse

    from open_maestro import cli

    monkeypatch.delenv("MAESTRO_BLIND_SAMPLES", raising=False)
    fidelity = "RESULT blockers=0 should_fix=0 contradictions=0 weakened=0"
    doc, seat, _ = _review(tmp_path, monkeypatch, [PASS, FAIL, fidelity])
    monkeypatch.chdir(tmp_path)

    rc = await cli._run_review_command(argparse.Namespace(review=str(doc)))

    out = capsys.readouterr().out
    assert rc == 1 and len(seat.prompts) == 3
    assert "- Reconciliation: 2 blind-reader samples disagree" in out
    assert (
        "blind-reader: failed {'correct': 10, 'reconciles': 0, 'confusions': 8, "
        "'blocking': 2, 'samples': 2}" in out
    )
    assert "review: blind-reader ×2 claude-cli/claude-haiku $0.200 (extra sample $0.100, +" in out
