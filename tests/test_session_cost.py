"""Per-call cost for resumed claude-cli sessions (MAE-226, qa-003 round 3 D-20).

A ``claude -p --resume <id>`` result reports ``total_cost_usd`` and
``modelUsage`` for the whole session so far; ``usage`` (tokens) is per call.
Round 3's session logs show it: the Ask's research call resumed the intake
chain step's session and reported $0.2487 = $0.1512 (that step) + $0.0975
(this call), with ``modelUsage`` 84 in / 6057 out = 66 + 18 / 5805 + 252,
while its ``usage`` was 18 / 252. The runtime keeps the last cumulative
figures per session and reports the delta.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest

from open_maestro.runtime.base import AgentConfig, AgentResult
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.session_cost import (
    BASELINE_UNKNOWN_NOTICE,
    SessionCostLedger,
    SessionTotals,
    default_ledger_path,
)
from open_maestro.runtime.stream_parse import claude_model_usage, subtract_model_usage

HAIKU = "claude-haiku-4-5-20251001"
SONNET = "claude-sonnet-5-5"
SID = "e4fe892f-a758-4c4b-9d2b-41f6a3c22489"


def _result_line(
    session_id: str,
    total: float,
    usage: tuple[int, int],
    model_usage: dict[str, tuple[int, int, float]],
) -> str:
    return json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "ok",
            "session_id": session_id,
            "num_turns": 1,
            "total_cost_usd": total,
            "usage": {"input_tokens": usage[0], "output_tokens": usage[1]},
            "modelUsage": {
                name: {"inputTokens": i, "outputTokens": o, "costUSD": c}
                for name, (i, o, c) in model_usage.items()
            },
        }
    )


def _assistant_line(model: str) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "message": {"id": "m", "model": model, "content": [{"type": "text", "text": "ok"}]},
        }
    )


def _install_fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A ``claude`` on PATH that prints the file named by ``FAKE_CLAUDE_OUT``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text('#!/bin/sh\ncat "$FAKE_CLAUDE_OUT"\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return tmp_path


def _next_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, *lines: str) -> None:
    out = tmp_path / f"{name}.ndjson"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_CLAUDE_OUT", str(out))


# -- what the CLI reports, and the delta helpers -------------------------------


def test_subtract_model_usage_keeps_only_this_calls_spend() -> None:
    cumulative = {
        HAIKU: {"cost": 0.2486931, "input": 84, "output": 6057},
        SONNET: {"cost": 0.05, "input": 3, "output": 9},
    }
    baseline = {
        HAIKU: {"cost": 0.1511943, "input": 66, "output": 5805},
        SONNET: {"cost": 0.05, "input": 3, "output": 9},
    }
    delta = subtract_model_usage(cumulative, baseline)
    assert list(delta) == [HAIKU]  # nothing new on sonnet this call
    assert delta[HAIKU]["cost"] == pytest.approx(0.0974988)
    assert (delta[HAIKU]["input"], delta[HAIKU]["output"]) == (18, 252)


def test_claude_model_usage_with_a_baseline_names_only_this_calls_models() -> None:
    stream = "\n".join(
        [
            _assistant_line(HAIKU),
            _result_line(
                SID,
                0.3,
                (18, 252),
                {HAIKU: (84, 6057, 0.25), SONNET: (3, 9, 0.05)},
            ),
        ]
    )
    baseline = {SONNET: {"cost": 0.05, "input": 3, "output": 9}}
    usage = claude_model_usage(stream, baseline=baseline)
    assert list(usage["model_usage"]) == [HAIKU]
    assert usage["models_seen"] == [HAIKU]
    # Unknown baseline: the cumulative rows are not this call's; drop them.
    dropped = claude_model_usage(stream, drop_reported=True)
    assert dropped["model_usage"] == {}
    assert dropped["models_seen"] == [HAIKU]


def test_ledger_round_trip_and_bad_files(tmp_path: Path) -> None:
    path = tmp_path / "ledger.json"
    ledger = SessionCostLedger(path)
    assert ledger.get(SID) is None
    ledger.put(SID, SessionTotals(cost=0.15, model_usage={HAIKU: {"cost": 0.15}}))
    again = SessionCostLedger(path).get(SID)
    assert again == SessionTotals(cost=0.15, model_usage={HAIKU: {"cost": 0.15}})
    path.write_text("not json", encoding="utf-8")
    assert SessionCostLedger(path).get(SID) is None  # unreadable -> no baseline, no crash


def test_ledger_keeps_the_most_recent_sessions(tmp_path: Path) -> None:
    ledger = SessionCostLedger(tmp_path / "ledger.json", max_entries=3)
    for n in range(5):
        ledger.put(f"s{n}", SessionTotals(cost=float(n), model_usage={}))
    assert ledger.get("s0") is None and ledger.get("s1") is None
    assert ledger.get("s4") == SessionTotals(cost=4.0, model_usage={})


def test_default_ledger_lives_in_the_user_state_dir() -> None:
    assert default_ledger_path() == Path.home() / ".open-maestro" / "claude-session-costs.json"


# -- the runtime: fresh then resumed -------------------------------------------


async def test_resumed_call_reports_the_delta_not_the_session_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two-call fixture: a fresh call, then a resume of its session."""
    _install_fake_claude(tmp_path, monkeypatch)
    runtime = ClaudeCLIRuntime()

    _next_output(
        tmp_path,
        monkeypatch,
        "fresh",
        _assistant_line(HAIKU),
        _result_line(SID, 0.1511943, (66, 5805), {HAIKU: (66, 5805, 0.1511943)}),
    )
    fresh = await runtime.run("intake", AgentConfig(model="claude-haiku"))
    assert fresh.cost_usd == pytest.approx(0.1511943)  # a fresh session: unchanged

    _next_output(
        tmp_path,
        monkeypatch,
        "resumed",
        _assistant_line(HAIKU),
        _result_line(SID, 0.2486931, (18, 252), {HAIKU: (84, 6057, 0.2486931)}),
    )
    resumed = await runtime.resume(SID, "ask", AgentConfig(model="claude-haiku"))
    assert resumed.cost_usd == pytest.approx(0.0974988)
    assert (resumed.input_tokens, resumed.output_tokens) == (18, 252)  # already per call
    assert resumed.metadata["models_seen"] == [HAIKU]
    assert "usage_partial" not in resumed.metadata
    assert "off_pin_models" not in resumed.metadata


async def test_resumed_call_names_only_its_own_off_pin_spend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier call's Sonnet subagent must not be blamed on this call."""
    _install_fake_claude(tmp_path, monkeypatch)
    runtime = ClaudeCLIRuntime()
    _next_output(
        tmp_path,
        monkeypatch,
        "fresh",
        _assistant_line(HAIKU),
        _result_line(SID, 0.15, (5, 50), {HAIKU: (5, 50, 0.1), SONNET: (2, 20, 0.05)}),
    )
    first = await runtime.run("x", AgentConfig(model="claude-haiku"))
    assert set(first.metadata["off_pin_models"]) == {SONNET}

    _next_output(
        tmp_path,
        monkeypatch,
        "resumed",
        _assistant_line(HAIKU),
        _result_line(SID, 0.25, (4, 40), {HAIKU: (9, 90, 0.2), SONNET: (2, 20, 0.05)}),
    )
    second = await runtime.resume(SID, "y", AgentConfig(model="claude-haiku"))
    assert second.cost_usd == pytest.approx(0.1)
    assert second.metadata["models_seen"] == [HAIKU]
    assert "off_pin_models" not in second.metadata


async def test_resume_without_a_baseline_is_flagged_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session this machine never saw finish: the delta cannot be known."""
    _install_fake_claude(tmp_path, monkeypatch)
    _next_output(
        tmp_path,
        monkeypatch,
        "resumed",
        _assistant_line(HAIKU),
        _result_line(SID, 0.8579646, (106, 20702), {HAIKU: (231, 37755, 0.8579646)}),
    )
    result = await ClaudeCLIRuntime().resume(SID, "design", AgentConfig(model="claude-haiku"))
    assert result.cost_usd is None  # never the session total
    assert result.metadata["usage_partial"] is True
    assert result.metadata["cost_baseline_unknown"] == SID
    assert (result.input_tokens, result.output_tokens) == (106, 20702)
    # The next resume has a baseline again.
    _next_output(
        tmp_path,
        monkeypatch,
        "again",
        _result_line(SID, 0.9, (1, 2), {HAIKU: (232, 37757, 0.9)}),
    )
    again = await ClaudeCLIRuntime().resume(SID, "more", AgentConfig(model="claude-haiku"))
    assert again.cost_usd == pytest.approx(0.9 - 0.8579646)
    assert "cost_baseline_unknown" not in again.metadata


async def test_fork_whose_cost_restarts_keeps_the_reported_figure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A total below the parent's baseline means the counter restarted."""
    _install_fake_claude(tmp_path, monkeypatch)
    runtime = ClaudeCLIRuntime()
    _next_output(tmp_path, monkeypatch, "a", _result_line(SID, 0.5, (1, 1), {HAIKU: (1, 1, 0.5)}))
    await runtime.run("x")
    child = "11111111-2222-4333-8444-555555555555"
    _next_output(
        tmp_path, monkeypatch, "b", _result_line(child, 0.04, (1, 1), {HAIKU: (1, 1, 0.04)})
    )
    forked = await runtime.fork(SID, "y")
    assert forked.cost_usd == pytest.approx(0.04)
    assert SessionCostLedger().get(child) == SessionTotals(
        cost=0.04, model_usage={HAIKU: {"cost": 0.04, "input": 1, "output": 1}}
    )


@pytest.mark.parametrize(
    ("baseline", "cumulative", "expected"),
    [
        # Round 3 (§8.5): the three resumed research calls.
        (0.1511943, 0.2486931, 0.0975),  # Ask: resumed the intake step's session
        (0.1147506, 0.43879720000000005, 0.3240),  # plan-001: resumed the Ask writer's
        (0.40366920000000006, 0.8579646000000003, 0.4543),  # design-001: plan-001 writer's
    ],
)
async def test_round3_resumed_research_calls_report_their_own_cost(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    baseline: float,
    cumulative: float,
    expected: float,
) -> None:
    _install_fake_claude(tmp_path, monkeypatch)
    SessionCostLedger().put(
        SID, SessionTotals(cost=baseline, model_usage={HAIKU: {"cost": baseline}})
    )
    _next_output(
        tmp_path,
        monkeypatch,
        "r",
        _assistant_line(HAIKU),
        _result_line(SID, cumulative, (90, 20609), {HAIKU: (108, 20901, cumulative)}),
    )
    result = await ClaudeCLIRuntime().resume(SID, "research", AgentConfig(model="claude-haiku"))
    assert result.cost_usd == pytest.approx(expected, abs=5e-5)


def test_ledger_is_untouched_by_results_without_a_cost(tmp_path: Path) -> None:
    from open_maestro.runtime.session_cost import per_call_report

    ledger = SessionCostLedger(tmp_path / "l.json")
    result = AgentResult(text="x", session_id=SID, cost_usd=None)
    report: dict[str, Any] = per_call_report(result, "", resumed_from=None, ledger=ledger)
    assert report["model_usage"] == {}
    assert ledger.get(SID) is None


async def test_pm_turns_an_unknown_baseline_into_a_record_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run record says why its cost is partial."""
    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.events.bus import EventBus
    from open_maestro.orchestrator.pm import ProjectManager
    from open_maestro.session.store import SessionStore
    from open_maestro.turns import TurnOutcome
    from open_maestro.turns.context import bound_run_id
    from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore

    _install_fake_claude(tmp_path, monkeypatch)
    _next_output(
        tmp_path,
        monkeypatch,
        "r",
        _assistant_line(HAIKU),
        _result_line(SID, 0.8579646, (106, 20702), {HAIKU: (231, 37755, 0.8579646)}),
    )
    bus = EventBus()
    agent = AgentDefinition(id="engineer", name="Engineer", role="engineer", tools=["Read"])
    pm = ProjectManager(
        runtime=ClaudeCLIRuntime(),
        registry=AgentRegistry({"engineer": agent}),
        session_store=SessionStore(base_dirs=[tmp_path / "sessions"]),
        event_bus=bus,
        critic_gate=False,
    )
    store = RunRecordStore(tmp_path)
    record = RunRecord(id="R1", runtime="claude-cli")
    with bound_run_id("R1"), RunRecorder(store, bus, record) as recorder:
        result = await pm.handle(
            "summarise", agent_id="engineer", session_id=SID, resume=True, use_memory=False
        )
        recorder.outcome = TurnOutcome(run_id="R1", result=result, executed=True)
    assert record.cost is None and record.usage_partial is True
    assert record.notices == [BASELINE_UNKNOWN_NOTICE.format(session_id=SID)]


def test_notice_text_names_the_session() -> None:
    assert BASELINE_UNKNOWN_NOTICE.format(session_id="abc") == (
        "cost baseline unknown for resumed session abc; its cost is not counted"
    )


# -- review round: restarted counters, lost calls, the SDK, the lock ------------


#: Round 3, plan-001: the handoff writer's result (session 8b0e...): total and
#: modelUsage. Its own ``usage`` was 10 / 773, against modelUsage 125 / 17053.
_PLAN_WRITER_TOTALS = SessionTotals(
    cost=0.40366920000000006,
    model_usage={HAIKU: {"cost": 0.40366920000000006, "input": 125, "output": 17053}},
)


async def test_token_bearing_baseline_with_a_correct_delta_is_not_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """design-001's research call resumed the plan-001 writer's session and
    reported the cumulative $0.8580 (modelUsage 231 / 37755). Per-call
    ``usage`` is unreliable (run 01M8R3QF7EHT: 10 / 773 vs 125 / 17053); here
    it exceeds the modelUsage increase, which the dropped token heuristic took
    for a restarted counter. The cost delta ($0.4543) is right."""
    _install_fake_claude(tmp_path, monkeypatch)
    SessionCostLedger().put(SID, _PLAN_WRITER_TOTALS)
    _next_output(
        tmp_path,
        monkeypatch,
        "r",
        _result_line(SID, 0.8579646000000003, (231, 37755), {HAIKU: (231, 37755, 0.8579646)}),
    )
    result = await ClaudeCLIRuntime().resume(SID, "design", AgentConfig(model="claude-haiku"))
    assert result.cost_usd == pytest.approx(0.4543, abs=5e-5)


async def test_total_below_the_baseline_is_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The session's counter was reset: the reported total is this call's."""
    _install_fake_claude(tmp_path, monkeypatch)
    SessionCostLedger().put(SID, _PLAN_WRITER_TOTALS)
    _next_output(
        tmp_path, monkeypatch, "r", _result_line(SID, 0.05, (10, 50), {HAIKU: (10, 50, 0.05)})
    )
    result = await ClaudeCLIRuntime().resume(SID, "x", AgentConfig(model="claude-haiku"))
    assert result.cost_usd == pytest.approx(0.05)


def test_restart_tolerance_ignores_float_noise() -> None:
    from open_maestro.runtime.session_cost import _restarted

    assert not _restarted(0.40366920000000006 - 1e-9, _PLAN_WRITER_TOTALS)
    assert _restarted(0.40366920000000006 - 1e-3, _PLAN_WRITER_TOTALS)


async def test_cancelled_resume_forgets_the_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its spend lands in the session total uncounted; the next resume must be
    flagged, not charged for both calls. (The timeout branch calls the same
    ``_forget_session_cost``.)"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    SessionCostLedger().put(SID, SessionTotals(cost=0.15, model_usage={}))

    call = asyncio.create_task(ClaudeCLIRuntime().resume(SID, "x"))
    await asyncio.sleep(0.3)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert SessionCostLedger().get(SID) is None


async def test_cancelled_fork_keeps_the_parent_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fork spends on its own new session: cancelling it must not wipe the
    parent's baseline (the parent's next resume would be flagged partial)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    SessionCostLedger().put(SID, SessionTotals(cost=0.15, model_usage={}))

    call = asyncio.create_task(ClaudeCLIRuntime().fork(SID, "x"))
    await asyncio.sleep(0.3)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert SessionCostLedger().get(SID) == SessionTotals(cost=0.15, model_usage={})


def test_ledger_forget(tmp_path: Path) -> None:
    ledger = SessionCostLedger(tmp_path / "l.json")
    ledger.put(SID, SessionTotals(cost=1.0))
    ledger.put("other", SessionTotals(cost=2.0))
    ledger.forget(SID)
    ledger.forget("never-seen")
    assert ledger.get(SID) is None and ledger.get("other") == SessionTotals(cost=2.0)


async def test_claude_sdk_resume_reports_the_delta(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Agent SDK drives the same CLI: its ``total_cost_usd`` is cumulative too."""
    import sys
    import types
    from dataclasses import dataclass, field

    from open_maestro.runtime.claude_sdk import ClaudeSDKRuntime

    @dataclass
    class Options:
        system_prompt: str = ""
        model: str | None = None
        cwd: str | None = None
        resume: str | None = None
        extra_args: dict[str, Any] | None = None
        env: dict[str, str] = field(default_factory=dict)
        disallowed_tools: list[str] | None = None  # MAE-234: every step sends deny rules
        setting_sources: list[str] | None = None  # MAE-241: always sent
        add_dirs: list[str] | None = None

    @dataclass
    class Result:
        total_cost_usd: float
        model_usage: dict[str, Any]
        usage: dict[str, Any]
        session_id: str = SID
        is_error: bool = False
        num_turns: int = 1

    replies: list[Result] = []

    async def query(*, prompt: str, options: Options) -> Any:
        yield replies.pop(0)

    sdk = types.ModuleType("claude_agent_sdk")
    sdk.ClaudeAgentOptions = Options  # type: ignore[attr-defined]
    sdk.query = query  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)

    def row(cost: float, tin: int, tout: int) -> dict[str, Any]:
        return {HAIKU: {"costUSD": cost, "inputTokens": tin, "outputTokens": tout}}

    replies.append(Result(0.15, row(0.15, 66, 5805), {"input_tokens": 66, "output_tokens": 5805}))
    fresh = await ClaudeSDKRuntime().run("x", AgentConfig(model="claude-haiku"))
    assert fresh.cost_usd == pytest.approx(0.15)
    replies.append(Result(0.25, row(0.25, 84, 6057), {"input_tokens": 18, "output_tokens": 252}))
    resumed = await ClaudeSDKRuntime().resume(SID, "y", AgentConfig(model="claude-haiku"))
    assert resumed.cost_usd == pytest.approx(0.10)
    assert resumed.metadata["models_seen"] == [HAIKU]
