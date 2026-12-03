"""Hardened, read-only git for the artifact diff (e2 B1.6, MAE-134; DN-e2-6).

Why: the artifact diff runs git in a project whose ``.git/config``,
``.gitattributes`` and ``.git/info/attributes`` an agent or a clone may have
written. ``git diff`` runs a repo-configured ``filter.<name>.clean`` /
``.process`` on stat-dirty work-tree files, and ``--no-ext-diff
--no-textconv`` plus ``core.fsmonitor=false`` do not stop it (PR #101 critique
H1). A view-only request must run no repo-configured command, reach no
network and write nothing.

What: every call is an argv list (no shell) through :func:`run_git`:

- **Environment** from a clean base: every ``GIT_*`` variable of the console's
  own environment is dropped (``GIT_DIR``, ``GIT_CONFIG_*``, ``GIT_EXTERNAL_DIFF``
  …), then ``GIT_TERMINAL_PROMPT=0``, ``GIT_LITERAL_PATHSPECS=1`` (no pathspec
  magic from file names), ``GIT_OPTIONAL_LOCKS=0``, ``GIT_NO_LAZY_FETCH=1``,
  ``GIT_ALLOW_PROTOCOL=`` (empty) and ``LC_ALL=C`` are added.
- **Flags**: ``--no-optional-locks``, ``core.fsmonitor=false``,
  ``core.quotePath=false``; diffs add ``--no-ext-diff --no-textconv
  --src-prefix=a/ --dst-prefix=b/``.
- **No network, no submodules** (v4.2.0 scan V2-01): a missing object is never
  fetched from a promisor remote, so ``uploadpack``, ``core.sshCommand``,
  credential helpers and ``ext::`` commands never run. Three layers, each
  enough on its own: an empty ``GIT_ALLOW_PROTOCOL`` allows no transport and
  overrides every ``protocol.*`` config, including the repo's own (a repo-level
  ``protocol.<name>.allow=always`` beats ``-c protocol.allow=never``, and a
  ``url.<base>.insteadOf`` may rewrite a remote to ``ext::``);
  ``GIT_NO_LAZY_FETCH=1`` skips the fetch (git >= 2.44; older git ignores
  it); ``-c protocol.allow=never`` covers the rest. Diffs pass
  ``--ignore-submodules=all``, so git starts no ``git status`` in a submodule
  (whose own config and ``info/attributes`` the filter override does not
  reach) and a gitlink is never a changed file. The config
  ``diff.ignoreSubmodules=all`` is set as well, but on its own it is not
  enough: ``submodule.<name>.ignore`` in ``.gitmodules`` overrides it, while
  the flag overrides that.
- **Filters off** (:func:`open_repo`): the configured filter names are listed
  without running anything (``git config --name-only -z --get-regexp
  ^filter\\.``), and each ``filter.<name>.clean``/``.smudge``/``.process`` is
  set to empty and ``.required`` to false through ``GIT_CONFIG_COUNT`` /
  ``GIT_CONFIG_KEY_n`` / ``GIT_CONFIG_VALUE_n`` (command-line scope: it beats
  every config file). ``GIT_ATTR_SOURCE`` is the empty tree (git >= 2.40), so
  the work tree's ``.gitattributes`` are not read; ``info/attributes`` and
  ``core.attributesFile`` still are, which the filter override covers. Older
  git ignores ``GIT_ATTR_SOURCE``; the override alone still stops the filter.
- **No index write**: every call reads a private copy of ``.git/index``
  (``GIT_INDEX_FILE``), made with its mtime kept so git's racy-entry check
  still compares content (build plan X-10). The copy is opened with
  ``O_NOFOLLOW`` and must be a regular file of at most ``INDEX_MAX_BYTES``
  (256 MiB); otherwise :class:`IndexRefused` and the diff is a notice (V2-03).
- **Bounded**: stdin closed, stderr dropped, stdout capped at 32 MiB, a
  ``GIT_TIMEOUT_S`` timeout per call (:class:`GitTimeout`), the child killed on
  timeout *and* on cancellation; path lists are split into argv chunks of at
  most ``ARGV_CHUNK_BYTES`` (``git diff`` and ``git ls-files`` have no
  ``--pathspec-from-file``), so a long list never hits ``E2BIG``. Any other
  ``OSError`` starting git is :class:`GitFailed`.

Test: tests/test_artifact_diff.py (H1 filter, env, index, timeout cases;
V2-01 ::test_a_promisor_remote_is_never_fetched,
::test_each_no_fetch_layer_alone_stops_a_lazy_fetch_of_a_base_blob,
::test_a_submodule_filter_never_runs).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import stat
import tempfile
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path

#: Every git call is killed after this many seconds (``GitTimeout``, 504).
GIT_TIMEOUT_S = 10.0
#: The most git output read per call; the rest is drained and dropped.
GIT_OUTPUT_MAX_BYTES = 32 * 1024 * 1024
#: The most path bytes passed on one git command line.
ARGV_CHUNK_BYTES = 64 * 1024
#: The largest ``.git/index`` copied per request (V2-03); a larger one is refused.
INDEX_MAX_BYTES = 256 * 1024 * 1024
#: A recorded ``git_head`` must look like a full SHA-1 or SHA-256 object name.
SHA_RE = re.compile(r"^[0-9a-f]{40,64}$")
#: The empty tree per object format: ``GIT_ATTR_SOURCE`` (no work-tree attributes).
EMPTY_TREE = {
    "sha1": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    "sha256": "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
}
#: Filter driver keys that name a command (plus ``required``, set to false).
FILTER_COMMAND_KEYS = ("clean", "smudge", "process")

_GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_LITERAL_PATHSPECS": "1",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "",
    "LC_ALL": "C",
}
_GIT_ARGV = (
    "git",
    "--no-optional-locks",
    "-c",
    "core.quotePath=false",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "diff.noprefix=false",
    "-c",
    "diff.mnemonicPrefix=false",
    "-c",
    "protocol.allow=never",
    "-c",
    "diff.ignoreSubmodules=all",
)
DIFF_ARGS = (
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--no-renames",
    "--ignore-submodules=all",
    "--relative",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)


class GitTimeout(TimeoutError):  # noqa: N818 - reads as a status
    """A git call ran past ``GIT_TIMEOUT_S``."""


class GitFailed(OSError):  # noqa: N818 - reads as a status
    """git could not be started (other than missing), or a matched file could
    not be read: the route answers 500 ``diff_failed``."""


class GitMissingError(OSError):
    """The ``git`` binary is missing: treated as a non-git project."""


class IndexRefused(Exception):  # noqa: N818 - reads as a status
    """The git index is a symlink, unreadable, not a regular file or over
    ``INDEX_MAX_BYTES``: answered with a notice, never diffed without it."""


def base_env() -> dict[str, str]:
    """Why: a console started from a git hook or a shell with ``GIT_DIR``,
    ``GIT_CONFIG_PARAMETERS`` or ``GIT_EXTERNAL_DIFF`` set must not steer the
    diff (critique L4).
    What: ``os.environ`` without any ``GIT_*`` variable, plus the hardened ones.
    Test: with GIT_DIR=/x in os.environ, "GIT_DIR" not in base_env().
    """
    clean = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    return {**clean, **_GIT_ENV}


async def _drain(stream: asyncio.StreamReader, cap: int) -> bytes:
    buf = bytearray()
    while chunk := await stream.read(65536):
        if len(buf) < cap:
            buf += chunk[: cap - len(buf)]
    return bytes(buf)


async def run_git(root: Path, *args: str, env: dict[str, str] | None = None) -> tuple[int, bytes]:
    """Why: one hardened, non-blocking way to ask git (DN-e2-6, build plan §7).
    What: runs ``git <hardening> -C root <args>`` (module docstring) with
    ``env`` over :func:`base_env`; returns (exit code, stdout). Raises
    ``GitTimeout`` after ``GIT_TIMEOUT_S``, ``GitMissingError`` when git is
    not installed, ``GitFailed`` on any other ``OSError`` starting it. The
    child is killed on timeout and when the caller is cancelled.
    Test: tests/test_artifact_diff.py::test_git_timeout_raises,
    ::test_a_cancelled_request_kills_git.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *_GIT_ARGV,
            "-C",
            str(root),
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**base_env(), **(env or {})},
        )
    except FileNotFoundError as exc:
        raise GitMissingError(str(exc)) from exc
    except OSError as exc:
        raise GitFailed(f"git {args[0]} could not start: {exc.strerror or exc}") from exc
    assert proc.stdout is not None
    try:
        out = await asyncio.wait_for(_drain(proc.stdout, GIT_OUTPUT_MAX_BYTES), GIT_TIMEOUT_S)
        code = await asyncio.wait_for(proc.wait(), GIT_TIMEOUT_S)
    except TimeoutError as exc:
        raise GitTimeout(f"git {args[0]} timed out after {GIT_TIMEOUT_S:g}s") from exc
    finally:
        if proc.returncode is None:
            proc.kill()
            with contextlib.suppress(ProcessLookupError):
                await asyncio.shield(proc.wait())
    return code, out


def nul_list(out: bytes) -> list[str]:
    """Why/What: ``-z`` output -> its non-empty entries. Test: b"a\\0b\\0" -> [a, b]."""
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def argv_chunks(paths: list[str], limit: int | None = None) -> Iterator[list[str]]:
    """Why: a command line has a size limit (``E2BIG``, critique M1).
    What: ``paths`` in order, split so each chunk's UTF-8 bytes stay under
    ``limit`` (default ``ARGV_CHUNK_BYTES``; one oversized path is a chunk of its own).
    Test: argv_chunks(["aa", "bb", "cc"], 6) -> [["aa", "bb"], ["cc"]] (a path costs len + 1).
    """
    limit = ARGV_CHUNK_BYTES if limit is None else limit
    chunk: list[str] = []
    size = 0
    for path in paths:
        cost = len(path.encode("utf-8", "surrogateescape")) + 1
        if chunk and size + cost > limit:
            yield chunk
            chunk, size = [], 0
        chunk.append(path)
        size += cost
    if chunk:
        yield chunk


async def in_work_tree(root: Path) -> bool:
    """Why/What: True when ``root`` is in a git work tree and git is installed.
    Test: tests/test_artifact_diff.py::test_not_a_git_repo_is_a_notice."""
    try:
        code, out = await run_git(root, "rev-parse", "--is-inside-work-tree")
    except GitMissingError:
        return False
    return code == 0 and out.strip() == b"true"


@dataclass(frozen=True)
class Repo:
    """Why: porcelain ``git diff <commit>`` rewrites ``.git/index`` to refresh
    stat-dirty entries even with ``--no-optional-locks``, and runs filters
    while doing so; a view-only request must do neither.
    What: a work tree plus the environment every call gets: the private index
    copy (``GIT_INDEX_FILE``), the filter override and ``GIT_ATTR_SOURCE``.
    Test: tests/test_artifact_diff.py::test_a_diff_request_does_not_touch_the_index,
    ::test_a_repo_clean_filter_never_runs.
    """

    root: Path
    env: dict[str, str] = field(default_factory=dict)

    async def git(self, *args: str) -> tuple[int, bytes]:
        """Why/What: ``run_git`` in this work tree with its env. Test: above."""
        return await run_git(self.root, *args, env=self.env)

    async def git_paths(self, *args: str, paths: list[str]) -> bytes:
        """Why/What: ``git <args> -- <paths>`` over argv chunks; the chunks'
        stdout concatenated in order. Test: ::test_many_files_do_not_overflow_argv."""
        out = bytearray()
        for chunk in argv_chunks(paths):
            _, part = await self.git(*args, "--", *chunk)
            out += part
        return bytes(out)


def filter_override(names: list[str]) -> dict[str, str]:
    """Why: H1: no repo-configured filter command may run.
    What: ``GIT_CONFIG_COUNT``/``KEY_n``/``VALUE_n`` setting every
    ``filter.<name>.{clean,smudge,process}`` of ``names`` to empty and
    ``.required`` to false.
    Test: filter_override(["x"])["GIT_CONFIG_KEY_0"] == "filter.x.clean".
    """
    pairs = [(f"filter.{name}.{key}", "") for name in names for key in FILTER_COMMAND_KEYS]
    pairs += [(f"filter.{name}.required", "false") for name in names]
    env = {"GIT_CONFIG_COUNT": str(len(pairs))}
    for n, (key, value) in enumerate(pairs):
        env[f"GIT_CONFIG_KEY_{n}"] = key
        env[f"GIT_CONFIG_VALUE_{n}"] = value
    return env


async def _filter_names(root: Path) -> list[str]:
    """Why/What: the subsection names of every configured ``filter.*`` key in
    any config scope, read without running a command (``git config`` only
    parses files). Test: ``filter.a.b.clean`` -> ["a.b"]."""
    _, out = await run_git(root, "config", "--name-only", "-z", "--get-regexp", r"^filter\.")
    names = {key.removeprefix("filter.").rpartition(".")[0] for key in nul_list(out)}
    return sorted(n for n in names if n)


def copy_index(real: str, copy: Path) -> None:
    """Why: V2-03: ``.git/index`` is agent-writable; a symlink to a huge file
    must not be copied in full on every view (the worker thread outlives the
    request timeout).
    What: copies ``real`` to ``copy`` keeping its times (racy entries are
    still compared by content, X-10); nothing when it does not exist. Opened
    with ``O_NOFOLLOW`` and checked by ``fstat`` before ``fdopen`` (which
    raises on a directory without closing the descriptor): ``IndexRefused``
    for a symlink, an unreadable or non-regular file or more than
    ``INDEX_MAX_BYTES``; the descriptor is closed on every path.
    Test: tests/test_artifact_diff.py::test_a_symlinked_or_oversized_index_is_a_notice,
    ::test_a_refused_index_leaks_no_file_descriptor.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(real, flags)
    except FileNotFoundError:
        return
    except PermissionError as exc:
        raise IndexRefused(real) from exc
    except OSError as exc:
        if Path(real).is_symlink():
            raise IndexRefused(real) from exc
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > INDEX_MAX_BYTES:
            raise IndexRefused(real)
        src = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with src:
        left = info.st_size  # what fstat saw: a file growing meanwhile is not followed
        with copy.open("wb") as dst:
            while left > 0 and (chunk := src.read(min(left, 1 << 20))):
                dst.write(chunk)
                left -= len(chunk)
    os.utime(copy, ns=(info.st_atime_ns, info.st_mtime_ns))


@contextlib.asynccontextmanager
async def open_repo(root: Path) -> AsyncIterator[Repo]:
    """Why/What: a :class:`Repo` whose index is a temp copy of the real one
    (:func:`copy_index`; none on an unborn repo with nothing staged), deleted
    on exit, with filters off and the attribute source the empty tree.
    Raises ``IndexRefused`` (a notice) for an index it will not copy.
    Test: as :class:`Repo`; ::test_a_same_size_rewrite_in_the_index_second_is_modified.
    """
    # Relative ``--git-path``: ``--path-format=absolute`` resolves a symlinked
    # index to its target, hiding the link from ``O_NOFOLLOW`` (V2-03).
    _, out = await run_git(root, "rev-parse", "--show-object-format", "--git-path", "index")
    lines = out.decode("utf-8", "surrogateescape").splitlines()
    fmt, rel = (lines + ["", ""])[:2]
    real = str(root / rel) if rel else ""
    env = filter_override(await _filter_names(root))
    if fmt.strip() in EMPTY_TREE:
        env["GIT_ATTR_SOURCE"] = EMPTY_TREE[fmt.strip()]
    with tempfile.TemporaryDirectory(prefix="maestro-diff-") as tmp:
        copy = Path(tmp) / "index"
        if real:
            try:
                await asyncio.to_thread(copy_index, real, copy)
            except OSError as exc:
                raise GitFailed(f"cannot copy the git index: {exc.strerror or exc}") from exc
        yield Repo(root, {**env, "GIT_INDEX_FILE": str(copy)})


async def commit(repo: Repo, ref: str) -> str | None:
    """Why/What: the full sha ``ref`` names when it is a commit, else None.
    ``--end-of-options`` keeps a ref from being read as an option.
    Test: commit(repo, "HEAD") on an unborn repo is None."""
    code, out = await repo.git("rev-parse", "--verify", "--quiet", "--end-of-options", ref)
    sha = out.decode("ascii", "replace").strip()
    return sha if code == 0 and SHA_RE.match(sha) else None
