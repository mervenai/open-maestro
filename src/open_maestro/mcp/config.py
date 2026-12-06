"""MCP server configuration discovery and loading.

Open Maestro looks for MCP server definitions in the same tiered order as agents
and skills:

1. ``./.open-maestro/mcp.json`` or ``./.open-maestro/mcp.yaml``
2. ``~/.open-maestro/mcp.json`` or ``~/.open-maestro/mcp.yaml``
3. ``./.mcp.json`` (common Claude Code convention)
4. ``OPEN_MAESTRO_MCP_CONFIG`` environment variable

The config may be either a flat mapping of server names to their settings or
already wrapped in ``{ "mcpServers": { ... } }``.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, NamedTuple

import yaml

logger = logging.getLogger(__name__)


def _candidate_paths(explicit: Path | None = None) -> list[Path]:
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    if os.environ.get("OPEN_MAESTRO_MCP_CONFIG"):
        candidates.append(Path(os.environ["OPEN_MAESTRO_MCP_CONFIG"]))
    candidates.extend(
        [
            Path.cwd() / ".open-maestro" / "mcp.json",
            Path.cwd() / ".open-maestro" / "mcp.yaml",
            Path.home() / ".open-maestro" / "mcp.json",
            Path.home() / ".open-maestro" / "mcp.yaml",
            Path.cwd() / ".mcp.json",
            Path.cwd() / ".mcp.yaml",
        ]
    )
    return candidates


#: Why a found MCP file was not used (a fixed vocabulary: no file content is echoed).
NOT_PARSABLE = "the file is not valid JSON or YAML; no MCP server is loaded from it"
NOT_AN_OBJECT = "the file is not a JSON object; no MCP server is loaded from it"
SERVERS_NOT_AN_OBJECT = "'mcpServers' is not a JSON object; no MCP server is loaded from it"


class McpResolution(NamedTuple):
    """The MCP file in effect: ``path`` (None when none exists), ``config`` in
    the ``{"mcpServers": {...}}`` shape (None when absent or invalid), and
    ``error`` (one of the fixed reasons above), ``line`` when the parser knows it."""

    path: Path | None
    config: dict[str, Any] | None
    error: str | None = None
    line: int | None = None


def resolve_mcp_config_checked(explicit_path: Path | None = None) -> McpResolution:
    """Why: the Admin MCP tab names the file in effect and why it is not used
    (DN-e3.8, critique #10); a broken file must not silently hand over to a
    lower-priority one the operator did not mean to be active.
    What: the first candidate that exists, with its config, or with ``error``
    (and no config) when it does not parse or is not a mapping of servers;
    ``(None, None)`` when no candidate exists.
    Test: tests/test_mcp.py::test_resolve_mcp_config_names_the_file.
    """
    for candidate in _candidate_paths(explicit_path):
        if not candidate.exists():
            continue
        try:
            raw = candidate.read_text(encoding="utf-8")
            if candidate.suffix in (".yaml", ".yml"):
                data = yaml.safe_load(raw) or {}
            else:
                data = json.loads(raw)
        except Exception as exc:
            logger.warning("Failed to load MCP config from %s: %s", candidate, exc)
            mark = getattr(exc, "problem_mark", None)
            line = getattr(exc, "lineno", None) or (mark.line + 1 if mark else None)
            return McpResolution(candidate, None, NOT_PARSABLE, line)
        if not isinstance(data, dict):
            logger.warning("MCP config %s is not a JSON object", candidate)
            return McpResolution(candidate, None, NOT_AN_OBJECT)
        servers = data.get("mcpServers", data)
        if not isinstance(servers, dict):  # scan V4-04: was dict(...) unguarded
            logger.warning("MCP config %s: mcpServers is not a JSON object", candidate)
            return McpResolution(candidate, None, SERVERS_NOT_AN_OBJECT)
        return McpResolution(candidate, {"mcpServers": dict(servers)})
    return McpResolution(None, None)


def resolve_mcp_config(
    explicit_path: Path | None = None,
) -> tuple[Path | None, dict[str, Any] | None]:
    """What: ``(path, config)`` of :func:`resolve_mcp_config_checked` (config
    None when the file in effect is invalid). Test: tests/test_mcp.py."""
    found = resolve_mcp_config_checked(explicit_path)
    return found.path, found.config


def load_mcp_config(explicit_path: Path | None = None) -> dict[str, Any] | None:
    """Load the first available MCP config file (:func:`resolve_mcp_config`
    without the path).

    Returns ``None`` if no config is found.  The returned dict is always in the
    ``{ "mcpServers": { name: settings, ... } }`` shape.
    """
    return resolve_mcp_config(explicit_path)[1]


def list_servers(config: dict[str, Any]) -> dict[str, Any]:
    """Return the ``mcpServers`` mapping from a config, or an empty dict."""
    return config.get("mcpServers", {}) if isinstance(config, dict) else {}
