"""Catalogues for the Launch and Ask pickers: ``GET /api/models``, ``GET /api/agents``.

Models come from the capability registry (``config/default_capabilities.yaml``
plus the user and project overrides, ``CapabilityRegistry.load``). Each model is
listed once, under the runtime that would serve it: the first of its runtimes
that is available now, else its first declared runtime (``available: false``),
the same rule ``runtime_for_model`` uses for a pinned model. Agents come from
the console's tiered agent registry.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from open_maestro.config.capabilities import CapabilityRegistry
from open_maestro.runtime.factory import list_runtimes
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.contract import AgentList, ModelCatalog
from open_maestro.ui.routes.runs import chain_forced_off, console_unavailable, default_chain

router = APIRouter(prefix="/api")


def model_catalog() -> list[dict[str, Any]]:
    """Why: the Ask screen's model picker (MAE-124).
    What: ``[{id, name, runtime, tier, cost_level, available}]`` sorted by name;
    models no runtime declares are skipped.
    Test: the default registry yields a non-empty list with string ids."""
    runtimes = list_runtimes()
    rows: list[dict[str, Any]] = []
    for model in CapabilityRegistry.load().list_models():
        declared = list(model.identifiers)
        if not declared:
            continue
        runtime = next((rt for rt in declared if runtimes.get(rt)), declared[0])
        caps = model.capabilities
        rows.append(
            {
                "id": model.id,
                "name": model.name,
                "runtime": runtime,
                "tier": str(caps.tier),
                "cost_level": str(caps.cost_level),
                "available": bool(runtimes.get(runtime)),
            }
        )
    rows.sort(key=lambda row: (str(row["name"]).lower(), row["id"]))
    return rows


@router.get("/models", response_model=ModelCatalog)
def models(request: Request) -> dict[str, Any]:
    """Why: the pickers must default to the console's ``--runtime``/``--model``
    pin, not to the first catalogue entry (which would override the pin, e.g.
    run a premium cloud model on a ``--runtime scripted`` demo console).
    What: ``{models: [...], default: {runtime, model}}`` (see
    :func:`model_catalog`); ``default`` holds the console's pins, None when
    unpinned (the router decides) or without turn support. ``default.chain``
    (MAE-201) is the Launch/Ask chain toggle's default for a non-read-only
    turn: the console's ``--chain/--no-chain``, True when not given; False on a
    scripted or demo console, which never chains (#53), unless its script
    declares ``supports_chain`` (e2 B1.4a, ``chain_forced_off``).
    Test: GET /api/models -> a non-empty list and the console's default."""
    console: ConsoleContext | None = getattr(request.app.state, "console", None)
    never_chains = console is not None and chain_forced_off(
        console.default_runtime, demo=console.demo
    )
    default = {
        "runtime": console.default_runtime if console else None,
        "model": console.default_model if console else None,
        "chain": not never_chains
        and default_chain(console.default_chain if console else None, read_only=False),
    }
    return {"models": model_catalog(), "default": default}


@router.get("/agents", response_model=AgentList)
def agents(request: Request) -> dict[str, Any] | JSONResponse:
    """Why: the Ask screen's agent picker (MAE-124).
    What: ``{agents: [{id, name, role}]}`` sorted by id; 503 without turn support.
    Test: GET /api/agents -> the console registry's agents."""
    console: ConsoleContext | None = getattr(request.app.state, "console", None)
    if console is None:
        return console_unavailable()
    listed = sorted(console.registry.list(), key=lambda agent: agent.id)
    return {"agents": [{"id": a.id, "name": a.name, "role": a.role} for a in listed]}
