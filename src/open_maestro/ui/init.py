"""Initialise a project's milestone plan without a terminal (MAE-120)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from open_maestro.milestones.discovery import discover_milestones
from open_maestro.milestones.store import MilestoneStore
from open_maestro.ui.registry import ProjectRegistry

logger = logging.getLogger(__name__)


class InitResult(BaseModel):
    """Outcome of :func:`initialize_project`.

    Why: the console's Initialize button needs to tell "created" from "already there".
    What: project id, completion, whether a plan already existed, and the detector's
    suggestions (empty when nothing was created).
    Test: tests/test_project_init.py.
    """

    path: str
    project_id: str
    already_initialized: bool
    overall_completion: int
    suggestions: list[dict[str, Any]] = Field(default_factory=list)


def initialize_project(path: str | Path) -> InitResult:
    """Why: the REPL, CLI and console must initialise a project identically.
    What: does what ``--discover-milestones`` does (default 8-milestone plan plus detection),
    then registers the project. On an initialised project it writes nothing, not even the
    registry, and reports ``already_initialized=True``.
    Test: fresh dir -> plan + registry entry; second call -> same bytes on disk.
    """
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(str(root))

    store = MilestoneStore(root)
    if store.exists():
        plan = store.load(create_if_missing=False)
        return InitResult(
            path=str(root),
            project_id=plan.project_id,
            already_initialized=True,
            overall_completion=int(plan.summary.overall_completion),
        )

    report = discover_milestones(root)
    try:
        ProjectRegistry().upsert(root)
    except Exception:
        logger.warning("Initialised %s but could not register it", root, exc_info=True)
    return InitResult(
        path=str(root),
        project_id=report.plan.project_id,
        already_initialized=False,
        overall_completion=int(report.plan.summary.overall_completion),
        suggestions=list(report.summary["suggestions"]),
    )
