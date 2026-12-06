"""Runtime and model availability probing.

Maestro can arbitrate across local and network models, but only if it can tell
which ones are actually reachable right now.  This module provides lightweight
probes for CLI binaries, local servers (Ollama, vLLM, LM Studio), and cloud
SDK credentials.
"""

from __future__ import annotations

import functools
import logging
import os
import re
import shutil
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from open_maestro.config.capabilities import ModelCapability

logger = logging.getLogger(__name__)


def _has_binary(name: str) -> bool:
    return shutil.which(name) is not None


def _ollama_host() -> str:
    """Return the Ollama base URL from the environment or the default."""
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    if not host.startswith("http"):
        host = f"http://{host}"
    return host


def _ollama_models(timeout: float = 2.0) -> set[str]:
    """Return the set of model names currently available in Ollama."""
    host = _ollama_host()
    try:
        response = httpx.get(
            f"{host}/api/tags",
            timeout=timeout,
        )
        response.raise_for_status()
        data = response.json()
        return {entry.get("name", "").split(":")[0] for entry in data.get("models", [])}
    except Exception as exc:
        logger.debug("Ollama probe failed for %s: %s", host, exc)
        return set()


def _probe_url(url: str, timeout: float = 2.0) -> bool:
    """Return True if *url* responds to a lightweight HTTP probe."""
    try:
        response = httpx.get(url, timeout=timeout)
        return response.status_code < 500
    except Exception as exc:
        logger.debug("URL probe failed for %s: %s", url, exc)
        return False


def _configured_model_endpoints() -> list[Any]:
    """Return endpoint overrides declared by registry models for openai-sdk."""
    from open_maestro.config.capabilities import CapabilityRegistry

    registry, _ = CapabilityRegistry.load_checked()
    return [
        m.endpoint
        for m in registry.list_models(runtime="openai-sdk")
        if m.endpoint is not None and m.endpoint.runtime == "openai-sdk"
    ]


def _openai_sdk_cloud_available() -> bool:
    """Return True when the openai-sdk runtime looks configured for a cloud endpoint."""
    base_url = os.environ.get("OPENAI_BASE_URL", "").rstrip("/")
    # A localhost/loopback base URL is a local backend, not a cloud endpoint.
    is_local_url = bool(base_url) and ("localhost" in base_url or "127.0.0.1" in base_url)
    if bool(os.environ.get("OPENAI_API_KEY") or (base_url and not is_local_url)):
        return True
    # A model-specific endpoint (e.g. Z.ai) also makes the runtime usable.
    return any(os.environ.get(endpoint.api_key_env) for endpoint in _configured_model_endpoints())


#: Fetches the Ollama model list; a request passes one memoised fetcher so the
#: list is fetched at most once however many rows ask (e3 S2, DN-e3.5).
OllamaFetch = Callable[[], set[str]]

_NO_OLLAMA = "Ollama is not running or has no models (OLLAMA_HOST)"
_NO_LOCAL_ENDPOINT = "the local endpoint in OPENAI_BASE_URL does not answer"
_ENDPOINT_KEY_UNSET = "the endpoint's api_key_env does not name a set variable"
_ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_NO_OPENAI_CREDENTIALS = "OPENAI_API_KEY is not set and OPENAI_BASE_URL is not a cloud endpoint"


def _base_url_reason(base_url: str, cache: dict[str, str | None] | None) -> str | None:
    """Why: a non-Ollama OPENAI_BASE_URL was GET-probed once per local row (2 s
    each; critique M2). What: the probe's reason, memoised in the request's
    ``cache`` under ``"probe:<url>"`` when one is given. Test:
    tests/test_availability.py::test_one_base_url_probe_per_request."""
    key = f"probe:{base_url}"
    if cache is not None and key in cache:
        return cache[key]
    reason = None if _probe_url(base_url) else _NO_LOCAL_ENDPOINT
    if cache is not None:
        cache[key] = reason
    return reason


def _openai_sdk_local_reason(
    identifier: str | None = None,
    ollama: OllamaFetch | None = None,
    cache: dict[str, str | None] | None = None,
) -> str | None:
    """Why a local OpenAI-compatible endpoint cannot serve *identifier* (None: it can).

    If *identifier* is an Ollama model name, the Ollama /api/tags list is
    checked.  Otherwise we probe OPENAI_BASE_URL if it is set (once per
    request ``cache``).
    """
    base_url = os.environ.get("OPENAI_BASE_URL", "").rstrip("/")
    is_ollama_endpoint = (
        not base_url or "localhost:11434" in base_url or "127.0.0.1:11434" in base_url
    )

    if is_ollama_endpoint:
        available = (ollama or _ollama_models)()
        if not available:
            # Ollama appears to be the intended local backend but is not
            # responding or has no models.
            return _NO_OLLAMA
        if identifier is None:
            return None
        # Ollama names may include tags; compare the base name.
        base_id = identifier.split(":")[0]
        if base_id in available or identifier in available:
            return None
        return f"{identifier} is not pulled in Ollama"

    # Generic local OpenAI-compatible endpoint.
    return _base_url_reason(base_url, cache)


def _openai_sdk_local_available(
    identifier: str | None = None,
    ollama: OllamaFetch | None = None,
    cache: dict[str, str | None] | None = None,
) -> bool:
    """Return True when a local OpenAI-compatible endpoint is reachable."""
    return _openai_sdk_local_reason(identifier, ollama, cache) is None


def _sdk_package_available(package: str) -> bool:
    """Return True when *package* is importable."""
    try:
        __import__(package)
        return True
    except ImportError:
        return False


def _claude_sdk_available() -> bool:
    """Return True when the claude-agent-sdk runtime looks configured."""
    return _runtime_reason("claude-sdk") is None


def _kimi_acp_available() -> bool:
    """Return True when the kimi-acp runtime looks configured."""
    return _runtime_reason("kimi-acp") is None


def _runtime_reason(
    runtime_name: str,
    ollama: OllamaFetch | None = None,
    cache: dict[str, str | None] | None = None,
) -> str | None:
    """Why *runtime_name* cannot run anything right now (None: it can)."""
    if runtime_name in ("kimi-cli", "claude-cli"):
        binary = runtime_name.removesuffix("-cli")
        return None if _has_binary(binary) else f"the {binary} CLI is not on PATH"
    if runtime_name == "claude-sdk":
        if not _sdk_package_available("claude_agent_sdk"):
            return "the claude-agent-sdk package is not installed"
        # The SDK ultimately needs an Anthropic API key.
        return None if os.environ.get("ANTHROPIC_API_KEY") else "ANTHROPIC_API_KEY is not set"
    if runtime_name == "kimi-acp":
        if not _sdk_package_available("acp"):
            return "the agent-client-protocol package is not installed"
        return None if _has_binary("kimi") else "the kimi CLI is not on PATH"
    if runtime_name == "openai-sdk":
        if not _sdk_package_available("openai"):
            return "the openai package is not installed"
        if _openai_sdk_cloud_available() or _openai_sdk_local_available(None, ollama, cache):
            return None
        return "no OpenAI credentials, cloud endpoint or local server is configured"
    if runtime_name == "scripted":
        # Usable once a script is configured (MAE-130); never network-probed.
        from open_maestro.runtime.scripted import ScriptedRuntime

        return None if ScriptedRuntime().is_available() else "no script is configured"
    return f"unknown runtime {runtime_name!r}"


def is_runtime_available(runtime_name: str) -> bool:
    """Return True if the runtime backend appears to be installed/configured.

    This is a coarse check: it answers "could this runtime work?" rather than
    "is a specific model pulled and ready?".  Use *is_model_available* for the
    latter.
    """
    return _runtime_reason(runtime_name) is None


def availability_reason(
    runtime_name: str,
    model: ModelCapability,
    ollama: OllamaFetch | None = None,
    runtime_reasons: dict[str, str | None] | None = None,
) -> str | None:
    """Why *model* is not reachable through *runtime_name* right now (None: it is).

    Why: Admin > Models shows why the router avoids a model (e3 S2, MAE-291,
    DN-e3.5); availability used to be a bare boolean.
    What: the single source of :func:`is_model_available`. The check is
    provider-aware: CLI runtimes require the vendor binary on PATH; cloud SDK
    runtimes require credentials or a configured endpoint; local/Ollama models
    require the local server to be running and the model to be pulled.
    ``ollama`` replaces the Ollama list fetch and ``runtime_reasons`` caches
    the per-runtime part: a request passes one of each (:func:`request_probes`).
    Test: tests/test_availability.py (reasons; one Ollama call per request).
    """
    if runtime_reasons is None:
        reason = _runtime_reason(runtime_name, ollama)
    else:
        if runtime_name not in runtime_reasons:
            runtime_reasons[runtime_name] = _runtime_reason(runtime_name, ollama, runtime_reasons)
        reason = runtime_reasons[runtime_name]
    if reason is not None:
        return reason

    if runtime_name in ("kimi-cli", "claude-cli", "claude-sdk", "kimi-acp"):
        # The runtime check already covers the binary, package or key.
        return None

    if runtime_name == "openai-sdk":
        identifier = model.identifier_for(runtime_name)
        provider = model.provider.lower()
        if provider in ("ollama", "local"):
            return _openai_sdk_local_reason(identifier, ollama, runtime_reasons)
        if model.endpoint is not None and model.endpoint.runtime == "openai-sdk":
            key = model.endpoint.api_key_env
            if os.environ.get(key):
                return None
            # Name the variable only when it is one (a pasted key must not echo).
            return f"{key} is not set" if _ENV_NAME_RE.match(key) else _ENDPOINT_KEY_UNSET
        # No model-specific endpoint: this model is only reachable through the
        # generic OpenAI credentials. Another provider's endpoint key (e.g.
        # DEEPSEEK_API_KEY for DeepSeek) must not make it look selectable —
        # without generic credentials the request would fall back to the
        # autodetected local endpoint and fail with a cryptic 404 there.
        base_url = os.environ.get("OPENAI_BASE_URL", "")
        if os.environ.get("OPENAI_API_KEY") or (
            base_url and "localhost" not in base_url and "127.0.0.1" not in base_url
        ):
            return None
        return _NO_OPENAI_CREDENTIALS

    return f"the {runtime_name} runtime serves no catalogue model"


def request_probes() -> tuple[OllamaFetch, dict[str, str | None]]:
    """Why: one table request must probe Ollama and each runtime at most once (DN-e3.5).
    What: a memoised Ollama fetcher and an empty per-runtime reason cache to pass
    to :func:`availability_reason`; the cache also memoises the
    ``OPENAI_BASE_URL`` probe (``"probe:<url>"``). Test: tests/test_availability.py."""
    return functools.cache(lambda: _ollama_models()), {}


def is_model_available(runtime_name: str, model: ModelCapability) -> bool:
    """Return True if *model* is reachable through *runtime_name* right now.

    See :func:`availability_reason` for the rules.
    """
    return availability_reason(runtime_name, model) is None
