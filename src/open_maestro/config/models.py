"""Model alias resolution.

Open Maestro uses short aliases (``fast``, ``smart``, ``reasoning``) so agent
definitions stay vendor-neutral.  At runtime, aliases are resolved to
provider-specific model identifiers based on the active backend and, optionally,
a task profile that scores models by capability.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml

from open_maestro.config.capabilities import (
    CapabilityRegistry,
    TaskProfile,
)

logger = logging.getLogger(__name__)

# Fallback aliases used only if the capability registry cannot be loaded.
_FALLBACK_ALIASES: dict[str, dict[str, str]] = {
    "kimi-cli": {
        "default": "kimi-code/kimi-for-coding",
        "fast": "kimi-code/kimi-for-coding",
        "smart": "kimi-code/k3",
        "reasoning": "kimi-code/k3",
    },
    "claude-cli": {
        "default": "claude-sonnet-5-5",
        "fast": "claude-haiku-4-5-20251001",
        "smart": "claude-sonnet-5-5",
        "reasoning": "claude-opus-5-5",
        # Vendor shorthand users type after /model or --model: the registry
        # has no entries under these names, so without the fallback they
        # passed through raw to the CLI.
        "opus": "claude-opus-5-5",
        "sonnet": "claude-sonnet-5-5",
        "haiku": "claude-haiku-4-5-20251001",
    },
    "openai-sdk": {
        "default": "gpt-4o",
        "fast": "gpt-4o-mini",
        "smart": "gpt-4o",
        "reasoning": "o3-mini",
        # Qwen / Alibaba Cloud DashScope identifiers (OpenAI-compatible mode).
        "qwen": "qwen-plus",
        "qwen-plus": "qwen-plus",
        "qwen-max": "qwen-max",
        "qwen-coder": "qwen-coder-plus",
        "qwen-coder-plus": "qwen-coder-plus",
    },
}


_DEFAULT_MODELS_FILE = Path(__file__).with_name("default_models.yaml")


def _packaged_providers() -> dict[str, Any]:
    """What: the ``providers`` table of the packaged ``default_models.yaml``
    ({} if unreadable). Test: it has a ``claude-sdk`` entry."""
    try:
        data = yaml.safe_load(_DEFAULT_MODELS_FILE.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Could not read %s: %s", _DEFAULT_MODELS_FILE, exc)
        return {}
    providers = data.get("providers")
    return providers if isinstance(providers, dict) else {}


_PACKAGED_PROVIDERS: dict[str, Any] = _packaged_providers()


def ids_backend(backend: str, providers: dict[str, Any] | None = None) -> str:
    """Why: MAE-224: claude-sdk drives the ``claude`` binary but had no model ids
    of its own, so ``claude-haiku`` passed through as the bare alias to
    ``--model`` and the subagent pin env (claude-cli got the full id).
    What: the runtime whose model identifiers *backend* uses: the
    ``providers.<backend>.model_ids_from`` entry (user config first, then the
    packaged ``default_models.yaml``), else *backend* itself.
    Test: ids_backend("claude-sdk") == "claude-cli"; ids_backend("kimi-cli") == "kimi-cli".
    """
    for table in (providers or {}, _PACKAGED_PROVIDERS):
        entry = table.get(backend)
        if isinstance(entry, dict) and isinstance(entry.get("model_ids_from"), str):
            return str(entry["model_ids_from"])
    return backend


class ModelResolver:
    """Resolve vendor-neutral model aliases to backend-specific identifiers."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        registry: CapabilityRegistry | None = None,
    ):
        self._config = config or {}
        if registry is None:
            try:
                registry = CapabilityRegistry.load()
            except Exception as exc:
                logger.warning(
                    "Failed to load capability registry; falling back to hardcoded aliases: %s",
                    exc,
                )
                registry = CapabilityRegistry({})
        self._registry = registry
        self._fallback = _FALLBACK_ALIASES

    def resolve(
        self,
        alias: str | None,
        backend: str,
        profile: TaskProfile | None = None,
    ) -> str | None:
        """Return the concrete model identifier for an alias and backend.

        If *alias* is already a full model identifier known to the registry, it
        is returned as-is.  If a *profile* is supplied, capability-aware scoring
        is used to pick the best model among alias matches.
        """
        if alias is None:
            alias = "default"
        backend = self._ids_backend(backend)

        # Try the capability registry first.
        resolved = self._registry.resolve(alias, backend, profile=profile)
        if resolved and resolved != alias:
            return resolved

        # If the registry has no opinion, try fallback aliases.
        if alias.lower() in self._fallback.get(backend, {}):
            return self._fallback[backend][alias.lower()]

        # Pass through concrete identifiers the registry does not know about.
        return alias

    def select_for_task(
        self,
        backend: str,
        profile: TaskProfile,
        required_alias: str | None = None,
        exclude: set[str] | None = None,
    ) -> str | None:
        """Pick the best concrete model identifier for *backend* and *profile*.

        *exclude* holds model ids or identifiers that must not be selected
        (e.g. quota-exhausted models).
        """
        backend = self._ids_backend(backend)
        model = self._registry.match(
            backend, profile, required_alias=required_alias, exclude=exclude
        )
        if model is not None:
            return model.identifier_for(backend)

        # Fallback to alias table.
        alias = required_alias or "default"
        return self._fallback.get(backend, {}).get(alias.lower())

    def _ids_backend(self, backend: str) -> str:
        """What: :func:`ids_backend` with this resolver's ``providers`` config."""
        providers = self._config.get("providers") if isinstance(self._config, dict) else None
        return ids_backend(backend, providers if isinstance(providers, dict) else None)

    @classmethod
    def from_file(cls, path: str | Path | None = None) -> ModelResolver:
        """Load resolver from a YAML file or default locations.

        Searches, in order:
        1. Explicit *path*.
        2. ``OPEN_MAESTRO_CONFIG`` env var.
        3. ``~/.open-maestro/models.yaml``.
        4. ``.open-maestro/models.yaml`` in the current working directory.
        5. Empty config (defaults only).
        """
        config = load_model_config(path)
        return cls(config)


def load_model_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load legacy model configuration from a YAML file.

    The modern source of truth is ``default_capabilities.yaml`` and user
    ``capabilities.yaml`` files.  This loader remains for backwards
    compatibility with existing ``models.yaml`` overrides.
    """
    candidates: list[Path] = []
    if path:
        candidates.append(Path(path))
    if os.environ.get("OPEN_MAESTRO_CONFIG"):
        candidates.append(Path(os.environ["OPEN_MAESTRO_CONFIG"]))
    candidates.append(Path.home() / ".open-maestro" / "models.yaml")
    candidates.append(Path.cwd() / ".open-maestro" / "models.yaml")

    for candidate in candidates:
        if candidate.exists():
            try:
                with candidate.open("r", encoding="utf-8") as f:
                    return yaml.safe_load(f) or {}
            except Exception as exc:
                raise RuntimeError(f"Failed to load model config from {candidate}: {exc}") from exc
    return {}
