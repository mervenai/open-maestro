"""MAE-158 review follow-ups: staged review root, no persona shell, hardened guard.

A live probe with the real persona argv read ``.open-maestro/gates/x.json``
through ``grep -r``, ``cat .open-m*/...``, ``find`` and ``rg --hidden``; the
in-process guard allowed recursive searches and wildcard spellings, kimi-cli
ignored the guard, and personas ran in Maestro's cwd. Personas now run in a
staged copy of the project with no ``.open-maestro/`` at all.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from open_maestro.events.bus import EventBus
from open_maestro.review import blueprint as review_blueprint
from open_maestro.review import staging
from open_maestro.review.blueprint import deep_review
from open_maestro.review.persona_guard import names_excluded_state, persona_tool_guard
from open_maestro.review.staging import StagingError, stage_project, staged_review
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.openai_sdk import _anchor_tool_input

MARKER = "ZEBRA-MARKER-158"
REPORT = "RESULT blockers=0 should_fix=0 contradictions=0 weakened=0"


def _project(root: Path) -> Path:
    """A project with Maestro state, build junk, and a doc citing src/."""
    files = {
        ".open-maestro/gates/x.json": f'{{"marker": "{MARKER}"}}',
        ".open-maestro/reviews/doc-1/fidelity.md": f"RESULT {MARKER}",
        ".open-maestro/milestones.yaml": "milestones: []",
        "node_modules/pkg/index.js": "x",
        ".venv/lib/site.py": "x",
        "dist/bundle.js": "x",
        "src/__pycache__/app.cpython-312.pyc": "x",
        "src/stale.pyc": "x",
        "src/app.py": "x = 1\n",
        "docs/blueprint-a.md": "# Blueprint A\nCites src/app.py:1.\n",
        "docs/blueprint-b.md": "# companion\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root / "docs" / "blueprint-a.md"


def _git_init(root: Path) -> None:
    (root / ".gitignore").write_text("build/\ndocs/blueprint-b.md\n")
    (root / "build").mkdir()
    (root / "build" / "out.txt").write_text("generated")
    (root / "notes.md").write_text("untracked, not ignored")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "src/app.py", "docs/blueprint-a.md"], check=True)


def _staged_files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


# -- the staged copy -----------------------------------------------------------


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_project_stages_listed_files_minus_state_and_junk(tmp_path: Path) -> None:
    doc = _project(tmp_path)
    _git_init(tmp_path)
    staged = stage_project(tmp_path, doc)
    try:
        assert staged.source == "git"
        files = _staged_files(staged.root)
        # Tracked, untracked-not-ignored, and the ignored companion document.
        assert {"src/app.py", "docs/blueprint-a.md", "notes.md", "docs/blueprint-b.md"} <= files
        assert "build/out.txt" not in files  # .gitignore holds
        assert not any(
            f.startswith((".open-maestro", ".git/", "node_modules", ".venv")) for f in files
        )
        assert not any(f.endswith(".pyc") or f.startswith("dist/") for f in files)
        assert staged.doc == staged.root / "docs" / "blueprint-a.md"
    finally:
        shutil.rmtree(staged.root)


def test_plain_directory_is_walked_with_the_same_exclusions(tmp_path: Path) -> None:
    doc = _project(tmp_path)
    staged = stage_project(tmp_path, doc)
    try:
        assert staged.source == "walk"
        assert _staged_files(staged.root) == {
            "src/app.py",
            "docs/blueprint-a.md",
            "docs/blueprint-b.md",
        }
        assert staged.files == 3
    finally:
        shutil.rmtree(staged.root)


def test_symlinks_into_the_state_or_out_of_the_project_are_not_copied(tmp_path: Path) -> None:
    project = tmp_path / "p"
    project.mkdir()
    doc = _project(project)
    (project / "docs" / "ledger.json").symlink_to(project / ".open-maestro/gates/x.json")
    secret = tmp_path / "outside.txt"
    secret.write_text("outside")
    (project / "docs" / "outside.txt").symlink_to(secret)
    (project / "docs" / "alias.md").symlink_to(project / "docs" / "blueprint-b.md")
    staged = stage_project(project, doc)
    try:
        files = _staged_files(staged.root)
        assert "docs/ledger.json" not in files and "docs/outside.txt" not in files
        assert "docs/alias.md" in files  # an in-project symlink is content
        assert MARKER not in "".join((staged.root / f).read_text() for f in files)
    finally:
        shutil.rmtree(staged.root)


def test_a_doc_outside_the_project_is_staged_at_the_root(tmp_path: Path) -> None:
    project = tmp_path / "p"
    project.mkdir()
    (project / "README.md").write_text("project readme")
    doc = tmp_path / "README.md"
    doc.write_text("the doc")
    staged = stage_project(project, doc)
    try:
        assert staged.doc.read_text() == "the doc"
        assert (staged.root / "README.md").read_text() == "project readme"
    finally:
        shutil.rmtree(staged.root)


def test_size_cap_raises_a_clear_error_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _project(tmp_path / "p")
    made: list[Path] = []
    real = staging.tempfile.mkdtemp

    def mkdtemp(**kw: Any) -> str:
        made.append(Path(real(**kw)))
        return str(made[-1])

    monkeypatch.setattr(staging.tempfile, "mkdtemp", mkdtemp)
    with pytest.raises(StagingError, match="too large to stage"):
        stage_project(tmp_path / "p", doc, max_files=2)
    with pytest.raises(StagingError, match="too large to stage"):
        stage_project(tmp_path / "p", doc, max_bytes=5)
    assert made and not any(p.exists() for p in made)


def test_staged_review_is_removed_on_exit_and_on_error(tmp_path: Path) -> None:
    doc = _project(tmp_path)
    with staged_review(tmp_path, doc) as staged:
        assert staged.doc.is_file()
    assert not staged.root.exists()
    with pytest.raises(RuntimeError), staged_review(tmp_path, doc) as staged:
        raise RuntimeError("persona crashed")
    assert not staged.root.exists()


# -- deep_review runs the personas in the stage ------------------------------------


class _Seat(AgentRuntime):
    """A seat that records where it ran and what it could see from there."""

    def __init__(self, reply: str = REPORT, fail: bool = False) -> None:
        self.reply, self.fail = reply, fail
        self.configs: list[AgentConfig | None] = []
        self.visible: list[set[str]] = []

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.configs.append(config)
        assert config is not None and config.cwd
        self.visible.append(_staged_files(Path(config.cwd)))
        if self.fail:
            raise RuntimeError("seat crashed")
        return AgentResult(text=self.reply.replace("{cwd}", config.cwd))

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id, prompt, config=None):
        return await self.run(prompt, config)


async def test_personas_run_in_the_staged_root_which_is_then_removed(tmp_path: Path) -> None:
    doc = _project(tmp_path)
    seat = _Seat(reply=REPORT + "\nSee {cwd}/src/app.py:1.")
    review = await deep_review(
        doc, project_path=tmp_path, personas=("fidelity",), runtime_factory=lambda _: seat
    )
    (config,) = seat.configs
    assert config is not None and config.cwd == review.staged_root
    assert not Path(review.staged_root).exists()
    (visible,) = seat.visible
    assert "docs/blueprint-a.md" in visible and "src/app.py" in visible
    assert not any(f.startswith(".open-maestro") for f in visible)
    # The report names the project, not the deleted stage; the ledger keeps the doc.
    assert f"{tmp_path}/src/app.py:1" in review.persona_reports["fidelity"]
    assert review.staged_root not in review.persona_reports["fidelity"]
    assert review.doc == doc


async def test_the_stage_is_removed_when_a_persona_crashes(tmp_path: Path) -> None:
    doc = _project(tmp_path)
    seat = _Seat(fail=True)
    review = await deep_review(
        doc, project_path=tmp_path, personas=("fidelity",), runtime_factory=lambda _: seat
    )
    assert "seat crashed" in review.errors["fidelity"]
    assert review.staged_root and not Path(review.staged_root).exists()


async def test_caller_companion_paths_are_rewritten_to_the_stage(tmp_path: Path) -> None:
    doc = _project(tmp_path)
    ignored = tmp_path / "build" / "base.md"
    ignored.parent.mkdir()
    ignored.write_text("# base\n")
    prompts: list[str] = []

    class Seat(_Seat):
        async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
            prompts.append(prompt)
            return await super().run(prompt, config)

    seat = Seat()
    review = await deep_review(
        doc,
        project_path=tmp_path,
        personas=("quote-context",),
        runtime_factory=lambda _: seat,
        extra_kwargs={"blueprint": str(ignored)},
    )
    assert f"{review.staged_root}/build/base.md" in prompts[0]
    assert str(tmp_path) not in prompts[0]
    assert "build/base.md" in seat.visible[0]


async def test_cli_review_reports_a_project_too_large_to_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from open_maestro import cli

    doc = _project(tmp_path)

    async def too_large(*_a: Any, **_k: Any) -> Any:
        raise StagingError("project too large to stage for review: over 20000 files")

    monkeypatch.setattr(review_blueprint, "deep_review", too_large)
    monkeypatch.chdir(tmp_path)
    assert await cli._run_review_command(argparse.Namespace(review=str(doc))) == 2
    assert "Review not run: project too large" in capsys.readouterr().err


# -- no shell for personas -----------------------------------------------------------


def test_persona_argv_has_no_shell_and_absolute_state_denies(tmp_path: Path) -> None:
    cfg = review_blueprint._persona_config("claude-haiku", 12, cwd=tmp_path, project=tmp_path)
    args = ClaudeCLIRuntime()._build_args("x", config=cfg)
    assert args[args.index("--allowedTools") + 1].split(",") == ["Read", "Grep", "Glob"]
    # Sealed: no other built-in tool (the live probe saw ToolSearch/TaskCreate
    # run under dontAsk), no MCP servers, no operator settings or CLAUDE.md.
    assert args[args.index("--tools") + 1] == "Read,Grep,Glob"
    sealed = {
        "--strict-mcp-config",
        "--setting-sources=",
        "--disable-slash-commands",
        "--restricted",
    }
    assert sealed <= set(args)
    # MAE-241 loads the project's CLAUDE.md via --add-dir; a persona loads nothing.
    assert not any(a.startswith("--add-dir") for a in args)
    disallowed = set(args[args.index("--disallowedTools") + 1].split(","))
    assert "Bash" in disallowed
    state = (tmp_path.resolve() / ".open-maestro").as_posix().lstrip("/")
    assert {f"Read(//{state}/**)", f"Grep(//{state}/**)", f"Glob(//{state}/**)"} <= disallowed
    assert cfg.cwd == str(tmp_path)


# -- the in-process guard (defense in depth) ---------------------------------------


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        # The critic's five cases.
        ("Bash", {"command": "grep -rn RESULT ."}),
        ("Bash", {"command": "cat .open-m*/gates/x.json"}),
        ("Grep", {"pattern": "RESULT", "path": "."}),
        ("Glob", {"pattern": "**/gates/*.json"}),
        ("Read", {"file_path": ".open-m*/gates/x.json"}),
        # The live probe's shell routes.
        ("Bash", {"command": f"grep -r {MARKER}"}),
        ("Bash", {"command": "find . -name '*.json'"}),
        ("Bash", {"command": "find -name '*.json'"}),
        ("Bash", {"command": f"rg --hidden {MARKER}"}),
        ("Bash", {"command": f"rg -g '*.json' {MARKER}"}),
        ("Bash", {"command": "ls -laR"}),
        ("Bash", {"command": "tree"}),
        ("Bash", {"command": "grep -R x src && grep -r x {root}"}),
        ("Bash", {"command": "cat */gates/x.json"}),
        ("Grep", {"pattern": "RESULT"}),
        ("Grep", {"pattern": "RESULT", "path": "{root}"}),
        ("Grep", {"pattern": "RESULT", "path": "/"}),
        ("Read", {"file_path": "{root}/.open-ma?stro/gates/x.json"}),
        ("Read", {"file_path": "{root}/.open-*/gates/x.json"}),
    ],
)
def test_guard_refuses_recursion_from_the_project_and_wildcard_spellings(
    tmp_path: Path, tool_name: str, tool_input: dict[str, str]
) -> None:
    _project(tmp_path)
    probe = {k: v.replace("{root}", str(tmp_path)) for k, v in tool_input.items()}
    assert names_excluded_state(tool_name, probe, tmp_path) is True


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("Grep", {"pattern": "RESULT", "path": "src"}),
        ("Grep", {"pattern": "x", "path": "docs/blueprint-a.md"}),
        ("Glob", {"pattern": "docs/*.md"}),
        ("Glob", {"pattern": "*.md"}),
        ("Bash", {"command": "grep -n x src/app.py"}),
        ("Bash", {"command": "grep -rn x src"}),
        ("Bash", {"command": "ls -la docs"}),
        ("Read", {"file_path": "docs/blueprint-a.md"}),
    ],
)
def test_guard_still_allows_scoped_reads(
    tmp_path: Path, tool_name: str, tool_input: dict[str, str]
) -> None:
    _project(tmp_path)
    assert names_excluded_state(tool_name, tool_input, tmp_path) is False


async def test_guard_allows_whole_tree_search_inside_the_stage(tmp_path: Path) -> None:
    project = tmp_path / "p"
    doc = _project(project)
    with staged_review(project, doc) as staged:
        guard = persona_tool_guard(project, staged.root)
        assert await guard("Grep", {"pattern": "x", "path": "."}) is True
        assert await guard("Glob", {"pattern": "**/*.md"}) is True
        assert await guard("Bash", {"command": "grep -rn x ."}) is True
        # ...but never a path into the original project's state.
        assert await guard("Read", {"file_path": f"{project}/.open-maestro/gates/x.json"}) is False
        assert await guard("Read", {"file_path": ".open-maestro/gates/x.json"}) is False


# -- runtimes ------------------------------------------------------------------------


def test_openai_sdk_tools_resolve_relative_paths_from_the_step_cwd() -> None:
    assert _anchor_tool_input("Read", {"path": "a.md"}, "/s") == {"path": "/s/a.md"}
    assert _anchor_tool_input("Read", {"path": "/abs/a.md"}, "/s") == {"path": "/abs/a.md"}
    assert _anchor_tool_input("Grep", {"pattern": "x"}, "/s") == {"pattern": "x", "path": "/s"}
    assert _anchor_tool_input("Bash", {"command": "ls"}, "/s") == {"command": "ls", "cwd": "/s"}
    assert _anchor_tool_input("Read", {"path": "a.md"}, None) == {"path": "a.md"}


async def test_kimi_cli_without_acp_records_that_the_guard_is_not_enforced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from open_maestro.runtime.kimi_cli import KimiCLIRuntime

    EventBus._instance = None
    seen: list[tuple[str, dict[str, Any]]] = []
    EventBus().on("*", lambda name, payload: seen.append((name, payload)))
    runtime = KimiCLIRuntime()
    monkeypatch.setattr(runtime, "_try_acp_runtime", lambda config: None)

    async def run(prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return AgentResult(text=REPORT)

    monkeypatch.setattr(runtime, "run", run)

    async def guard(tool_name: str, tool_input: dict[str, Any]) -> bool:
        return False

    try:
        await runtime.run_with_hooks("x", tool_guard=guard, config=AgentConfig())
        notices = [p["message"] for name, p in seen if name == "notice"]
        assert len(notices) == 1
        assert notices[0].startswith("tool guard not enforceable on kimi-cli")
    finally:
        EventBus._instance = None


def test_claude_sdk_persona_options_are_sealed_too(tmp_path: Path) -> None:
    pytest.importorskip("claude_agent_sdk")
    from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

    cfg = review_blueprint._persona_config("claude-haiku", 12, cwd=tmp_path, project=tmp_path)
    options = ClaudeSDKRuntime()._build_options("x", config=cfg)
    assert options.tools == ["Read", "Grep", "Glob"]
    assert options.setting_sources == [] and options.strict_mcp_config is True
    assert "restricted" in options.extra_args
    assert not options.add_dirs
    assert str(options.cwd) == str(tmp_path)
