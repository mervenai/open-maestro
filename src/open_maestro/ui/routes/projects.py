"""``/api/projects``: the Projects picker (MAE-119; design §7.3, §7.11).

One project per process: ``open`` hands the browser to that project's own
console, reusing a live one from ``ui-servers.yaml`` or spawning
``maestro --ui --no-browser --ui-port 0`` in the project directory.

OQ-e1-2 (open): a reused console's token is not known here (``ui-servers.yaml``
stores no token), so ``mode: "existing"`` returns the bare URL. It works when the
browser already holds that console's session cookie; a fresh browser context needs
that console's own launch URL, and launch tokens are single-use (#45), so once it
has been redeemed the remedy is to stop that console and open the project again.
A spawned console's URL carries its fresh, unredeemed token.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from open_maestro.ui.auth import error_response
from open_maestro.ui.consoles import LiveServer, SpawnError, live_servers, spawn_console
from open_maestro.ui.registry import ProjectEntry, ProjectRegistry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

UNKNOWN_PROJECT = "unknown_project"
PROJECT_MISSING = "project_missing"
SPAWN_FAILED = "spawn_failed"
SPAWN_TIMEOUT = "spawn_timeout"


class ProjectItem(ProjectEntry):
    """A registry entry plus the console serving it right now, if any."""

    live: LiveServer | None = None


class ProjectList(BaseModel):
    """``GET /api/projects`` body."""

    projects: list[ProjectItem]


class PinRequest(BaseModel):
    """``POST /api/projects/{id}/pin`` body."""

    pinned: bool


class OpenResult(BaseModel):
    """``POST /api/projects/{id}/open`` body: where to send the browser."""

    url: str
    mode: Literal["existing", "spawned"]
    port: int
    pid: int


def _find(project_id: str) -> ProjectEntry | None:
    """What: the registry entry with ``project_id`` (computed fields filled), or None."""
    return next((e for e in ProjectRegistry().list() if e.id == project_id), None)


def _unknown(project_id: str) -> JSONResponse:
    """What: the 404 for an id that is not in the registry."""
    return error_response(404, UNKNOWN_PROJECT, f"No registered project with id {project_id!r}.")


@router.get("/projects")
def list_projects() -> ProjectList:
    """Why: the picker lists every project the operator has used, with progress.
    What: registry entries (pinned first, then newest) plus ``live: {port, pid}``
    when a console with a live pid serves that path, else null.
    Test: two registered projects, one deleted -> ``missing`` True for it.
    """
    live = live_servers()
    return ProjectList(
        projects=[
            ProjectItem(**e.model_dump(), live=live.get(e.path)) for e in ProjectRegistry().list()
        ]
    )


@router.post("/projects/{project_id}/pin", response_model=None)
def pin_project(project_id: str, body: PinRequest) -> ProjectItem | JSONResponse:
    """Why: favourites sort first in the picker.
    What: sets ``pinned`` and returns the updated entry; 404 ``unknown_project``.
    Test: pin one of two projects -> it is listed first.
    """
    if not ProjectRegistry().pin(project_id, body.pinned):
        return _unknown(project_id)
    entry = _find(project_id)
    if entry is None:  # removed between the two calls
        return _unknown(project_id)
    return ProjectItem(**entry.model_dump(), live=live_servers().get(entry.path))


@router.post("/projects/{project_id}/open", response_model=None)
async def open_project(project_id: str, request: Request) -> OpenResult | JSONResponse:
    """Why: open another project's console without a terminal (MAE-119 AC 2).
    What: ``existing`` with ``http://127.0.0.1:<port>/`` when a live console serves
    the path (no token: see the module docstring, OQ-e1-2); otherwise spawns one and
    returns its URL with the token (``spawned``). Opens are serialised per process so
    a double click cannot start two consoles. Errors: 404 ``unknown_project``, 409
    ``project_missing`` (directory gone), 502 ``spawn_failed``, 504 ``spawn_timeout``
    (both with ``log_tail``).
    Test: tests/test_ui_projects.py (live entry, patched Popen, timeout).
    """
    lock: asyncio.Lock = request.app.state.projects_open_lock
    async with lock:
        entry = _find(project_id)
        if entry is None:
            return _unknown(project_id)
        path = Path(entry.path)
        if not path.is_dir():
            return error_response(409, PROJECT_MISSING, f"{path} no longer exists.", path=str(path))
        live = live_servers().get(entry.path)
        if live is not None:
            result = OpenResult(
                url=f"http://127.0.0.1:{live.port}/", mode="existing", port=live.port, pid=live.pid
            )
        else:
            try:
                spawned = await spawn_console(path, entry.id)
            except SpawnError as exc:
                status, code = (504, SPAWN_TIMEOUT) if exc.timed_out else (502, SPAWN_FAILED)
                return error_response(status, code, str(exc), log_tail=exc.log_tail)
            result = OpenResult(url=spawned.url, mode="spawned", port=spawned.port, pid=spawned.pid)
    try:
        ProjectRegistry().upsert(path)  # opening counts as using it (last_opened)
    except Exception:
        logger.debug("Registry upsert after open failed for %s", path, exc_info=True)
    return result
