"""MAE-120: the project init library (initialize_project)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
import yaml

from open_maestro import cli
from open_maestro.milestones import MilestoneStore
from open_maestro.ui.init import initialize_project
from open_maestro.ui.registry import ProjectRegistry


def _discover(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> str:
    monkeypatch.setattr(sys, "argv", ["maestro", "--discover-milestones"])
    assert asyncio.run(cli.main_async()) == 0
    return capsys.readouterr().out


def test_initialize_project_creates_plan_and_registers(tmp_path: Path) -> None:
    project = tmp_path / "acme"
    project.mkdir()
    result = initialize_project(project)
    assert result.already_initialized is False
    assert result.project_id == "acme"
    assert result.overall_completion == 0
    assert len(result.suggestions) >= 8
    assert MilestoneStore(project).exists()
    (entry,) = ProjectRegistry().list()
    assert entry.path == str(project.resolve())
    assert entry.initialized is True


def test_initialize_project_is_idempotent_and_writes_nothing(tmp_path: Path) -> None:
    project = tmp_path / "acme"
    project.mkdir()
    initialize_project(project)
    state = project / ".open-maestro"
    before = {p.name: p.read_bytes() for p in state.iterdir()}
    mtime = (state / "milestones.yaml").stat().st_mtime_ns
    registry_before = ProjectRegistry().path.read_bytes()
    again = initialize_project(project)
    assert again.already_initialized is True
    assert again.suggestions == []
    assert {p.name: p.read_bytes() for p in state.iterdir()} == before
    assert (state / "milestones.yaml").stat().st_mtime_ns == mtime
    assert ProjectRegistry().path.read_bytes() == registry_before


def test_initialize_project_matches_discover_output_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli_dir = tmp_path / "a" / "acme"
    lib_dir = tmp_path / "b" / "acme"
    cli_dir.mkdir(parents=True)
    lib_dir.mkdir(parents=True)
    monkeypatch.chdir(cli_dir)
    _discover(monkeypatch, capsys)
    initialize_project(lib_dir)

    def strip(path: Path) -> dict:
        data = yaml.safe_load((path / ".open-maestro" / "milestones.yaml").read_text())
        data.pop("last_updated", None)
        data.pop("project_path", None)
        return data

    assert strip(cli_dir) == strip(lib_dir)


def test_initialize_project_rejects_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        initialize_project(tmp_path / "nope")


def test_discover_milestones_registers_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "acme"
    project.mkdir()
    monkeypatch.chdir(project)
    _discover(monkeypatch, capsys)
    (entry,) = ProjectRegistry().list()
    assert entry.path == str(project.resolve())
    assert entry.initialized is True
