"""Catalogues for the Launch and Ask pickers: ``GET /api/models``, ``GET /api/agents``.

Models come from the capability registry (``config/default_capabilities.yaml``
plus the user and project overrides, ``CapabilityRegistry.load_checked``). Each model is
listed once, under the runtime that would serve it: the first of its runtimes
that is available now, else its first declared runtime (``available: false``),
the same rule ``runtime_for_model`` uses for a pinned model. Agents come from
the console's tiered agent registry.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from open_maestro.config.capabilities import (
    CapabilityRegistry,
    ConfigError,
    TaskProfiler,
    project_capabilities_path,
)
from open_maestro.orchestrator.preview import chain_forced_reason
from open_maestro.runtime.factory import list_runtimes
from open_maestro.runtime.scripted import RUNTIME_NAME as SCRIPTED_RUNTIME
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.contract import AgentList, ModelCatalog
from open_maestro.ui.routes.runs import console_unavailable, default_chain

router = APIRouter(prefix="/api")


def model_catalog(registry: CapabilityRegistry | None = None) -> list[dict[str, Any]]:
    """Why: the Ask screen's model picker (MAE-124).
    What: ``[{id, name, runtime, tier, cost_level, available}]`` sorted by name;
    models no runtime declares are skipped. ``registry`` defaults to the
    checked load of the current directory's files.
    Test: the default registry yields a non-empty list with string ids."""
    runtimes = list_runtimes()
    rows: list[dict[str, Any]] = []
    registry = registry or CapabilityRegistry.load_checked()[0]
    for model in registry.list_models():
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
    e2.1 S1: ``chain_supported``/``swarm_supported`` (false on a scripted or
    demo console unless the script declares ``supports_chain``; swarm never
    there, MAE-198), ``chain_forced_reason`` and the console default's
    ``cost_tier`` (MAE-214, :func:`default_cost_tier`).
    e3 S2 (DN-e3.3): ``config_error`` ``{file, line, message}`` names an
    invalid capability file; the models are then the packaged catalogue.
    Test: GET /api/models -> a non-empty list and the console's default."""
    root = getattr(request.app.state, "project_root", None)
    registry, config_error = CapabilityRegistry.load_checked(
        project_path=project_capabilities_path(root)
    )
    console: ConsoleContext | None = getattr(request.app.state, "console", None)
    runtime = console.default_runtime if console else None
    model = console.default_model if console else None
    reason = chain_forced_reason(runtime, demo=console.demo) if console else None
    default = {
        "runtime": runtime,
        "model": model,
        "chain": reason is None
        and default_chain(console.default_chain if console else None, read_only=False),
        "chain_supported": reason is None,
        "swarm_supported": not (runtime == SCRIPTED_RUNTIME or (console and console.demo)),
        "chain_forced_reason": reason,
        "cost_tier": default_cost_tier(runtime, model, registry),
    }
    return {
        "models": model_catalog(registry),
        "default": default,
        "config_error": _error_dict(config_error),
    }


def _error_dict(error: ConfigError | None) -> dict[str, Any] | None:
    return error.as_dict() if error is not None else None


#: ``cost_tier`` of a scripted console: replays spend no tokens.
SCRIPTED_TIER = {"tier": "scripted", "cost_level": "none"}


def default_cost_tier(
    runtime: str | None, model: str | None, registry: CapabilityRegistry | None = None
) -> dict[str, str] | None:
    """Why: MAE-214 (qa-003 F-4): "console default" showed no cost tier.
    What: ``{tier, cost_level}`` of the console's default model: the pinned
    model's catalogue row (by id or a per-runtime identifier); the scripted
    runtime is :data:`SCRIPTED_TIER`; a runtime-only pin rates the model the
    registry would pick on it for an unremarkable task; None with no pin (the
    router picks per task) or an unknown model.
    Test: tests/test_ui_runs_preview.py::test_models_report_capabilities_and_cost_tier.
    """
    if runtime == SCRIPTED_RUNTIME:
        return dict(SCRIPTED_TIER)
    registry = registry or CapabilityRegistry.load_checked()[0]
    if model is None and runtime is not None:
        matched = registry.match(runtime, TaskProfiler.from_prompt(""))
        model = matched.id if matched is not None else None
    if model is None:
        return None
    for entry in registry.list_models():
        if model == entry.id or model in entry.identifiers.values():
            caps = entry.capabilities
            return {"tier": str(caps.tier), "cost_level": str(caps.cost_level)}
    return None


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
