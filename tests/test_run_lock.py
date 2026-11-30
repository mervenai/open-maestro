"""Cross-surface run lock tests (MAE-116, design §7.8).

Unit tests for ``turns.lock.RunLock`` (acquire/release, held, stale and
unparsable reclaim, ownership-checked release), TurnService contention through
two concurrent ``run()`` tasks, release on error/cancellation, a SIGKILLed
holder process, and the one-shot CLI refusing with exit code 2.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from test_turn_service import StubIO, _service, make_project

from open_maestro.turns import ConversationState, TurnRequest
from open_maestro.turns.lock import (
    LOCK_RELPATH,
    LockHolder,
    RunLock,
    RunLockHeld,
    pid_alive,
    refusal_message,
)

REQUEST = {"text": "hello", "runtime": "fake", "model": "fake-model", "chain": False}


def _lock_path(root: Path) -> Path:
    return root / ".open-maestro" / "run.lock"


def _dead_pid() -> int:
    """Why/What: a pid that is certainly not running: a reaped child's.
    Test: pid_alive(_dead_pid()) is False."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _write_lock(root: Path, content: str) -> Path:
    path = _lock_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


# --- RunLock unit tests -----------------------------------------------------


def test_acquire_writes_holder_and_release_removes(tmp_path: Path) -> None:
    """Why/What: the basic cycle: the file holds {pid, surface, run_id, started}
    while held and is gone after release (and after the ``with`` block).
    Test: this test."""
    handle = RunLock(tmp_path).acquire("repl", "run-1")
    data = json.loads(_lock_path(tmp_path).read_text(encoding="utf-8"))
    assert set(data) == {"pid", "surface", "run_id", "started"}
    assert (data["pid"], data["surface"], data["run_id"]) == (os.getpid(), "repl", "run-1")
    handle.release()
    assert not _lock_path(tmp_path).exists()

    with RunLock(tmp_path).acquire("ui", "run-2"):
        assert _lock_path(tmp_path).exists()
    assert not _lock_path(tmp_path).exists()
    assert not list((tmp_path / ".open-maestro").glob(".run.lock.*")), "temp file leaked"


def test_second_acquire_raises_held_with_holder_fields(tmp_path: Path) -> None:
    """Why/What: a live holder (here: this process) refuses at once, naming itself.
    Test: this test."""
    with RunLock(tmp_path).acquire("ui", "run-1"):
        with pytest.raises(RunLockHeld) as info:
            RunLock(tmp_path).acquire("repl", "run-2")
    holder = info.value.holder
    assert (holder.pid, holder.surface, holder.run_id) == (os.getpid(), "ui", "run-1")
    assert info.value.message == refusal_message(holder)
    assert f"pid {os.getpid()}, surface ui, started {holder.started}" in info.value.message
    assert LOCK_RELPATH in info.value.message


def test_dead_pid_lock_is_reclaimed_with_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Why/What: a crashed run's lock must not wedge the project.
    Test: this test."""
    dead = _dead_pid()
    assert not pid_alive(dead)
    stale = LockHolder(pid=dead, surface="ui", run_id="old", started="2026-01-01T00:00:00+00:00")
    _write_lock(tmp_path, stale.to_json())
    with caplog.at_level(logging.WARNING, logger="open_maestro.turns.lock"):
        handle = RunLock(tmp_path).acquire("repl", "new")
    assert "Reclaiming stale run lock" in caplog.text
    assert f"pid {dead}" in caplog.text and "run_id old" in caplog.text
    data = json.loads(_lock_path(tmp_path).read_text(encoding="utf-8"))
    assert (data["pid"], data["run_id"]) == (os.getpid(), "new")
    handle.release()


@pytest.mark.parametrize("content", ["", "not json", '{"pid": "x"}', '{"pid": 1}', "[1, 2]"])
def test_unparsable_lock_is_reclaimed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: str
) -> None:
    """Why/What: a corrupt or foreign lock file reads as stale, not as held.
    Test: this test."""
    _write_lock(tmp_path, content)
    with caplog.at_level(logging.WARNING, logger="open_maestro.turns.lock"):
        with RunLock(tmp_path).acquire("cli", "new") as handle:
            assert handle.holder.run_id == "new"
    assert "Reclaiming unparsable run lock" in caplog.text


def test_release_is_idempotent_and_spares_foreign_locks(tmp_path: Path) -> None:
    """Why/What: release twice is fine; a lock retaken by someone else survives.
    Test: this test."""
    handle = RunLock(tmp_path).acquire("repl", "mine")
    handle.release()
    handle.release()  # no file: no error

    handle = RunLock(tmp_path).acquire("repl", "mine")
    foreign = LockHolder(pid=os.getpid(), surface="ui", run_id="theirs", started="t")
    _lock_path(tmp_path).write_text(foreign.to_json(), encoding="utf-8")
    handle.release()
    assert json.loads(_lock_path(tmp_path).read_text())["run_id"] == "theirs"


def test_pid_alive_treats_eperm_as_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why/What: another user's live process (EPERM) still holds the lock.
    Test: this test."""

    def deny(_pid: int, _sig: int) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "kill", deny)
    assert pid_alive(12345)


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is POSIX-only")
def test_sigkilled_holder_is_reclaimed(tmp_path: Path) -> None:
    """Why: crash safety: a holder killed without running its ``finally``.
    What: a child acquires and sleeps; SIGKILL it; the next acquire reclaims.
    Test: this test."""
    code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from open_maestro.turns.lock import RunLock\n"
        "RunLock(Path(sys.argv[1])).acquire('ui', 'child-run')\n"
        "print('held', flush=True)\n"
        "time.sleep(60)\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert child.stdout is not None and child.stdout.readline().strip() == "held"
        with pytest.raises(RunLockHeld) as info:
            RunLock(tmp_path).acquire("repl", "parent-run")
        assert (info.value.holder.pid, info.value.holder.run_id) == (child.pid, "child-run")
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=10)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    assert _lock_path(tmp_path).exists(), "SIGKILL must leave the lock behind"
    with RunLock(tmp_path).acquire("repl", "parent-run") as handle:
        assert handle.holder.run_id == "parent-run"


# --- TurnService ------------------------------------------------------------


async def test_concurrent_turns_second_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: the story's acceptance: a turn submitted while another runs is refused.
    What: turn A blocks inside the runtime holding the lock; turn B in another
    task gets executed=False, the error and a warning notify, and writes no
    run record; A completes and the lock is gone.
    Test: this test."""
    root = make_project(tmp_path, monkeypatch)
    started, release = asyncio.Event(), asyncio.Event()

    async def block() -> None:
        started.set()
        await release.wait()

    calls_a: list[dict[str, Any]] = []
    task_a = asyncio.create_task(
        _service(root, calls_a, on_call=block).run(
            TurnRequest(**REQUEST, surface="ui"), ConversationState()
        )
    )
    await started.wait()

    io_b = StubIO()
    calls_b: list[dict[str, Any]] = []
    state_b = ConversationState()
    outcome_b = await asyncio.create_task(
        _service(root, calls_b, io=io_b).run(TurnRequest(**REQUEST), state_b)
    )
    assert outcome_b.executed is False and outcome_b.cancelled is False
    assert outcome_b.error is not None
    assert outcome_b.error.startswith(
        f"Another Maestro run is active in this project (pid {os.getpid()}, surface ui, started "
    )
    assert outcome_b.error.endswith(f"Wait for it or remove {LOCK_RELPATH} if it is stale.")
    assert io_b.notices == [("warning", outcome_b.error)]
    assert calls_b == [] and state_b.turn == 0
    runs = list((root / ".open-maestro" / "runs").glob("*.yaml"))
    assert len(runs) == 1, "the refused turn must not write a run record"

    release.set()
    outcome_a = await task_a
    assert outcome_a.executed and outcome_a.error is None
    assert not _lock_path(root).exists()


async def test_lock_released_after_error_and_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why/What: the lock is freed on a failing runtime and on outer
    cancellation (CancelledError), so the next turn proceeds.
    Test: this test."""
    root = make_project(tmp_path, monkeypatch)

    def boom() -> None:
        raise RuntimeError("backend exploded")

    outcome = await _service(root, [], on_call=boom).run(
        TurnRequest(**REQUEST), ConversationState()
    )
    assert outcome.error and not _lock_path(root).exists()

    started = asyncio.Event()

    async def hang() -> None:
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(
        _service(root, [], on_call=hang).run(TurnRequest(**REQUEST), ConversationState())
    )
    await started.wait()
    assert _lock_path(root).exists()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not _lock_path(root).exists()

    outcome = await _service(root, []).run(TurnRequest(**REQUEST), ConversationState())
    assert outcome.executed and outcome.error is None


async def test_stale_lock_reclaimed_by_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why/What: story acceptance 2: a dead-pid lock is reclaimed and the turn runs.
    Test: this test."""
    root = make_project(tmp_path, monkeypatch)
    stale = LockHolder(pid=_dead_pid(), surface="ui", run_id="old", started="t")
    _write_lock(root, stale.to_json())
    io = StubIO()
    outcome = await _service(root, [], io=io).run(TurnRequest(**REQUEST), ConversationState())
    assert outcome.executed and outcome.error is None
    assert not [n for n in io.notices if n[0] == "warning"]
    assert not _lock_path(root).exists()


# --- one-shot CLI (separate process) -----------------------------------------


def _run_cli(cwd: Path, home: Path) -> subprocess.CompletedProcess[str]:
    # A dummy OpenAI key makes the openai SDK runtime "available", so the
    # --dry-run turn resolves a runtime without claude/kimi on PATH (CI has
    # neither); --dry-run never calls the API.
    env = {
        **os.environ,
        "MAESTRO_MEMORY_BACKEND": "none",
        "HOME": str(home),
        "OPENAI_API_KEY": "sk-test",
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "open_maestro.cli",
            "x",
            "--dry-run",
            "--no-memory",
            "--no-llm-route",
            "--skip-sync",
        ],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_cli_refuses_with_exit_2_while_lock_held(tmp_path: Path) -> None:
    """Why: the one-shot path (``maestro "<prompt>"``) must honour the lock too.
    What: with this process holding the lock, a real ``maestro x --dry-run``
    exits 2 with the refusal on stderr; once released it exits 0 and leaves no lock.
    Test: this test."""
    project, home = tmp_path / "project", tmp_path / "home"
    project.mkdir()
    home.mkdir()
    with RunLock(project).acquire("ui", "holder-run") as handle:
        held = _run_cli(project, home)
    assert held.returncode == 2, held.stderr
    assert refusal_message(handle.holder) in held.stderr
    assert held.stdout == ""

    free = _run_cli(project, home)
    assert free.returncode == 0, free.stderr
    assert not _lock_path(project).exists()


@pytest.mark.parametrize("bad", ["web", "", "REPL"])
def test_acquire_rejects_an_unknown_surface(tmp_path: Path, bad: str) -> None:
    """MAE-164: the lock records the same surface vocabulary as run records."""
    with pytest.raises(ValueError, match="surface"):
        RunLock(tmp_path).acquire(bad, "run-1")  # type: ignore[arg-type]
    assert not _lock_path(tmp_path).exists()


def test_holder_reports_a_live_lock_without_touching_it(tmp_path: Path) -> None:
    """Why: the console answers 409 with the holder before starting a run
    (MAE-126) and must never take or reclaim the lock to find out.
    What: live lock -> its holder; absent, dead-pid or garbage -> None, and
    the file is left in place. Test: this test."""
    lock = RunLock(tmp_path)
    assert lock.holder() is None
    with lock.acquire("repl", "r1"):
        holder = lock.holder()
        assert holder is not None
        assert (holder.pid, holder.surface, holder.run_id) == (os.getpid(), "repl", "r1")
    stale = LockHolder(pid=_dead_pid(), surface="ui", run_id="old", started="t")
    _write_lock(tmp_path, stale.to_json())
    assert lock.holder() is None and _lock_path(tmp_path).exists()
    _write_lock(tmp_path, "garbage")
    assert lock.holder() is None and _lock_path(tmp_path).read_text() == "garbage"
