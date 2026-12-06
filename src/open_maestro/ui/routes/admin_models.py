"""Admin > Models: catalogue table, safe capability edits, quota clear (e3 S2,
MAE-291/292, DN-e3.3, DN-e3.5).

Registered empty by S0 (MAE-288) so S2 adds routes here without editing
``ui/app.py``. Routes:

- ``GET /api/admin/models``: every catalogue model with availability (and the
  reason), this console's quota state, measured tokens per second, the masked
  endpoint, and the project ``capabilities.yaml`` etag (never its contents).
- ``PATCH /api/admin/capabilities/{model_id}``: edits routing order, tier,
  cost level or (openai-sdk rows) prices in the project file through
  :mod:`open_maestro.config.capability_writer`; ``If-Match`` required.
- ``POST /api/admin/quota/clear``: empties this console's exhausted-model set.

The routes are sync: they read files and may run ``git``, so FastAPI runs them
in its threadpool.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from open_maestro.config.capabilities import (
    CapabilityRegistry,
    ModelCapability,
    project_capabilities_path,
)
from open_maestro.config.capability_writer import (
    CapabilityEditError,
    edit_capability,
    has_comments,
    overridden_fields,
    prices_editable,
)
from open_maestro.runtime import quota as quota_mod
from open_maestro.runtime.availability import availability_reason, request_probes
from open_maestro.runtime.latency import LatencyCache
from open_maestro.ui.auth import error_response
from open_maestro.ui.contract import (
    REFUSAL_RESPONSES,
    AdminCapabilityResult,
    AdminModels,
    CapabilityPatchBody,
    QuotaCleared,
)
from open_maestro.ui.masking import mask_api_key_env, mask_text, mask_url
from open_maestro.ui.safe_write import (
    WriteRefusedError,
    etag_of,
    is_tracked_by_git,
    read_state_file,
)

router = APIRouter(prefix="/api")

#: When this console process started counting quota (the set lives in memory).
QUOTA_SINCE = datetime.now(UTC).isoformat(timespec="seconds")
LATENCY_NOTE = "The router reads the model id key; other keys are listed under Other measurements."


def _quota_scope() -> str:
    return f"this console since {QUOTA_SINCE}"


def _project_file(path: Path) -> tuple[dict[str, Any], Any]:
    """What: ``(AdminProjectFile, parsed contents or None)``; the bytes are never served.
    A path that exists but cannot be read (a directory, no permission, a link:
    critique M1) is ``exists`` with the empty-file etag; ``config_error``
    already names it, so the table still answers 200.
    Test: tests/test_ui_admin_models.py::test_unreadable_file_still_lists_the_table.
    """
    try:
        data, etag = read_state_file(path)
    except (OSError, WriteRefusedError):
        view = {"path": str(path), "exists": True, "etag": etag_of(b""), "has_comments": False}
        return {**view, "tracked": False}, None
    text = data.decode("utf-8", errors="replace") if data is not None else None
    try:
        parsed = yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        parsed = None
    view = {
        "path": str(path),
        "exists": data is not None,
        "etag": etag,
        "has_comments": has_comments(text),
        "tracked": data is not None and is_tracked_by_git(path),
    }
    return view, parsed


def _latency_key(model: ModelCapability, measured: dict[str, Any]) -> str | None:
    """What: the ``latency.yaml`` key for ``model``: its id (what the router
    reads), else the first identifier recorded (what the writer records)."""
    if model.id in measured:
        return model.id
    return next((i for i in model.identifiers.values() if i in measured), None)


class _Probes:
    """Why/What: the per-request state rows share: one Ollama fetch, one reason
    per runtime, one quota snapshot, one latency load. Test: via the GET route."""

    def __init__(self) -> None:
        self.ollama, self.runtime_reasons = request_probes()
        self.exhausted = quota_mod.exhausted()
        self.latency = LatencyCache.load()

    def availability(self, model: ModelCapability) -> tuple[bool, str | None]:
        reasons = [
            (rt, availability_reason(rt, model, self.ollama, self.runtime_reasons))
            for rt in model.identifiers
        ]
        if not reasons:
            return False, "no runtime serves this model"
        if any(reason is None for _, reason in reasons):
            return True, None
        return False, mask_text("; ".join(f"{rt}: {reason}" for rt, reason in reasons))


#: The credential an openai-sdk model without its own endpoint needs (QA F-7).
OPENAI_KEY_ENV = "OPENAI_API_KEY"


def _api_key_env(model: ModelCapability) -> dict[str, Any] | None:
    """Why: QA F-7: openai-* rows showed "—" while their reason named
    ``OPENAI_API_KEY``. What: the masked variable a row needs (its endpoint's,
    else ``OPENAI_API_KEY`` for a cloud openai-sdk model), None for local or
    CLI models. Test: tests/test_ui_admin_models.py::test_endpoint_is_masked."""
    if model.endpoint is not None:
        return mask_api_key_env(model.endpoint.api_key_env)
    cloud = model.provider.lower() not in ("ollama", "local")
    return (
        mask_api_key_env(OPENAI_KEY_ENV) if cloud and model.supports_runtime("openai-sdk") else None
    )


def _row(model: ModelCapability, probes: _Probes, file_data: Any) -> dict[str, Any]:
    caps = model.capabilities
    available, reason = probes.availability(model)
    keys = {model.id, *model.identifiers.values()}
    latency_key = _latency_key(model, probes.latency.measurements)
    endpoint = model.endpoint
    return {
        "id": model.id,
        "name": model.name,
        "provider": model.provider,
        "runtimes": [{"runtime": rt, "identifier": i} for rt, i in model.identifiers.items()],
        "tier": str(caps.tier),
        "cost_level": str(caps.cost_level),
        "relative_cost": caps.relative_cost,
        "price_input_per_million": caps.price_input_per_million,
        "price_output_per_million": caps.price_output_per_million,
        "prices_editable": prices_editable(model),
        "available": available,
        "unavailable_reason": reason,
        "quota": {"exhausted": bool(keys & probes.exhausted), "scope": _quota_scope()},
        "tokens_per_second": probes.latency.tokens_per_second(latency_key) if latency_key else None,
        "latency_key": latency_key,
        "overridden_fields": overridden_fields(file_data, model.id),
        "api_key_env": _api_key_env(model),
        "endpoint": None
        if endpoint is None
        else {
            "runtime": endpoint.runtime,
            "base_url": mask_url(endpoint.base_url),
            "api_key_env": mask_api_key_env(endpoint.api_key_env),
        },
    }


def _root(request: Request) -> Path:
    return Path(request.app.state.project_root)


@router.get("/admin/models", response_model=AdminModels)
def admin_models(request: Request) -> dict[str, Any]:
    """Why: MAE-291: one table of every catalogue model and why the router
    avoids one (availability, quota, speed), plus the etag an edit needs.
    What: ``AdminModels``; with an invalid capability file the rows are the
    packaged catalogue and ``config_error`` names the file. Probes Ollama and
    each runtime at most once.
    Test: tests/test_ui_admin_models.py.
    """
    path = project_capabilities_path(_root(request))
    registry, error = CapabilityRegistry.load_checked(project_path=path)
    project_file, file_data = _project_file(path)
    probes = _Probes()
    rows = [_row(model, probes, file_data) for model in registry.list_models()]
    used = {row["latency_key"] for row in rows}
    other = [
        {"key": str(key), "tokens_per_second": probes.latency.tokens_per_second(key)}
        for key in probes.latency.measurements
        if key not in used
    ]
    return {
        "rows": rows,
        "other_latency": other,
        "latency_note": LATENCY_NOTE,
        "quota_since": QUOTA_SINCE,
        "project_file": project_file,
        "config_error": error.as_dict() if error is not None else None,
    }


@router.patch(
    "/admin/capabilities/{model_id}",
    response_model=AdminCapabilityResult,
    responses=REFUSAL_RESPONSES,
)
def patch_capability(
    request: Request,
    model_id: str,
    body: CapabilityPatchBody,
    if_match: str | None = Header(default=None),
) -> dict[str, Any] | JSONResponse:
    """Why: MAE-292: tune routing order, tier, cost level or prices without
    hand-editing YAML, and without a bad value breaking Launch or Ask.
    What: writes only the keys sent to the project ``capabilities.yaml``
    (validated as that file first, backed up, replaced atomically) and answers
    the re-read row with the new etag. Refusals: ``428 precondition_required``,
    ``404 unknown_model``, ``422 invalid_capability`` (``field``),
    ``422 field_not_editable``, ``422 config_error``, ``409 drift``,
    ``409 tracked_by_git`` (resend with ``confirm_tracked``),
    ``409 symlink_refused``, ``409 state_not_ignored``, ``409 locked``;
    unknown body keys are ``422 invalid_request``.
    Test: tests/test_ui_admin_models.py.
    """
    root = _root(request)
    changes = {key: getattr(body, key) for key in body.model_fields_set - {"confirm_tracked"}}
    try:
        result = edit_capability(
            root, model_id, changes, if_match=if_match, confirm_tracked=body.confirm_tracked
        )
    except CapabilityEditError as exc:
        return error_response(exc.http_status, exc.code, exc.detail, field=exc.field)
    except WriteRefusedError as exc:
        return error_response(exc.http_status, exc.code, exc.detail)
    path = project_capabilities_path(root)
    registry, _ = CapabilityRegistry.load_checked(project_path=path)
    project_file, file_data = _project_file(path)
    model = registry.models.get(model_id)
    if model is None:  # the file changed by hand since the write
        return error_response(409, "drift", "The capability file changed after the save.")
    return {
        "row": _row(model, _Probes(), file_data),
        "project_file": project_file,
        "changed": result.changed,
        "comments_preserved": result.comments_preserved,
    }


@router.post("/admin/quota/clear", response_model=QuotaCleared)
def clear_quota() -> dict[str, Any]:
    """Why: MAE-291 AC3: a topped-up credential should be tried again without
    restarting the console. What: empties this process's exhausted-model set
    and returns the keys it held (sorted). Test: tests/test_ui_admin_models.py.
    """
    return {"cleared": sorted(quota_mod.clear())}
