"""The ``mcp`` package is an optional extra (MAE-131, Phase 0 part)."""

from __future__ import annotations

import asyncio
import importlib
import sys
import types

import pytest

from open_maestro.mcp import MCP_INSTALL_HINT, MCPNotInstalledError, MCPVersionError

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


@pytest.fixture
def mcp_wrong_major(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: simulate mcp 2.x, which is importable but has no mcp.server.fastmcp.
    What: installs a stub ``mcp`` (version 2.3.0) and masks the fastmcp modules.
    Test: used by the tests below; importing mcp.server.fastmcp raises ImportError.
    """
    stub = types.ModuleType("mcp")
    stub.__version__ = "2.3.0"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", stub)
    monkeypatch.setitem(sys.modules, "mcp.server", None)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", None)
    monkeypatch.delitem(sys.modules, "open_maestro.mcp.server", raising=False)


_WRONG_MAJOR_MSG = (
    "open-maestro requires mcp 1.x (found 2.3.0); install with: pip install 'open-maestro[mcp]'"
)


def test_server_import_with_wrong_mcp_major_reports_version(mcp_wrong_major: None) -> None:
    """Why: "not installed" is misleading when mcp 2.x is present.
    What: importing the server raises MCPVersionError (a MCPNotInstalledError) naming 2.3.0.
    Test: this test.
    """
    with pytest.raises(MCPVersionError) as info:
        importlib.import_module("open_maestro.mcp.server")
    assert isinstance(info.value, MCPNotInstalledError)
    assert str(info.value) == _WRONG_MAJOR_MSG


def test_mcp_serve_with_wrong_mcp_major_exits_1(
    mcp_wrong_major: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path,
) -> None:
    """Why: the CLI must show the version-specific message, not the generic hint.
    What: --mcp-serve returns 1 and prints the version message on stderr.
    Test: this test.
    """
    from open_maestro import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["maestro", "--mcp-serve"])
    assert asyncio.run(cli.main_async()) == 1
    err = capsys.readouterr().err
    assert _WRONG_MAJOR_MSG in err
    assert MCP_INSTALL_HINT not in err
