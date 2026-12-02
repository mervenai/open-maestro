"""Where a console turn's prompts go, for the header trust note (MAE-207, D-8).

The banner used to say "Nothing leaves this machine" on every console, even on
``--runtime claude-cli`` or ``kimi-cli`` where the brief and the prompts go to
Anthropic or Moonshot AI. :func:`data_handling` classifies the console's pinned
runtime (or, unpinned, every paid runtime the router could pick) as ``local``
or ``paid`` and names the provider(s). It never makes a network probe: the
answer is served on every ``GET /api/project``.
"""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlparse

from open_maestro.runtime.scripted import RUNTIME_NAME as SCRIPTED_RUNTIME

LOCAL = "local"
PAID = "paid"

# Runtimes whose every call goes to one vendor's cloud.
_CLOUD_PROVIDERS: dict[str, str] = {
    "claude-cli": "Anthropic",
    "claude-sdk": "Anthropic",
    "kimi-cli": "Moonshot AI",
    "kimi-acp": "Moonshot AI",
}
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_LOCAL_MODEL_PROVIDERS = frozenset({"ollama", "local"})
_OPENAI_SDK = "openai-sdk"


def _is_local_url(url: str) -> bool:
    """Why/What: True when ``url``'s host is loopback (a local OpenAI-compatible server).
    Test: "http://127.0.0.1:8000/v1" -> True; "https://api.z.ai/v4" -> False."""
    return (urlparse(url).hostname or "") in _LOCAL_HOSTS


def _url_provider(url: str) -> str | None:
    """Why/What: the provider named by an endpoint URL: None when local, else its host.
    Test: "https://api.z.ai/api/paas/v4" -> "api.z.ai"."""
    if _is_local_url(url):
        return None
    return urlparse(url).hostname or url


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
    return "OpenAI" if os.environ.get("OPENAI_API_KEY") else None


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

    registry = CapabilityRegistry.load()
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


def data_handling(runtime: str | None, model: str | None, *, demo: bool) -> dict[str, Any]:
    """Why: the header must not promise "Nothing leaves this machine" on a paid runtime.
    What: ``{runtime_kind: "local"|"paid", providers: [...]}`` for the console's
    pins. Demo and scripted consoles are local. A pinned runtime (or the runtime
    a pinned model implies) names its provider. Unpinned, the router may pick
    any available runtime, so every paid one that looks available is listed.
    Test: ("claude-cli", None, demo=False) -> paid, ["Anthropic"];
    ("scripted", None, demo=False) -> local, [].
    """
    if demo or runtime == SCRIPTED_RUNTIME:
        providers: list[str] = []
    elif runtime is not None:
        entry = _model_entry(model) if model else None
        providers = [p for p in [_provider(runtime, entry)] if p]
    elif model:
        entry = _model_entry(model)
        implied = _pinned_model_runtime(entry) if entry is not None else None
        providers = [p for p in [_provider(implied, entry) if implied else None] if p]
    else:
        found = (_provider(rt) for rt in [*_CLOUD_PROVIDERS, _OPENAI_SDK] if _cheap_available(rt))
        providers = list(dict.fromkeys(p for p in found if p))
    return {"runtime_kind": PAID if providers else LOCAL, "providers": providers}
