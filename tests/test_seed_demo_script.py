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


def test_seed_script_exit_handler_deletes_the_credential_files(tmp_path: Path) -> None:
    """e3 S7 critique L-7: the EXIT trap removes the secret header file, the
    cookie jar and the last body, and keeps the log. The paid path cannot run
    here, so the trap's handler is run alone against a scratch ``$WORK``."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "trap on_exit EXIT" in text and "trap stop_console EXIT" not in text
    stop = text[text.index("stop_console() {") : text.index("on_exit() {")]
    handler = text[text.index("on_exit() {") : text.index("trap on_exit EXIT")]
    for name in ("session.hdr", "cookies", "body", "console.log"):
        (tmp_path / name).write_text("x")
    script = f'WORK="{tmp_path}"; JAR="$WORK/cookies"; CONSOLE_PID=""\n{stop}\n{handler}\non_exit\n'
    result = subprocess.run([BASH, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == ["console.log"]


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


def test_seed_script_stops_at_intake_complete_and_leaves_plan_001_for_the_live_demo() -> None:
    """Rehearsal 2 restructure (build plan §3.0 e1.3): the seed runs intake-001 only;
    plan-001 is the live run, so the seed must not launch it or mark its milestone."""
    lines = [ln.strip() for ln in SCRIPT.read_text(encoding="utf-8").splitlines()]
    launches = [ln for ln in lines if ln.startswith("launch ")]
    statuses = [ln for ln in lines if ln.startswith("set_status ")]

    assert launches == ["launch intake-001 false"]
    assert statuses == [
        "set_status intake-discovery completed",
        "set_status execution-planning in_progress",
    ]
