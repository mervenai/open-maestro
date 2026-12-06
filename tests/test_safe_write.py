"""The shared writer for console-edited project files (e3 S0, MAE-288 AC3, DN-e3.3)."""

from __future__ import annotations

import os
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from open_maestro.project_state import GITIGNORE_CONTENT
from open_maestro.ui import safe_write
from open_maestro.ui.safe_write import (
    DRIFT,
    SYMLINK_REFUSED,
    TRACKED_BY_GIT,
    WriteRefusedError,
    etag_of,
    is_tracked_by_git,
    read_state_file,
    write_state_file,
)

T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
    )


@pytest.fixture
def state(tmp_path: Path) -> Path:
    return tmp_path / "project" / ".open-maestro"


def _clock(start: datetime = T0) -> object:
    ticks = iter(start + timedelta(seconds=i) for i in range(1000))
    return lambda: next(ticks)


def test_gitignore_is_written_before_the_file(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: retro lesson 3: no write may leave untracked files in a client repo."""
    seen: list[bool] = []
    real = safe_write.ensure_state_gitignore

    def spy(d: Path) -> bool:
        seen.append((d / "console.yaml").exists())
        return real(d)

    monkeypatch.setattr(safe_write, "ensure_state_gitignore", spy)
    write_state_file(state / "console.yaml", b"a: 1\n", state_dir=state)
    assert seen == [False]
    assert (state / ".gitignore").read_text() == GITIGNORE_CONTENT
    assert (state / "console.yaml").read_bytes() == b"a: 1\n"


def test_a_new_repo_stays_clean(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    state = root / ".open-maestro"
    write_state_file(state / "console.yaml", b"a: 1\n", state_dir=state)
    write_state_file(state / "console.yaml", b"a: 2\n", state_dir=state)
    status = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True
    )
    assert status.stdout == ""


def test_a_tracked_file_is_refused_unless_confirmed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    state = root / ".open-maestro"
    state.mkdir(parents=True)
    target = state / "capabilities.yaml"
    target.write_text("models: {}\n")
    _git(root, "init", "-q")
    _git(root, "add", "-f", ".open-maestro/capabilities.yaml")
    assert is_tracked_by_git(target)
    with pytest.raises(WriteRefusedError) as refused:
        write_state_file(target, b"x: 1\n", state_dir=state)
    assert refused.value.code == TRACKED_BY_GIT
    assert target.read_text() == "models: {}\n"
    write_state_file(target, b"x: 1\n", state_dir=state, confirm_tracked=True)
    assert target.read_bytes() == b"x: 1\n"


def test_outside_a_repo_nothing_is_tracked(state: Path) -> None:
    state.mkdir(parents=True)
    (state / "f").write_text("x")
    assert not is_tracked_by_git(state / "f")


def test_first_backup_kept_then_five_timestamped(state: Path) -> None:
    target = state / "capabilities.yaml"
    state.mkdir(parents=True)
    target.write_bytes(b"# original, with a comment\n")
    clock = _clock()
    for n in range(8):
        write_state_file(target, f"v: {n}\n".encode(), state_dir=state, now=clock)  # type: ignore[arg-type]
    assert (state / "capabilities.yaml.bak").read_bytes() == b"# original, with a comment\n"
    stamped = sorted(state.glob("capabilities.yaml.bak.*"))
    assert len(stamped) == 5
    # The newest backup holds the version before the last write.
    assert stamped[-1].read_bytes() == b"v: 6\n"
    assert stamped[-1].name.endswith("Z")
    assert target.read_bytes() == b"v: 7\n"


def test_no_backup_when_the_file_is_new(state: Path) -> None:
    write_state_file(state / "console.yaml", b"a: 1\n", state_dir=state)
    assert not list(state.glob("console.yaml.bak*"))


def test_a_symlink_target_is_refused(state: Path, tmp_path: Path) -> None:
    state.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere.yaml"
    elsewhere.write_text("keep\n")
    (state / "console.yaml").symlink_to(elsewhere)
    with pytest.raises(WriteRefusedError) as refused:
        write_state_file(state / "console.yaml", b"x\n", state_dir=state)
    assert refused.value.code == SYMLINK_REFUSED
    assert elsewhere.read_text() == "keep\n"


def test_a_path_outside_the_state_dir_is_a_programming_error(state: Path) -> None:
    with pytest.raises(ValueError):
        write_state_file(state / "sub" / "x.yaml", b"x", state_dir=state)
    with pytest.raises(ValueError):
        write_state_file(state / ".." / "x.yaml", b"x", state_dir=state)


def test_the_mode_is_preserved(state: Path) -> None:
    state.mkdir(parents=True)
    target = state / "capabilities.yaml"
    target.write_text("a: 1\n")
    target.chmod(0o600)
    write_state_file(target, b"a: 2\n", state_dir=state)
    assert target.stat().st_mode & 0o777 == 0o600


def test_a_new_file_gets_the_default_mode(state: Path) -> None:
    write_state_file(state / "console.yaml", b"a: 1\n", state_dir=state)
    assert (state / "console.yaml").stat().st_mode & 0o777 == safe_write.NEW_FILE_MODE


def test_etag_mismatch_is_drift_and_leaves_the_file(state: Path) -> None:
    target = state / "console.yaml"
    tag = write_state_file(target, b"a: 1\n", state_dir=state)
    assert read_state_file(target) == (b"a: 1\n", tag)
    with pytest.raises(WriteRefusedError) as refused:
        write_state_file(target, b"a: 2\n", state_dir=state, expected_etag=etag_of(b"other"))
    assert refused.value.code == DRIFT
    assert target.read_bytes() == b"a: 1\n"
    assert write_state_file(target, b"a: 2\n", state_dir=state, expected_etag=tag) == etag_of(
        b"a: 2\n"
    )


def test_absent_and_empty_share_a_tag(state: Path) -> None:
    assert read_state_file(state / "missing.yaml") == (None, etag_of(b""))


def test_two_threads_with_one_tag_give_one_drift(
    state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: read-check-replace must be atomic: both saw the same tag, one wins."""
    target = state / "capabilities.yaml"
    tag = write_state_file(target, b"v: 0\n", state_dir=state)
    barrier = threading.Barrier(2)
    real_read = safe_write.read_state_file

    def slow_read(path: Path) -> tuple[bytes | None, str]:
        out = real_read(path)
        threading.Event().wait(0.05)
        return out

    monkeypatch.setattr(safe_write, "read_state_file", slow_read)
    results: list[str] = []

    def worker(n: int) -> None:
        barrier.wait()
        try:
            write_state_file(target, f"v: {n}\n".encode(), state_dir=state, expected_etag=tag)
            results.append("ok")
        except WriteRefusedError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=worker, args=(n,)) for n in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [DRIFT, "ok"]
    assert target.read_bytes() in {b"v: 1\n", b"v: 2\n"}


def test_a_failed_write_leaves_no_temp_file(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = state / "console.yaml"
    write_state_file(target, b"a: 1\n", state_dir=state)

    def boom(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(safe_write.os, "replace", boom)
    with pytest.raises(OSError):
        write_state_file(target, b"a: 2\n", state_dir=state)
    assert target.read_bytes() == b"a: 1\n"
    assert not list(state.glob(".console.yaml.*.tmp"))


@pytest.mark.parametrize(
    ("returncode", "stderr", "tracked"),
    [
        (0, b"", True),
        (1, b"error: pathspec 'x' did not match any file(s) known to git", False),
        (128, b"fatal: not a git repository (or any of the parent directories): .git", False),
        (128, b"fatal: detected dubious ownership in repository at '/p'", True),
    ],
)
def test_git_failures_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, returncode: int, stderr: bytes, tracked: bool
) -> None:
    """Why: a git that cannot answer must not let a committed file be overwritten."""
    done = subprocess.CompletedProcess(args=[], returncode=returncode, stdout=b"", stderr=stderr)
    monkeypatch.setattr(safe_write.subprocess, "run", lambda *a, **k: done)
    assert is_tracked_by_git(tmp_path / "f") is tracked


def test_a_git_timeout_fails_closed_and_no_git_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def timeout(*a: object, **k: object) -> None:
        raise subprocess.TimeoutExpired(cmd="git", timeout=1)

    def missing(*a: object, **k: object) -> None:
        raise FileNotFoundError("git")

    monkeypatch.setattr(safe_write.subprocess, "run", timeout)
    assert is_tracked_by_git(tmp_path / "f") is True
    monkeypatch.setattr(safe_write.subprocess, "run", missing)
    assert is_tracked_by_git(tmp_path / "f") is False


def test_a_planted_lock_or_backup_link_is_never_written_through(
    state: Path, tmp_path: Path
) -> None:
    target = state / "capabilities.yaml"
    write_state_file(target, b"v: 0\n", state_dir=state)
    victim = tmp_path / "victim"
    # A dangling .bak link: the original goes to a timestamped backup instead.
    (state / "capabilities.yaml.bak").symlink_to(victim)
    write_state_file(target, b"v: 1\n", state_dir=state, now=_clock())  # type: ignore[arg-type]
    assert not victim.exists()
    assert [p.read_bytes() for p in state.glob("capabilities.yaml.bak.*")] == [b"v: 0\n"]
    # A planted lock link: refused, file untouched.
    (state / "capabilities.yaml.lock").unlink()
    (state / "capabilities.yaml.lock").symlink_to(victim)
    with pytest.raises(WriteRefusedError) as refused:
        write_state_file(target, b"v: 2\n", state_dir=state)
    assert refused.value.code == SYMLINK_REFUSED
    assert not victim.exists() and target.read_bytes() == b"v: 1\n"
