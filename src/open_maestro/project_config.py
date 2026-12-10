"""Project governance config: ``.open-maestro/project.yaml`` (Pre-demo V2, MAE-318).

Why: IIC's R-18/R-19 ruling treated the prototype as a "vision artifact" while
M3 treats it as the binding spec; agents silently picked one interpretation and
shipped five of IIC's seven bugs. Recording ``prototype_authority`` once makes
the playbook prompts and gates agree. Missing files default to ``binding``.
Written by Python (``maestro --set-prototype-authority``), never by agent steps.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from open_maestro.fsutil import atomic_write_text
from open_maestro.project_state import STATE_DIRNAME, ensure_state_gitignore

DEFAULT_PROJECT_CONFIG_PATH = Path(STATE_DIRNAME) / "project.yaml"


class ProjectConfigError(ValueError):
    """Raised when ``.open-maestro/project.yaml`` is present but invalid."""


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    version: int = 1
    prototype_authority: Literal["binding", "vision"] = "binding"
    common_components: list[str] = Field(default_factory=list)
    prototype_frames: str = ""


def load_project_config(project_path: Path) -> ProjectConfig:
    """Read ``.open-maestro/project.yaml``; defaults to ``binding`` when absent."""
    path = project_path / DEFAULT_PROJECT_CONFIG_PATH
    if not path.is_file():
        return ProjectConfig()
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ProjectConfigError(f"cannot read {path}: {exc}") from exc
    if raw is None:
        return ProjectConfig()
    if not isinstance(raw, dict):
        raise ProjectConfigError(f"{path}: expected a YAML mapping")
    try:
        return ProjectConfig.model_validate(raw)
    except ValidationError as exc:
        raise ProjectConfigError(f"{path}: {exc}") from exc


def save_project_config(project_path: Path, config: ProjectConfig) -> Path:
    """Write the config atomically under ``.open-maestro/`` (git-ignored)."""
    state_dir = project_path / STATE_DIRNAME
    ensure_state_gitignore(state_dir)
    path = project_path / DEFAULT_PROJECT_CONFIG_PATH
    atomic_write_text(path, yaml.safe_dump(config.model_dump(), sort_keys=False))
    return path


def format_project_config(project_path: Path, config: ProjectConfig) -> str:
    source = project_path / DEFAULT_PROJECT_CONFIG_PATH
    origin = str(source) if source.is_file() else f"{source} (absent — defaults)"
    components = ", ".join(config.common_components) or "(none listed)"
    return (
        f"prototype_authority: {config.prototype_authority}\n"
        f"common_components: {components}\n"
        f"prototype_frames: {config.prototype_frames or '(none listed)'}\n"
        f"source: {origin}"
    )
