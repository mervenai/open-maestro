"""The ``mcp`` package is an optional extra (MAE-131, Phase 0 part)."""

from __future__ import annotations

import asyncio
import importlib
import sys

import pytest

from open_maestro.mcp import MCP_INSTALL_HINT, MCPNotInstalledError

_MCP_MODULES = ("mcp", "mcp.server", "mcp.server.fastmcp")


@pytest.fixture
def mcp_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: simulate an install without the [mcp] extra, even when mcp is installed.
    What: masks the mcp modules (None in sys.modules makes import fail) and drops
    any cached server module so the next import re-runs its guarded import.
    Test: used by the tests below; importing mcp inside them raises ImportError.
    """
    for name in _MCP_MODULES:
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.delitem(sys.modules, "open_maestro.mcp.server", raising=False)


def test_server_import_without_mcp_raises_install_hint(mcp_missing: None) -> None:
    """Why: a missing extra must say how to fix it, not show a bare ModuleNotFoundError.
    What: importing the server module raises MCPNotInstalledError with the hint.
    Test: this test.
    """
    with pytest.raises(MCPNotInstalledError, match=r"open-maestro\[mcp\]"):
        importlib.import_module("open_maestro.mcp.server")


def test_mcp_serve_without_mcp_prints_hint_and_exits_1(
    mcp_missing: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path,
) -> None:
    """Why: `maestro --mcp-serve` is the user-facing entry point for the server.
    What: with mcp absent it returns 1 and prints the install hint on stderr.
    Test: this test.
    """
    from open_maestro import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["maestro", "--mcp-serve"])
    assert asyncio.run(cli.main_async()) == 1
    assert MCP_INSTALL_HINT in capsys.readouterr().err
