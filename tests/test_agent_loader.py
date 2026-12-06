"""Tests for tiered agent loading."""

from __future__ import annotations

from pathlib import Path

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.loader import AgentLoader
from open_maestro.agents.registry import AgentRegistry


class TestAgentLoader:
    def test_project_overrides_user_overrides_bundled(self, tmp_path: Path):
        bundled = tmp_path / "bundled"
        user = tmp_path / "user"
        project = tmp_path / "project"
        bundled.mkdir()
        user.mkdir()
        project.mkdir()

        (bundled / "engineer.md").write_text(
            "---\nid: engineer\nname: Bundled Engineer\nrole: engineer\n---\n"
        )
        (user / "engineer.md").write_text(
            "---\nid: engineer\nname: User Engineer\nrole: engineer\n---\n"
        )
        (project / "engineer.md").write_text(
            "---\nid: engineer\nname: Project Engineer\nrole: engineer\n---\n"
        )

        registry = AgentLoader.load_tiered_dirs(project, user, bundled)
        assert registry.get("engineer").name == "Project Engineer"

    def test_missing_dirs_are_ignored(self, tmp_path: Path):
        bundled = tmp_path / "bundled"
        bundled.mkdir()
        (bundled / "engineer.md").write_text(
            "---\nid: engineer\nname: Engineer\nrole: engineer\n---\n"
        )

        registry = AgentLoader.load_tiered_dirs(
            project_dir=tmp_path / "missing_project",
            user_dir=tmp_path / "missing_user",
            bundled_dir=bundled,
        )
        assert len(registry.list()) == 1

    def test_empty_tiers_return_empty_registry(self, tmp_path: Path):
        registry = AgentLoader.load_tiered_dirs(
            project_dir=tmp_path / "missing_project",
            user_dir=tmp_path / "missing_user",
            bundled_dir=tmp_path / "missing_bundled",
        )
        assert registry.list() == []


class TestAgentRegistryMerge:
    def test_merge_other_overrides_self(self):
        a = AgentDefinition(id="engineer", name="A", role="engineer")
        b = AgentDefinition(id="engineer", name="B", role="engineer")
        base = AgentRegistry({"engineer": a})
        override = AgentRegistry({"engineer": b})

        merged = base.merge(override)
        assert merged.get("engineer").name == "B"

    def test_merge_preserves_distinct_ids(self):
        a = AgentDefinition(id="engineer", name="Engineer", role="engineer")
        b = AgentDefinition(id="researcher", name="Researcher", role="research")
        merged = AgentRegistry({"engineer": a}).merge(AgentRegistry({"researcher": b}))
        assert {agent.id for agent in merged.list()} == {"engineer", "researcher"}


class TestOrigin:
    """MAE-293 AC1: each agent and skill records where it was loaded from (the
    merge used to drop it), so Admin › Agents can say bundled, home, project
    or the source's name."""

    @staticmethod
    def _agent(directory: Path, agent_id: str, extra: str = "") -> None:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{agent_id}.md").write_text(
            f"---\nid: {agent_id}\nname: {agent_id}\nrole: engineer\n{extra}---\n"
        )

    def test_each_tier_and_source_tags_its_agents(self, tmp_path: Path) -> None:
        from open_maestro.sources.sync import GitSource

        bundled, user, project = tmp_path / "b", tmp_path / "u" / "agents", tmp_path / "p"
        self._agent(bundled, "kept")
        self._agent(bundled, "overridden")
        self._agent(bundled / "nested", "deep")
        self._agent(user, "mine")
        self._agent(project, "overridden")
        source = GitSource(name="team", kind="agents", url="https://h/t.git")
        self._agent(source.content_path, "shared")

        registry = AgentLoader.load_tiered_dirs(project, user, bundled, agent_sources=[source])
        origins = {a.id: (a.origin, a.path) for a in registry.list()}
        assert origins == {
            "kept": ("bundled", "kept.md"),
            "deep": ("bundled", "nested/deep.md"),
            "overridden": ("project", "overridden.md"),
            "mine": ("home", "mine.md"),
            "shared": ("source:team", "shared.md"),
        }

    def test_a_child_keeps_its_own_origin_over_its_base(self, tmp_path: Path) -> None:
        bundled, project = tmp_path / "b", tmp_path / "p"
        self._agent(bundled, "base-eng")
        self._agent(project, "child", "extends: base-eng\n")
        registry = AgentLoader.load_tiered_dirs(project, None, bundled)
        assert registry.get("child").origin == "project"

    def test_skills_carry_their_origin(self, tmp_path: Path) -> None:
        from open_maestro.sources.sync import GitSource

        bundled_skills, project_skills = tmp_path / "bs", tmp_path / "ps"
        for directory, skill in ((bundled_skills, "a"), (project_skills, "b")):
            directory.mkdir()
            (directory / f"{skill}.md").write_text(f"---\nid: {skill}\ntags: [t]\n---\nx\n")
        source = GitSource(name="kit", kind="skills", url="https://h/k.git")
        source.content_path.mkdir(parents=True)
        (source.content_path / "c.md").write_text("---\nid: c\n---\nx\n")
        registry = AgentLoader.load_tiered_dirs(
            None,
            None,
            tmp_path / "none",
            project_skills_dir=project_skills,
            bundled_skills_dir=bundled_skills,
            skill_sources=[source],
        )
        assert {(s.id, s.origin) for s in registry.skills} == {
            ("a", "bundled"),
            ("b", "project"),
            ("c", "source:kit"),
        }
        assert AgentRegistry().skills == []  # an injected registry lists none
