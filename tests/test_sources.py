"""Tests for Git-based agent/skill source syncing."""

from __future__ import annotations

import contextlib
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from open_maestro.agents.loader import AgentLoader
from open_maestro.skills.registry import SkillRegistry
from open_maestro.sources.config import (
    CLAUDE_MPM_SKILLS_URL,
    DEFAULT_SKILL_SOURCE_NAME,
    SourceRegistry,
    default_source_name,
)
from open_maestro.sources.sync import (
    GitSource,
    SyncAborted,
    SyncControl,
    _fast_forward,
    resolve_remote_default_branch,
    sync_source,
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _commit_file(repo: Path, rel: str, content: str, message: str) -> None:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", message)


def _make_repo(repo: Path, default_branch: str) -> Path:
    """Create a local Git repo with an agent and a skill on *default_branch*.

    The branch is pinned with ``symbolic-ref`` (works on every git version,
    unlike ``git init -b`` >= 2.28) so the host's ``init.defaultBranch`` never
    leaks in; identity is repo-local so global git config is not needed.
    """
    repo.mkdir()
    (repo / "agents").mkdir()
    (repo / "skills").mkdir()

    (repo / "agents" / "frontend.md").write_text(
        "---\nid: frontend\nname: Frontend Engineer\nrole: engineer\n---\n\nUI work.\n"
    )
    (repo / "skills" / "react.md").write_text(
        "---\nid: react\nname: React\ntags: [frontend]\n---\n\nUse hooks.\n"
    )

    _git(repo, "init")
    _git(repo, "symbolic-ref", "HEAD", f"refs/heads/{default_branch}")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


@pytest.fixture
def tmp_git_repo(tmp_path: Path) -> Path:
    """Create a local Git repo whose default branch is ``main``."""
    return _make_repo(tmp_path / "upstream", "main")


@pytest.fixture
def master_git_repo(tmp_path: Path) -> Path:
    """Create a local Git repo whose default branch is ``master`` (MAE-151)."""
    return _make_repo(tmp_path / "upstream-master", "master")


class TestGitSourceSync:
    def test_clone_new_source(self, tmp_path: Path, tmp_git_repo: Path):
        source = GitSource(
            name="demo",
            kind="agents",
            url=str(tmp_git_repo),
            ref="main",
            subdir="agents",
        )
        updated = sync_source(source)

        assert updated.last_sync is not None
        assert updated.checkout_path.exists()
        assert (updated.content_path / "frontend.md").exists()

    def test_update_existing_source(self, tmp_path: Path, tmp_git_repo: Path):
        source = GitSource(
            name="demo",
            kind="agents",
            url=str(tmp_git_repo),
            ref="main",
            subdir="agents",
        )
        sync_source(source)

        # Add a new file upstream.
        (tmp_git_repo / "agents" / "backend.md").write_text(
            "---\nid: backend\nname: Backend Engineer\nrole: engineer\n---\n\nAPI work.\n"
        )
        subprocess.run(["git", "add", "."], cwd=tmp_git_repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "add backend"],
            cwd=tmp_git_repo,
            check=True,
            capture_output=True,
        )

        updated = sync_source(source, force=True)
        assert (updated.content_path / "backend.md").exists()

    def test_skip_sync_when_fresh(self, tmp_path: Path, tmp_git_repo: Path):
        source = GitSource(
            name="demo",
            kind="agents",
            url=str(tmp_git_repo),
            ref="main",
            subdir="agents",
        )
        sync_source(source)

        # Add a new file upstream.
        (tmp_git_repo / "agents" / "backend.md").write_text(
            "---\nid: backend\nname: Backend Engineer\nrole: engineer\n---\n\nAPI work.\n"
        )
        subprocess.run(["git", "add", "."], cwd=tmp_git_repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "add backend"],
            cwd=tmp_git_repo,
            check=True,
            capture_output=True,
        )

        # Sync with a long TTL should skip.
        updated = sync_source(source, ttl_seconds=3600)
        assert not (updated.content_path / "backend.md").exists()


class TestDefaultBranch:
    """MAE-151: sources without ``ref`` follow the remote default branch."""

    def test_resolve_remote_default_branch(self, master_git_repo: Path):
        assert resolve_remote_default_branch(str(master_git_repo)) == "master"

    def test_resolve_falls_back_to_main_when_remote_unavailable(self, tmp_path: Path):
        assert resolve_remote_default_branch(str(tmp_path / "no-such-repo")) == "main"

    def test_unset_ref_defaults_to_none(self):
        assert GitSource(name="x", kind="agents", url="u").ref is None

    def test_master_default_clone_and_update_without_ref(self, master_git_repo: Path):
        source = GitSource(name="demo", kind="agents", url=str(master_git_repo), subdir="agents")

        sync_source(source)
        assert (source.content_path / "frontend.md").exists()

        _commit_file(
            master_git_repo,
            "agents/backend.md",
            "---\nid: backend\nname: Backend\nrole: engineer\n---\n\nAPI work.\n",
            "add backend",
        )
        updated = sync_source(source, force=True)

        assert (updated.content_path / "backend.md").exists()
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=master_git_repo, capture_output=True, text=True
        ).stdout.strip()
        assert updated.last_remote_head == head

    def test_update_uses_branch_resolved_at_clone(self, master_git_repo: Path):
        # A fresh GitSource object (registry not saved between runs) must
        # still update against the branch persisted in the checkout.
        sync_source(GitSource(name="demo", kind="agents", url=str(master_git_repo)))
        _commit_file(master_git_repo, "agents/late.md", "late\n", "late")

        updated = sync_source(
            GitSource(name="demo", kind="agents", url=str(master_git_repo)), force=True
        )

        assert (updated.checkout_path / "agents" / "late.md").exists()

    def test_explicit_non_default_ref_is_respected(self, tmp_git_repo: Path):
        _git(tmp_git_repo, "checkout", "-q", "-b", "feature")
        _commit_file(tmp_git_repo, "agents/feature.md", "feature\n", "feature only")
        _git(tmp_git_repo, "checkout", "-q", "main")
        source = GitSource(
            name="demo", kind="agents", url=str(tmp_git_repo), ref="feature", subdir="agents"
        )

        sync_source(source)
        assert (source.content_path / "feature.md").exists()

        _git(tmp_git_repo, "checkout", "-q", "feature")
        _commit_file(tmp_git_repo, "agents/feature2.md", "more\n", "feature update")
        _git(tmp_git_repo, "checkout", "-q", "main")
        _commit_file(tmp_git_repo, "agents/main-only.md", "main\n", "main update")

        updated = sync_source(source, force=True)
        assert updated.ref == "feature"
        assert (updated.content_path / "feature2.md").exists()
        assert not (updated.content_path / "main-only.md").exists()


class TestSourceRegistry:
    def test_round_trip_save_load(self, tmp_path: Path):
        registry = SourceRegistry()
        registry.add(GitSource(name="skills", kind="skills", url="https://example.com/s"))
        registry.add(GitSource(name="agents", kind="agents", url="https://example.com/a"))

        path = tmp_path / "sources.yaml"
        registry.save(path)

        loaded = SourceRegistry.load(path)
        assert len(loaded.sources) == 2
        assert loaded.get("skills", "skills").url == "https://example.com/s"

    def test_round_trip_keeps_unset_and_explicit_ref(self, tmp_path: Path):
        registry = SourceRegistry()
        registry.add(GitSource(name="follow", kind="skills", url="https://example.com/f"))
        registry.add(GitSource(name="pinned", kind="skills", url="https://x/p", ref="v2"))
        path = tmp_path / "sources.yaml"
        registry.save(path)

        assert "ref: main" not in path.read_text()
        loaded = SourceRegistry.load(path)
        assert loaded.get("follow", "skills").ref is None
        assert loaded.get("pinned", "skills").ref == "v2"

    def test_add_replaces_existing(self, tmp_path: Path):
        registry = SourceRegistry()
        registry.add(GitSource(name="skills", kind="skills", url="https://old"))
        registry.add(GitSource(name="skills", kind="skills", url="https://new"))
        assert len(registry.sources) == 1
        assert registry.sources[0].url == "https://new"

    def test_default_source_name(self):
        assert (
            default_source_name("https://github.com/bobmatnyc/claude-mpm-skills", "skills")
            == "skills"
        )
        assert default_source_name("https://github.com/user/my-agents.git", "agents") == "my-agents"

    def test_default_skill_source_when_registry_missing(self, tmp_path: Path):
        missing = tmp_path / "does-not-exist.yaml"
        loaded = SourceRegistry.load(missing)
        source = loaded.get(DEFAULT_SKILL_SOURCE_NAME, "skills")
        assert source is not None
        assert source.url == CLAUDE_MPM_SKILLS_URL
        assert "docs/**/*.md" in source.exclude

    def test_default_sources_not_added_when_registry_exists(self, tmp_path: Path):
        path = tmp_path / "sources.yaml"
        path.write_text("sources: []\n")
        loaded = SourceRegistry.load(path)
        assert loaded.get(DEFAULT_SKILL_SOURCE_NAME, "skills") is None


class TestSkillRegistryExclude:
    def test_skips_excluded_paths(self, tmp_path: Path):
        (tmp_path / "README.md").write_text("# readme")
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "guide.md").write_text("---\nid: guide\n---\n")
        skill_dir = tmp_path / "universal" / "web"
        skill_dir.mkdir(parents=True)
        (skill_dir / "api.md").write_text("---\nid: api-design\n---\nDesign APIs.\n")

        registry = SkillRegistry.from_directory(
            tmp_path,
            exclude=["**/README.md", "docs/**/*.md"],
        )
        ids = {skill.id for skill in registry.list()}
        assert "api-design" in ids
        assert "guide" not in ids
        assert "README" not in ids


class TestAgentLoaderSources:
    def test_loads_agents_from_source(self, tmp_path: Path, tmp_git_repo: Path):
        source = GitSource(
            name="demo",
            kind="agents",
            url=str(tmp_git_repo),
            ref="main",
            subdir="agents",
        )
        sync_source(source)

        registry = AgentLoader.load_tiered_dirs(
            None,
            None,
            tmp_path / "empty",
            agent_sources=[source],
        )
        assert "frontend" in {agent.id for agent in registry.list()}

    def test_loads_skills_from_source(self, tmp_path: Path, tmp_git_repo: Path):
        source = GitSource(
            name="demo",
            kind="skills",
            url=str(tmp_git_repo),
            ref="main",
            subdir="skills",
        )
        sync_source(source)

        agent_source = tmp_path / "agents"
        agent_source.mkdir()
        (agent_source / "fe.md").write_text(
            "---\nid: fe\nname: FE\nrole: engineer\nskills:\n  - react\n---\n\nDo UI.\n"
        )

        registry = AgentLoader.load_tiered_dirs(
            agent_source,
            None,
            tmp_path / "empty",
            skill_sources=[source],
        )
        fe = registry.get("fe")
        assert "Use hooks" in fe.instructions


class TestGitArgumentInjection:
    """impl-005 scan (2026-11-30): a source URL or ref starting with ``-`` must
    reach git as a repository/ref, never as an option such as ``--upload-pack``
    (CWE-88), which git runs as a local command."""

    @pytest.mark.parametrize(
        "call",
        [
            lambda url: resolve_remote_default_branch(url),
            lambda url: sync_source(GitSource(name="evil", kind="agents", url=url)),
            lambda url: sync_source(GitSource(name="evil", kind="agents", url=url, ref="main")),
        ],
        ids=["resolve-default-branch", "clone-unset-ref", "clone-explicit-ref"],
    )
    def test_option_like_url_is_not_executed(self, tmp_path: Path, call):
        marker = tmp_path / "pwned"

        with contextlib.suppress(RuntimeError):  # git rejects the bogus repository
            call(f"--upload-pack=touch {marker};false")

        assert not marker.exists()

    def test_option_like_ref_is_not_executed_on_fetch(self, tmp_path: Path, tmp_git_repo: Path):
        # A ref reaches fetch only when the remote advertises it, so call the
        # fast-forward step directly rather than through sync_source.
        source = sync_source(GitSource(name="demo", kind="agents", url=str(tmp_git_repo)))
        marker = tmp_path / "pwned"

        with contextlib.suppress(RuntimeError):
            _fast_forward(source.checkout_path, f"--upload-pack=touch {marker};false")

        assert not marker.exists()


# --- e3 S3 (MAE-294, DN-e3.7): one overall deadline, process-group kill, cleanup.

FAKE_GIT = """#!/bin/sh
# A fake git (no network): logs each call, then behaves per FAKE_GIT_HANG.
echo "$*" >> "$FAKE_GIT_LOG.args"
while [ "$1" = "-c" ]; do shift 2; done
echo "$1" >> "$FAKE_GIT_LOG"
case "$1" in
  clone)
    for last in "$@"; do :; done
    mkdir -p "$last/.git" && touch "$last/.git/index.lock"
    ;;
  fetch|ls-remote|rev-parse)
    mkdir -p .git 2>/dev/null && touch .git/shallow.lock 2>/dev/null
    if [ "$1" != "$FAKE_GIT_HANG" ]; then
      [ "$1" = rev-parse ] && sleep "${FAKE_GIT_STEP:-0}"
      [ "$1" = ls-remote ] && sleep "${FAKE_GIT_STEP:-0}" && echo "abc123	HEAD"
      [ "$1" = rev-parse ] && echo "def456"
      exit 0
    fi
    ;;
  *) exit 0 ;;
esac
# A grandchild (ignores SIGTERM when FAKE_GIT_STUBBORN is set) keeps the pipe open.
if [ -n "$FAKE_GIT_STUBBORN" ]; then (trap '' TERM; exec sleep 300) & else sleep 300 & fi
echo $! > "$FAKE_GIT_PIDS"
sleep 300
"""


@pytest.fixture
def fake_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why: the deadline tests must not touch the network or a real remote.
    What: puts a fake ``git`` first on PATH; returns its call log."""
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    script = bin_dir / "git"
    script.write_text(FAKE_GIT)
    script.chmod(0o755)
    log = tmp_path / "git.log"
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GIT_LOG", str(log))
    monkeypatch.setenv("FAKE_GIT_PIDS", str(tmp_path / "git.pids"))
    return log


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _grandchild(tmp_path: Path) -> int:
    return int((tmp_path / "git.pids").read_text().strip())


class TestBoundedSync:
    """MAE-294 AC3: the deadline kills the whole process group and leaves no
    lock file or half-clone; no git call starts after the deadline."""

    def test_deadline_kills_the_group_and_removes_the_half_clone(
        self, tmp_path: Path, fake_git: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_GIT_HANG", "clone")
        source = GitSource(name="slow", kind="agents", url="https://h/x.git", ref="main")
        control = SyncControl.after(1.0, grace=0.5)
        started = time.monotonic()
        with pytest.raises(SyncAborted) as caught:
            sync_source(source, control=control)
        assert caught.value.reason == "timeout"
        assert time.monotonic() - started < 1.0 + 0.5 + 2.0
        assert not _alive(_grandchild(tmp_path))
        assert not source.checkout_path.exists()  # the half-clone is gone
        assert source.last_sync is None

    def test_a_term_ignoring_grandchild_is_killed_after_the_grace(
        self, tmp_path: Path, fake_git: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_GIT_HANG", "clone")
        monkeypatch.setenv("FAKE_GIT_STUBBORN", "1")
        source = GitSource(name="stubborn", kind="agents", url="https://h/x.git", ref="main")
        started = time.monotonic()
        with pytest.raises(SyncAborted):
            sync_source(source, control=SyncControl.after(0.5, grace=0.5))
        elapsed = time.monotonic() - started
        assert 0.9 <= elapsed < 3.0  # deadline + the TERM grace, then KILL
        assert not _alive(_grandchild(tmp_path))

    @pytest.mark.parametrize("age", [3600.0, 1.0])  # critique #8: a 1 s old foreign lock too
    def test_update_timeout_removes_its_lock_files_and_keeps_the_checkout(
        self, tmp_path: Path, fake_git: Path, monkeypatch: pytest.MonkeyPatch, age: float
    ) -> None:
        source = GitSource(name="locked", kind="agents", url="https://h/x.git", ref="main")
        (source.checkout_path / ".git" / "refs").mkdir(parents=True)
        foreign = source.checkout_path / ".git" / "refs" / "main.lock"
        foreign.write_text("")
        os.utime(foreign, (time.time() - age, time.time() - age))  # another process's
        monkeypatch.setenv("FAKE_GIT_HANG", "fetch")  # the fake fetch writes .git/shallow.lock
        with pytest.raises(SyncAborted):
            sync_source(source, force=True, control=SyncControl.after(1.0, grace=0.5))
        assert source.checkout_path.exists()
        assert list(source.checkout_path.rglob("*.lock")) == [foreign]
        # Auto-gc/maintenance is off, so nothing detaches from the killed group.
        assert (
            "-c gc.auto=0 -c maintenance.auto=false fetch" in Path(f"{fake_git}.args").read_text()
        )

    def test_one_deadline_spans_every_call_and_none_starts_after_it(
        self, tmp_path: Path, fake_git: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # ls-remote and rev-parse each take 0.6 s: alone each fits a 1 s
        # per-call timeout, together they overrun the shared deadline.
        monkeypatch.setenv("FAKE_GIT_STEP", "0.6")
        source = GitSource(name="steps", kind="agents", url="https://h/x.git", ref="main")
        (source.checkout_path / ".git").mkdir(parents=True)
        with pytest.raises(SyncAborted):
            sync_source(source, force=True, control=SyncControl.after(1.0, grace=0.2))
        calls = fake_git.read_text().split()
        assert "fetch" not in calls and "reset" not in calls
        assert source.last_sync is None

    def test_cancel_stops_the_running_call(
        self, tmp_path: Path, fake_git: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_GIT_HANG", "clone")
        source = GitSource(name="cancel", kind="agents", url="https://h/x.git", ref="main")
        control = SyncControl.after(30.0, grace=0.5)
        threading.Timer(0.5, control.cancel.set).start()
        started = time.monotonic()
        with pytest.raises(SyncAborted) as caught:
            sync_source(source, control=control)
        assert caught.value.reason == "cancelled"
        assert time.monotonic() - started < 3.0
        assert not _alive(_grandchild(tmp_path))
        assert not source.checkout_path.exists()

    def test_next_sync_clones_fresh_after_a_timeout(
        self, tmp_path: Path, tmp_git_repo: Path, fake_git: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_GIT_HANG", "clone")
        source = GitSource(
            name="retry", kind="agents", url=str(tmp_git_repo), ref="main", subdir="agents"
        )
        with pytest.raises(SyncAborted):
            sync_source(source, control=SyncControl.after(0.5, grace=0.2))
        monkeypatch.delenv("FAKE_GIT_HANG")
        monkeypatch.setenv("PATH", os.environ["PATH"].split(":", 1)[1])  # the real git again
        updated = sync_source(source, control=SyncControl.after(30.0))
        assert (updated.content_path / "frontend.md").exists()
        assert updated.last_sync is not None


class TestCheckoutGuard:
    """Critique #1 (CRITICAL): a checkout dir without ``.git`` (a half-clone
    left by a crash) is not a checkout. git run there would walk up to an
    enclosing work tree (a ``git init ~`` dotfiles HOME) and ``reset --hard`` it."""

    @staticmethod
    def _dotfiles_home() -> tuple[Path, dict[str, str]]:
        home = Path.home()
        _git(home, "init", "-q")
        (home / ".zshrc").write_text("x\n")
        _git(home, "add", ".zshrc")
        _git(home, "-c", "user.email=t@e", "-c", "user.name=T", "commit", "-qm", "i")
        (home / ".zshrc").write_text("x\ndirty\n")
        _git(home, "remote", "add", "origin", "https://example.invalid/x.git")
        return home, _home_state(home)

    @pytest.mark.parametrize("bounded", [False, True], ids=["cli", "sync-now"])
    def test_a_dir_without_git_is_recloned_and_the_enclosing_repo_is_untouched(
        self, tmp_git_repo: Path, bounded: bool
    ) -> None:
        home, before = self._dotfiles_home()
        source = GitSource(name="x", kind="agents", url=str(tmp_git_repo), ref="main")
        source.checkout_path.mkdir(parents=True)  # empty: no .git
        control = SyncControl.after(30.0) if bounded else None
        updated = sync_source(source, force=True, control=control)
        assert _home_state(home) == before
        assert (home / ".zshrc").read_text() == "x\ndirty\n"
        assert (source.checkout_path / ".git").is_dir()
        assert (updated.checkout_path / "agents" / "frontend.md").exists()
        assert updated.last_remote_head

    def test_an_aborted_reclone_removes_the_dir_without_git(
        self, tmp_path: Path, fake_git: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_GIT_HANG", "clone")
        source = GitSource(name="half", kind="agents", url="https://h/x.git", ref="main")
        (source.checkout_path / "agents").mkdir(parents=True)  # a half-clone from a crash
        with pytest.raises(SyncAborted):
            sync_source(source, force=True, control=SyncControl.after(0.5, grace=0.2))
        assert not source.checkout_path.exists()
        assert "remote" not in fake_git.read_text().split()  # nothing ran inside it


def _home_state(home: Path) -> dict[str, str]:
    """What: HOME repo's remote, HEAD, index and tracked-file status (porcelain)."""

    def out(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(home), *args], capture_output=True, text=True, check=True
        ).stdout

    return {
        "remote": out("remote", "get-url", "origin"),
        "head": out("rev-parse", "HEAD"),
        "index": out("ls-files", "--stage"),
        "status": out("status", "--porcelain", "--untracked-files=no"),
    }


def test_registry_save_is_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """MAE-294 AC5: a failed save leaves the previous ``sources.yaml`` whole."""
    path = tmp_path / "sources.yaml"
    SourceRegistry([GitSource(name="a", kind="agents", url="https://h/a")]).save(path)
    before = path.read_text()

    def boom(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        SourceRegistry([GitSource(name="b", kind="agents", url="https://h/b")]).save(path)
    assert path.read_text() == before
    assert [p.name for p in tmp_path.iterdir()] == ["sources.yaml"]


# --- e3 S6 scan V4-02: a source name or kind is one path segment --------------------


def _failing_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "git").write_text("#!/bin/sh\necho 'fatal: offline' >&2\nexit 128\n")
    (bin_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("team/../../../victim", "agents"),
        ("..", "agents"),
        ("team\\..\\victim", "agents"),
        ("team", "../../../victim"),
        ("a\x00b", "agents"),
        ("", "agents"),
        ("a\nb", "agents"),
        ("-rf", "agents"),
        ("x" * 65, "agents"),
        ("team", "ag ents"),
    ],
    ids=[
        "name-dotdot",
        "name-is-dotdot",
        "name-backslash",
        "kind-dotdot",
        "nul",
        "empty",
        "newline",
        "leading-dash",
        "too-long",
        "kind-space",
    ],
)
def test_a_source_name_or_kind_that_is_not_one_segment_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, kind: str
) -> None:
    """Scan V4-02: ``checkout_path`` is ``sources/<kind>-<name>``; a name such as
    ``team/../../../victim`` (with ``agents-team`` checked out) resolved to
    ``~/victim``, and a sync of a directory without ``.git`` removes it."""
    with pytest.raises(ValueError, match="one path segment"):
        GitSource(name=name, url="https://h.example/x.git", kind=kind)


def test_a_traversing_entry_in_sources_yaml_is_skipped_and_nothing_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Path.home()
    (home / ".open-maestro" / "sources" / "agents-team" / ".git").mkdir(parents=True)
    victim = home / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("precious")
    registry_file = home / ".open-maestro" / "sources.yaml"
    registry_file.write_text(
        "sources:\n"
        "  - {name: team, kind: agents, url: 'https://h.example/team.git'}\n"
        "  - {name: 'team/../../../victim', kind: agents, url: 'https://h.example/x.git'}\n",
        encoding="utf-8",
    )
    _failing_git(tmp_path, monkeypatch)
    loaded = SourceRegistry.load()
    assert [s.name for s in loaded.sources] == ["team"]
    assert (victim / "keep.txt").read_text() == "precious"


def test_sync_never_removes_outside_the_sources_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defence in depth: even a source whose fields were changed after
    construction cannot make ``sync_source`` remove a directory outside
    ``~/.open-maestro/sources``."""
    home = Path.home()
    (home / ".open-maestro" / "sources" / "agents-team").mkdir(parents=True)
    victim = home / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("precious")
    source = GitSource(name="team", url="https://h.example/x.git", kind="agents", ref="main")
    source.name = "team/../../../victim"
    _failing_git(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="outside"):
        sync_source(source, force=True)
    assert (victim / "keep.txt").read_text() == "precious"


# --- e3 S6 critique #6-#8: allowlist, realpath, symlinked checkout, subdir, CLI ------------


@pytest.mark.parametrize("subdir", ["../../..", "/etc", "a/../../b", "a\x00b"])
def test_a_subdir_outside_the_checkout_is_refused(subdir: str) -> None:
    """Critique #8 (scan V4-08): ``content_path`` is ``checkout / subdir``."""
    with pytest.raises(ValueError, match="subdir"):
        GitSource(name="team", url="https://h.example/x.git", kind="agents", subdir=subdir)


def test_a_nested_subdir_is_accepted() -> None:
    source = GitSource(name="team", url="https://h.example/x.git", kind="agents", subdir="a/b")
    assert source.content_path == source.checkout_path / "a" / "b"


def test_a_symlinked_checkout_is_not_a_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique #6: ``sources/agents-team`` as a link to a repository elsewhere
    was taken for a checkout, so git ran ``remote set-url`` / ``reset --hard``
    in the link's target. Now the link is unlinked, never entered."""
    target = tmp_path / "elsewhere"
    (target / ".git").mkdir(parents=True)
    (target / "keep.txt").write_text("precious")
    sources = Path.home() / ".open-maestro" / "sources"
    sources.mkdir(parents=True)
    (sources / "agents-team").symlink_to(target)
    source = GitSource(name="team", url="https://h.example/x.git", kind="agents", ref="main")
    assert source.checked_out is False
    _failing_git(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="offline"):
        sync_source(source, force=True)
    assert not (sources / "agents-team").is_symlink()
    assert (target / "keep.txt").read_text() == "precious"
    assert (target / ".git").is_dir()


def test_a_symlinked_sources_dir_parent_is_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``_inside_sources`` compares realpaths: a sources dir reached through a
    link is still the sources dir (no false refusal)."""
    real = tmp_path / "real-om"
    (real / "sources").mkdir(parents=True)
    (Path.home() / ".open-maestro").symlink_to(real)
    source = GitSource(name="team", url="https://h.example/x.git", kind="agents", ref="main")
    _failing_git(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="offline"):  # reached git: not refused as outside
        sync_source(source, force=True)


@pytest.mark.parametrize("url", ["https://h.example/x/..", "https://h.example/x/.", "https://h/"])
def test_cli_add_with_a_url_that_names_no_segment_is_a_clean_error(
    url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Critique #7: ``default_source_name`` gave ``..`` and the CLI printed a traceback."""
    import asyncio
    import sys

    from open_maestro import cli

    monkeypatch.setattr(sys, "argv", ["maestro", "--add-agent-source", url])
    code = asyncio.run(cli.main_async())
    err = capsys.readouterr().err
    if url == "https://h/":
        assert code == 0  # "h" is a valid name
        return
    assert code == 1
    assert err.startswith("Cannot add agent source: source name must be one path segment")
    assert "Traceback" not in err and len(err.strip().splitlines()) == 1
    assert not (Path.home() / ".open-maestro" / "sources.yaml").exists()


# --- e3 S6 critique #3/#4: sources.yaml shape guard and non-destructive save ----------


class TestRegistryShape:
    """A hand-edited ``sources.yaml`` never stops the console, and nothing the
    loader could not read is erased by a later save."""

    @pytest.mark.parametrize(
        ("body", "error"),
        [
            ("- {name: a, kind: agents, url: 'https://h/a'}\n", "BAD_SHAPE"),
            ("sources: 5\n", "BAD_SHAPE"),
            ("sources: {a: 1}\n", "BAD_SHAPE"),
            ("just a string\n", "BAD_SHAPE"),
            ("sources: [\n", "UNPARSABLE"),
        ],
        ids=["list-root", "int", "mapping", "scalar-root", "unparsable"],
    )
    def test_a_bad_shape_loads_empty_with_an_error_and_is_never_rewritten(
        self, body: str, error: str
    ) -> None:
        from open_maestro.sources import config as source_config

        path = Path.home() / ".open-maestro" / "sources.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(body, encoding="utf-8")
        registry = SourceRegistry.load()
        assert registry.sources == [] and registry.rejected == []
        assert registry.load_error == getattr(source_config, error)
        assert registry.config_error == registry.load_error
        with pytest.raises(source_config.SourceConfigError):
            registry.save()
        source_config.sync_registry(registry, force=False, warn=lambda _m: None)
        assert path.read_text(encoding="utf-8") == body

    @pytest.mark.parametrize("body", ["sources:\n", "", "sources: []\n"])
    def test_an_empty_sources_key_is_an_empty_registry(self, body: str) -> None:
        """Bare ``sources:`` (left after deleting every entry) is no error."""
        path = Path.home() / ".open-maestro" / "sources.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(body, encoding="utf-8")
        registry = SourceRegistry.load()
        assert (registry.sources, registry.config_error) == ([], None)

    def test_console_start_warns_and_continues_on_a_bad_shape(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """``bootstrap.load_agent_registry`` (the console start path) used to
        raise ``AttributeError`` on a list root."""
        import argparse

        from open_maestro.ui.bootstrap import load_agent_registry

        path = Path.home() / ".open-maestro" / "sources.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("- 1\n- 2\n", encoding="utf-8")
        agents = tmp_path / "agents"
        agents.mkdir()
        (agents / "a.md").write_text("---\nid: a\nname: A\nrole: qa\n---\nx\n")
        args = argparse.Namespace(skip_sync=False, sync_sources=False, agents_dir=agents)
        with caplog.at_level("WARNING"):
            registry = load_agent_registry(args)
        assert "a" in {agent.id for agent in registry.list()}
        assert "sources not synced" in caplog.text
        assert path.read_text(encoding="utf-8") == "- 1\n- 2\n"

    def test_a_rejected_entry_survives_a_console_start(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Critique #4: V4-02's skip erased the skipped entry on the first save
        (start-up sync, Sync now, CLI add). Now the file keeps it as written and
        only the valid entry's sync fields change."""
        import argparse
        import datetime as dt

        import yaml

        from open_maestro.sources import config as source_config
        from open_maestro.ui.bootstrap import load_agent_registry

        path = Path.home() / ".open-maestro" / "sources.yaml"
        path.parent.mkdir(parents=True)
        rejected = {"name": "org/repo", "kind": "agents", "url": "https://h/org/repo", "x": [1]}
        before = {
            "note": "hand-written",
            "sources": [
                rejected,
                {"name": "team", "kind": "agents", "url": "https://h/team.git"},
                "not-a-mapping",
            ],
        }
        path.write_text(yaml.safe_dump(before, sort_keys=False), encoding="utf-8")
        stamp = dt.datetime(2026, 12, 7, tzinfo=dt.UTC)

        def fake_sync(source: GitSource, *, force: bool) -> GitSource:
            source.last_sync, source.last_remote_head = stamp, "abc123"
            return source

        monkeypatch.setattr(source_config, "sync_source", fake_sync)
        agents = tmp_path / "agents"
        agents.mkdir()
        (agents / "a.md").write_text("---\nid: a\nname: A\nrole: qa\n---\nx\n")
        load_agent_registry(
            argparse.Namespace(skip_sync=False, sync_sources=False, agents_dir=agents)
        )

        after = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert after["note"] == "hand-written"
        assert after["sources"][0] == rejected
        assert after["sources"][2] == "not-a-mapping"
        assert after["sources"][1] == {
            "name": "team",
            "kind": "agents",
            "url": "https://h/team.git",
            "last_sync": stamp.isoformat(),
            "last_remote_head": "abc123",
        }
        reloaded = SourceRegistry.load()
        assert [s.name for s in reloaded.sources] == ["team"]
        assert reloaded.config_error == source_config.SKIPPED.format(count=2)

    def test_cli_add_keeps_rejected_entries(self) -> None:
        path = Path.home() / ".open-maestro" / "sources.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("sources:\n- {name: '../x', kind: agents, url: u}\n", encoding="utf-8")
        registry = SourceRegistry.load()
        registry.add(GitSource(name="b", kind="agents", url="https://h/b"))
        registry.save()
        import yaml

        assert yaml.safe_load(path.read_text())["sources"] == [
            {"name": "../x", "kind": "agents", "url": "u"},
            {"name": "b", "url": "https://h/b", "kind": "agents"},
        ]
