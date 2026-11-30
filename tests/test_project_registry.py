"""MAE-119: user-level project registry and the REPL / one-shot hooks (DN-15)."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from open_maestro import cli, interactive
from open_maestro.milestones import MilestoneStore
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.ui.registry import ProjectRegistry, project_id_for

AGENT = (
    "---\nid: engineer\nname: Engineer\nrole: engineer\nmodel: smart\n"
    "description: Implements features.\ntools:\n- Read\n---\n\nYou implement features.\n"
)


def _project(root: Path, name: str, *, initialized: bool = True) -> Path:
    project = root / name
    project.mkdir()
    if initialized:
        MilestoneStore(project).load()
    return project


OLD = "2000-01-01T00:00:00Z"


def _age(registry: ProjectRegistry) -> None:
    data = yaml.safe_load(registry.path.read_text())
    for item in data["projects"]:
        item["last_opened"] = OLD
    registry.path.write_text(yaml.safe_dump(data))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "reg-home"
    path.mkdir()
    return path


def test_empty_registry_lists_nothing_and_creates_nothing(home: Path) -> None:
    registry = ProjectRegistry(home)
    assert registry.list() == []
    assert registry.path == home / ".open-maestro" / "projects.yaml"
    assert not registry.path.exists()


def test_upsert_twice_keeps_one_entry_and_refreshes_last_opened(home: Path, tmp_path: Path) -> None:
    project = _project(tmp_path, "alpha")
    registry = ProjectRegistry(home)
    first = registry.upsert(project)
    _age(registry)
    second = registry.upsert(project)
    entries = registry.list()
    assert len(entries) == 1
    assert entries[0].id == first.id == second.id == project_id_for(project.resolve())
    assert entries[0].last_opened > OLD
    assert entries[0].path == str(project.resolve())
    assert list(registry.path.parent.glob("*.tmp")) == []


def test_upsert_without_touch_keeps_last_opened(home: Path, tmp_path: Path) -> None:
    project = _project(tmp_path, "alpha")
    registry = ProjectRegistry(home)
    registry.upsert(project)
    _age(registry)
    registry.upsert(project, touch=False)
    assert registry.list()[0].last_opened == OLD


def test_two_projects_listed_with_completion_and_ids_differ(home: Path, tmp_path: Path) -> None:
    a = _project(tmp_path, "alpha")
    (tmp_path / "other").mkdir()
    b = _project(tmp_path / "other", "alpha")  # same directory name, different path
    registry = ProjectRegistry(home)
    registry.upsert(a)
    registry.upsert(b)
    entries = registry.list()
    assert len(entries) == 2
    assert entries[0].id != entries[1].id
    assert all(e.initialized and e.summary is not None for e in entries)
    assert all(e.summary.overall_completion == 0 for e in entries if e.summary)
    assert all(e.name == "alpha" for e in entries)


def test_uninitialised_project_is_flagged_and_never_written(home: Path, tmp_path: Path) -> None:
    project = _project(tmp_path, "bare", initialized=False)
    registry = ProjectRegistry(home)
    registry.upsert(project)
    (entry,) = registry.list()
    assert entry.initialized is False
    assert entry.summary is None
    assert list(project.iterdir()) == []  # listing never creates .open-maestro/


def test_broken_plan_marks_uninitialised_without_raising(home: Path, tmp_path: Path) -> None:
    project = _project(tmp_path, "broken", initialized=False)
    (project / ".open-maestro").mkdir()
    (project / ".open-maestro" / "milestones.yaml").write_text("{{{ not yaml", encoding="utf-8")
    registry = ProjectRegistry(home)
    registry.upsert(project)
    (entry,) = registry.list()
    assert entry.initialized is False
    assert entry.summary is None


def test_corrupt_registry_is_backed_up_and_started_fresh(
    home: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    registry = ProjectRegistry(home)
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text("{{{ not: yaml: [", encoding="utf-8")
    with caplog.at_level("WARNING"):
        assert registry.list() == []
    assert "unreadable" in caplog.text
    assert registry.path.with_name("projects.yaml.bak").read_text() == "{{{ not: yaml: ["
    assert not registry.path.exists()
    registry.upsert(_project(tmp_path, "alpha"))
    assert len(registry.list()) == 1


def test_wrong_shape_is_treated_as_corrupt(home: Path) -> None:
    registry = ProjectRegistry(home)
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text("projects: not-a-list\n", encoding="utf-8")
    assert registry.list() == []
    assert registry.path.with_name("projects.yaml.bak").exists()


def test_missing_directory_is_flagged_but_kept_in_file(home: Path, tmp_path: Path) -> None:
    project = _project(tmp_path, "gone")
    registry = ProjectRegistry(home)
    registry.upsert(project)
    for child in (project / ".open-maestro").iterdir():
        child.unlink()
    (project / ".open-maestro").rmdir()
    project.rmdir()
    (entry,) = registry.list()
    assert entry.missing is True
    assert entry.initialized is False
    assert len(yaml.safe_load(registry.path.read_text())["projects"]) == 1


def test_file_schema_is_only_persisted_fields(home: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry(home)
    registry.upsert(_project(tmp_path, "alpha"))
    (item,) = yaml.safe_load(registry.path.read_text())["projects"]
    assert set(item) == {"id", "name", "path", "last_opened", "pinned"}
    assert item["pinned"] is False


def test_pin_and_remove(home: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry(home)
    a = registry.upsert(_project(tmp_path, "alpha"))
    b = registry.upsert(_project(tmp_path, "beta"))
    assert registry.pin(a.id, True) is True
    assert registry.list()[0].id == a.id
    assert registry.pin("nope", True) is False
    assert registry.remove(b.id) is True
    assert registry.remove(b.id) is False
    assert [e.id for e in registry.list()] == [a.id]


# ---- hooks ---------------------------------------------------------------------------------


class _FakeRuntime(AgentRuntime):
    """Why: hook tests need a turn without a backend. What: fixed text. Test: used below."""

    @property
    def runtime_name(self) -> str:
        return "fake"

    def is_available(self) -> bool:
        return True

    def _result(self) -> AgentResult:
        return AgentResult(text="ok", session_id="s1", cost_usd=0.0, num_turns=1, duration_ms=1)

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return self._result()

    async def run_with_hooks(
        self, prompt: str, tool_guard: Any = None, blocked_tools: Any = None, config: Any = None
    ) -> AgentResult:
        return self._result()

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return self._result()

    async def fork(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return self._result()


@pytest.fixture
def agents_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    agents = tmp_path / "agents-fixture"
    agents.mkdir()
    (agents / "engineer.md").write_text(AGENT, encoding="utf-8")
    (tmp_path / "no-bundled").mkdir()
    tiers = (agents, None, tmp_path / "no-bundled")
    monkeypatch.setattr(interactive, "_resolve_agent_tiers", lambda _e: tiers)
    monkeypatch.setattr(cli, "_resolve_agent_tiers", lambda _e: tiers)
    monkeypatch.setattr(interactive, "create_runtime", lambda *_a, **_k: _FakeRuntime())
    monkeypatch.setattr(cli, "create_runtime", lambda *_a, **_k: _FakeRuntime())
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    return agents


def _registry_entries() -> list[dict[str, Any]]:
    path = Path(os.environ["HOME"]) / ".open-maestro" / "projects.yaml"
    if not path.exists():
        return []
    return yaml.safe_load(path.read_text())["projects"]


async def _run_repl(monkeypatch: pytest.MonkeyPatch) -> int:
    async def eof(_prompt: str = "> ") -> str:
        raise EOFError

    monkeypatch.setattr(interactive, "_read_line", eof)
    args = cli._build_parser().parse_args(
        ["--interactive", "--no-memory", "--no-llm-route", "--skip-sync", "--no-chain"]
    )
    args.runtime = "fake"
    return await interactive.run_interactive(args)


async def test_repl_start_registers_cwd(
    agents_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project = _project(tmp_path, "repl-project")
    monkeypatch.chdir(project)
    assert await _run_repl(monkeypatch) == 0
    (entry,) = _registry_entries()
    assert entry["path"] == str(project.resolve())


async def test_repl_registration_failure_never_breaks_the_session(
    agents_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise OSError("read-only home")

    monkeypatch.setattr(ProjectRegistry, "upsert", boom)
    monkeypatch.chdir(_project(tmp_path, "repl-project"))
    assert await _run_repl(monkeypatch) == 0


def _one_shot(monkeypatch: pytest.MonkeyPatch, *extra: str) -> int:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "maestro",
            "--runtime",
            "claude-cli",
            "--no-memory",
            "--no-llm-route",
            "--skip-sync",
            "--no-chain",
            *extra,
            "say hello",
        ],
    )
    return asyncio.run(cli.main_async())


def test_one_shot_registers_only_when_initialised(
    agents_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bare = _project(tmp_path, "bare", initialized=False)
    monkeypatch.chdir(bare)
    assert _one_shot(monkeypatch) == 0
    assert _registry_entries() == []

    ready = _project(tmp_path, "ready")
    monkeypatch.chdir(ready)
    assert _one_shot(monkeypatch) == 0
    (entry,) = _registry_entries()
    assert entry["path"] == str(ready.resolve())


def test_one_shot_dry_run_in_random_dir_registers_nothing(
    agents_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(_project(tmp_path, "random", initialized=False))
    assert _one_shot(monkeypatch, "--dry-run") == 0
    assert _registry_entries() == []
