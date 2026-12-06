"""Where a console turn's prompts go, for the header trust note (MAE-207, D-8).

The banner used to say "Nothing leaves this machine" on every console, even on
``--runtime claude-cli`` or ``kimi-cli`` where the brief and the prompts go to
Anthropic or Moonshot AI. :func:`data_handling` classifies the console's pinned
runtime (or, unpinned, every paid runtime the router could pick) as ``local``,
``paid`` or ``unknown`` and names the provider(s); it fails closed, so an
unidentified model or runtime is never reported local. It is served on every
``GET /api/project``, so it makes no network probe, except that a pinned model
the registry does not list is resolved once per process through
``runtime_for_model`` (cached).
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

from open_maestro.runtime.scripted import RUNTIME_NAME as SCRIPTED_RUNTIME

LOCAL = "local"
PAID = "paid"
UNKNOWN = "unknown"
_CUSTOM_ENDPOINT = "a custom endpoint"

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_LOCAL_MODEL_PROVIDERS = frozenset({"ollama", "local"})
_OPENAI_SDK = "openai-sdk"
_ANTHROPIC = "Anthropic"
_MOONSHOT = "Moonshot AI"
_OPENAI = "OpenAI"
# Runtimes whose every call goes to one vendor's cloud.
_CLOUD_PROVIDERS: dict[str, str] = {
    "claude-cli": _ANTHROPIC,
    "claude-sdk": _ANTHROPIC,
    "kimi-cli": _MOONSHOT,
    "kimi-acp": _MOONSHOT,
}
# Model-name fragments that identify a vendor when the registry does not know
# the id (dated ids, vendor shorthand, typos). Checked in order, lowercase.
_NAME_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"claude-|haiku|sonnet|opus"), _ANTHROPIC),
    (re.compile(r"kimi"), _MOONSHOT),
    (re.compile(r"gpt-|^o[13](?:$|[-.:])"), _OPENAI),
)


def _is_local_url(url: str) -> bool:
    """Why/What: True when ``url``'s host is loopback (a local OpenAI-compatible server).
    Test: "http://127.0.0.1:8000/v1" -> True; "https://api.z.ai/v4" -> False."""
    return (urlparse(url).hostname or "") in _LOCAL_HOSTS


def _url_provider(url: str) -> str | None:
    """Why/What: the provider named by an endpoint URL: None when local, else its host;
    "a custom endpoint" when the URL has no host (never echo the raw URL, which
    may carry credentials or paths).
    Test: "https://api.z.ai/api/paas/v4" -> "api.z.ai"; "not a url" -> "a custom endpoint"."""
    if _is_local_url(url):
        return None
    return urlparse(url).hostname or _CUSTOM_ENDPOINT


def _openai_provider(model: Any | None) -> str | None:
    """Why: openai-sdk is local (Ollama, vLLM on localhost) or cloud depending on config.
    What: the provider an openai-sdk call reaches, mirroring ``OpenAISDKRuntime``:
    a model's own endpoint, else ``OPENAI_BASE_URL``, else OpenAI when
    ``OPENAI_API_KEY`` is set, else the local Ollama fallback (None).
    Test: no env -> None; OPENAI_API_KEY only -> "OpenAI"."""
    if model is not None:
        if str(model.provider).lower() in _LOCAL_MODEL_PROVIDERS:
            return None
        if model.endpoint is not None and model.endpoint.runtime == _OPENAI_SDK:
            return _url_provider(model.endpoint.base_url)
    base_url = os.environ.get("OPENAI_BASE_URL", "").strip()
    if base_url:
        return _url_provider(base_url)
    return _OPENAI if os.environ.get("OPENAI_API_KEY") else None


def _provider(runtime: str, model: Any | None = None) -> str | None:
    """Why/What: the provider ``runtime`` sends prompts to; None for a local runtime.
    Test: "claude-cli" -> "Anthropic"; "scripted" -> None."""
    if runtime in _CLOUD_PROVIDERS:
        return _CLOUD_PROVIDERS[runtime]
    if runtime == _OPENAI_SDK:
        return _openai_provider(model)
    return None


def _cheap_available(runtime: str) -> bool:
    """Why: the unpinned case must list what the router could pick, without the
    2 s Ollama/URL probes ``is_runtime_available`` may make.
    What: binary/package/env checks only; openai-sdk counts when cloud-configured.
    Test: monkeypatched in tests; "scripted" -> False."""
    from open_maestro.runtime import availability as av

    if runtime == _OPENAI_SDK:
        return av._sdk_package_available("openai") and av._openai_sdk_cloud_available()
    if runtime in _CLOUD_PROVIDERS:
        return av.is_runtime_available(runtime)
    return False


def _model_entry(model: str) -> Any | None:
    """Why/What: the capability-registry entry for a model id or alias, or None.
    Test: "claude-haiku" -> an entry with a claude-cli identifier."""
    from open_maestro.config.capabilities import CapabilityRegistry

    registry, _ = CapabilityRegistry.load_checked()
    entry = registry.models.get(model)
    if entry is None:
        matches = registry.models_for_alias(model)
        entry = matches[0] if matches else None
    return entry


def _pinned_model_runtime(entry: Any) -> str | None:
    """Why/What: the runtime a pinned model implies (``runtime_for_model``'s rule
    without probes): the first declared runtime that looks available, else the first.
    Test: claude-haiku -> "claude-cli"."""
    declared = list(entry.identifiers)
    return next((rt for rt in declared if _cheap_available(rt)), next(iter(declared), None))


@lru_cache(maxsize=32)
def _runtime_for_unlisted_model(model: str) -> str | None:
    """Why: a dated id ("claude-haiku-4-5-20251001") or vendor shorthand ("haiku")
    is not a registry key/alias, but ``runtime_for_model`` still maps it via
    runtime identifiers and the fallback alias table.
    What: ``runtime_for_model(model)``, cached because it may probe runtimes and
    the answer is fixed for a console's lifetime; None when nothing claims it.
    Test: "haiku" -> a claude runtime; "zzz-typo" -> None."""
    from open_maestro.runtime.factory import runtime_for_model

    try:
        return runtime_for_model(model)
    except Exception:  # registry/probe failure: classify by name instead
        return None


def _name_provider(model: str) -> str | None:
    """Why: fail closed — an unrecognised id that looks like a vendor's must read paid.
    What: the vendor whose name fragment ``model`` contains, else None.
    Test: "claude-hauku" -> "Anthropic"; "kimi-k2" -> "Moonshot AI"; "gpt-4o" -> "OpenAI"."""
    lowered = model.lower()
    return next((p for pattern, p in _NAME_HINTS if pattern.search(lowered)), None)


def _model_classification(model: str) -> tuple[str, list[str]]:
    """Why: a pinned model with no ``--runtime`` must never default to "local" (MAE-207 review).
    What: ``(runtime_kind, providers)`` for a pinned model: registry entry, then
    ``runtime_for_model``, then name hints; an unidentifiable model is unknown.
    Test: "claude-haiku-4-5-20251001" -> paid Anthropic; "zzz-typo" -> unknown."""
    entry = _model_entry(model)
    runtime = _pinned_model_runtime(entry) if entry is not None else None
    runtime = runtime or _runtime_for_unlisted_model(model)
    provider = _provider(runtime, entry) if runtime else None
    if provider is None and entry is None:
        provider = _name_provider(model)
    if provider is not None:
        return PAID, [provider]
    if runtime == SCRIPTED_RUNTIME or (runtime == _OPENAI_SDK and entry is not None):
        return LOCAL, []
    return UNKNOWN, []


def _runtime_classification(runtime: str, model: str | None) -> tuple[str, list[str]]:
    """Why/What: ``(runtime_kind, providers)`` for a pinned runtime; a runtime this
    module does not know is unknown, never local.
    Test: "claude-cli" -> paid Anthropic; "openai-sdk" (no env) -> local; "mystery" -> unknown."""
    if runtime not in _CLOUD_PROVIDERS and runtime != _OPENAI_SDK:
        return UNKNOWN, []
    provider = _provider(runtime, _model_entry(model) if model else None)
    return (PAID, [provider]) if provider else (LOCAL, [])


def _unpinned_classification() -> tuple[str, list[str]]:
    """Why/What: every paid provider the router could pick; unknown when none looks
    available (the router may still find something, so never claim local).
    Test: monkeypatched ``_cheap_available``."""
    found = (_provider(rt) for rt in [*_CLOUD_PROVIDERS, _OPENAI_SDK] if _cheap_available(rt))
    providers = list(dict.fromkeys(p for p in found if p))
    return (PAID if providers else UNKNOWN), providers


def data_handling(runtime: str | None, model: str | None, *, demo: bool) -> dict[str, Any]:
    """Why: the header must not promise "Nothing leaves this machine" on a paid runtime.
    What: ``{runtime_kind: "local"|"paid"|"unknown", providers: [...], pinned}``
    for the console's pins. Demo and scripted consoles are local. A pinned
    runtime (or the runtime a pinned model implies) names its provider. Unpinned,
    the router may pick any available runtime, so every paid one that looks
    available is listed. Anything not positively identified is ``unknown``
    (fails closed: never "local" by default).
    Test: ("claude-cli", None, demo=False) -> paid, ["Anthropic"];
    ("scripted", None, demo=False) -> local, []; (None, "zzz", demo=False) -> unknown.
    """
    pinned = demo or runtime is not None or bool(model)
    if demo or runtime == SCRIPTED_RUNTIME:
        kind, providers = LOCAL, []
    elif runtime is not None:
        kind, providers = _runtime_classification(runtime, model)
    elif model:
        kind, providers = _model_classification(model)
    else:
        kind, providers = _unpinned_classification()
    return {"runtime_kind": kind, "providers": providers, "pinned": pinned}
