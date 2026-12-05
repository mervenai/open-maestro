"""maestro MCP server — out-of-band milestone state, enforced in code.

Any MCP-capable agent (Claude Code, Kimi, ...) can record project progress —
client answers, resolved risks, status flips — through these tools instead of
hand-editing ``.open-maestro/milestones.yaml``. Writes go through
:mod:`open_maestro.milestones.mutations`, so the drift guard, summary
recomputation, and one-line-delta discipline hold regardless of which agent
performed them, and every mutation also stores a dated memory so the narrative
advances with the state.

Run ``maestro --mcp-serve`` (stdio, blocks) or wire it into a project's
``.mcp.json`` via ``maestro --mcp-init``.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from open_maestro.mcp import MCP_INSTALL_HINT, MCPNotInstalledError, MCPVersionError

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as exc:
    try:
        import mcp as _mcp_pkg
    except ImportError:  # the optional [mcp] extra is not installed
        raise MCPNotInstalledError(MCP_INSTALL_HINT) from exc
    # mcp is present but lacks fastmcp: an unsupported major (2.x renamed it).
    _found = getattr(_mcp_pkg, "__version__", None)
    if _found is None:
        from importlib.metadata import PackageNotFoundError, version

        try:
            _found = version("mcp")
        except PackageNotFoundError:
            _found = "unknown"
    raise MCPVersionError(
        f"open-maestro requires mcp 1.x (found {_found}); "
        "install with: pip install 'open-maestro[mcp]'"
    ) from exc

from open_maestro.memory import create_memory_client
from open_maestro.milestones import mutations
from open_maestro.milestones.store import PlanUnreadableError

logger = logging.getLogger(__name__)

mcp = FastMCP("maestro")

#: Leading token of every tool's reply when the project has no plan (MAE-115, MAE-149).
NOT_INITIALIZED = "not_initialized:"

#: Leading token of a tool's reply when the plan file cannot be read (MAE-228).
PLAN_UNREADABLE = "plan_unreadable:"


def _project_root() -> Path:
    """The project the server operates on.

    MCP hosts start stdio servers in the project root; MAESTRO_PROJECT_ROOT
    overrides for hosts that do not.
    """
    return Path(os.environ.get("MAESTRO_PROJECT_ROOT", os.getcwd()))


async def _record_memory(root: Path, content: str) -> None:
    """Store the mutation's narrative line; never fail the mutation on this."""
    try:
        client = create_memory_client(str(root))
        if client is None:
            logger.info("maestro-mcp: memory backend not available")
            return
    except Exception as exc:
        logger.info("maestro-mcp: memory not recorded (%s)", exc)
        return
    try:
        if not client.is_initialized():
            return  # do not bootstrap a memory DB from a state write
        await client.store(content, memory_type="maestro-mcp")
    except Exception as exc:
        logger.warning("maestro-mcp: memory store failed: %s", exc)


def _not_initialized(exc: mutations.NoPlanError) -> str:
    """Why: every milestone tool must report a missing plan as a normal, parseable reply.
    What: ``"not_initialized: <NoPlanError message>"``; nothing is written.
    Test: call get_state on an empty project; reply starts with NOT_INITIALIZED.
    """
    return f"{NOT_INITIALIZED} {exc}"


def _plan_unreadable(exc: PlanUnreadableError) -> str:
    """Why: MAE-228 review: an unreadable plan raised out of the edit tools
    (and out of the read tools without a backup) as an MCP error; like a
    missing plan it is a normal, parseable reply.
    What: ``"plan_unreadable: <detail>"`` plus the restore hint; nothing is
    written.
    Test: add_blocker on a plan whose blocker lacks ``description`` -> a reply
    starting with PLAN_UNREADABLE that names ``description``.
    """
    return (
        f"{PLAN_UNREADABLE} {exc.detail} ({exc.path}). Nothing was changed; fix the file "
        "or restore the last good plan (console: Restore last good plan)."
    )


@mcp.tool()
async def get_state() -> str:
    """Compact project summary: per-epic milestone statuses, current/next
    milestones, and active blockers. Cheaper than reading milestones.yaml.
    Replies `not_initialized: ...` when the project has no milestone plan."""
    try:
        # Read-only tool: the last good plan if the file is unreadable (MAE-228).
        session = mutations.open_session(_project_root(), fallback=True)
    except mutations.NoPlanError as exc:
        return _not_initialized(exc)
    except PlanUnreadableError as exc:
        return _plan_unreadable(exc)
    return mutations.compact_state(session)


@mcp.tool()
async def list_blockers(active_only: bool = True) -> str:
    """List blockers. Defaults to active only; pass active_only=False for the
    full history including resolved ones. Replies `not_initialized: ...` when
    the project has no milestone plan."""
    try:
        # Read-only tool: the last good plan if the file is unreadable (MAE-228).
        session = mutations.open_session(_project_root(), fallback=True)
    except mutations.NoPlanError as exc:
        return _not_initialized(exc)
    except PlanUnreadableError as exc:
        return _plan_unreadable(exc)
    rows: list[str] = []
    for epic in session.plan.epics:
        for milestone in epic.milestones:
            for blocker in milestone.blockers:
                if active_only and blocker.resolved_at is not None:
                    continue
                state = (
                    "active"
                    if blocker.resolved_at is None
                    else f"resolved {blocker.resolved_at.astimezone().date().isoformat()}"
                )
                rows.append(
                    f"- [{state}] {blocker.id} [{epic.id}/{milestone.id}] {blocker.description}"
                )
    if not rows:
        return "No blockers recorded." if not active_only else "No active blockers."
    return "\n".join(rows)


@mcp.tool()
async def add_blocker(epic_id: str, milestone_id: str, description: str) -> str:
    """Record a new active blocker on a milestone. Keep description to one
    line (what blocks, who owns the next step, doc pointer); details belong in
    the decision register or design-decisions doc, not here. Replies
    `not_initialized: ...` (not an error) and writes nothing when the project
    has no milestone plan."""
    root = _project_root()
    try:
        session = mutations.open_session(root)
    except mutations.NoPlanError as exc:
        return _not_initialized(exc)
    except PlanUnreadableError as exc:
        return _plan_unreadable(exc)
    result = mutations.add_blocker(session, epic_id, milestone_id, description)
    mutations.commit(session)
    await _record_memory(root, result["memory"])
    return (
        f"Blocker {result['blocker_id']} recorded on {result['location']}. "
        "Dashboard Active Blockers now includes it."
    )


@mcp.tool()
async def resolve_blocker(
    blocker_id: str,
    resolution: str,
    date: str | None = None,
) -> str:
    """Mark a blocker resolved. `resolution` is a dated one-liner appended to
    the blocker's description (verdict + decision source); the full analysis
    stays in the register/design-decisions doc. `date` is ISO (default today).
    The blocker drops off the dashboard once resolved. Replies
    `not_initialized: ...` (not an error) and writes nothing when the project
    has no milestone plan."""
    root = _project_root()
    try:
        session = mutations.open_session(root)
    except mutations.NoPlanError as exc:
        return _not_initialized(exc)
    except PlanUnreadableError as exc:
        return _plan_unreadable(exc)
    result = mutations.resolve_blocker(session, blocker_id, resolution, date)
    mutations.commit(session)
    await _record_memory(root, result["memory"])
    return (
        f"Blocker {result['blocker_id']} on {result['location']} resolved {result['resolved_at']}."
    )


@mcp.tool()
async def set_milestone_status(
    epic_id: str,
    milestone_id: str,
    status: str,
    note: str | None = None,
) -> str:
    """Flip a milestone status (not_started|in_progress|blocked|completed|skipped).
    Optional `note` is appended to the milestone notes as a dated one-liner.
    Replies `not_initialized: ...` (not an error) and writes nothing when the
    project has no milestone plan."""
    root = _project_root()
    try:
        session = mutations.open_session(root)
    except mutations.NoPlanError as exc:
        return _not_initialized(exc)
    except PlanUnreadableError as exc:
        return _plan_unreadable(exc)
    result = mutations.set_milestone_status(session, epic_id, milestone_id, status, note)
    mutations.commit(session)
    await _record_memory(root, result["memory"])
    return (
        f"Milestone {result['epic']}/{result['milestone']}: "
        f"{result['old_status']} -> {result['status']}."
    )


@mcp.tool()
async def add_milestone_note(epic_id: str, milestone_id: str, text: str) -> str:
    """Append a dated one-line note to a milestone (version bumps, gates
    closed/opened, provenance), with a doc pointer; narrative belongs in the
    decision register or design-decisions doc. Use this instead of editing
    .open-maestro/milestones.yaml. Replies `not_initialized: ...` (not an
    error) and writes nothing when the project has no milestone plan."""
    root = _project_root()
    try:
        session = mutations.open_session(root)
    except mutations.NoPlanError as exc:
        return _not_initialized(exc)
    except PlanUnreadableError as exc:
        return _plan_unreadable(exc)
    result = mutations.add_milestone_note(session, epic_id, milestone_id, text)
    mutations.commit(session)
    await _record_memory(root, result["memory"])
    return f"Note added to {result['epic']}/{result['milestone']} ({result['day']})."


@mcp.tool()
async def add_epic(
    epic_id: str,
    name: str,
    order: int | None = None,
    skip_intake: bool = True,
) -> str:
    """Add a work epic scaffolded with the 8 standard lifecycle milestones.
    `epic_id` must match ^[a-z0-9_-]+$ and be unique; `order` defaults to
    max(existing)+1 and must not collide with another epic. With skip_intake
    (default) the project-wide intake-discovery/execution-planning copies start
    skipped (reactivate with set_milestone_status). Errors name the cause:
    invalid or duplicate id/order, or the plan changed on disk (retry). Replies
    `not_initialized: ...` (not an error) and writes nothing when the project
    has no milestone plan."""
    root = _project_root()
    try:
        session = mutations.open_session(root)
    except mutations.NoPlanError as exc:
        return _not_initialized(exc)
    except PlanUnreadableError as exc:
        return _plan_unreadable(exc)
    result = mutations.add_epic(session, epic_id, name, order=order, skip_intake=skip_intake)
    mutations.commit(session)
    await _record_memory(root, result["memory"])
    milestones = " ".join(f"{m['id']}({m['status']})" for m in result["milestones"])
    return (
        f"Epic {result['epic']} ('{result['name']}') added at order {result['order']}: "
        f"{milestones}."
    )


def run_stdio() -> None:
    """Serve the tools over stdio (invoked by `maestro --mcp-serve`)."""
    mcp.run(transport="stdio")
