"""MCP (Model Context Protocol) integration for Open Maestro.

The ``mcp`` package is the optional ``[mcp]`` extra. Nothing on the core import
path imports it at module load; :mod:`open_maestro.mcp.server` raises
:class:`MCPNotInstalledError` when it is missing.
"""

from __future__ import annotations

#: Shown when ``mcp`` is needed but not installed (MAE-131).
MCP_INSTALL_HINT = (
    "The MCP server needs the optional 'mcp' package. "
    "Install it with: pip install 'open-maestro[mcp]'"
)


class MCPNotInstalledError(ImportError):
    """Raised when an MCP feature is used without the ``[mcp]`` extra.

    Why: lets ``maestro --mcp-serve`` print an install hint instead of a traceback,
    without catching unrelated ImportErrors from the server module.
    What: an ImportError subclass whose message is :data:`MCP_INSTALL_HINT`.
    Test: import ``open_maestro.mcp.server`` with ``mcp`` hidden; assert this is raised.
    """


class MCPVersionError(MCPNotInstalledError):
    """Raised when ``mcp`` is installed but is not a supported major version.

    Why: mcp 2.x removed ``mcp.server.fastmcp``; reporting that as "not installed"
    sends users down the wrong path. Subclassing MCPNotInstalledError keeps the
    ``--mcp-serve`` handler in cli.py unchanged.
    What: an MCPNotInstalledError subclass carrying the version-specific message.
    Test: stub an ``mcp`` module without ``server.fastmcp``; assert this is raised.
    """
