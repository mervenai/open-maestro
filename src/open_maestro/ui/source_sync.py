"""Source sync from the console and the in-process agents reload (e3 S3,
MAE-294, DN-e3.7).

S0 (MAE-288) creates this module and calls :func:`make_reload_agents` from
``ui/bootstrap.py``, so S3 never edits the bootstrap. Owner: S3, which adds
the sync job (one at a time, run-lock check, overall deadline) here.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable

from open_maestro.agents.registry import AgentRegistry

#: Rebuilds the console's agent registry without a source sync.
ReloadAgents = Callable[[], AgentRegistry]


def make_reload_agents(args: argparse.Namespace, injected: AgentRegistry | None) -> ReloadAgents:
    """Why: after Sync now, ``ctx.registry`` must be rebuilt so the next run
    (``TurnService`` is built per run from it) sees new agents without a restart.
    What: a callable returning a fresh registry from the console's original
    ``--agents-dir``/``--skills-dir`` with ``skip_sync`` forced on; when the
    registry was injected (tests), the callable returns that same registry
    (reload is a no-op).
    Test: tests/test_ui_admin_shell.py::test_reload_agents_*.
    """
    if injected is not None:
        return lambda: injected
    frozen = argparse.Namespace(**{**vars(args), "skip_sync": True})

    def reload() -> AgentRegistry:
        from open_maestro.ui.bootstrap import load_agent_registry

        return load_agent_registry(frozen)

    return reload
