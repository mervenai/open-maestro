"""Console start-up: the collaborators a turn needs, built once (design §7.1).

:func:`build_console_context` mirrors the start of ``interactive.run_interactive``
(source sync, tiered agent registry, session store, project memory, search,
context budget, event bus, ``TurnSettings``) for ``maestro --ui``. The REPL keeps
its own start-up code unchanged; the only shared piece is
``interactive._resolve_agent_tiers`` (a pure lookup), so the REPL golden is not
affected. Differences from the REPL, all deliberate:

- warnings go to the log, not stdout (the console has no terminal UI);
- ``--no-memory`` skips creating the memory client altogether (the REPL creates
  it and only drops it per turn), so a ``--ui --no-memory`` start never touches
  the memory backend;
- no progress indicator, ``--stream`` printer or resumed session: the browser
  is the renderer, and a restarted console starts a fresh conversation
  (build plan §3.4, OQ-e1-6).

Everything blocking (source sync, memory initialisation) happens here, before
uvicorn starts serving (DN-7).
"""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from open_maestro.agents.loader import AgentLoader
from open_maestro.agents.registry import AgentRegistry
from open_maestro.config.models import models_yaml_warning
from open_maestro.context.budget import ContextBudget
from open_maestro.events.bus import EventBus
from open_maestro.memory import MemoryClient, create_memory_client
from open_maestro.search.vector_client import VectorSearchClient
from open_maestro.session.store import SessionStore
from open_maestro.sources.config import SourceRegistry
from open_maestro.sources.sync import sync_source
from open_maestro.turns.critic_gates import critic_blocking_from_env
from open_maestro.turns.lock import RunLock
from open_maestro.turns.models import TurnSettings
from open_maestro.turns.records import RunRecordStore
from open_maestro.ui.console_settings import SOURCE_NONE, SettingsSource, initial_default
from open_maestro.ui.source_sync import make_reload_agents

logger = logging.getLogger(__name__)


class NoAgentsError(RuntimeError):
    """Why/What: the console cannot route a turn without agent definitions;
    ``maestro --ui`` prints this and exits 1 (as the REPL does).
    Test: an empty agents tier raises it from build_console_context."""


@dataclass
class ConsoleContext:
    """Why: one place holding what every console turn needs, built at ``--ui`` start.
    What: project root, ``TurnSettings``, the collaborators ``TurnService`` takes,
    and the request defaults that come from CLI flags (``--runtime``, ``--model``,
    ``--agent``) for runs whose body leaves them unset. ``demo`` (``--demo``,
    MAE-130) pins every turn to the scripted runtime and shows the Demo banner.
    e3 Admin (S0 adds them, plan §3.2): ``console_settings_source`` says where
    ``default_model`` came from (S1), ``reload_agents`` rebuilds ``registry``
    after a source sync (S3; None when the context was built by hand) and
    ``mcp_config_path`` names the MCP file loaded into ``settings`` (S3).
    Test: ConsoleContext(root, TurnSettings(), registry) has a SessionStore,
    a ContextBudget and the EventBus singleton by default.
    """

    project_root: Path
    settings: TurnSettings
    registry: AgentRegistry
    memory: MemoryClient | None = None
    session_store: SessionStore = field(default_factory=SessionStore)
    search: VectorSearchClient | None = None
    budget: ContextBudget = field(default_factory=ContextBudget)
    bus: EventBus = field(default_factory=EventBus)
    default_runtime: str | None = None
    default_model: str | None = None
    default_agent: str | None = None
    # ``--chain/--no-chain`` (None = not given: Launch/Ask chain unless read-only, MAE-201).
    default_chain: bool | None = None
    demo: bool = False
    # e3 Admin: defaulted here, filled by build_console_context.
    console_settings_source: SettingsSource = SOURCE_NONE
    reload_agents: Callable[[], AgentRegistry] | None = None
    mcp_config_path: Path | None = None


def _sync_sources(registry: SourceRegistry, *, force: bool) -> None:
    """Why: same source refresh as the REPL, but logged instead of printed.
    What: syncs every source (failures logged), then saves the registry.
    Test: a failing source logs a warning and the others still sync."""
    for source in registry.sources:
        try:
            sync_source(source, force=force)
        except Exception as exc:
            logger.warning("failed to sync source '%s': %s", source.name, exc)
    registry.save()


def load_agent_registry(args: argparse.Namespace) -> AgentRegistry:
    """Why: the console routes turns through the same tiered agents as the REPL.
    What: source sync unless ``--skip-sync``, then project, user and bundled
    agent tiers (``interactive._resolve_agent_tiers``) with source agents/skills.
    Test: with --skip-sync and a fixture --agents-dir, the fixture agents load.
    """
    from open_maestro.interactive import _resolve_agent_tiers

    sources = SourceRegistry.load()
    if not getattr(args, "skip_sync", False):
        _sync_sources(sources, force=bool(getattr(args, "sync_sources", False)))
    project_dir, user_dir, bundled_dir = _resolve_agent_tiers(getattr(args, "agents_dir", None))
    return AgentLoader.load_tiered_dirs(
        project_dir,
        user_dir,
        bundled_dir,
        project_skills_dir=getattr(args, "skills_dir", None),
        agent_sources=sources.list("agents"),
        skill_sources=sources.list("skills"),
    )


async def open_memory(project_root: Path, *, disabled: bool) -> MemoryClient | None:
    """Why: memory must never block or break console start-up (R-7).
    What: None when ``disabled``; otherwise the project memory client after
    ``ensure_initialized`` (None when unavailable), as the REPL does.
    Test: open_memory(root, disabled=True) is None without importing a backend.
    """
    if disabled:
        return None
    memory = create_memory_client(project_root=str(project_root))
    if memory is None:
        if os.environ.get("MAESTRO_MEMORY_BACKEND", "").lower() not in {"", "none"}:
            logger.warning("requested memory backend is not installed")
        return None
    try:
        if not await memory.ensure_initialized():
            logger.warning("Project memory could not be initialized for %s", project_root)
    except Exception as exc:
        logger.warning("memory backend unavailable: %s", exc)
        return None
    return memory


def recover_orphaned_runs(project_root: Path) -> list[str]:
    """Why: MAE-192 (OQ-e2.1-4: console start only): a run whose process died
    must not read "running" in the console that starts next.
    What: ``RunRecordStore.recover_orphans`` for the project's run lock;
    returns the recovered run ids. Never raises: a failure is logged and the
    console starts anyway.
    Test: tests/test_run_recovery.py::test_console_start_recovers_the_orphan.
    """
    try:
        records = RunRecordStore(project_root).recover_orphans(RunLock(project_root))
    except Exception as exc:
        logger.warning("Could not recover orphaned runs in %s: %s", project_root, exc)
        return []
    return [r.id for r in records]


def _arg(args: argparse.Namespace, name: str, default: Any = None) -> Any:
    return getattr(args, name, default)


async def build_console_context(
    args: argparse.Namespace, project_root: Path, *, registry: AgentRegistry | None = None
) -> ConsoleContext:
    """Why: ``maestro --ui`` builds its turn collaborators once (MAE-121/123).
    What: a :class:`ConsoleContext` from parsed CLI ``args`` (see module
    docstring); ``registry`` overrides agent loading (tests). Raises
    :class:`NoAgentsError` when no agent definitions are found.
    Test: tests/test_ui_runs.py builds one with --skip-sync --no-memory.
    """
    from open_maestro.mcp.config import resolve_mcp_config

    if ignored := models_yaml_warning(project_root):
        logger.warning(ignored)
    agents = registry if registry is not None else load_agent_registry(args)
    if not agents.list():
        raise NoAgentsError("No agent definitions found.")
    session_dir = _arg(args, "session_dir")
    no_memory = bool(_arg(args, "no_memory", False))
    recover_orphaned_runs(project_root)
    default_model, settings_source = initial_default(args, project_root)
    mcp_path, mcp_servers = resolve_mcp_config(_arg(args, "mcp_config"))
    return ConsoleContext(
        project_root=project_root,
        settings=TurnSettings.from_args(
            args,
            mcp_servers=mcp_servers,
            # DN-e2-3: a switcher-spawned console (fixed argv) inherits
            # --critic-blocking through MAESTRO_CRITIC_BLOCKING.
            critic_blocking=bool(_arg(args, "critic_blocking", False))
            or critic_blocking_from_env(),
        ),
        registry=agents,
        memory=await open_memory(project_root, disabled=no_memory),
        session_store=SessionStore(base_dirs=[session_dir] if session_dir else None),
        search=VectorSearchClient() if _arg(args, "search", False) else None,
        budget=ContextBudget(
            max_context_tokens=_arg(args, "max_context_tokens"),
            warning_threshold=_arg(args, "warning_threshold"),
            critical_threshold=_arg(args, "critical_threshold"),
        ),
        bus=EventBus(),
        default_runtime=_arg(args, "runtime"),
        default_model=default_model,
        default_agent=_arg(args, "agent"),
        default_chain=_arg(args, "chain"),
        demo=bool(_arg(args, "demo", False)),
        console_settings_source=settings_source,
        reload_agents=make_reload_agents(args, registry),
        mcp_config_path=mcp_path,
    )
