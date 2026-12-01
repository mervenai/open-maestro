"""Handoff runs record both agents' spend; only write requests hand off (MAE-225).

qa-003 round 3 (D-19): a read-only agent (``research``) that hands off to a
writer recorded only the writer's usage, hiding 44% of the spend; and the
handoff fired for any prompt containing ".md", questions included.

``tests/fixtures/cost/round3-plan001-usage.jsonl`` holds the usage of every
assistant message of round 3's plan-001 run (research resumed session
``ead63c13``; the writer ``javascript-engineer`` ran fresh in ``5139dd89`` and
started one Claude Code subagent), copied from the Claude session logs with
content removed. Claude streams one line per content block, and the first
lines of a message carry placeholder ``output_tokens``; pricing each message
by its last line gives $0.7276 (research $0.3240 + writer $0.4036). The
playbook's §8.5 estimate of $0.6566 priced the first line, which is where
D-20's unexplained "$0.07 writer excess" came from: the writer's reported
$0.4037 was right.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import AgentRegistry, _task_requests_write
from open_maestro.events.bus import EventBus
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime
from open_maestro.runtime.session_cost import SessionCostLedger, SessionTotals
from open_maestro.session.store import SessionStore
from open_maestro.turns import TurnOutcome
from open_maestro.turns.context import bound_run_id
from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore

FIXTURE = Path(__file__).parent / "fixtures" / "cost" / "round3-plan001-usage.jsonl"
HAIKU = "claude-haiku-4-5-20251001"
ASK_WRITER_SESSION = "ead63c13-0549-4b57-96c7-bd4a69ca4d80"
PLAN_WRITER_SESSION = "5139dd89-6ac9-4336-8a45-71cf40107c20"
#: Haiku 4.5 list prices per MTok: input, output, cache write 5m, 1h, cache read.
HAIKU_PRICES = (1.0, 5.0, 1.25, 2.0, 0.10)


def _researcher() -> AgentDefinition:
    return AgentDefinition(
        id="research",
        name="Research",
        role="research",
        tools=["Read", "Grep", "Bash"],
        blocked_tools=["Write", "Edit"],
    )


def _writer(agent_id: str = "javascript-engineer") -> AgentDefinition:
    return AgentDefinition(
        id=agent_id, name="JavaScript Engineer", role="engineer", tools=["Read", "Edit", "Write"]
    )


# -- the write-intent trigger ---------------------------------------------------


@pytest.mark.parametrize(
    "prompt",
    [
        "write a PRD and codebase analysis to analysis.md",
        "verify the react component architecture and write the execution plan to docs/plan.md",
        "Draft the contract.\nWrite the output to docs/blueprint-design-and-data-contract.md.\n",
        "Save the summary in notes/summary.txt",
        "Please create docs/adr/0001-record.md with the decision.",
        "Can you update src/app.py to log the request id?",
        "First check the tests, then fix tests/test_parser.py.",
        "Conversation so far:\nUser: hi\n\nCurrent task: Write the output to docs/x.md.",
        # Review round: the path may come first, and more verbs ask for writes.
        "Read docs/spec.md and add tests for the parser.",
        "Record the decision in docs/decisions.md",
        "Output the report to docs/report.md",
        "Document the API in docs/api.md",
        "Let's write docs/plan.md",
        "Write the analysis (e.g. risks, owners) to docs/out.md.",
        # Review follow-ups: more leads, artifact nouns, home paths.
        "Update the changelog",
        "Write to ~/notes.md",
        "Make a new file docs/x.md",
        "Edit the README to mention the CLI flag.",
        "Add a line to the changelog.",
        "Modify src/app.py so it logs the request id.",
    ],
)
def test_write_requests_hand_off(prompt: str) -> None:
    assert _task_requests_write(prompt)


@pytest.mark.parametrize(
    "prompt",
    [
        "what does docs/x.md say?",
        # The round-3 Ask that ran two agents (D-19).
        "Current task: In one line: what is the title of docs/intake/synthesis-2026-12-01.md? "
        "Do not use any tools other than Read.",
        "summarise README.md",
        "How does the build script in scripts/build.sh work?",
        "write a short PRD for the export feature",  # no target file: answer inline
        "Explain what update_docs.py does.",
        "What would change in src/app.py if we drop the cache?",
        "Where does the store in src/store.py keep its state?",
        "Summarise the document at docs/x.md, e.g. its open questions.",
        "analyze the codebase",
        # Earlier turns in the transcript are not this turn's request.
        "Conversation so far:\nUser: Write the output to docs/x.md.\nAssistant: done\n\n"
        "Current task: what does docs/x.md say?",
        "compare src/a.py with src/b.py",
        "Show me how to update src/a.py",
        "Make sure docs/x.md is valid YAML front matter.",
        "What is in the changelog?",
    ],
)
def test_questions_and_mentions_do_not_hand_off(prompt: str) -> None:
    assert not _task_requests_write(prompt)


def test_impl004_without_an_artifact_target_hands_off() -> None:
    """impl-004 has ``artifact_target: ""`` (no "Write the output to"), but
    asks to "update the traceability matrix": a write request."""
    import yaml

    import open_maestro.milestones as milestones_pkg

    path = Path(milestones_pkg.__file__).parent / "playbooks" / "software-consulting.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    templates = [
        t
        for prompts in data["milestone_prompts"].values()
        for t in prompts
        if t.get("id") == "impl-004"
    ]
    (impl004,) = templates
    assert impl004["artifact_target"] == ""
    assert _task_requests_write(impl004["prompt"])


# -- the record: one row per call -------------------------------------------------


class UsageRuntime(AgentRuntime):
    """Returns a scripted usage per call, in order."""

    def __init__(self, results: list[AgentResult]) -> None:
        self.results = results
        self.calls: list[str] = []

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.calls.append("run")
        return self.results[len(self.calls) - 1]

    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard: Any = None,
        blocked_tools: set[str] | None = None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        return await self.run(prompt, config)

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        self.calls.append("resume")
        return self.results[len(self.calls) - 1]


def _pm(runtime: AgentRuntime, tmp_path: Path, bus: EventBus | None = None) -> ProjectManager:
    return ProjectManager(
        runtime=runtime,
        registry=AgentRegistry({"research": _researcher(), "javascript-engineer": _writer()}),
        session_store=SessionStore(base_dirs=[tmp_path / "sessions"]),
        event_bus=bus or EventBus(),
        critic_gate=False,
    )


async def test_handoff_records_the_analysis_and_the_writer(tmp_path: Path) -> None:
    runtime = UsageRuntime(
        [
            AgentResult(text="analysis", cost_usd=0.3240, input_tokens=90, output_tokens=20609),
            AgentResult(
                text="written",
                session_id="w",
                cost_usd=0.4037,
                input_tokens=10,
                output_tokens=773,
                metadata={"models_seen": [HAIKU]},
            ),
        ]
    )
    result = await _pm(runtime, tmp_path).handle(
        "Verify the plan. Write the output to docs/plan.md.", agent_id="research", use_memory=False
    )
    assert runtime.calls == ["run", "run"]
    steps = result.metadata["steps"]
    assert [(s["index"], s["agent"], s.get("handoff")) for s in steps] == [
        (1, "research", True),
        (2, "javascript-engineer", None),
    ]
    assert steps[0]["cost"] == pytest.approx(0.3240) and steps[1]["cost"] == pytest.approx(0.4037)
    assert result.cost_usd == pytest.approx(0.7277)
    assert (result.input_tokens, result.output_tokens) == (100, 21382)
    assert "usage_partial" not in result.metadata
    assert result.metadata["handoff_from"] == "research"
    assert result.metadata["selected_agent"] == "javascript-engineer"


async def test_handoff_with_an_unknown_cost_is_partial(tmp_path: Path) -> None:
    runtime = UsageRuntime(
        [
            AgentResult(text="analysis", cost_usd=None, input_tokens=90, output_tokens=5),
            AgentResult(text="written", cost_usd=0.4, input_tokens=10, output_tokens=7),
        ]
    )
    result = await _pm(runtime, tmp_path).handle(
        "Write the output to docs/plan.md.", agent_id="research", use_memory=False
    )
    assert result.cost_usd == pytest.approx(0.4)
    assert result.metadata["usage_partial"] is True


async def test_question_naming_a_md_file_runs_one_agent(tmp_path: Path) -> None:
    runtime = UsageRuntime([AgentResult(text="Intake Synthesis", cost_usd=0.1)])
    result = await _pm(runtime, tmp_path).handle(
        "In one line: what is the title of docs/intake/synthesis-2026-12-01.md? "
        "Do not use any tools other than Read.",
        agent_id="research",
        use_memory=False,
    )
    assert runtime.calls == ["run"]
    assert "handoff_from" not in result.metadata
    assert "steps" not in result.metadata
    assert result.cost_usd == pytest.approx(0.1)


def test_handoff_safety_net_applies_to_pinned_agents_only() -> None:
    from open_maestro.orchestrator.pm import _handoff_wanted

    prompt = "Generate release notes for v4.0.2"  # no path, no artifact lead
    assert not _task_requests_write(prompt)
    assert _handoff_wanted(prompt, agent_pinned=True)
    assert not _handoff_wanted(prompt, agent_pinned=False)
    # A file name alone is not a write keyword: the D-19 question stays one agent.
    assert not _handoff_wanted("what is the title of docs/x.md?", agent_pinned=True)
    # Earlier turns in the transcript do not trip the net.
    assert not _handoff_wanted(
        "Conversation so far:\nUser: generate notes\n\nCurrent task: who owns it?",
        agent_pinned=True,
    )


async def test_pinned_read_only_agent_keeps_the_safety_net(tmp_path: Path) -> None:
    """D-2/D-14: a pinned read-only agent given a write task the strict test
    misses still hands off to a writer."""
    runtime = UsageRuntime(
        [
            AgentResult(text="analysis", cost_usd=0.1),
            AgentResult(text="written", session_id="w", cost_usd=0.2),
        ]
    )
    result = await _pm(runtime, tmp_path).handle(
        "Generate release notes for v4.0.2", agent_id="research", use_memory=False
    )
    assert runtime.calls == ["run", "run"]
    assert result.metadata["handoff_from"] == "research"


async def test_review_rows_follow_the_handoff_rows(tmp_path: Path) -> None:
    """design-001's shape: handoff, then the deep-review personas; worst verdict wins."""
    runtime = UsageRuntime(
        [
            AgentResult(text="analysis", cost_usd=0.4543, input_tokens=106, output_tokens=20702),
            AgentResult(text="written", cost_usd=0.1127, input_tokens=10, output_tokens=2075),
        ]
    )
    pm = _pm(runtime, tmp_path)
    result = await pm.handle(
        "Write the output to docs/blueprint.md.", agent_id="research", use_memory=False
    )
    result.metadata["steps"][1]["verdict"] = "WARN"
    folded = pm._fold_review_usage(
        pm_ctx(pm),
        result,
        [
            ("review.blind-reader", {"runtime": "fake", "cost": 0.1015, "input": 18, "output": 1}),
            ("review.fidelity", {"runtime": "fake", "cost": 0.1682, "input": 34, "output": 1}),
        ],
        "m",
    )
    agents = [s["agent"] for s in folded.metadata["steps"]]
    assert agents == ["research", "javascript-engineer", "review.blind-reader", "review.fidelity"]
    assert folded.cost_usd == pytest.approx(0.4543 + 0.1127 + 0.1015 + 0.1682)
    assert folded.metadata["critic_verdict"] == "WARN"


def pm_ctx(pm: ProjectManager) -> Any:
    from open_maestro.orchestrator.pm import OrchestrationContext

    ctx = OrchestrationContext(original_prompt="x")
    ctx.selected_agent = _writer()
    return ctx


# -- the round-3 plan-001 run: record vs session log --------------------------------


def _price(usage: dict[str, Any]) -> float:
    pi, po, pw5, pw1, pr = HAIKU_PRICES
    cc = usage.get("cache_creation") or {}
    w1 = cc.get("ephemeral_1h_input_tokens", 0)
    w5 = cc.get("ephemeral_5m_input_tokens", usage.get("cache_creation_input_tokens", 0) - w1)
    return (
        usage.get("input_tokens", 0) * pi
        + usage.get("output_tokens", 0) * po
        + w5 * pw5
        + w1 * pw1
        + usage.get("cache_read_input_tokens", 0) * pr
    ) / 1e6


def _jsonl_spend(*, last_line: bool) -> dict[str, float]:
    """Spend per call label, each message priced once (by its last or first line)."""
    per_message: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in FIXTURE.read_text(encoding="utf-8").splitlines():
        line = json.loads(raw)
        key = (line["message"]["id"], line["requestId"])
        if last_line or key not in per_message:
            per_message[key] = line
    spend: dict[str, float] = {}
    for line in per_message.values():
        label = "research" if line["call"].startswith("research") else "writer"
        spend[label] = spend.get(label, 0.0) + _price(line["message"]["usage"])
    return spend


def test_fixture_reproduces_the_session_log_figures() -> None:
    spend = _jsonl_spend(last_line=True)
    assert spend["research"] == pytest.approx(0.3240, abs=5e-5)
    assert spend["writer"] == pytest.approx(0.4037, abs=2e-4)  # = the writer's reported cost
    # The playbook's $0.6566 priced each subagent message by its first line.
    assert sum(_jsonl_spend(last_line=False).values()) == pytest.approx(0.6566, abs=1e-4)


def _result_line(session_id: str, total: float, usage: tuple[int, int], mu: tuple[int, int]) -> str:
    return json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "done",
            "session_id": session_id,
            "num_turns": 3,
            "total_cost_usd": total,
            "usage": {"input_tokens": usage[0], "output_tokens": usage[1]},
            "modelUsage": {HAIKU: {"inputTokens": mu[0], "outputTokens": mu[1], "costUSD": total}},
        }
    )


async def test_round3_plan001_record_is_within_5pct_of_the_session_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before: record $0.4037 (writer only). After: both calls, each per call."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    research_out = tmp_path / "research.ndjson"
    research_out.write_text(
        # Cumulative: the Ask writer's $0.1148 plus this call's $0.3240.
        _result_line(ASK_WRITER_SESSION, 0.43879720000000005, (90, 20609), (108, 20901)) + "\n",
        encoding="utf-8",
    )
    writer_out = tmp_path / "writer.ndjson"
    writer_out.write_text(
        _result_line(PLAN_WRITER_SESSION, 0.40366920000000006, (10, 773), (125, 17053)) + "\n",
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text(
        "#!/bin/sh\n"
        f'case "$*" in *--resume*) cat "{research_out}";; *) cat "{writer_out}";; esac\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    # The Ask's writer call (fresh) left this baseline for its session.
    SessionCostLedger().put(
        ASK_WRITER_SESSION,
        SessionTotals(cost=0.1147506, model_usage={HAIKU: {"cost": 0.1147506}}),
    )

    bus = EventBus()
    pm = _pm(ClaudeCLIRuntime(), tmp_path, bus)
    store = RunRecordStore(tmp_path)
    record = RunRecord(id="PLAN001", runtime="claude-cli", model="claude-haiku")
    with bound_run_id("PLAN001"), RunRecorder(store, bus, record) as recorder:
        result = await pm.handle(
            "Verify the architecture.\nWrite the output to docs/execution-plan-2026-12-01.md.\n",
            agent_id="research",
            model="claude-haiku",
            session_id=ASK_WRITER_SESSION,
            resume=True,
            use_memory=False,
        )
        recorder.outcome = TurnOutcome(run_id="PLAN001", result=result, executed=True)

    jsonl = sum(_jsonl_spend(last_line=True).values())
    assert record.cost is not None
    assert abs(record.cost - jsonl) / jsonl < 0.05
    assert [(s.agent, s.handoff) for s in record.steps] == [
        ("research", True),
        ("javascript-engineer", False),
    ]
    assert record.steps[0].cost == pytest.approx(0.3240, abs=5e-5)
    assert record.usage_partial is False
    assert record.models_seen == [HAIKU]
