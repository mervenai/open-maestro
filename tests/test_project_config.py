"""Project governance config and playbook context interpolation (MAE-318, V2).

Why: IIC's R-18/R-19 ruling treated the prototype as a "vision artifact" while
M3 treats it as binding; agents silently picked one and shipped five of IIC's
seven bugs. ``.open-maestro/project.yaml`` pins the authority once: absent
defaults to ``binding``, invalid values are refused, and the playbook injects
``prototype_authority`` and ``common_components`` into prompts.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from open_maestro import cli
from open_maestro.milestones.playbook import get_prompts_for_milestone
from open_maestro.project_config import (
    DEFAULT_PROJECT_CONFIG_PATH,
    ProjectConfig,
    ProjectConfigError,
    load_project_config,
    save_project_config,
)


def test_absent_defaults_to_binding(tmp_path: Path) -> None:
    cfg = load_project_config(tmp_path)
    assert cfg.prototype_authority == "binding"
    assert cfg.common_components == []
    assert not (tmp_path / DEFAULT_PROJECT_CONFIG_PATH).exists()


def test_save_and_reload_vision_config(tmp_path: Path) -> None:
    save_project_config(
        tmp_path,
        ProjectConfig(
            prototype_authority="vision",
            common_components=["CoreSelect", "GridSelectRenderComponent"],
            prototype_frames="docs/prototype/",
        ),
    )
    cfg = load_project_config(tmp_path)
    assert cfg.prototype_authority == "vision"
    assert cfg.common_components == ["CoreSelect", "GridSelectRenderComponent"]
    # No leftover temp files from the atomic write.
    assert list((tmp_path / ".open-maestro").glob("*.tmp*")) == []


def test_invalid_authority_and_unknown_keys_rejected(tmp_path: Path) -> None:
    path = tmp_path / DEFAULT_PROJECT_CONFIG_PATH
    path.parent.mkdir(parents=True)
    path.write_text("prototype_authority: mood-board\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError):
        load_project_config(tmp_path)
    path.write_text("prototype_authority: binding\nextra_key: 1\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError):
        load_project_config(tmp_path)
    path.write_text("- a list\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="expected a YAML mapping"):
        load_project_config(tmp_path)


def test_playbook_injects_authority_and_components(tmp_path: Path) -> None:
    save_project_config(
        tmp_path,
        ProjectConfig(
            prototype_authority="vision",
            common_components=["CoreSelect", "SlideToggle"],
        ),
    )
    prompts = dict(
        (t.id, rendered) for t, rendered in get_prompts_for_milestone(tmp_path, "design-blueprint")
    )
    d3 = prompts["design-003"]
    assert "Prototype authority: vision." in d3
    assert "Common components: CoreSelect, SlideToggle." in d3
    assert "{prototype_authority}" not in d3

    impl = dict(
        (t.id, rendered) for t, rendered in get_prompts_for_milestone(tmp_path, "implementation")
    )
    assert "Project prototype authority: vision." in impl["impl-000"]


def test_playbook_defaults_to_binding_without_config(tmp_path: Path) -> None:
    prompts = dict(
        (t.id, rendered) for t, rendered in get_prompts_for_milestone(tmp_path, "design-blueprint")
    )
    assert "Prototype authority: binding." in prompts["design-003"]
    assert "Common components: (none listed)." in prompts["design-003"]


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


async def test_cli_project_config_and_set_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = await _run_cli(monkeypatch, capsys, tmp_path, ["--project-config"])
    assert code == 0 and "prototype_authority: binding" in out and "absent" in out

    code, out, _ = await _run_cli(
        monkeypatch, capsys, tmp_path, ["--set-prototype-authority", "vision"]
    )
    assert code == 0 and "prototype_authority: vision" in out
    assert load_project_config(tmp_path).prototype_authority == "vision"

    code, out, _ = await _run_cli(monkeypatch, capsys, tmp_path, ["--project-config"])
    assert code == 0 and "prototype_authority: vision" in out

    (tmp_path / DEFAULT_PROJECT_CONFIG_PATH).write_text("prototype_authority: bad\n")
    code, _, err = await _run_cli(monkeypatch, capsys, tmp_path, ["--project-config"])
    assert code == 2 and "Error:" in err
