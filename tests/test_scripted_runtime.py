"""Scripted runtime: replays a YAML event script with no network (MAE-130, Phase 0 part)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from open_maestro import awaiting_input
from open_maestro.config.capabilities import TaskProfile
from open_maestro.events.bus import EventBus
from open_maestro.runtime import factory
from open_maestro.runtime.base import (
    ROLE_CRITIC,
    ROLE_PLANNER,
    ROLE_STEP,
    AgentConfig,
    CallSite,
)
from open_maestro.runtime.scripted import (
    FAST_ENV,
    SCRIPT_ENV,
    ScriptedRuntime,
    ScriptError,
    reset_cursors,
    script_supports_chain,
)

MINIMAL = Path(__file__).parent / "fixtures" / "scripted" / "minimal.yaml"
EXPECTED_TYPES = ["tool.call", "tool.result", "runtime.text"]


@pytest.fixture
def bus_events() -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """Why: the runtime publishes on the singleton EventBus; tests need what it saw.
    What: subscribes a wildcard collector for the test and unsubscribes after.
    Test: used by the replay tests below.
    """
    seen: list[tuple[str, dict[str, Any]]] = []

    def collect(event_type: str, payload: dict[str, Any]) -> None:
        seen.append((event_type, payload))

    bus = EventBus()
    bus.on("*", collect)
    yield seen
    bus.off("*", collect)


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: most tests should not wait for scripted delays.
    What: sets OPEN_MAESTRO_SCRIPT_FAST=1.
    Test: used by tests that do not measure timing.
    """
    monkeypatch.setenv(FAST_ENV, "1")


def _run(runtime: ScriptedRuntime, project: Path, prompt: str = "anything") -> Any:
    return asyncio.run(runtime.run(prompt, AgentConfig(cwd=str(project))))


def test_replay_emits_events_in_order(tmp_path: Path, fast: None, bus_events: list) -> None:
    """Why: demo mode and headless tests depend on a faithful, ordered replay.
    What: one run() publishes the turn's events on the bus, in script order, with payloads.
    Test: this test.
    """
    _run(ScriptedRuntime(script_path=MINIMAL), tmp_path)
    assert [t for t, _ in bus_events] == EXPECTED_TYPES
    assert bus_events[0][1] == {"tool_name": "Read", "tool_input": {"file_path": "docs/brief.md"}}
    assert bus_events[2][1] == {"delta": "Drafting the scripted summary."}


def test_file_written_under_project_root(tmp_path: Path, fast: None) -> None:
    """Why: the artifact write is part of the demo story.
    What: write_files paths resolve against config.cwd (the project root).
    Test: this test.
    """
    _run(ScriptedRuntime(script_path=MINIMAL), tmp_path)
    out = tmp_path / "docs" / "scripted-output.md"
    assert out.read_text(encoding="utf-8").startswith("# Scripted output")


def test_awaiting_input_marker_uses_real_schema(tmp_path: Path, fast: None) -> None:
    """Why: the REPL (and later the Inbox) read the marker through awaiting_input.load.
    What: the scripted batch round-trips through the real loader, fresh for this turn.
    Test: this test.
    """
    started = time.time()
    _run(ScriptedRuntime(script_path=MINIMAL), tmp_path)
    batch = awaiting_input.load(tmp_path, since=started)
    assert batch is not None
    assert batch.source == "scripted minimal fixture"
    assert batch.created_at
    [question] = batch.questions
    assert question.id == "Q1"
    assert question.audience == "lead"
    assert question.question == "Approve the scripted summary?"
    assert question.options == ["approve", "revise"]


def test_result_fields(tmp_path: Path, fast: None) -> None:
    """Why: callers (PM, cost display, critic badge) read these AgentResult fields.
    What: text, tokens, cost and metadata come from the script's result block.
    Test: this test.
    """
    result = _run(ScriptedRuntime(script_path=MINIMAL), tmp_path)
    assert result.text.startswith("Scripted turn complete")
    assert result.input_tokens == 1200
    assert result.output_tokens == 340
    assert result.tokens_used == 1540
    assert result.cost_usd == pytest.approx(0.0116)
    assert result.metadata["critic_verdict"] == "WARN"
    assert result.metadata["scripted_turn"] == 0
    assert result.is_error is False
    assert result.tool_calls == [{"name": "Read", "input": {"file_path": "docs/brief.md"}}]


def test_fast_env_zeroes_delays(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: headless tests must not pay scripted delays.
    What: the script sleeps 100 ms in total; with OPEN_MAESTRO_SCRIPT_FAST=1 a run
    takes well under that, and without it at least that long.
    Test: this test.
    """
    monkeypatch.setenv(FAST_ENV, "1")
    start = time.perf_counter()
    _run(ScriptedRuntime(script_path=MINIMAL), tmp_path)
    assert time.perf_counter() - start < 0.1

    monkeypatch.delenv(FAST_ENV)
    start = time.perf_counter()
    _run(ScriptedRuntime(script_path=MINIMAL), tmp_path / "slow")
    assert time.perf_counter() - start >= 0.1


def test_turns_advance_then_repeat_last(tmp_path: Path, fast: None) -> None:
    """Why: multi-turn scripts must be deterministic past their end.
    What: each run() consumes the next turn; after the last, the last turn repeats.
    Test: this test.
    """
    script = tmp_path / "two.yaml"
    script.write_text(
        "turns:\n  - result: {text: one}\n  - result: {text: two}\n", encoding="utf-8"
    )
    runtime = ScriptedRuntime(script_path=script)
    texts = [_run(runtime, tmp_path).text for _ in range(3)]
    assert texts == ["one", "two", "two"]


IDS_SCRIPT = (
    "turns:\n"
    "  - {id: design, result: {text: design}}\n"
    "  - {id: rulings, result: {text: rulings}}\n"
    "  - {result: {text: plain}}\n"
)


def test_turn_id_selects_the_named_turn(tmp_path: Path, fast: None) -> None:
    """Why: DN-11; a runtime rebuilt per turn must replay the turn meant for it.
    What: a string id picks that turn every time; a list picks the first id the
    script defines; a list with no match falls back to sequential replay.
    Test: this test.
    """
    script = tmp_path / "ids.yaml"
    script.write_text(IDS_SCRIPT, encoding="utf-8")
    named = ScriptedRuntime(script_path=script, turn_id="rulings")
    assert [_run(named, tmp_path).text for _ in range(2)] == ["rulings", "rulings"]
    listed = ScriptedRuntime(script_path=script, turn_id=["design-001", "design"])
    assert _run(listed, tmp_path).text == "design"
    assert _run(listed, tmp_path).metadata["scripted_turn"] == 0
    fallback = ScriptedRuntime(script_path=script, turn_id=["ask"])
    assert [_run(fallback, tmp_path).text for _ in range(2)] == ["design", "rulings"]


def test_selected_turn_side_effects_happen_once_per_runtime(
    tmp_path: Path, fast: None, bus_events: list
) -> None:
    """Why: one console turn can call the same runtime twice (the PM's
    read-only analysis pass, then the writer pass); the demo must not replay
    the tool log, the file writes and the questions twice (MAE-130).
    What: an id-selected turn emits its events, writes its files and the
    awaiting marker on the first call of a runtime instance; later calls on
    that instance return the same result only. A new instance replays again.
    Test: this test.
    """
    script = tmp_path / "once.yaml"
    script.write_text(
        "turns:\n"
        "  - id: design\n"
        "    events: [{type: runtime.text, payload: {delta: drafting}}]\n"
        "    write_files: [{path: docs/out.md, content: first}]\n"
        "    awaiting_input: {questions: [{id: Q1, question: 'Approve'}]}\n"
        "    result: {text: drafted, tokens_in: 10, tokens_out: 2}\n",
        encoding="utf-8",
    )
    runtime = ScriptedRuntime(script_path=script, turn_id=["design"])
    first = _run(runtime, tmp_path)
    (tmp_path / "docs" / "out.md").write_text("edited", encoding="utf-8")
    awaiting_input.clear(tmp_path)
    second = _run(runtime, tmp_path)
    assert (first.text, second.text) == ("drafted", "drafted")
    assert (first.input_tokens, first.output_tokens) == (10, 2)
    # MAE-225: the repeat replays nothing, so it reports no spend of its own.
    assert (second.input_tokens, second.output_tokens) == (0, 0)
    assert [t for t, _ in bus_events].count("runtime.text") == 1
    assert (tmp_path / "docs" / "out.md").read_text() == "edited"
    assert awaiting_input.load(tmp_path) is None
    _run(ScriptedRuntime(script_path=script, turn_id=["design"]), tmp_path)
    assert [t for t, _ in bus_events].count("runtime.text") == 2
    assert (tmp_path / "docs" / "out.md").read_text() == "first"


def test_unknown_or_duplicate_turn_ids_are_errors(tmp_path: Path, fast: None) -> None:
    """Why: a typo'd demo turn id must fail loudly, not replay the wrong turn.
    What: an unknown string id raises ScriptError naming it; duplicate ids in
    a script fail validation. Test: this test.
    """
    script = tmp_path / "ids.yaml"
    script.write_text(IDS_SCRIPT, encoding="utf-8")
    with pytest.raises(ScriptError, match="no turn with id 'nope'"):
        _run(ScriptedRuntime(script_path=script, turn_id="nope"), tmp_path)
    dup = tmp_path / "dup.yaml"
    dup.write_text("turns:\n  - {id: a}\n  - {id: a}\n", encoding="utf-8")
    with pytest.raises(ScriptError, match="duplicate turn id"):
        _run(ScriptedRuntime(script_path=dup), tmp_path)


def test_env_var_configures_script(
    tmp_path: Path, fast: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: `--runtime scripted` builds the runtime with no arguments.
    What: OPEN_MAESTRO_SCRIPT supplies the script path; is_available() reflects it.
    Test: this test.
    """
    monkeypatch.setenv(SCRIPT_ENV, str(MINIMAL))
    runtime = factory.create_runtime("scripted", config=AgentConfig())
    assert runtime.runtime_name == "scripted"
    assert runtime.is_available()
    assert _run(runtime, tmp_path).metadata["critic_verdict"] == "WARN"


def test_missing_script_path_is_a_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: a misconfigured demo must say what to set, not fail obscurely.
    What: no path -> ScriptError naming OPEN_MAESTRO_SCRIPT; a missing file -> ScriptError
    naming the path; is_available() is False in both cases.
    Test: this test.
    """
    monkeypatch.delenv(SCRIPT_ENV, raising=False)
    runtime = ScriptedRuntime()
    assert not runtime.is_available()
    with pytest.raises(ScriptError, match=SCRIPT_ENV):
        _run(runtime, tmp_path)

    missing = tmp_path / "nope.yaml"
    runtime = ScriptedRuntime(script_path=missing)
    assert not runtime.is_available()
    with pytest.raises(ScriptError, match="nope.yaml"):
        _run(runtime, tmp_path)


@pytest.mark.parametrize(
    "body, match",
    [
        ("turns: []\n", "at least one turn"),
        ("turns:\n  - events: [{type: tool.bogus}]\n", "tool.bogus"),
        ("turns:\n  - write_files: [{path: ../escape.md, content: x}]\n", "inside the project"),
        ("turns:\n  - write_files: [{path: /abs.md, content: x}]\n", "relative"),
    ],
)
def test_invalid_scripts_are_rejected(tmp_path: Path, fast: None, body: str, match: str) -> None:
    """Why: script typos and path escapes must fail loudly before anything runs.
    What: empty scripts, unknown event types, and paths leaving the project raise ScriptError.
    Test: this test.
    """
    script = tmp_path / "bad.yaml"
    script.write_text(body, encoding="utf-8")
    with pytest.raises(ScriptError, match=match):
        _run(ScriptedRuntime(script_path=script), tmp_path / "project")
    assert not (tmp_path / "escape.md").exists()


def test_critic_gate_event_supported(tmp_path: Path, fast: None, bus_events: list) -> None:
    """Why: the demo shows a canned critic WARN on the bus like the chain does.
    What: a chain.critic_gate event is replayed with its payload.
    Test: this test.
    """
    script = tmp_path / "critic.yaml"
    script.write_text(
        "turns:\n  - events:\n"
        "      - {type: chain.critic_gate, payload: {verdict: WARN, files: [a.py]}}\n",
        encoding="utf-8",
    )
    _run(ScriptedRuntime(script_path=script), tmp_path)
    assert bus_events == [("chain.critic_gate", {"verdict": "WARN", "files": ["a.py"]})]


def test_registered_and_listed() -> None:
    """Why: `--runtime scripted` and `--list-runtimes` read the factory registry.
    What: scripted is a registered runtime and appears in list_runtimes().
    Test: this test.
    """
    assert "scripted" in factory._RUNTIMES
    assert "scripted" in factory.list_runtimes()


def test_never_auto_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: a demo runtime must never be picked by cost-based selection or auto-detect.
    What: even when it is the only available runtime, select_runtime_for_task finds no
    candidate (no capabilities entry) and _auto_detect_runtime does not return it.
    Test: this test.
    """
    monkeypatch.setenv(SCRIPT_ENV, str(MINIMAL))
    monkeypatch.delenv("OPEN_MAESTRO_RUNTIME", raising=False)
    monkeypatch.setattr(factory, "list_runtimes", lambda: {"scripted": True})
    with pytest.raises(RuntimeError, match="No available runtime"):
        factory.select_runtime_for_task(TaskProfile())

    monkeypatch.setattr(factory, "_load_class", _unavailable_class)
    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(RuntimeError, match="No supported runtime"):
        factory._auto_detect_runtime()


class _Unavailable:
    def is_available(self) -> bool:
        return False


def _unavailable_class(_dotted: str) -> type[_Unavailable]:
    return _Unavailable


def test_one_shot_cli_end_to_end(
    tmp_path: Path,
    fast: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why: `maestro "..." --runtime scripted` is how headless runs use the runtime.
    What: the one-shot CLI path replays the script in the project dir: prints the
    canned text, writes the artifact and the awaiting-input marker, exits 0.
    Test: this test.
    """
    from open_maestro import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(SCRIPT_ENV, str(MINIMAL))
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    argv = ["maestro", "anything", "--runtime", "scripted", "--no-memory"]
    argv += ["--no-llm-route", "--skip-sync"]
    monkeypatch.setattr("sys.argv", argv)
    assert asyncio.run(cli.main_async()) == 0
    assert "Scripted turn complete" in capsys.readouterr().out
    assert (tmp_path / "docs" / "scripted-output.md").is_file()
    assert awaiting_input.load(tmp_path) is not None


# -- e2 B1.4a: per-agent / critic / planner selectors and the shared cursor ----

CRITIC_BLOCK = Path(__file__).parent / "fixtures" / "scripted" / "critic-block.yaml"
CRITIC_WARN = Path(__file__).parent / "fixtures" / "scripted" / "critic-warn.yaml"

SELECTORS_SCRIPT = (
    "turns:\n"
    "  - {for: {agent: '*'}, result: {text: any-step}}\n"
    "  - {for: {agent: engineer}, result: {text: engineer}}\n"
    "  - {for: {agent: engineer, step: 2}, result: {text: engineer-step-2}}\n"
    "  - {for: {critic: true}, result: {text: critic-any}}\n"
    "  - {for: {critic: true, step: 1}, result: {text: critic-step-1}}\n"
    "  - {for: {planner: true}, result: {text: plan}}\n"
    "  - {id: named, result: {text: named}}\n"
    "  - {result: {text: plain}}\n"
)


@pytest.fixture(autouse=True)
def fresh_cursors() -> Iterator[None]:
    """Why: the shared cursor is per process; one test's replay must not move
    another's. What: resets every script's cursor before and after each test.
    Test: used by every test in this module."""
    reset_cursors()
    yield
    reset_cursors()


def _call(script: Path, project: Path, site: CallSite | None, **kwargs: Any) -> Any:
    """Why/What: one run() on a *fresh* runtime instance, as a chain step does."""
    runtime = ScriptedRuntime(script_path=script, **kwargs)
    return asyncio.run(runtime.run("anything", AgentConfig(cwd=str(project), call_site=site)))


def _step(agent: str, step: int) -> CallSite:
    return CallSite(role=ROLE_STEP, agent_id=agent, step=step)


def test_selectors_pick_the_most_specific_matching_turn(tmp_path: Path, fast: None) -> None:
    """Why: B1.4a; each chain call (planner, step, critic pass) builds its own
    runtime and must replay the turn written for it.
    What: role is a hard filter (critic/planner turns never answer a step and
    vice versa); among matches, agent + step beats agent, agent beats ``'*'``;
    a call with no call site skips ``for`` turns; a string ``turn_id`` wins,
    a ``turn_id`` list (the console's soft preference) loses to a match.
    Test: this test."""
    script = tmp_path / "selectors.yaml"
    script.write_text(SELECTORS_SCRIPT, encoding="utf-8")
    texts = {
        "engineer@1": _call(script, tmp_path, _step("engineer", 1)).text,
        "engineer@2": _call(script, tmp_path, _step("engineer", 2)).text,
        "researcher@1": _call(script, tmp_path, _step("researcher", 1)).text,
        "critic@1": _call(script, tmp_path, CallSite(ROLE_CRITIC, "code-critic", 1)).text,
        "critic@2": _call(script, tmp_path, CallSite(ROLE_CRITIC, "code-critic", 2)).text,
        "planner": _call(script, tmp_path, CallSite(ROLE_PLANNER)).text,
        "no-site": _call(script, tmp_path, None).text,
        "id-wins": _call(script, tmp_path, _step("engineer", 1), turn_id="named").text,
        "list-loses": _call(script, tmp_path, _step("engineer", 1), turn_id=["named"]).text,
        "list-no-site": _call(script, tmp_path, None, turn_id=["named"]).text,
    }
    assert texts == {
        "engineer@1": "engineer",
        "engineer@2": "engineer-step-2",
        "researcher@1": "any-step",
        "critic@1": "critic-step-1",
        "critic@2": "critic-any",
        "planner": "plan",
        "no-site": "plain",
        "id-wins": "named",
        "list-loses": "engineer",
        "list-no-site": "named",
    }


def test_cursor_is_shared_across_instances(tmp_path: Path, fast: None) -> None:
    """Why: the chain builds a fresh ScriptedRuntime per step and per critic
    pass; with a per-instance cursor every one replayed turn 0.
    What: in a chain-aware script (``supports_chain`` or any ``for``), tied
    selector matches and the plain sequential turns advance one cursor per
    script, shared by every instance; a tie past its end repeats its last turn;
    ``reset_cursors`` starts the replay over. Test: this test."""
    script = tmp_path / "shared.yaml"
    script.write_text(
        "supports_chain: true\n"
        "turns:\n"
        "  - {for: {critic: true}, result: {text: critic-a}}\n"
        "  - {for: {critic: true}, result: {text: critic-b}}\n"
        "  - {result: {text: one}}\n"
        "  - {result: {text: two}}\n",
        encoding="utf-8",
    )
    critic = CallSite(ROLE_CRITIC, "code-critic", None)
    assert [_call(script, tmp_path, critic).text for _ in range(3)] == [
        "critic-a",
        "critic-b",
        "critic-b",
    ]
    step = _step("engineer", 1)
    assert [_call(script, tmp_path, step).text for _ in range(2)] == ["one", "two"]
    reset_cursors()
    assert _call(script, tmp_path, critic).text == "critic-a"


def test_unmatched_call_is_an_error_turn(tmp_path: Path, fast: None, bus_events: list) -> None:
    """Why: replaying turn 0 (the plan, say) as a step's output hid a script gap.
    What: a chain-aware script with no turn for the call (no ``for`` match, no
    plain turn left) returns an error result naming the call and the fix, and
    replays nothing. Test: this test."""
    script = tmp_path / "gap.yaml"
    script.write_text(
        "supports_chain: true\n"
        "turns:\n"
        "  - {for: {planner: true}, result: {text: plan}}\n"
        "  - {result: {text: once}}\n",
        encoding="utf-8",
    )
    assert _call(script, tmp_path, _step("engineer", 1)).text == "once"
    result = _call(script, tmp_path, CallSite(ROLE_CRITIC, "code-critic", 1))
    assert result.is_error
    assert "code-critic" in result.text and "critic" in result.text and "for:" in result.text
    assert result.metadata["error"] == "scripted_no_turn"
    assert result.metadata["scripted_turn"] is None
    # Nothing replays; a critic-pass gap also surfaces as one notice (B1.4a review).
    assert [e for e, _ in bus_events] == ["notice"]
    assert "no turn for critic pass on step 1" in bus_events[0][1]["message"]


def test_legacy_script_keeps_its_per_instance_cursor(tmp_path: Path, fast: None) -> None:
    """Why: the demo and every existing script must replay byte-identically.
    What: a script with no ``for`` and no ``supports_chain`` ignores the call
    site: each fresh instance starts at turn 0 and the last turn repeats.
    Test: this test."""
    script = tmp_path / "legacy.yaml"
    script.write_text(
        "turns:\n  - result: {text: one}\n  - result: {text: two}\n", encoding="utf-8"
    )
    site = _step("engineer", 1)
    assert [_call(script, tmp_path, site).text for _ in range(2)] == ["one", "one"]
    runtime = ScriptedRuntime(script_path=script)
    config = AgentConfig(cwd=str(tmp_path), call_site=site)
    texts = [asyncio.run(runtime.run("x", config)).text for _ in range(3)]
    assert texts == ["one", "two", "two"]


@pytest.mark.parametrize(
    ("selector", "match"),
    [
        ("{critic: true, planner: true}", "both critic and planner"),
        ("{planner: true, agent: engineer}", "planner turn"),
        ("{planner: true, step: 1}", "planner turn"),
        ("{step: 0}", "greater than or equal to 1"),
        ("{agnet: engineer}", "agnet"),
    ],
)
def test_invalid_selectors_are_rejected(
    tmp_path: Path, fast: None, selector: str, match: str
) -> None:
    """Why/What: a selector typo fails at load, naming the problem. Test: this test."""
    script = tmp_path / "bad.yaml"
    script.write_text(f"turns:\n  - {{for: {selector}, result: {{text: x}}}}\n", encoding="utf-8")
    with pytest.raises(ScriptError, match=match):
        _call(script, tmp_path, None)


def test_script_supports_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Why: the console lifts the scripted chain-off rule (#53) only for a
    script that opts in. What: True for critic-block.yaml (via the argument or
    OPEN_MAESTRO_SCRIPT); False for minimal.yaml, no script, or an invalid one.
    Test: this test."""
    assert script_supports_chain(CRITIC_BLOCK) and script_supports_chain(CRITIC_WARN)
    assert not script_supports_chain(MINIMAL)
    monkeypatch.delenv(SCRIPT_ENV, raising=False)
    assert not script_supports_chain()
    monkeypatch.setenv(SCRIPT_ENV, str(CRITIC_BLOCK))
    assert script_supports_chain()
    broken = tmp_path / "broken.yaml"
    broken.write_text("supports_chain: true\nturns: []\n", encoding="utf-8")
    monkeypatch.setenv(SCRIPT_ENV, str(broken))
    assert not script_supports_chain()


@pytest.mark.parametrize(("script", "verdict"), [(CRITIC_BLOCK, "BLOCK"), (CRITIC_WARN, "WARN")])
def test_critic_fixtures_address_every_chain_call(
    tmp_path: Path, fast: None, script: Path, verdict: str
) -> None:
    """Why: B1.4's console proof replays these fixtures through a 2-step chain.
    What: planner, step 1 (engineer), the critic after step 1 and step 2 each
    get a distinct turn; the critic's text carries the verdict and two findings.
    Test: this test."""
    calls = [
        CallSite(ROLE_PLANNER),
        _step("engineer", 1),
        CallSite(ROLE_CRITIC, "code-critic", 1),
        _step("engineer", 2),
    ]
    results = [_call(script, tmp_path, site) for site in calls]
    assert [r.metadata["scripted_turn"] for r in results] == [0, 1, 2, 3]
    assert not any(r.is_error for r in results)
    assert f"## Verdict: {verdict}" in results[2].text
    assert results[2].text.count("\n- src/claims/") == 2
    assert (tmp_path / "src" / "claims" / "validator.py").is_file()
