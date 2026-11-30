"""Characterization of ``maestro --discover-milestones`` (MAE-120 refactor guard)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
import yaml

from open_maestro import cli


def _discover(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> str:
    monkeypatch.setattr(sys, "argv", ["maestro", "--discover-milestones"])
    assert asyncio.run(cli.main_async()) == 0
    return capsys.readouterr().out


def test_discover_milestones_output_is_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Why: the init path is being refactored into a library; output must not move.
    What: pins stdout and the written plan for a fresh project named ``acme``.
    Test: runs the real CLI entry point in an empty directory, twice.
    """
    project = tmp_path / "acme"
    project.mkdir()
    monkeypatch.chdir(project)
    out = _discover(monkeypatch, capsys)
    header = "Project: acme\nOverall completion: 0%\n\nDetected milestone suggestions:\n"
    assert out.startswith(header)
    lines = out.splitlines()[4:]
    assert len(lines) >= 8
    assert all(line.startswith("  ") for line in lines)
    assert lines[0].startswith("  default/intake-discovery: not_started")
    plan_file = project / ".open-maestro" / "milestones.yaml"
    assert plan_file.is_file()
    plan = yaml.safe_load(plan_file.read_text())
    assert plan["project_id"] == "acme"
    assert sum(len(e["milestones"]) for e in plan["epics"]) == 8
    # A second run on the initialised project prints the same report.
    assert _discover(monkeypatch, capsys) == out
