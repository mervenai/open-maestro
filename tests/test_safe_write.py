"""The shared writer for console-edited project files (e3 S0, MAE-288 AC3, DN-e3.3)."""

from __future__ import annotations

import contextlib
import errno
import os
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from open_maestro.project_state import GITIGNORE_CONTENT
from open_maestro.ui import safe_write
from open_maestro.ui.safe_write import (
    DRIFT,
    LOCKED,
    NOT_A_FILE,
    PRECONDITION_REQUIRED,
    STATE_FILE_MAX_BYTES,
    STATE_NOT_IGNORED,
    SYMLINK_REFUSED,
    TOO_LARGE,
    TRACKED_BY_GIT,
    UNCONDITIONAL,
    WRITE_FAILED,
    DriftError,
    FileTooLargeError,
    LockTimeoutError,
    NotAFileError,
    PreconditionRequiredError,
    StateNotIgnoredError,
    SymlinkRefusedError,
    TrackedByGitError,
    WriteFailedError,
    WriteRefusedError,
    WriteResult,
    etag_of,
    is_tracked_by_git,
    read_state_file,
    require_if_match,
    write_state_file,
)

T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
SRC = str(Path(safe_write.__file__).resolve().parents[2])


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


def _clock(start: datetime = T0, step: timedelta = timedelta(seconds=1)) -> Callable[[], datetime]:
    ticks = iter(start + step * i for i in range(1000))
    return lambda: next(ticks)


def _write(path: Path, data: bytes, **kw: object) -> WriteResult:
    """A first write with no prior read (the one legitimate UNCONDITIONAL use)."""
    return write_state_file(path, data, state_dir=path.parent, expected_etag=UNCONDITIONAL, **kw)  # type: ignore[arg-type]


# -- the precondition (HIGH-1) ---------------------------------------------------


def test_the_precondition_has_no_default(state: Path) -> None:
    with pytest.raises(TypeError):
        write_state_file(state / "console.yaml", b"a: 1\n", state_dir=state)  # type: ignore[call-arg]
    assert not (state / "console.yaml").exists()


@pytest.mark.parametrize("tag", [None, ""])
def test_a_missing_precondition_is_428(state: Path, tag: str | None) -> None:
    target = state / "console.yaml"
    _write(target, b"a: 1\n")
    with pytest.raises(PreconditionRequiredError) as refused:
        write_state_file(target, b"a: 2\n", state_dir=state, expected_etag=tag)  # type: ignore[arg-type]
    assert (refused.value.code, refused.value.http_status) == (PRECONDITION_REQUIRED, 428)
    assert target.read_bytes() == b"a: 1\n"


@pytest.mark.parametrize("header", [None, "", "  ", '""'])
def test_require_if_match_refuses_an_absent_header(state: Path, header: str | None) -> None:
    with pytest.raises(PreconditionRequiredError):
        require_if_match(header, state / "console.yaml")


def test_require_if_match_unquotes_the_tag(state: Path) -> None:
    assert require_if_match(' "abc" ', state / "console.yaml") == "abc"
    assert require_if_match("abc", state / "console.yaml") == "abc"


def test_etag_mismatch_is_409_drift_and_leaves_the_file(state: Path) -> None:
    target = state / "console.yaml"
    tag = _write(target, b"a: 1\n").etag
    assert read_state_file(target) == (b"a: 1\n", tag)
    with pytest.raises(DriftError) as refused:
        write_state_file(target, b"a: 2\n", state_dir=state, expected_etag=etag_of(b"other"))
    assert (refused.value.code, refused.value.http_status) == (DRIFT, 409)
    assert target.read_bytes() == b"a: 1\n"
    assert write_state_file(target, b"a: 2\n", state_dir=state, expected_etag=tag) == WriteResult(
        etag_of(b"a: 2\n"), True
    )


def test_unconditional_is_explicit_and_writes_over_anything(state: Path) -> None:
    target = state / "console.yaml"
    _write(target, b"a: 1\n")
    target.write_bytes(b"changed elsewhere\n")
    assert _write(target, b"a: 2\n").changed
    assert target.read_bytes() == b"a: 2\n"
    assert repr(UNCONDITIONAL) == "UNCONDITIONAL"


def test_absent_and_empty_share_a_tag(state: Path) -> None:
    assert read_state_file(state / "missing.yaml") == (None, etag_of(b""))
    target = state / "new.yaml"
    assert write_state_file(target, b"x\n", state_dir=state, expected_etag=etag_of(None)).changed


# -- the .gitignore and git (MEDIUM a, d) ----------------------------------------


def test_gitignore_is_written_before_the_file(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: retro lesson 3: no write may leave untracked files in a client repo."""
    seen: list[bool] = []
    real = safe_write.ensure_state_gitignore

    def spy(d: Path) -> bool:
        seen.append((d / "console.yaml").exists())
        return real(d)

    monkeypatch.setattr(safe_write, "ensure_state_gitignore", spy)
    _write(state / "console.yaml", b"a: 1\n")
    assert seen == [False]
    assert (state / ".gitignore").read_text() == GITIGNORE_CONTENT
    assert (state / "console.yaml").read_bytes() == b"a: 1\n"


def test_a_failed_gitignore_refuses_the_write(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: ``ensure_state_gitignore`` never raises; a failure must not fail open."""
    state.mkdir(parents=True)
    monkeypatch.setattr(safe_write, "ensure_state_gitignore", lambda d: False)
    with pytest.raises(StateNotIgnoredError) as refused:
        _write(state / "console.yaml", b"a: 1\n")
    assert (refused.value.code, refused.value.http_status) == (STATE_NOT_IGNORED, 409)
    assert not (state / "console.yaml").exists()


def test_a_gitignore_that_does_not_cover_the_file_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    state = root / ".open-maestro"
    state.mkdir(parents=True)
    _git(root, "init", "-q")
    (state / ".gitignore").write_text("*\n!console.yaml\n")  # a user-edited file
    with pytest.raises(StateNotIgnoredError):
        _write(state / "console.yaml", b"a: 1\n")
    assert not (state / "console.yaml").exists()
    _write(state / "other.yaml", b"a: 1\n")  # still covered by "*"


def test_a_new_repo_stays_clean(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    state = root / ".open-maestro"
    tag = _write(state / "console.yaml", b"a: 1\n").etag
    write_state_file(state / "console.yaml", b"a: 2\n", state_dir=state, expected_etag=tag)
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
    tag = etag_of(target.read_bytes())
    with pytest.raises(TrackedByGitError) as refused:
        write_state_file(target, b"x: 1\n", state_dir=state, expected_etag=tag)
    assert (refused.value.code, refused.value.http_status) == (TRACKED_BY_GIT, 409)
    assert target.read_text() == "models: {}\n"
    write_state_file(target, b"x: 1\n", state_dir=state, expected_etag=tag, confirm_tracked=True)
    assert target.read_bytes() == b"x: 1\n"


def test_the_git_check_runs_inside_the_lock(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: a ``git add`` between the check and the replace is a TOCTOU."""
    held: list[bool] = []
    real = safe_write._check_git

    def spy(path: Path, confirm: bool) -> None:
        held.append(safe_write._thread_lock(path.resolve()).locked())
        real(path, confirm)

    monkeypatch.setattr(safe_write, "_check_git", spy)
    _write(state / "console.yaml", b"a: 1\n")
    assert held == [True]


def test_outside_a_repo_nothing_is_tracked(state: Path) -> None:
    state.mkdir(parents=True)
    (state / "f").write_text("x")
    assert not is_tracked_by_git(state / "f")


def _fake_git(rev_parse: tuple[int, bytes], ls_files: int) -> Callable[..., object]:
    def run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        if "rev-parse" in cmd:
            code, out = rev_parse
            # A localised message: only the exit code may be trusted.
            return subprocess.CompletedProcess(cmd, code, out, b"fatal: kein Git-Repository")
        return subprocess.CompletedProcess(cmd, ls_files, b"", b"")

    return run


@pytest.mark.parametrize(
    ("rev_parse", "ls_files", "dot_git", "tracked"),
    [
        ((0, b"true\n"), 0, True, True),
        ((0, b"true\n"), 1, True, False),
        ((0, b"true\n"), 128, True, True),  # e.g. dubious ownership on ls-files
        ((128, b""), 0, False, False),  # not a repository, whatever the locale
        ((128, b""), 0, True, True),  # a .git it cannot read: fail closed
    ],
)
def test_git_answers_by_exit_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rev_parse: tuple[int, bytes],
    ls_files: int,
    dot_git: bool,
    tracked: bool,
) -> None:
    """Why: a git that cannot answer must not let a committed file be overwritten,
    and a translated "not a git repository" must not read as "cannot answer"."""
    if dot_git:
        (tmp_path / ".git").mkdir()
    monkeypatch.setattr(safe_write.subprocess, "run", _fake_git(rev_parse, ls_files))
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


# -- backups (MEDIUM c, b) ---------------------------------------------------------


def test_first_backup_kept_then_five_timestamped(state: Path) -> None:
    target = state / "capabilities.yaml"
    state.mkdir(parents=True)
    target.write_bytes(b"# original, with a comment\n")
    clock = _clock()
    for n in range(8):
        _write(target, f"v: {n}\n".encode(), now=clock)
    assert (state / "capabilities.yaml.bak").read_bytes() == b"# original, with a comment\n"
    stamped = sorted(state.glob("capabilities.yaml.bak.*"))
    assert len(stamped) == 5
    # The newest backup holds the version before the last write.
    assert stamped[-1].read_bytes() == b"v: 6\n"
    assert stamped[-1].name.endswith("Z")
    assert target.read_bytes() == b"v: 7\n"


def test_an_identical_save_writes_nothing(state: Path) -> None:
    """Why: pressing Save twice must not evict the backup history."""
    target = state / "capabilities.yaml"
    state.mkdir(parents=True)
    target.write_bytes(b"v: 0\n")
    tag = _write(target, b"v: 1\n", now=_clock()).etag
    before = sorted(p.name for p in state.iterdir())
    inode = target.stat().st_ino
    for _ in range(3):
        assert write_state_file(target, b"v: 1\n", state_dir=state, expected_etag=tag) == (
            WriteResult(tag, changed=False)
        )
    assert sorted(p.name for p in state.iterdir()) == before
    assert target.stat().st_ino == inode


def test_a_backup_name_collision_gets_a_counter(state: Path) -> None:
    target = state / "capabilities.yaml"
    fixed = lambda: T0  # noqa: E731
    for n in range(4):
        _write(target, f"v: {n}\n".encode(), now=fixed)
    names = sorted(p.name.removeprefix("capabilities.yaml.bak") for p in state.glob("*.bak*"))
    stamp = T0.strftime("%Y%m%dT%H%M%S%fZ")
    assert names == ["", f".{stamp}", f".{stamp}.1"]


def test_no_backup_when_the_file_is_new(state: Path) -> None:
    _write(state / "console.yaml", b"a: 1\n")
    assert not list(state.glob("console.yaml.bak*"))


# -- refusals and failures (MEDIUM b, LOW 11) --------------------------------------


def test_a_symlink_target_is_refused(state: Path, tmp_path: Path) -> None:
    state.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere.yaml"
    elsewhere.write_text("keep\n")
    (state / "console.yaml").symlink_to(elsewhere)
    with pytest.raises(SymlinkRefusedError) as refused:
        _write(state / "console.yaml", b"x\n")
    assert (refused.value.code, refused.value.http_status) == (SYMLINK_REFUSED, 409)
    assert elsewhere.read_text() == "keep\n"


def test_a_symlinked_state_dir_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "project" / ".open-maestro"
    link.parent.mkdir()
    link.symlink_to(real)
    with pytest.raises(SymlinkRefusedError):
        _write(link / "console.yaml", b"x\n")
    assert list(real.iterdir()) == []


def test_a_directory_target_is_422(state: Path) -> None:
    (state / "console.yaml").mkdir(parents=True)
    with pytest.raises(NotAFileError) as refused:
        _write(state / "console.yaml", b"x\n")
    assert (refused.value.code, refused.value.http_status) == (NOT_A_FILE, 422)


def test_a_path_outside_the_state_dir_is_a_programming_error(state: Path) -> None:
    for path in (state / "sub" / "x.yaml", state / ".." / "x.yaml"):
        with pytest.raises(ValueError):
            write_state_file(path, b"x", state_dir=state, expected_etag=UNCONDITIONAL)


@pytest.mark.parametrize(
    ("where", "err"),
    [
        ("replace", errno.EACCES),
        ("mkstemp", errno.ENOSPC),
        ("fsync", errno.EIO),
    ],
)
def test_io_errors_are_500_write_failed_and_leave_the_file(
    state: Path, monkeypatch: pytest.MonkeyPatch, where: str, err: int
) -> None:
    target = state / "console.yaml"
    tag = _write(target, b"a: 1\n").etag

    def boom(*a: object, **k: object) -> None:
        raise OSError(err, os.strerror(err))

    owner = {"replace": safe_write.os, "mkstemp": safe_write.tempfile, "fsync": safe_write.os}
    monkeypatch.setattr(owner[where], where, boom)
    with pytest.raises(WriteFailedError) as failed:
        write_state_file(target, b"a: 2\n", state_dir=state, expected_etag=tag)
    assert (failed.value.code, failed.value.http_status) == (WRITE_FAILED, 500)
    assert isinstance(failed.value.__cause__, OSError) and failed.value.__cause__.errno == err
    assert "a: " not in failed.value.detail  # no content in the message
    monkeypatch.undo()
    assert target.read_bytes() == b"a: 1\n"
    assert not list(state.glob(".console.yaml.*.tmp"))


def test_every_refusal_is_a_write_refused_error() -> None:
    for cls in (
        DriftError,
        PreconditionRequiredError,
        TrackedByGitError,
        SymlinkRefusedError,
        StateNotIgnoredError,
        NotAFileError,
        LockTimeoutError,
        WriteFailedError,
    ):
        assert issubclass(cls, WriteRefusedError) and cls.http_status in {409, 422, 428, 500}


def test_the_mode_is_preserved(state: Path) -> None:
    state.mkdir(parents=True)
    target = state / "capabilities.yaml"
    target.write_text("a: 1\n")
    target.chmod(0o600)
    _write(target, b"a: 2\n")
    assert target.stat().st_mode & 0o777 == 0o600


def test_a_new_file_gets_the_default_mode(state: Path) -> None:
    _write(state / "console.yaml", b"a: 1\n")
    assert (state / "console.yaml").stat().st_mode & 0o777 == safe_write.NEW_FILE_MODE


def test_a_planted_lock_or_backup_link_is_never_written_through(
    state: Path, tmp_path: Path
) -> None:
    target = state / "capabilities.yaml"
    _write(target, b"v: 0\n")
    victim = tmp_path / "victim"
    # A dangling .bak link: the original goes to a timestamped backup instead.
    (state / "capabilities.yaml.bak").symlink_to(victim)
    _write(target, b"v: 1\n", now=_clock())
    assert not victim.exists()
    assert [p.read_bytes() for p in state.glob("capabilities.yaml.bak.*")] == [b"v: 0\n"]
    # A planted lock link: refused, file untouched.
    (state / "capabilities.yaml.lock").unlink()
    (state / "capabilities.yaml.lock").symlink_to(victim)
    with pytest.raises(SymlinkRefusedError):
        _write(target, b"v: 2\n")
    assert not victim.exists() and target.read_bytes() == b"v: 1\n"


# -- concurrency (MEDIUM g) ----------------------------------------------------------


@pytest.mark.parametrize("locked", [True, False])
def test_two_threads_with_one_tag_give_one_drift(
    state: Path, monkeypatch: pytest.MonkeyPatch, locked: bool
) -> None:
    """Why: read-check-replace must be atomic: both saw the same tag, one wins.
    What: the read every writer does under the lock waits for the other writer;
    with the real lock the second is still outside, so the barrier breaks and
    the second sees the first's bytes (drift). With the lock stubbed out both
    meet at the barrier and both pass the drift check (one may then trip over
    the other's backup): the race the lock closes is real."""
    target = state / "capabilities.yaml"
    tag = _write(target, b"v: 0\n").etag
    meet = threading.Barrier(2, timeout=0.5)
    real_read = safe_write._read_nofollow

    def interleaving_read(path: Path) -> tuple[bytes | None, int]:
        out = real_read(path)
        with contextlib.suppress(threading.BrokenBarrierError):
            meet.wait()
        return out

    @contextlib.contextmanager
    def no_lock(path: Path, timeout: float) -> Iterator[None]:
        yield

    monkeypatch.setattr(safe_write, "_read_nofollow", interleaving_read)
    if not locked:
        monkeypatch.setattr(safe_write, "_locked", no_lock)
    start = threading.Barrier(2)
    results: list[str] = []

    def worker(n: int) -> None:
        start.wait()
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
    if locked:
        assert sorted(results) == [DRIFT, "ok"]
    else:
        assert len(results) == 2 and DRIFT not in results
    assert target.read_bytes() in {b"v: 1\n", b"v: 2\n"}


def _python(code: str, *args: str) -> subprocess.Popen[str]:
    env = {**os.environ, "PYTHONPATH": SRC}
    return subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(code), *args],
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )


@pytest.mark.skipif(safe_write.fcntl is None, reason="flock needs fcntl")
def test_another_process_holding_the_lock_times_out_typed(state: Path) -> None:
    target = state / "capabilities.yaml"
    tag = _write(target, b"v: 0\n").etag
    holder = _python(
        """
        import fcntl, sys, time
        with open(sys.argv[1], "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            print("held", flush=True)
            time.sleep(30)
        """,
        str(state / "capabilities.yaml.lock"),
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        began = time.monotonic()
        with pytest.raises(LockTimeoutError) as refused:
            write_state_file(
                target, b"v: 1\n", state_dir=state, expected_etag=tag, lock_timeout=0.3
            )
        assert time.monotonic() - began >= 0.3  # it waited for the other process
        assert (refused.value.code, refused.value.http_status) == (LOCKED, 409)
        assert target.read_bytes() == b"v: 0\n"
    finally:
        holder.kill()
        holder.wait()
    assert write_state_file(target, b"v: 1\n", state_dir=state, expected_etag=tag).changed


@pytest.mark.skipif(safe_write.fcntl is None, reason="flock needs fcntl")
def test_two_processes_with_one_tag_give_one_drift(state: Path) -> None:
    """Why: only the ``flock`` serialises two console processes (no shared thread lock)."""
    target = state / "capabilities.yaml"
    tag = _write(target, b"v: 0\n").etag
    code = """
        import sys, time
        from pathlib import Path
        from open_maestro.ui import safe_write

        real = safe_write._read_nofollow

        def slow(path):
            out = real(path)
            time.sleep(0.3)  # widen the read-check-replace window
            return out

        safe_write._read_nofollow = slow
        target = Path(sys.argv[1])
        try:
            safe_write.write_state_file(
                target, sys.argv[3].encode(), state_dir=target.parent, expected_etag=sys.argv[2]
            )
            print("ok")
        except safe_write.WriteRefusedError as exc:
            print(exc.code)
        """
    procs = [_python(code, str(target), tag, f"v: {n}\n") for n in (1, 2)]
    results = sorted(p.communicate(timeout=30)[0].strip() for p in procs)
    assert results == [DRIFT, "ok"]
    assert target.read_bytes() in {b"v: 1\n", b"v: 2\n"}


def test_read_refuses_a_directory_a_fifo_and_a_link(state: Path, tmp_path: Path) -> None:
    """e3 S1 critique #6: the GET/start-up read never follows a link, never
    blocks on a FIFO (opened non-blocking) and refuses a directory."""
    (state / "dir.yaml").mkdir(parents=True)
    os.mkfifo(state / "fifo.yaml")
    target = tmp_path / "elsewhere.yaml"
    target.write_bytes(b"a: 1\n")
    (state / "link.yaml").symlink_to(target)
    for name in ("dir.yaml", "fifo.yaml"):
        with pytest.raises(NotAFileError) as refused:
            read_state_file(state / name)
        assert (refused.value.code, refused.value.http_status) == (NOT_A_FILE, 422)
    with pytest.raises(SymlinkRefusedError):
        read_state_file(state / "link.yaml")


def test_read_refuses_an_oversized_file(state: Path) -> None:
    state.mkdir(parents=True)
    target = state / "console.yaml"
    target.write_bytes(b"#" * STATE_FILE_MAX_BYTES)
    assert read_state_file(target)[0] == b"#" * STATE_FILE_MAX_BYTES
    target.write_bytes(b"#" * (STATE_FILE_MAX_BYTES + 1))
    with pytest.raises(FileTooLargeError) as refused:
        read_state_file(target)
    assert (refused.value.code, refused.value.http_status) == (TOO_LARGE, 422)
