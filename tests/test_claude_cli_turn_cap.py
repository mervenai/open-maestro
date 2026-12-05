"""MAE-251: why a retried persona reported 81 turns against ``--max-turns 24``.

MAE-161 run 5 (``docs/qa/mae-161-live-review-2026-12-02.md`` §8.2): fidelity's
retry ran with ``--max-turns 24`` and claude-cli reported ``num_turns: 81``.
The retry is a fresh session, not a resume (``_run_persona`` calls ``run``),
so nothing is added up across sessions. The session log of the retry
(``6959ad5d``) holds 20 model responses carrying 80 ``tool_use`` blocks
(up to 5 in parallel per response) and 80 separate ``tool_result`` user
messages: 81 = the prompt + 80 tool results. ``--max-turns`` caps model
responses, and 20 <= 24, so the cap held; on ``success`` claude-cli's
``num_turns`` counts the user side of the conversation, which parallel tool
calls inflate. (On ``error_max_turns`` it reports cap + 1: 13 at cap 12.)

The fixture ``claude-parallel-tools.ndjson`` has that shape at small scale:
3 model responses, 5 parallel tool calls, ``num_turns: 6``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from open_maestro.review import blueprint as review_blueprint
from open_maestro.review import run_record
from open_maestro.review.blueprint import DeepReviewResult, deep_review
from open_maestro.runtime.base import MODEL_TURNS, AgentConfig, AgentResult, AgentRuntime
from open_maestro.runtime.claude_cli import ClaudeCLIRuntime

FIXTURE = Path(__file__).parent / "fixtures" / "stream" / "claude-parallel-tools.ndjson"
CAP = review_blueprint.PERSONA_MAX_TURNS
REPORT = "RESULT blockers=0 should_fix=0 contradictions=0 weakened=0"


def test_stream_counts_model_turns_beside_num_turns() -> None:
    out = ClaudeCLIRuntime._parse_stream_output(FIXTURE.read_text())
    assert out.num_turns == 6  # claude-cli's count: prompt + 5 tool results
    assert out.metadata[MODEL_TURNS] == 3  # model responses: what --max-turns caps


def test_parallel_tool_calls_exceed_num_turns_cap_within_the_model_turn_cap() -> None:
    """The run 5 shape: a cap the model-turn count honours while num_turns exceeds it."""
    out = ClaudeCLIRuntime._parse_stream_output(FIXTURE.read_text())
    cap = 4
    assert out.metadata[MODEL_TURNS] <= cap < out.num_turns


def test_plain_json_has_no_model_turn_count() -> None:
    out = ClaudeCLIRuntime._parse_output('{"result": "ok", "num_turns": 2}')
    assert MODEL_TURNS not in out.metadata


class _Seat(AgentRuntime):
    """A claude-cli seat: capped first, then the fixture's successful retry."""

    def __init__(self) -> None:
        self.configs: list[AgentConfig | None] = []
        self.calls = 0

    @property
    def runtime_name(self) -> str:
        return "claude-cli"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.configs.append(config)
        self.calls += 1
        if self.calls == 1:
            return ClaudeCLIRuntime._result_from_dict(
                {
                    "type": "result",
                    "subtype": "error_max_turns",
                    "is_error": True,
                    "num_turns": CAP + 1,
                }
            )
        return ClaudeCLIRuntime._parse_stream_output(FIXTURE.read_text())

    async def run_with_hooks(self, prompt: str, tool_guard=None, blocked_tools=None, config=None):  # type: ignore[no-untyped-def]
        return await self.run(prompt, config)

    async def resume(self, session_id: str, prompt: str, config=None):  # type: ignore[no-untyped-def]
        raise AssertionError("the turn-cap retry must not resume the capped session")


@pytest.fixture
def seat(monkeypatch: pytest.MonkeyPatch) -> _Seat:
    s = _Seat()
    monkeypatch.setattr(
        review_blueprint, "_seat_persona_runtime", lambda used, excl, pin=None: (s, "haiku")
    )
    return s


async def test_retry_is_a_fresh_session_with_the_doubled_cap(tmp_path: Path, seat: _Seat) -> None:
    doc = tmp_path / "spec.md"
    doc.write_text("# spec\n")
    review = await deep_review(doc, project_path=tmp_path, personas=("fidelity",))

    retry_args = ClaudeCLIRuntime()._build_args("audit", config=seat.configs[1])
    assert "--resume" not in retry_args
    assert retry_args[retry_args.index("--max-turns") + 1] == str(CAP * 2)
    row = review.persona_usage["fidelity"]
    assert row["num_turns"] == 6 and row[MODEL_TURNS] == 3


def test_record_notice_explains_what_num_turns_counts() -> None:
    review = DeepReviewResult(doc=Path("d.md"))
    row = {
        "runtime": "claude-cli",
        "model": "claude-haiku",
        "cost": 0.45,
        "num_turns": 81,
        MODEL_TURNS: 20,
        "turn_cap_retry": {"num_turns": 13, "max_turns": 24},
    }
    review.persona_usage = {"fidelity": row}
    rec = run_record.open_record("A", "d.md", None)
    run_record.complete_record(rec, review, gate_passed=True)
    assert rec.notices == [
        "fidelity: turns: 13 → retried at 24 (finished in 20 model turns; "
        "claude-cli num_turns 81 also counts each tool result)"
    ]


def test_record_notice_without_a_model_turn_count_is_unchanged() -> None:
    notice = run_record._turn_cap_notice(
        "fidelity", {"turn_cap_retry": {"num_turns": 13, "max_turns": 24}, "num_turns": 19}
    )
    assert notice == "fidelity: turns: 13 → retried at 24 (finished in 19)"
