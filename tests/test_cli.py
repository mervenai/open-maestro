"""Tests for the maestro CLI argument parsing."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from test_scripted_chain import CODE_CRITIC, CRITIC_BLOCK, ENGINEER, PROMPT, git_project

from open_maestro import cli
from open_maestro.events.bus import EventBus
from open_maestro.runtime.scripted import FAST_ENV, SCRIPT_ENV, reset_cursors
from open_maestro.turns.critic_gates import CRITIC_BLOCKING_ENV, CRITIC_GATE_ENV
from open_maestro.turns.records import RunRecordStore, RunStatus


class TestCLIParsing:
    def test_multi_word_prompt_joined(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--runtime", "kimi-cli", "the", "budget", "import", "feature"])
        assert " ".join(args.prompt) == "the budget import feature"

    def test_quoted_prompt_preserved(self):
        parser = cli._build_parser()
        args = parser.parse_args(["the budget import feature"])
        assert " ".join(args.prompt) == "the budget import feature"

    def test_prompt_after_double_dash_excludes_separator(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--", "-p", "is", "a", "flag"])
        assert args.prompt == ["-p", "is", "a", "flag"]

    def test_reasoning_flag_not_absorbed_into_prompt(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--reasoning", "design", "the", "architecture"])
        assert args.reasoning is True
        assert args.prompt == ["design", "the", "architecture"]

    def test_fast_flag_not_absorbed_into_prompt(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--fast", "quick", "summary"])
        assert args.fast is True
        assert args.prompt == ["quick", "summary"]

    def test_dry_run_flag_parsed(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--dry-run", "hello"])
        assert args.dry_run is True
        assert args.prompt == ["hello"]

    def test_show_plan_flag_parsed(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--show-plan", "hello"])
        assert args.show_plan is True
        assert args.prompt == ["hello"]

    def test_dry_run_and_show_plan_are_equivalent_in_parser(self):
        parser = cli._build_parser()
        dry = parser.parse_args(["--dry-run", "hello"])
        plan = parser.parse_args(["--show-plan", "hello"])
        assert dry.dry_run is True
        assert plan.show_plan is True
        assert dry.prompt == plan.prompt

    def test_list_runtimes_requires_no_prompt(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--list-runtimes"])
        assert args.list_runtimes is True

    def test_allowed_tools_flag_parsed(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--allowed-tools", "Read,Grep", "search"])
        assert args.allowed_tools == ["Read", "Grep"]
        assert args.prompt == ["search"]

    def test_block_tools_flag_parsed(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--block-tools", "Write,Bash", "hello"])
        assert args.block_tools == ["Write", "Bash"]

    def test_max_turns_flag_parsed(self):
        parser = cli._build_parser()
        args = parser.parse_args(["--max-turns", "10", "hello"])
        assert args.max_turns == 10

    def test_mcp_config_flag_parsed(self, tmp_path):
        parser = cli._build_parser()
        cfg = tmp_path / "mcp.json"
        cfg.write_text('{"mcpServers": {}}')
        args = parser.parse_args(["--mcp-config", str(cfg), "hello"])
        assert args.mcp_config == cfg

    def test_context_budget_flags_parsed(self):
        parser = cli._build_parser()
        args = parser.parse_args(
            [
                "--max-context-tokens",
                "128000",
                "--warning-threshold",
                "0.6",
                "--critical-threshold",
                "0.8",
                "hello",
            ]
        )
        assert args.max_context_tokens == 128000
        assert args.warning_threshold == 0.6
        assert args.critical_threshold == 0.8


# -- e2 B1.4: --critic-blocking (spec docs/spec-critic-blocking.md §3, §4.2 step 9) --


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Why/What: ``main_async`` writes ``os.environ``; seed both critic
    variables through monkeypatch so whatever it exports is undone at teardown."""
    for key in [k for k in os.environ if k.startswith(("MAESTRO_", "OPEN_MAESTRO_"))]:
        monkeypatch.delenv(key)
    monkeypatch.setenv(CRITIC_BLOCKING_ENV, "0")
    monkeypatch.setenv(CRITIC_GATE_ENV, "on")
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    EventBus._instance = None
    yield monkeypatch
    EventBus._instance = None


async def _main(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", ["maestro", *argv])
    root_logger = logging.getLogger()
    monkeypatch.setattr(root_logger, "handlers", [])
    monkeypatch.setattr(root_logger, "level", root_logger.level)
    return await cli.main_async()


class _AvailableRuntime:
    runtime_name = "fake"

    def is_available(self) -> bool:
        return True


class TestCriticBlockingFlag:
    def test_flag_parsed_and_off_by_default(self) -> None:
        parser = cli._build_parser()
        assert parser.parse_args(["hello"]).critic_blocking is False
        assert parser.parse_args(["--critic-blocking", "hello"]).critic_blocking is True

    async def test_refused_with_no_critic_gate(
        self, clean_env: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(SystemExit) as exc:
            await _main(clean_env, "--critic-blocking", "--no-critic-gate", "hello")
        assert exc.value.code == 2
        assert "--critic-blocking cannot be combined with --no-critic-gate" in (
            capsys.readouterr().err
        )
        # Refused before anything is exported.
        assert os.environ[CRITIC_BLOCKING_ENV] == "0"
        assert os.environ[CRITIC_GATE_ENV] == "on"

    async def test_flag_is_exported_for_spawned_consoles(
        self, clean_env: pytest.MonkeyPatch
    ) -> None:
        clean_env.setattr(cli, "list_runtimes", lambda: {})
        assert await _main(clean_env, "--critic-blocking", "--list-runtimes") == 0
        assert os.environ[CRITIC_BLOCKING_ENV] == "1"

    async def test_env_alone_does_not_block_a_one_shot_run(
        self, clean_env: pytest.MonkeyPatch
    ) -> None:
        """Review: the exported variable reaches every child process (an agent's
        own ``maestro``); only a console reads it (DN-e2-3)."""
        clean_env.setenv(CRITIC_BLOCKING_ENV, "1")
        seen: list[Any] = []

        def spy(*args: Any, **kwargs: Any) -> Any:
            seen.append(kwargs.get("critic_gate_hook"))
            raise SystemExit(0)

        clean_env.setattr(cli, "ProjectManager", spy)
        clean_env.setattr(cli, "create_runtime", lambda *a, **k: _AvailableRuntime())
        # Pinned, so no installed backend is needed to reach the ProjectManager.
        with pytest.raises(SystemExit):
            await _main(
                clean_env,
                "hello",
                "--runtime",
                "scripted",
                "--no-memory",
                "--no-llm-route",
                "--skip-sync",
            )
        assert seen == [None]

    async def test_env_turns_the_flag_on_for_a_spawned_console(
        self, clean_env: pytest.MonkeyPatch
    ) -> None:
        """A console spawned from the switcher (fixed argv) reads the env (DN-e2-3)."""
        clean_env.setenv(CRITIC_BLOCKING_ENV, "1")
        seen: list[bool] = []

        async def fake_serve_ui(args: Any) -> int:
            seen.append(args.critic_blocking)
            return 0

        import open_maestro.ui.launch as launch

        clean_env.setattr(launch, "serve_ui", fake_serve_ui)
        clean_env.setattr(launch, "ensure_ui_extra", lambda: None)
        assert await _main(clean_env, "--ui", "--no-browser") == 0
        assert seen == [True]


STOP_NOTICE = "Chain stopped after step 1/2: critic BLOCK (--critic-blocking)"


def _critic_block_project(tmp_path: Path, env: pytest.MonkeyPatch, module: Any) -> Path:
    """Why: the one-shot and REPL proofs share critic-block.yaml's
    preconditions and the "never prompt" guard (spec §7, X-4).
    What: a git project with agents engineer + code-critic (resolved through
    ``module._resolve_agent_tiers``), the scripted runtime on the fixture, and
    ``questionary.confirm`` replaced by one that fails the test; chdirs in.
    Test: both tests below pass and print no prompt.
    """
    import questionary

    project = git_project(tmp_path / "project")
    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "engineer.md").write_text(ENGINEER, encoding="utf-8")
    (agents / "code-critic.md").write_text(CODE_CRITIC, encoding="utf-8")
    (tmp_path / "no-bundled").mkdir()
    env.chdir(project)
    env.setattr(
        module, "_resolve_agent_tiers", lambda _explicit: (agents, None, tmp_path / "no-bundled")
    )
    env.setenv(SCRIPT_ENV, str(CRITIC_BLOCK))
    env.setenv(FAST_ENV, "1")

    def no_prompt(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("no surface without a browser may prompt at a critic gate")

    env.setattr(questionary, "confirm", no_prompt)
    return project


async def test_one_shot_critic_blocking_stops_after_step_1_without_prompting(
    tmp_path: Path,
    clean_env: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Spec §8 (Turn service and CLI): ``maestro --critic-blocking "..."`` over
    a chain whose critic BLOCKs after step 1 (the B1.4a scripted fixture in a
    git project) stops before step 2, prompts nothing, prints step 1's output
    and exits 1; the record ends ``failed`` / ``critic_rejected`` with the
    gate's ``rejected``/``auto`` decision."""
    project = _critic_block_project(tmp_path, clean_env, cli)
    reset_cursors()
    try:
        exit_code = await _main(
            clean_env,
            PROMPT,
            "--runtime",
            "scripted",
            "--chain",
            "--critic-blocking",
            "--no-memory",
            "--no-llm-route",
            "--skip-sync",
        )
    finally:
        reset_cursors()
    out, err = capsys.readouterr()

    assert exit_code == 1
    assert "Implemented src/claims/validator.py" in out
    assert "CODE REVIEW BLOCK" in out
    assert "Summary: validate()" not in out  # step 2 never ran
    assert STOP_NOTICE in err
    [record] = RunRecordStore(project).list_recent()
    assert (record.surface, record.status, record.error) == (
        "cli",
        RunStatus.FAILED,
        "critic_rejected",
    )
    [gate] = record.critic_gates
    assert (gate.verdict, gate.mode, gate.step, gate.total) == ("BLOCK", "blocking", 1, 2)
    assert [(d.decision, d.decided_by, d.surface) for d in gate.decisions] == [
        ("rejected", "auto", "cli")
    ]
    assert STOP_NOTICE in record.notices


async def test_repl_critic_blocking_stops_after_step_1_through_the_spinner(
    tmp_path: Path,
    clean_env: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Spec §7 / X-4 (REPL): the real ``run_interactive`` (its own
    ``TurnService`` and ``_repl_gate_hook``) with ``--critic-blocking`` over
    the critic-block chain stops after step 1/2 with no prompt (neither
    questionary nor ``TerminalIO.confirm``), prints the stop notice through
    the spinner (``ProgressIndicator.print_line``) and records it in
    ``notices`` with the gate's ``rejected``/``auto`` decision."""
    from open_maestro import interactive
    from open_maestro.events.progress import ProgressIndicator
    from open_maestro.turns.terminal_io import TerminalIO

    project = _critic_block_project(tmp_path, clean_env, interactive)
    home = tmp_path / "home"
    home.mkdir()
    clean_env.setenv("HOME", str(home))
    clean_env.setenv("NO_COLOR", "1")
    clean_env.setattr(interactive, "_HISTORY_FILE", home / "interactive_history")
    inputs = [PROMPT]

    async def read_line(prompt: str = "> ") -> str:
        if not inputs:
            raise EOFError
        return inputs.pop(0)

    async def no_confirm(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the REPL must never confirm at a critic gate")

    spinner_lines: list[str] = []
    print_line = ProgressIndicator.print_line

    async def spy_print_line(self: ProgressIndicator, text: str) -> None:
        spinner_lines.append(text)
        await print_line(self, text)

    clean_env.setattr(interactive, "_read_line", read_line)
    clean_env.setattr(TerminalIO, "confirm", no_confirm)
    clean_env.setattr(ProgressIndicator, "print_line", spy_print_line)
    args = cli._build_parser().parse_args(
        [
            "--interactive",
            "--runtime",
            "scripted",
            "--chain",
            "--critic-blocking",
            "--no-memory",
            "--no-llm-route",
            "--skip-sync",
        ]
    )
    reset_cursors()
    try:
        exit_code = await interactive.run_interactive(args)
    finally:
        reset_cursors()
    out = capsys.readouterr().out

    assert exit_code == 0
    assert not inputs
    assert "Summary: validate()" not in out  # step 2 never ran
    assert STOP_NOTICE in spinner_lines
    [record] = RunRecordStore(project).list_recent()
    assert (record.surface, record.status, record.error) == (
        "repl",
        RunStatus.FAILED,
        "critic_rejected",
    )
    assert [s.agent for s in record.steps if s.agent != "planner"] == ["engineer"]
    [gate] = record.critic_gates
    assert (gate.verdict, gate.mode, gate.step, gate.total) == ("BLOCK", "blocking", 1, 2)
    assert [(d.decision, d.decided_by, d.surface) for d in gate.decisions] == [
        ("rejected", "auto", "repl")
    ]
    assert STOP_NOTICE in record.notices
