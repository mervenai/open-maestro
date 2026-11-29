"""Suite-wide test isolation (MAE-138).

Production code defaults project state to ``Path.cwd() / ".open-maestro"`` and
user state to ``Path.home() / ".open-maestro"`` (sessions, sources, latency,
models, capabilities, REPL history). Without isolation, any test that builds a
``PMOrchestrator`` or calls ``sync_source`` without explicit paths writes into
the developer's checkout and real home directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import open_maestro.interactive as interactive


@pytest.fixture(autouse=True)
def isolate_maestro_state(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Why: stops tests leaking session YAMLs / milestones / source caches into
    the repo's ``.open-maestro`` and the real ``~/.open-maestro``.
    What: chdirs into tmp_path, points HOME at a per-test home, clears
    MAESTRO_PROJECT_ROOT, and repoints the import-time REPL history path.
    Test: run the suite after touching a marker; ``find . ~/.open-maestro -newer
    marker`` must report no ``.open-maestro`` or ``dashboard.html`` files.
    """
    # Separate from tmp_path so tests that scan tmp_path never see the home dir.
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MAESTRO_PROJECT_ROOT", raising=False)
    monkeypatch.setattr(
        interactive, "_HISTORY_FILE", home / ".open-maestro" / "interactive_history"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path
