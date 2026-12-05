"""Suite-wide test isolation (MAE-138).

Production code defaults project state to ``Path.cwd() / ".open-maestro"`` and
user state to ``Path.home() / ".open-maestro"`` (sessions, sources, latency,
models, capabilities, REPL history). Without isolation, any test that builds a
``PMOrchestrator`` or calls ``sync_source`` without explicit paths writes into
the developer's checkout and real home directory.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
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


@pytest.fixture
def pin_tz() -> Iterator[Callable[[str], None]]:
    """Why: DN-e2.1-3 (MAE-273/253): naive timestamps are read as local time, so
    time tests must run under a known, non-UTC zone and leave the process's
    zone as they found it.
    What: yields ``set(name)`` that sets ``TZ`` and calls ``time.tzset()``;
    teardown restores the old ``TZ`` and re-runs ``tzset``. Skips where
    ``time.tzset`` does not exist (Windows).
    Test: tests/test_time_tz.py runs under Pacific/Auckland and America/Los_Angeles.
    """
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is not available on this platform")

    saved = os.environ.get("TZ")

    def set_tz(name: str) -> None:
        os.environ["TZ"] = name
        time.tzset()

    try:
        yield set_tz
    finally:
        if saved is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = saved
        time.tzset()
