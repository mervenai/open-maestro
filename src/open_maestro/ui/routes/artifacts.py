"""Milestone artifact list and diff (e2 B1.6, MAE-134; DN-e2-6).

- ``GET /api/artifacts?milestone=<epic>/<ms>``: the milestone's matched
  artifacts with status and ``+/-`` counts against the diff base.
- ``GET /api/artifacts/diff?milestone=&path=&base=``: the same files with
  their unified diff (``path``: one matched file; ``base``: ``head`` or
  ``run:<id>``, default the milestone's earliest recorded run, else HEAD).

View-only: nothing is written to the project or to git (no Submit PR, design
§5.1). A project outside git answers 200 ``{"git": false, "notice"}``
(MAE-134/AC2). ``milestones.artifact_diff`` does the work; this module maps
its exceptions to the error envelope.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from open_maestro.milestones.artifact_diff import (
    GitFailed,
    GitTimeout,
    UnknownArtifact,
    UnknownRun,
    list_artifacts,
    milestone_diff,
)
from open_maestro.milestones.models import Milestone
from open_maestro.milestones.store import (
    MilestoneNotInitialized,
    MilestoneStore,
    PlanUnreadableError,
)
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import ArtifactDiff, ArtifactList
from open_maestro.ui.routes.milestones import NOT_INITIALIZED, PLAN_UNREADABLE
from open_maestro.ui.routes.runs import UNKNOWN_RUN

router = APIRouter(prefix="/api")

UNKNOWN_MILESTONE = "unknown_milestone"
UNKNOWN_ARTIFACT = "unknown_artifact"
GIT_TIMEOUT = "git_timeout"
DIFF_FAILED = "diff_failed"
#: The whole request (every git call, the file walk, the reads) ends by then: 504.
REQUEST_TIMEOUT_S = 20.0
#: ``base``: ``head`` or ``run:<run id>`` (a ULID or any single file-name-safe id).
BASE_PATTERN = r"^(head|run:[A-Za-z0-9_.-]{1,64})$"

_MILESTONE_QUERY = Query(..., min_length=1, max_length=256, description="``<epic>/<milestone>``")
_BASE_QUERY = Query(None, pattern=BASE_PATTERN)


class _RefusalError(Exception):
    def __init__(self, response: JSONResponse) -> None:
        super().__init__(response.status_code)
        self.response = response


def _find_milestone(root: Path, ref: str) -> tuple[str, Milestone]:
    """Why/What: ``<epic>/<ms>`` (or a bare ``<ms>``, first match) -> (epic id,
    milestone) from the plan on disk, never creating one; raises ``_RefusalError``
    with 404 ``not_initialized`` / ``unknown_milestone`` or 500
    ``plan_unreadable`` (no readable plan or backup). Blocking: in a thread.
    Test: tests/test_ui_artifacts.py::test_unknown_milestone_is_404."""
    try:
        plan = MilestoneStore(root).load(create_if_missing=False)
    except MilestoneNotInitialized as exc:
        detail = "Initialise the project first."
        raise _RefusalError(
            error_response(404, NOT_INITIALIZED, detail, code=NOT_INITIALIZED)
        ) from exc
    except PlanUnreadableError as exc:
        raise _RefusalError(error_response(500, PLAN_UNREADABLE, str(exc))) from exc
    epic_id, sep, milestone_id = ref.partition("/")
    if sep:
        milestone = plan.get_milestone(epic_id, milestone_id)
        if milestone is not None:
            return epic_id, milestone
    elif (found := plan.find_milestone(ref)) is not None:
        return found[0].id, found[1]
    raise _RefusalError(
        error_response(404, UNKNOWN_MILESTONE, f"No milestone {ref!r}.", milestone=ref)
    )


_Call = Callable[[Path, str, Milestone], Awaitable[BaseModel]]


async def _serve(request: Request, milestone: str, call: _Call) -> dict[str, Any] | JSONResponse:
    """Why/What: shared body of both routes: find the milestone, run ``call``,
    map refusals to the error envelope (404 ``unknown_run`` /
    ``unknown_artifact``; 504 ``git_timeout`` for one git call past its 10 s
    or the whole request past ``REQUEST_TIMEOUT_S``, the running git child
    killed; 500 ``diff_failed`` when git cannot start or a matched file
    cannot be read). Test: tests/test_ui_artifacts.py."""
    root: Path = request.app.state.project_root
    try:
        epic_id, found = await asyncio.to_thread(_find_milestone, root, milestone)
        async with asyncio.timeout(REQUEST_TIMEOUT_S):
            result = await call(root, epic_id, found)
    except _RefusalError as refusal:
        return refusal.response
    except UnknownRun as exc:
        return error_response(404, UNKNOWN_RUN, f"No run {exc.args[0]!r}.", run_id=exc.args[0])
    except UnknownArtifact as exc:
        return error_response(
            404,
            UNKNOWN_ARTIFACT,
            f"{exc.args[0]!r} is not a matched artifact of {milestone!r}.",
            path=exc.args[0],
        )
    except GitTimeout as exc:
        return error_response(504, GIT_TIMEOUT, str(exc))
    except TimeoutError:
        detail = f"the artifact diff took longer than {REQUEST_TIMEOUT_S:g}s"
        return error_response(504, GIT_TIMEOUT, detail)
    except GitFailed as exc:
        return error_response(500, DIFF_FAILED, str(exc))
    return result.model_dump(mode="json")


@router.get("/artifacts", response_model=ArtifactList)
async def artifacts(
    request: Request, milestone: str = _MILESTONE_QUERY, base: str | None = _BASE_QUERY
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-134: the Artifacts view's file list for a milestone.
    What: ``ArtifactList`` (``milestones.artifact_diff.list_artifacts``); 404
    ``not_initialized`` / ``unknown_milestone`` / ``unknown_run``; 504
    ``git_timeout``; 500 ``diff_failed``; 200 ``git: false`` with a notice
    outside git.
    Test: tests/test_ui_artifacts.py.
    """
    return await _serve(
        request, milestone, lambda root, epic, ms: list_artifacts(root, epic, ms, base)
    )


@router.get("/artifacts/diff", response_model=ArtifactDiff)
async def artifacts_diff(
    request: Request,
    milestone: str = _MILESTONE_QUERY,
    path: str | None = Query(None, min_length=1, max_length=1024),
    base: str | None = _BASE_QUERY,
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-134/AC1: the unified diff of a milestone's changed artifacts.
    What: ``ArtifactDiff`` (``milestones.artifact_diff.milestone_diff``); as
    ``GET /api/artifacts`` plus 404 ``unknown_artifact`` when ``path`` is not
    a matched file (an allow-list: never read as a filesystem path).
    Test: tests/test_ui_artifacts.py.
    """
    return await _serve(
        request, milestone, lambda root, epic, ms: milestone_diff(root, epic, ms, base, path)
    )
