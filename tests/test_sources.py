"""Tests for Git-based agent/skill source syncing."""

from __future__ import annotations

import contextlib
import subprocess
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
