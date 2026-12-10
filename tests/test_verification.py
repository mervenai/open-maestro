"""Verification ledger validator and ``maestro --verify-ledger`` (MAE-317, X-PV-1).

A verify-X risk flagged at intake must map to a build task in a plan file and a
test whose file (and optional case) exists on disk; orphans exit 1, malformed
YAML or a missing file exits 2, and the check never writes under
``.open-maestro/``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

from open_maestro import cli
from open_maestro.verification import (
    DEFAULT_LEDGER_PATH,
    LedgerError,
    load_ledger,
    validate_ledger,
)

PLAN = """# Build plan: Claims API

| Task | Story | Target |
|---|---|---|
| T-7 | MAE-317 | transactional batch save |
"""


def _project(tmp_path: Path) -> Path:
    (tmp_path / "docs" / "intake").mkdir(parents=True)
    (tmp_path / "docs" / "build-plan-claims-api.md").write_text(PLAN, encoding="utf-8")
    (tmp_path / "docs" / "maestro-user-stories.csv").write_text(
        "Story ID,Summary\r\nMAE-317,ledger\r\n", encoding="utf-8"
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_save.py").write_text(
        "def test_atomic_batch_save_rolls_back():\n    pass\n", encoding="utf-8"
    )
    return tmp_path


def _write_ledger(project: Path, items: list[dict[str, object]]) -> Path:
    path = project / DEFAULT_LEDGER_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump({"version": 1, "items": items}, sort_keys=False),
        encoding="utf-8",
    )
    return path


def _item(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "V-1",
        "source": "docs/intake/risk-register.md#RR-4",
        "category": "transaction",
        "statement": "Batch save must roll back all rows when row 2 fails validation",
        "severity": "high",
        "task": "docs/build-plan-claims-api.md#T-7",
        "test": "tests/test_save.py::test_atomic_batch_save_rolls_back",
        "status": "planned",
    }
    base.update(overrides)
    return base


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


def test_covered_risk_passes(tmp_path: Path) -> None:
    project = _project(tmp_path)
    ledger = load_ledger(_write_ledger(project, [_item()]))
    report = validate_ledger(project, ledger)
    assert report.ok and report.count == 1
    assert "1 item(s)" in report.format()


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"task": ""}, "no build task"),
        ({"test": ""}, "no verification test"),
        ({"task": "docs/build-plan-missing.md#T-7"}, "task file not found"),
        ({"task": "docs/build-plan-claims-api.md#T-99"}, "task anchor #T-99 not found"),
        ({"task": "MAE-999"}, "not found in any build plan"),
        ({"test": "tests/test_missing.py"}, "test file not found"),
        (
            {"test": "tests/test_save.py::test_does_not_exist"},
            "test case 'test_does_not_exist' not found",
        ),
    ],
)
def test_orphans_and_missing_references_fail(
    tmp_path: Path, overrides: dict[str, object], needle: str
) -> None:
    project = _project(tmp_path)
    ledger = load_ledger(_write_ledger(project, [_item(**overrides)]))
    report = validate_ledger(project, ledger)
    assert not report.ok
    assert any(needle in e for e in report.errors), report.errors


def test_task_by_story_id_resolves_against_plan_and_csv(tmp_path: Path) -> None:
    project = _project(tmp_path)
    for ref in ("MAE-317", "T-7"):
        ledger = load_ledger(_write_ledger(project, [_item(task=ref)]))
        assert validate_ledger(project, ledger).ok, ref


def test_duplicate_ids_fail(tmp_path: Path) -> None:
    project = _project(tmp_path)
    ledger = load_ledger(_write_ledger(project, [_item(), _item()]))
    report = validate_ledger(project, ledger)
    assert any("duplicate id" in e for e in report.errors)


def test_waived_requires_reason(tmp_path: Path) -> None:
    project = _project(tmp_path)
    ledger = load_ledger(
        _write_ledger(project, [_item(status="waived", waiver_reason="descoped for v1 (D-9)")])
    )
    report = validate_ledger(project, ledger)
    assert report.ok and len(report.waived) == 1

    bad = load_ledger(_write_ledger(project, [_item(status="waived")]))
    assert not validate_ledger(project, bad).ok


def test_unknown_field_and_category_rejected(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write_ledger(project, [_item(category="magic")])
    with pytest.raises(LedgerError, match="unknown category"):
        load_ledger(project / DEFAULT_LEDGER_PATH)
    _write_ledger(project, [_item(taks="typo")])
    with pytest.raises(LedgerError):
        load_ledger(project / DEFAULT_LEDGER_PATH)


def test_missing_and_malformed_files_raise(tmp_path: Path) -> None:
    with pytest.raises(LedgerError, match="not found"):
        load_ledger(tmp_path / DEFAULT_LEDGER_PATH)
    bad = tmp_path / DEFAULT_LEDGER_PATH
    bad.parent.mkdir(parents=True)
    bad.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(LedgerError, match="expected a YAML mapping"):
        load_ledger(bad)


async def test_cli_exit_codes_and_no_state_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path)
    _write_ledger(project, [_item(task="")])
    code, out, _ = await _run_cli(monkeypatch, capsys, project, ["--verify-ledger"])
    assert code == 1 and "V-1: no build task" in out

    _write_ledger(project, [_item()])
    code, out, _ = await _run_cli(monkeypatch, capsys, project, ["--verify-ledger"])
    assert code == 0 and "OK" in out

    (project / DEFAULT_LEDGER_PATH).write_text("[broken", encoding="utf-8")
    code, _, err = await _run_cli(monkeypatch, capsys, project, ["--verify-ledger"])
    assert code == 2 and "Error:" in err

    (project / DEFAULT_LEDGER_PATH).unlink()
    code, _, err = await _run_cli(monkeypatch, capsys, project, ["--verify-ledger"])
    assert code == 2 and "not found" in err
    assert not (project / ".open-maestro").exists()
