"""YAML-backed persistence for milestone plans."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from open_maestro.milestones.models import MilestonePlan
from open_maestro.milestones.templates import default_software_template
from open_maestro.project_state import ensure_state_gitignore

logger = logging.getLogger(__name__)


def _normalize_project_id(name: str) -> str:
    """Convert a folder name to a valid milestone project_id."""
    normalized = name.lower()
    # Replace spaces and dots with hyphens; keep alphanumerics, hyphens, underscores.
    import re

    normalized = re.sub(r"[^a-z0-9_-]+", "-", normalized)
    normalized = re.sub(r"-+", "-", normalized).strip("-")
    return normalized or "project"


def _normalize_legacy_milestones(raw: dict[str, Any]) -> dict[str, Any]:
    """Coerce hand-edited or agent-written YAML into schema v2.0 shape.

    Early milestone files stored artifacts and blockers as plain strings. The
    Pydantic models require ``Artifact`` and ``Blocker`` objects, so this
    normalizer converts strings into the minimal valid dicts before validation.
    The stored ``summary`` is recomputed on load, so it is dropped.
    """
    raw = dict(raw)
    raw.pop("summary", None)

    status_aliases = {
        "complete": "completed",
        "done": "completed",
        "in-progress": "in_progress",
        "not-started": "not_started",
    }

    def _normalize_status(value: Any) -> Any:
        if isinstance(value, str):
            return status_aliases.get(value.lower(), value)
        return value

    for epic in raw.get("epics", []):
        if "status" in epic:
            epic["status"] = _normalize_status(epic["status"])
        epic_id = epic.get("id", "unknown")
        for milestone in epic.get("milestones", []):
            milestone_id = milestone.get("id", "unknown")
            if "status" in milestone:
                milestone["status"] = _normalize_status(milestone["status"])
            artifacts = milestone.get("artifacts", [])
            normalized_artifacts: list[dict[str, Any]] = []
            for artifact in artifacts:
                if isinstance(artifact, str):
                    normalized_artifacts.append(
                        {"path": artifact, "required": True, "detected": False}
                    )
                elif isinstance(artifact, dict):
                    normalized_artifacts.append(artifact)
            milestone["artifacts"] = normalized_artifacts

            blockers = milestone.get("blockers", [])
            normalized_blockers: list[dict[str, Any]] = []
            for blocker in blockers:
                if isinstance(blocker, str):
                    normalized_blockers.append(
                        {
                            "description": blocker,
                            "epic_id": epic_id,
                            "milestone_id": milestone_id,
                        }
                    )
                elif isinstance(blocker, dict):
                    normalized_blockers.append(blocker)
            milestone["blockers"] = normalized_blockers

    return raw


class MilestoneNotInitialized(FileNotFoundError):  # noqa: N818 -- name fixed by MAE-115 spec
    """No milestone plan exists and the caller asked not to create one.

    Why: read-only consumers (MCP read tools, dashboard/API GETs) must tell
    "not initialised" apart from "empty plan" without writing to disk.
    What: raised by ``MilestoneStore.load(create_if_missing=False)``; a
    ``FileNotFoundError`` so generic missing-file handlers still catch it.
    Test: load(create_if_missing=False) on an empty tmp dir raises this and
    leaves the dir empty.
    """


class MilestoneStore:
    """Load and save milestone plans to ``.open-maestro/milestones.yaml``."""

    FILENAME = "milestones.yaml"

    def __init__(self, project_path: str | Path):
        self.project_path = Path(project_path)
        self.open_maestro_dir = self.project_path / ".open-maestro"
        self.file_path = self.open_maestro_dir / self.FILENAME

    def exists(self) -> bool:
        """Return True if a milestone plan already exists for this project."""
        return self.file_path.exists()

    def load(self, *, create_if_missing: bool = True) -> MilestonePlan:
        """Load the milestone plan from disk.

        If no plan exists and ``create_if_missing`` is True (the default),
        initialize one from the default software template and save it. With
        ``create_if_missing=False`` nothing is written and
        :class:`MilestoneNotInitialized` is raised instead (MAE-115).
        """
        if not self.exists():
            if not create_if_missing:
                raise MilestoneNotInitialized(f"No milestone plan at {self.file_path}")
            logger.info("No milestone plan found; creating default template at %s", self.file_path)
            plan = default_software_template(
                project_id=_normalize_project_id(self.project_path.name),
                project_path=str(self.project_path),
            )
            ensure_state_gitignore(self.open_maestro_dir)  # MAE-168 (S-05)
            self.save(plan)
            return plan

        try:
            raw = yaml.safe_load(self.file_path.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            raise RuntimeError(
                f"Failed to load milestone plan from {self.file_path}: {exc}"
            ) from exc

        schema_version = str(raw.get("schema_version", "1.0"))
        if schema_version != "2.0" or "milestones" in raw:
            raise RuntimeError(
                f"Old milestone schema ({schema_version}) detected in {self.file_path}. "
                "Run `maestro --sync-milestones` to regenerate from Merven, "
                "or delete the file to create a fresh schema v2.0 plan."
            )

        raw = _normalize_legacy_milestones(raw)
        return MilestonePlan(**raw)

    def save(self, plan: MilestonePlan) -> None:
        """Save the milestone plan to disk."""
        self.open_maestro_dir.mkdir(parents=True, exist_ok=True)
        plan.last_updated = datetime.now()
        plan.schema_version = "2.0"
        data = plan.to_dict()
        try:
            self.file_path.write_text(
                yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
        except Exception as exc:
            raise RuntimeError(f"Failed to save milestone plan to {self.file_path}: {exc}") from exc

    def update(self, plan: MilestonePlan, *, auto_populate: bool = True) -> None:
        """Recompute summary, auto-populate work epics if ready, and save.

        ``auto_populate=False`` (the console API, MAE-205) only recomputes and
        saves: no ``docs/intake/epics.md``, no work epics, no ``dashboard.html``.
        """
        added = False
        if auto_populate:
            from open_maestro.milestones.auto_populate import (
                maybe_create_epics_doc,
                maybe_populate_work_epics,
            )

            maybe_create_epics_doc(plan, self.project_path)
            added, _ = maybe_populate_work_epics(plan, self.project_path)
        plan._recompute_summary()  # noqa: SLF001
        self.save(plan)

        if added:
            from open_maestro.milestones.auto_populate import maybe_export_dashboard

            maybe_export_dashboard(plan, self.project_path)

    def export_dashboard(self, plan: MilestonePlan) -> dict[str, Any]:
        """Return a client-safe dashboard projection."""
        from open_maestro.milestones.dashboard import _milestone_summary

        return {
            "project_id": plan.project_id,
            "project_name": plan.project_name or plan.project_id.replace("-", " ").title(),
            "overall_completion": plan.summary.overall_completion,
            "current_milestone": plan.summary.current_milestone_ids,
            "active_blockers": [
                {
                    "epic": b.epic_id,
                    "milestone": b.milestone_id,
                    "description": b.description,
                }
                for b in plan.summary.active_blockers
            ],
            "epics": [
                {
                    "id": epic.id,
                    "name": epic.name,
                    "completion": epic.completion(),
                    "milestones": [
                        {
                            "id": m.id,
                            "name": m.name,
                            "status": m.status.value,
                            "completion": m.completion(),
                            "summary": _milestone_summary(m),
                        }
                        for m in sorted(epic.milestones, key=lambda x: x.order)
                    ],
                }
                for epic in sorted(plan.epics, key=lambda x: x.order)
            ],
        }
