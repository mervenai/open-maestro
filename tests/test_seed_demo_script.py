"""MAE-238: the live-demo seed script exists, parses, and refuses to touch a
non-empty directory (it must never seed over a client repo or a used project).

These tests never reach the paid part of the script: every case exits before the
console starts or any model is called.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_demo_project.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is not installed")


def _run(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, **(env or {})},
        check=False,
    )


def test_seed_script_exists_and_is_executable() -> None:
    assert SCRIPT.is_file()
    assert os.access(SCRIPT, os.X_OK), "scripts/seed_demo_project.sh must be executable"


def test_seed_script_parses_with_bash_n() -> None:
    result = subprocess.run([BASH, "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_seed_script_refuses_a_non_empty_directory(tmp_path: Path) -> None:
    target = tmp_path / "client-repo"
    target.mkdir()
    keep = target / "keep.txt"
    keep.write_text("client work\n", encoding="utf-8")

    # A maestro stub that would fail loudly if the script got as far as calling it.
    result = _run(str(target), env={"MAESTRO": "/nonexistent/maestro-must-not-run"})

    assert result.returncode == 2
    assert "exists and is not empty" in result.stderr
    assert sorted(p.name for p in target.iterdir()) == ["keep.txt"]
    assert keep.read_text(encoding="utf-8") == "client work\n"


def test_seed_script_refuses_a_path_that_is_a_file(tmp_path: Path) -> None:
    target = tmp_path / "brief.md"
    target.write_text("x\n", encoding="utf-8")

    result = _run(str(target), env={"MAESTRO": "/nonexistent/maestro-must-not-run"})

    assert result.returncode == 2
    assert "not a directory" in result.stderr
    assert target.read_text(encoding="utf-8") == "x\n"


def test_seed_script_without_a_path_prints_usage_and_exits_2() -> None:
    result = _run()

    assert result.returncode == 2
    assert "Usage:" in result.stderr
    assert "seed_demo_project.sh <path>" in result.stderr


def test_seed_script_stops_before_creating_anything_when_maestro_is_missing(
    tmp_path: Path,
) -> None:
    target = tmp_path / "acme-claims"

    result = _run(str(target), env={"MAESTRO": "/nonexistent/maestro-must-not-run"})

    assert result.returncode == 2
    assert "maestro not found" in result.stderr
    assert not target.exists()
