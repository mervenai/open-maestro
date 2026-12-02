"""Maestro agents never load the operator's Claude Code settings (MAE-241).

Rehearsal D-31 (2026-12-02): ``~/.claude/settings.json`` ``outputStyle:
claude_mpm`` reached the design-001 writer, which answered "I'm operating in PM
mode and cannot write files". Every Maestro ``claude`` call now passes
``--setting-sources=`` (SDK: ``setting_sources=[]``) and keeps the project's
``CLAUDE.md`` through ``--add-dir`` plus
``CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1``. A project may opt into its
own ``.claude/settings.json`` with ``settings_sources: [project]`` in
``.open-maestro/config.yaml``; ``user`` is never honoured.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from open_maestro.runtime.base import AgentConfig
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.claude_settings import (
    ADD_DIR_MEMORY_ENV,
    ClaudeSettingsScope,
    configured_sources,
    scope_for,
)

FIXTURE = Path(__file__).parent / "fixtures" / "stream" / "claude-read-tool.ndjson"


def _opt_in(root: Path, body: str) -> None:
    (root / ".open-maestro").mkdir(exist_ok=True)
    (root / ".open-maestro" / "config.yaml").write_text(body, encoding="utf-8")


# Every argv shape a Maestro step builds: plain run, writer, read-only
# (research / critic / review persona), MCP-carrying writer, resume, fork.
_CONFIGS = {
    "no-config": None,
    "writer": AgentConfig(allowed_tools=["Read", "Write", "Edit", "Bash"]),
    "read-only": AgentConfig(permission_mode="read-only", allowed_tools=["Read", "Grep"]),
    "critic": AgentConfig(permission_mode="read-only", system_prompt="critic", max_turns=4),
    "persona": AgentConfig(permission_mode="read-only", system_prompt="persona", max_turns=8),
    "mcp-writer": AgentConfig(
        allowed_tools=["Read"], mcp_servers={"linear": {"command": "linear-mcp"}}
    ),
}


@pytest.mark.parametrize("name", sorted(_CONFIGS))
@pytest.mark.parametrize(
    ("resume", "fork"), [(None, False), ("sess-1", False), ("sess-1", True)], ids=str
)
def test_every_claude_cli_argv_drops_operator_settings(
    tmp_path: Path, name: str, resume: str | None, fork: bool
) -> None:
    config = _CONFIGS[name]
    runtime = ClaudeCLIRuntime(cwd=str(tmp_path))
    args = runtime._build_args(
        "write probe.md", config=config, resume_session=resume, fork=fork, stream_json=False
    )
    assert "--setting-sources=" in args
    assert not any(a.startswith("--setting-sources=") and a != "--setting-sources=" for a in args)
    assert f"--add-dir={tmp_path}" in args
    assert args[:3] == ["claude", "-p", "write probe.md"]


def test_planner_argv_loads_no_settings_and_no_claude_md(tmp_path: Path) -> None:
    _opt_in(tmp_path, "settings_sources: [project]\n")
    config = AgentConfig(no_tools=True, max_turns=1, cwd=str(tmp_path))
    args = ClaudeCLIRuntime()._build_args("plan", config=config, stream_json=False)
    assert "--setting-sources=" in args
    assert not any(a.startswith("--add-dir") for a in args)


def test_project_opt_in_loads_project_settings_without_add_dir(tmp_path: Path) -> None:
    _opt_in(tmp_path, "dashboard: {project_token: x}\nsettings_sources: [project]\n")
    args = ClaudeCLIRuntime(cwd=str(tmp_path))._build_args(
        "t", config=AgentConfig(allowed_tools=["Read"]), stream_json=False
    )
    assert "--setting-sources=project" in args
    assert "--setting-sources=" not in args
    assert not any(a.startswith("--add-dir") for a in args)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("settings_sources: [user, project]\n", ("project",)),
        ("settings_sources: [local, project]\n", ("project", "local")),
        ("settings_sources: user\n", ()),
        ("settings_sources: project\n", ("project",)),
        ("settings_sources: {a: 1}\n", ()),
        ("dashboard: {}\n", ()),
        (": : not yaml [\n", ()),
    ],
)
def test_configured_sources_honours_only_project_and_local(
    tmp_path: Path, body: str, expected: tuple[str, ...]
) -> None:
    _opt_in(tmp_path, body)
    assert configured_sources(tmp_path) == expected


def test_configured_sources_without_a_config_file_is_empty(tmp_path: Path) -> None:
    assert configured_sources(tmp_path) == ()


def test_scope_defaults_to_the_process_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert scope_for(None) == ClaudeSettingsScope((), str(tmp_path))
    assert scope_for(None, no_tools=True) == ClaudeSettingsScope()


def test_scope_env_is_set_only_with_a_memory_dir() -> None:
    assert ClaudeSettingsScope((), "/p").env() == {ADD_DIR_MEMORY_ENV: "1"}
    assert ClaudeSettingsScope(("project",), None).env() == {}


async def test_claude_cli_child_gets_the_claude_md_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The spawned ``claude`` sees the add-dir CLAUDE.md switch and the flags."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    dump = tmp_path / "dump.txt"
    script = bin_dir / "claude"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "env=${{{ADD_DIR_MEMORY_ENV}:-unset}}" > "{dump}"\n'
        f'for a in "$@"; do echo "arg=$a" >> "{dump}"; done\n'
        f'cat "{FIXTURE}"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv(ADD_DIR_MEMORY_ENV, raising=False)
    project = tmp_path / "proj"
    project.mkdir()
    await ClaudeCLIRuntime(cwd=str(project)).run("hi", AgentConfig(allowed_tools=["Read"]))
    lines = dump.read_text().splitlines()
    assert lines[0] == "env=1"
    assert "arg=--setting-sources=" in lines
    assert f"arg=--add-dir={project}" in lines


def _sdk_runtime(cwd: Path):  # type: ignore[no-untyped-def]
    pytest.importorskip("claude_agent_sdk")
    from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

    return ClaudeSDKRuntime(cwd=str(cwd))


@pytest.mark.parametrize("name", sorted(_CONFIGS))
def test_sdk_options_drop_operator_settings(tmp_path: Path, name: str) -> None:
    options = _sdk_runtime(tmp_path)._build_options("t", _CONFIGS[name])
    assert options.setting_sources == []
    assert options.add_dirs == [str(tmp_path)]
    assert options.env.get(ADD_DIR_MEMORY_ENV) == "1"


def test_sdk_options_resume_and_fork_drop_operator_settings(tmp_path: Path) -> None:
    runtime = _sdk_runtime(tmp_path)
    for kwargs in ({"resume_session": "s"}, {"fork_session": "s"}):
        assert runtime._build_options("t", AgentConfig(), **kwargs).setting_sources == []


def test_sdk_planner_options_load_nothing(tmp_path: Path) -> None:
    options = _sdk_runtime(tmp_path)._build_options("t", AgentConfig(no_tools=True))
    assert options.setting_sources == []
    assert options.add_dirs == []


def test_sdk_project_opt_in(tmp_path: Path) -> None:
    _opt_in(tmp_path, "settings_sources: [project]\n")
    options = _sdk_runtime(tmp_path)._build_options("t", AgentConfig())
    assert options.setting_sources == ["project"]
    assert options.add_dirs == []


def test_sdk_extra_cannot_reenable_user_settings(tmp_path: Path) -> None:
    config = AgentConfig(extra={"setting_sources": ["user"]})
    assert _sdk_runtime(tmp_path)._build_options("t", config).setting_sources == []
