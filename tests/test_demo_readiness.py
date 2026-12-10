"""Pre-demo readiness gate and Pre-QA waiver (MAE-320, X-PV-4).

Why: clients must not be handed an unlabelled pre-QA build. ``demo-002`` checks
the smoke report (passing, on the current HEAD commit) and UI conformance
(green on the current bytes, or "Not applicable: no screens"); a lead's early
look requires an explicit operator waiver and stamps the handoff Pre-QA.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from test_artifact_diff import commit, git, write

from open_maestro import cli
from open_maestro.demo_readiness import (
    check_demo_readiness,
    load_waivers,
    waive_demo_readiness,
)
from open_maestro.review.gate import GateLedger

EPIC = "claims-api"


def _project(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    write(tmp_path, "README.md", "baseline\n")
    head = commit(tmp_path, "baseline")
    write(
        tmp_path,
        f"docs/qa/{EPIC}-smoke-report.md",
        f"# Smoke\nCommit: {head}\nURL: https://preview.example\npassed: 6, failed: 0\n",
    )
    write(
        tmp_path,
        f"docs/ui-conformance-{EPIC}.md",
        "Not applicable: no screens\n",
    )
    return tmp_path


def _smoke_with_failing(project: Path, head: str) -> None:
    write(
        project,
        f"docs/qa/{EPIC}-smoke-report.md",
        f"# Smoke\nCommit: {head}\npassed: 5, failed: 1\n",
    )


def test_ready_when_smoke_passes_on_head_and_no_screens(tmp_path: Path) -> None:
    project = _project(tmp_path)
    report = check_demo_readiness(project, EPIC)
    assert report.ready and report.proceeds and not report.pre_qa


def test_blocked_on_failing_or_stale_smoke(tmp_path: Path) -> None:
    project = _project(tmp_path)
    head = commit(tmp_path, "second")
    _smoke_with_failing(project, head)
    report = check_demo_readiness(project, EPIC)
    assert not report.proceeds
    assert any("failing tests" in p for p in report.problems)

    write(
        project,
        f"docs/qa/{EPIC}-smoke-report.md",
        f"# Smoke\nCommit: {'0' * 40}\npassed: 6, failed: 0\n",
    )
    stale = check_demo_readiness(project, EPIC)
    assert not stale.proceeds and any("does not match current HEAD" in p for p in stale.problems)

    (project / f"docs/qa/{EPIC}-smoke-report.md").unlink()
    missing = check_demo_readiness(project, EPIC)
    assert not missing.proceeds and any("smoke report missing" in p for p in missing.problems)


def test_blocked_on_zero_passed_tests(tmp_path: Path) -> None:
    project = _project(tmp_path)
    head = commit(tmp_path, "second")
    write(
        project,
        f"docs/qa/{EPIC}-smoke-report.md",
        f"# Smoke\nCommit: {head}\npassed: 0, failed: 0\n",
    )
    report = check_demo_readiness(project, EPIC)
    assert not report.proceeds and any("no passed smoke tests" in p for p in report.problems)


def test_ui_conformance_requires_green_current_bytes(tmp_path: Path) -> None:
    project = _project(tmp_path)
    doc = write(
        project,
        f"docs/ui-conformance-{EPIC}.md",
        "# Map\n| Screen | Frame |\n|---|---|\n| Grid | frames/grid.png |\n",
    )
    report = check_demo_readiness(project, EPIC)
    assert not report.proceeds and any("UI conformance not green" in p for p in report.problems)

    ledger = GateLedger().for_project(project)
    ledger.record(
        doc,
        "ui-conformance",
        "RESULT blockers=0 should_fix=0 missing_components=0",
    )
    assert check_demo_readiness(project, EPIC).ready

    doc.write_text(doc.read_text() + "\nEdited after the audit.\n")
    stale = check_demo_readiness(project, EPIC)
    assert not stale.proceeds and any("UI conformance not green" in p for p in stale.problems)


def test_waiver_proceeds_as_pre_qa_and_lists_open_risks(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / f"docs/qa/{EPIC}-smoke-report.md").unlink()
    write(
        project,
        "docs/intake/verification-ledger.yaml",
        "version: 1\nitems:\n"
        "  - id: V-1\n    statement: Atomic save\n    category: transaction\n"
        "    status: planned\n",
    )
    with pytest.raises(ValueError, match="non-empty reason"):
        waive_demo_readiness(project, EPIC, "  ")
    waive_demo_readiness(project, EPIC, "lead approved early stakeholder look (D-9)")
    report = check_demo_readiness(project, EPIC)
    assert report.proceeds and report.pre_qa and not report.ready
    assert "Pre-QA demo — not UAT-tested" in report.format(EPIC)
    assert report.open_risks == ("V-1 (medium, planned)",)
    assert EPIC in load_waivers(project)


async def _run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    project: Path,
    argv: list[str],
) -> tuple[int, str, str]:
    monkeypatch.chdir(project)
    monkeypatch.setattr(sys, "argv", ["maestro", *argv])
    code = await cli.main_async()
    captured = capsys.readouterr()
    return code, captured.out, captured.err


async def test_cli_demo_readiness_and_waiver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path)
    (project / f"docs/qa/{EPIC}-smoke-report.md").unlink()
    code, out, _ = await _run_cli(monkeypatch, capsys, project, ["--demo-readiness", EPIC])
    assert code == 1 and "BLOCKED" in out

    code, out, _ = await _run_cli(
        monkeypatch,
        capsys,
        project,
        ["--demo-readiness", EPIC, "--waive", "early look agreed in D-9"],
    )
    assert code == 0 and "Pre-QA demo — not UAT-tested" in out

    code, out, _ = await _run_cli(monkeypatch, capsys, project, ["--demo-readiness", EPIC])
    assert code == 0 and "Pre-QA" in out
