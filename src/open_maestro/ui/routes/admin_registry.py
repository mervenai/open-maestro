"""Admin > Agents, Sources & skills, MCP and Sync now (e3 S3, MAE-293/294,
DN-e3.4, DN-e3.7, DN-e3.8, DN-e3.10).

Read-only views of what this console uses, every value through the
default-deny masking of ``ui/masking.py``: source URLs lose userinfo and
query, MCP servers are an allowlisted projection (names and counts, never an
argument, env or header value), free text is masked. Sync now is the one
write: ``POST /api/admin/sources/{kind}/{name}/sync`` (``ui/source_sync.py``).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import agent_is_read_only
from open_maestro.mcp.config import resolve_mcp_config_checked
from open_maestro.sources.config import SourceRegistry, sources_file
from open_maestro.sources.sync import GitSource
from open_maestro.timeutil import iso_z
from open_maestro.ui.auth import error_response
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.contract import (
    AdminAgents,
    AdminMcp,
    AdminSkills,
    AdminSources,
    SyncAccepted,
)
from open_maestro.ui.masking import mask_mcp_config, mask_text, mask_url
from open_maestro.ui.routes.runs import console_unavailable, in_progress_response
from open_maestro.ui.runs import RunInProgress
from open_maestro.ui.source_sync import SourceSyncer, SyncStatus

router = APIRouter(prefix="/api")

#: DN-e3.4: an agent's ``model:`` binds only when the router finds no model.
MODEL_NOTE = "Fallback only: the router picks first; used when it finds no model."
DEMO_REASON = "disabled in demo"
UNKNOWN_SOURCE = "unknown_source"
SYNC_IN_PROGRESS = "sync_in_progress"
DISABLED_IN_DEMO = "disabled_in_demo"


def _console(request: Request) -> ConsoleContext | None:
    """Why/What: the console context, None for an app built without turn
    support (the routes answer 503). Test: test_admin_gets_need_a_console."""
    return getattr(request.app.state, "console", None)


def _syncer(request: Request) -> SourceSyncer:
    """Why: one syncer per console process, created on first use (``ui/app.py``
    is S0's and is not edited). What: ``app.state.source_sync``. Test: helper."""
    syncer: SourceSyncer | None = getattr(request.app.state, "source_sync", None)
    if syncer is None:
        syncer = SourceSyncer(request.app.state.console, request.app.state.runs)
        request.app.state.source_sync = syncer
    return syncer


def _agent_row(agent: AgentDefinition) -> dict[str, Any]:
    """Why/What: one ``AdminAgent`` (description masked, DN-e3.10).
    Test: test_agents_show_origin_declared_model_and_the_fallback_note."""
    return {
        "id": agent.id,
        "name": agent.name,
        "role": agent.role,
        "description": mask_text(agent.description),
        "origin": agent.origin or None,
        "path": agent.path or None,
        "declared_model": agent.model,
        "model_note": MODEL_NOTE,
        "skills": list(agent.skills),
        "tools": list(agent.tools),
        "read_only": agent_is_read_only(agent),
    }


@router.get("/admin/agents", response_model=AdminAgents)
def admin_agents(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: Admin › Agents shows which agents this console routes to and where
    each came from (MAE-293 AC1). What: ``{agents: [AdminAgent]}`` sorted by
    id, from the live ``ctx.registry`` (so a Sync now reload shows at once);
    503 without turn support. Test: tests/test_ui_admin_registry.py."""
    console = _console(request)
    if console is None:
        return console_unavailable()
    listed = sorted(console.registry.list(), key=lambda agent: agent.id)
    return {"agents": [_agent_row(agent) for agent in listed]}


def _source_row(source: GitSource, status: SyncStatus) -> dict[str, Any]:
    """Why/What: one ``AdminSource``: the URL through ``mask_url`` (no
    userinfo or query), ``last_sync`` as UTC ``Z``, this console's last job.
    Test: test_sources_mask_the_url_and_report_last_sync."""
    return {
        "name": source.name,
        "kind": source.kind,
        "url": mask_url(source.url),
        "ref": source.ref,
        "subdir": source.subdir or None,
        "last_sync": iso_z(source.last_sync) if source.last_sync else None,
        "last_remote_head": source.last_remote_head,
        "stale": source.is_stale(),
        "checked_out": source.checked_out,
        "sync": vars(status),
    }


@router.get("/admin/sources", response_model=AdminSources)
def admin_sources(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: Admin › Sources lists ``~/.open-maestro/sources.yaml`` with each
    source's last sync (MAE-293 AC2). What: ``AdminSources``; the URL masked to
    ``scheme://host/path``; ``sync_enabled`` false on the demo; 503 without
    turn support. Test: tests/test_ui_admin_registry.py."""
    console = _console(request)
    if console is None:
        return console_unavailable()
    syncer = _syncer(request)
    registry = SourceRegistry.load()
    rows = [_source_row(s, syncer.status(s.kind, s.name)) for s in registry.sources]
    return {
        "sources": rows,
        "sync_enabled": not console.demo,
        "sync_disabled_reason": DEMO_REASON if console.demo else None,
        "deadline_seconds": syncer.deadline,
        "config_error": _file_error(sources_file(), registry.config_error),
    }


@router.get("/admin/skills", response_model=AdminSkills)
def admin_skills(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: Admin › Sources & skills lists the skills agents can embed (MAE-293
    AC2). What: ``{skills: [{id, name, tags, origin}]}`` sorted by id, as the
    loader found them (empty for an injected registry); 503 without turn
    support. Test: tests/test_ui_admin_registry.py."""
    console = _console(request)
    if console is None:
        return console_unavailable()
    skills = sorted(console.registry.skills, key=lambda skill: skill.id)
    return {
        "skills": [
            {"id": s.id, "name": s.name, "tags": list(s.tags), "origin": s.origin or None}
            for s in skills
        ]
    }


def _file_error(path: Path | None, message: str | None, line: int | None = None) -> Any:
    """What: a ``CapabilityConfigError``-shaped dict naming ``path`` (home as
    ``~``) with a fixed ``message``; None when ``message`` is None."""
    if message is None:
        return None
    return {"file": _home_relative(path), "line": line, "message": message}


def _home_relative(path: Path | None) -> str | None:
    """What: ``path`` with the home directory shown as ``~``; None for None."""
    if path is None:
        return None
    try:
        return f"~/{path.relative_to(Path.home()).as_posix()}"
    except ValueError:
        return str(path)


@router.get("/admin/mcp", response_model=AdminMcp)
def admin_mcp(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: Admin › MCP names the MCP file and its servers without any secret
    (MAE-293 AC3, DN-e3.8). What: the file as it reads now (the console's
    ``--mcp-config`` first, then the usual candidates), each server through
    ``mask_mcp_config``, and ``differs_from_running`` when the file or its
    contents differ from what the console loaded at start; never the raw file.
    503 without turn support. Test: tests/test_ui_admin_registry.py."""
    console = _console(request)
    if console is None:
        return console_unavailable()
    found = resolve_mcp_config_checked(console.mcp_config_path)
    return {
        "file": _home_relative(found.path),
        "servers": mask_mcp_config(found.config),
        "differs_from_running": found.path != console.mcp_config_path
        or found.config != console.settings.mcp_servers,
        "config_error": _file_error(found.path, found.error, found.line),
    }


@router.post("/admin/sources/{kind}/{name}/sync", status_code=202, response_model=SyncAccepted)
async def sync_now(kind: str, name: str, request: Request) -> dict[str, Any] | JSONResponse:
    """Why: Sync now updates one source and makes its agents usable without a
    restart (MAE-294). What: 202 ``{job_id, kind, name, state: "running"}``
    and the job runs in the background (``admin.sources.synced`` reports it);
    409 ``disabled_in_demo`` on the demo, 404 ``unknown_source``, 409
    ``run_in_progress`` while a run holds the slot, 409 ``sync_in_progress``
    while another sync runs; 503 without turn support.
    Test: tests/test_ui_admin_sync.py."""
    console = _console(request)
    if console is None:
        return console_unavailable()
    if console.demo:
        return error_response(409, DISABLED_IN_DEMO, "Sync now is disabled in demo.")
    if (await asyncio.to_thread(SourceRegistry.load)).get(name, kind) is None:
        return error_response(404, UNKNOWN_SOURCE, "No such source.", kind=kind[:64])
    # From here to ``start`` nothing awaits: the run and busy checks hold when the job starts.
    taken = request.app.state.runs.holder()
    if taken is not None:
        return in_progress_response(RunInProgress(*taken))
    syncer = _syncer(request)
    if syncer.busy:
        return error_response(409, SYNC_IN_PROGRESS, "A source sync is already running.")
    status = syncer.start(kind, name)
    return {"job_id": status.job_id, "kind": kind, "name": name, "state": "running"}
