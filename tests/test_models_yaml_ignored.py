"""``models.yaml`` is not read; a leftover one is named once at start-up (MAE-289, DN-e3.2).

The loader (``ModelResolver.from_file``/``load_model_config``) had no caller, so
an operator editing ``~/.open-maestro/models.yaml`` changed nothing. It is gone;
the console and the REPL warn once when such a file exists, pointing at
``capabilities.yaml``.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

import open_maestro.config as config_pkg
from open_maestro.agents.registry import AgentRegistry
from open_maestro.config import models
from open_maestro.config.models import ModelResolver, models_yaml_warning

BOGUS = "models:\n  fast: not-a-real-model\nproviders: {}\n"


def _plant(base: Path) -> Path:
    path = base / ".open-maestro" / "models.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BOGUS, encoding="utf-8")
    return path


def test_the_loader_is_gone() -> None:
    """Why: MAE-289 AC1. What: neither name exists in the package or its export."""
    assert not hasattr(models, "load_model_config")
    assert not hasattr(ModelResolver, "from_file")
    assert "load_model_config" not in config_pkg.__all__
    assert not hasattr(config_pkg, "load_model_config")


def test_no_file_no_warning(tmp_path: Path) -> None:
    assert models_yaml_warning(tmp_path / "project", home=tmp_path / "home") is None


@pytest.mark.parametrize("where", ["home", "project"])
def test_one_file_is_named_with_capabilities_yaml(tmp_path: Path, where: str) -> None:
    planted = _plant(tmp_path / where)
    message = models_yaml_warning(tmp_path / "project", home=tmp_path / "home")
    assert message is not None
    assert str(planted) in message
    assert "capabilities.yaml" in message


def test_both_files_make_one_warning(tmp_path: Path) -> None:
    home, project = _plant(tmp_path / "home"), _plant(tmp_path / "project")
    message = models_yaml_warning(tmp_path / "project", home=tmp_path / "home")
    assert message is not None
    assert str(home) in message and str(project) in message


def test_a_planted_file_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: AC2 "nothing is loaded". What: alias resolution is the same with
    a home and a project ``models.yaml`` naming a bogus model."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    before = ModelResolver().resolve("fast", "claude-cli")
    _plant(tmp_path / "home")
    _plant(tmp_path)
    assert ModelResolver().resolve("fast", "claude-cli") == before
    assert before != "not-a-real-model"


async def test_console_start_warns_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from ui_console_support import init_project

    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.cli import _build_parser
    from open_maestro.ui.bootstrap import build_console_context

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    init_project(tmp_path)
    planted = _plant(tmp_path)
    registry = AgentRegistry({"a": AgentDefinition(id="a", name="A", role="r")})
    args = _build_parser().parse_args(["--ui", "--skip-sync", "--no-memory"])
    with caplog.at_level(logging.WARNING, logger="open_maestro.ui.bootstrap"):
        await build_console_context(args, tmp_path, registry=registry)
    hits = [r for r in caplog.records if "models.yaml" in r.getMessage()]
    assert len(hits) == 1
    assert str(planted) in hits[0].getMessage()


async def test_repl_start_warns_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from open_maestro import interactive
    from open_maestro.cli import _build_parser

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(interactive, "_HISTORY_FILE", home / "interactive_history")
    # Stop right after start-up: no agents -> exit 1.
    monkeypatch.setattr(
        interactive.AgentLoader, "load_tiered_dirs", staticmethod(lambda *a, **k: AgentRegistry())
    )
    planted = _plant(home)
    args = _build_parser().parse_args(["--interactive", "--skip-sync", "--no-memory"])
    assert await interactive.run_interactive(args) == 1
    err = capsys.readouterr().err
    assert err.count("models.yaml is no longer read") == 1
    assert str(planted) in err
