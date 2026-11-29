"""Golden characterization of the REPL turn path (MAE-110 precondition).

Pins what one playbook-prompt turn and one free-form turn of ``run_interactive``
do today, before the per-turn logic moves into ``TurnService`` (design doc
§12, "characterization first"). See ``tests/golden/interactive/README.md``.

Seam: the real ``run_interactive(args)`` runs end to end, with ``args`` built by
the real CLI parser. Only these edges are replaced:

* ``_read_line``: scripted stdin (``/next``, a free-form task, then EOF).
* ``_select_prompts_tui`` / ``_prompt_action_tui``: the questionary pickers
  that ``/next`` opens. They pick the first prompt and choose "execute".
* ``create_runtime``: a deterministic fake runtime with fixed text, cost and
  tokens.
* ``_resolve_agent_tiers``: a fixture agent dir, so edits to bundled agents
  can't shift routing.

Memory is off (``MAESTRO_MEMORY_BACKEND=none`` plus ``--no-memory``), LLM routing
is off (``--no-llm-route``), sources are not synced (``--skip-sync``), and chain
mode is off (``--no-chain``). The test pins the REPL turn; PM chain/swarm
planning has its own tests. Regenerate goldens with ``GOLDEN_UPDATE=1`` (refused
when ``CI`` is set, MAE-145).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from open_maestro import interactive
from open_maestro.cli import _build_parser
from open_maestro.milestones import MilestoneStore
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime

GOLDEN_DIR = Path(__file__).parent / "golden" / "interactive"
UPDATE_ENV = "GOLDEN_UPDATE"
_FALSY = {"", "0", "false", "no", "off"}

PLAYBOOK_YAML = """\
playbook_id: golden-fixture
version: "1.0.0"
milestone_prompts:
  intake-discovery:
    - id: golden-001
      title: Summarize the brief
      order: 1
      agent_hint: analyst
      read_only: true
      artifact_target: docs/intake/golden-summary.md
      inputs:
        - name: client
          question: Which client is this for?
      prompt: |
        Summarize the client brief for {client} in five bullet points.
"""

AGENTS = {
    "analyst": (
        "---\nid: analyst\nname: Analyst\nrole: research\nmodel: smart\n"
        "description: Reads briefs and summarizes requirements.\n"
        "tools:\n- Read\n---\n\nYou analyze project briefs.\n"
    ),
    "engineer": (
        "---\nid: engineer\nname: Engineer\nrole: engineer\nmodel: smart\n"
        "description: Implements features, writes code and status updates.\n"
        "tools:\n- Read\n- Edit\n- Write\n- Bash\n---\n\nYou implement features.\n"
    ),
}

SCRIPTED_INPUT = [
    "/next",  # opens the (patched) prompt picker -> queues golden-001
    "Acme Corp",  # answer to the playbook input question {client}
    "List three next steps for the status update.",  # free-form turn
]


class GoldenFakeRuntime(AgentRuntime):
    """Why: the golden must not depend on a real backend or the network.
    What: returns a fixed text, session id, cost and token counts per call, and
    logs (method, session_id, model) for every call.
    Test: two calls produce "Fake response #1" / "#2" and two ``calls`` rows.
    """

    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self.calls = calls

    @property
    def runtime_name(self) -> str:
        return "fake"

    def is_available(self) -> bool:
        return True

    def _result(self, method: str, session_id: str | None, config: AgentConfig | None):
        self.calls.append(
            {
                "method": method,
                "session_id": session_id,
                "model": config.model if config else None,
            }
        )
        n = len(self.calls)
        return AgentResult(
            text=f"Fake response #{n}: done.",
            session_id=session_id or "golden-session-1",
            cost_usd=0.0125,
            num_turns=1,
            duration_ms=1234,
            input_tokens=100,
            output_tokens=40,
            tokens_used=140,
            metadata={"fake": True},
        )

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return self._result("run", None, config)

    async def run_with_hooks(
        self, prompt: str, tool_guard=None, blocked_tools=None, config=None
    ) -> AgentResult:
        return self._result("run_with_hooks", None, config)

    async def resume(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return self._result("resume", session_id, config)

    async def fork(
        self, session_id: str, prompt: str, config: AgentConfig | None = None
    ) -> AgentResult:
        return self._result("fork", session_id, config)


# ProgressIndicator redraws "\r\x1b[2K<frame> <message>" every 0.5 s, so how many
# frames appear depends on timing; drop the frames and the redraw sequences.
_SPINNER_RE = re.compile(r"\r\x1b\[2K(?:[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏][^\r\n\x1b]*)?")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_ISO_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_UUID_RE = re.compile(r"\b[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}\b")
_DURATION_RE = re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s)\b")


def _normalize(text: str, root: Path) -> str:
    """Why: goldens must be byte-stable across machines and runs.
    What: strips spinner redraws and ANSI codes, swaps the tmp project path for
    <PROJECT>, and masks timestamps, dates, uuids and durations.
    Test: "\\x1b[1m<root>/x 2026-01-02T03:04:05 12ms" -> "<PROJECT>/x <TS> <DURATION>".
    """
    text = _SPINNER_RE.sub("", text)
    text = _ANSI_RE.sub("", text).replace("\r", "")
    for variant in {str(root), str(root.resolve())}:
        text = text.replace(variant, "<PROJECT>")
    text = _ISO_TS_RE.sub("<TS>", text)
    text = _DATE_RE.sub("<DATE>", text)
    text = _UUID_RE.sub("<UUID>", text)
    text = _DURATION_RE.sub("<DURATION>", text)
    return text.rstrip() + "\n"


def _dump(data: Any) -> str:
    """Why/What: stable YAML (sorted keys) for snapshots. Test: dict order is irrelevant."""
    return yaml.safe_dump(data, sort_keys=True, allow_unicode=True)


def _env_truthy(name: str) -> bool:
    """Why: CI runners set ``CI`` to "true"/"1"; "0"/"false" must not count.
    What: True when the variable is set to anything but an empty/falsy word.
    Test: see test_golden_update_refused_under_ci (CI=0 is not truthy).
    """
    return os.environ.get(name, "").strip().lower() not in _FALSY


def _refuse_update_under_ci() -> None:
    """Why: goldens must never be silently regenerated in CI (MAE-145).
    What: fails the test when both GOLDEN_UPDATE and CI are truthy.
    Test: CI=1 GOLDEN_UPDATE=1 -> pytest.fail; either alone -> no-op.
    """
    if _env_truthy(UPDATE_ENV) and _env_truthy("CI"):
        pytest.fail(f"{UPDATE_ENV} is not allowed under CI")


def _assert_golden(name: str, actual: str) -> None:
    """Why: one place for compare-or-regenerate so every snapshot behaves the same.
    What: writes ``actual`` when GOLDEN_UPDATE=1, else asserts it equals the file.
    Test: change a golden by one byte -> this fails with a diff naming the file.
    """
    _refuse_update_under_ci()
    path = GOLDEN_DIR / name
    if os.environ.get(UPDATE_ENV) == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(actual.encode("utf-8"))
        return
    assert path.exists(), f"missing golden {path}; run with {UPDATE_ENV}=1"
    # Bytes, not read_text(): universal newlines would turn a stray "\r" into "\n".
    assert actual == path.read_bytes().decode("utf-8"), (
        f"{name} drifted from golden; if intended, regenerate with {UPDATE_ENV}=1"
    )


@pytest.fixture
def golden_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why: the test must isolate itself from the repo, the real HOME and any
    other conftest (MAE-138 lands separately).
    What: builds a fixture project with the default milestones.yaml, a fixture
    playbook and fixture agents, chdirs into it and sandboxes HOME/env.
    Test: after the run, nothing exists under the real repo's .open-maestro.
    """
    project = tmp_path / "project"
    (project / ".open-maestro").mkdir(parents=True)
    (project / ".open-maestro" / "playbook.yaml").write_text(PLAYBOOK_YAML, encoding="utf-8")
    agents = tmp_path / "agents"
    agents.mkdir()
    for agent_id, body in AGENTS.items():
        (agents / f"{agent_id}.md").write_text(body, encoding="utf-8")
    (tmp_path / "no-bundled").mkdir()
    home = tmp_path / "home"
    home.mkdir()

    for key in [k for k in os.environ if k.startswith("MAESTRO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.chdir(project)
    monkeypatch.setattr(interactive, "_HISTORY_FILE", home / "interactive_history")
    monkeypatch.setattr(
        interactive,
        "_resolve_agent_tiers",
        lambda _explicit: (agents, None, tmp_path / "no-bundled"),
    )

    store = MilestoneStore(project)
    store.save(store.load())  # default plan, as `maestro` would create it
    return project


async def test_repl_turn_golden(
    golden_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why: TurnService extraction (MAE-110) must not change observable REPL
    behaviour; this pins it before the refactor.
    What: drives /next -> playbook turn -> free-form turn -> EOF through the real
    run_interactive and snapshots transcript, prompt history, milestone
    statuses, session records and runtime calls.
    Test: run twice -> identical goldens; GOLDEN_UPDATE=1 regenerates them.
    """
    _refuse_update_under_ci()  # before the REPL runs or any golden is written
    inputs = list(SCRIPTED_INPUT)
    calls: list[dict[str, Any]] = []

    async def fake_read_line(prompt: str = "> ") -> str:
        print(f"{prompt}", end="")
        if not inputs:
            raise EOFError
        line = inputs.pop(0)
        print(line)
        return line

    async def fake_select(suggested, **_kwargs):
        return suggested[:1]

    async def fake_action(_title: str) -> str:
        return "execute"

    def fake_create_runtime(name: str, config: AgentConfig | None = None) -> AgentRuntime:
        assert name == "fake"
        return GoldenFakeRuntime(calls)

    monkeypatch.setattr(interactive, "_read_line", fake_read_line)
    monkeypatch.setattr(interactive, "_select_prompts_tui", fake_select)
    monkeypatch.setattr(interactive, "_prompt_action_tui", fake_action)
    monkeypatch.setattr(interactive, "create_runtime", fake_create_runtime)

    args = _build_parser().parse_args(
        [
            "--interactive",
            "--model",
            "fake-model",
            "--no-memory",
            "--no-llm-route",
            "--skip-sync",
            "--no-chain",
            "--session-dir",
            str(golden_project / ".open-maestro" / "sessions"),
        ]
    )
    args.runtime = "fake"  # argparse restricts choices to real backends
    exit_code = await interactive.run_interactive(args)
    captured = capsys.readouterr()

    assert exit_code == 0
    assert not inputs, "scripted input was not fully consumed"

    root = golden_project
    om = root / ".open-maestro"
    transcript = "=== stdout ===\n" + captured.out + "\n=== stderr ===\n" + captured.err
    _assert_golden("transcript.txt", _normalize(transcript, root))

    history = yaml.safe_load((om / "prompt_history.yaml").read_text(encoding="utf-8"))
    _assert_golden("prompt_history.yaml", _normalize(_dump(history), root))

    plan = MilestoneStore(root).load()
    statuses = {
        epic.id: {
            "status": epic.status.value,
            "milestones": {m.id: m.status.value for m in epic.milestones},
        }
        for epic in plan.epics
    }
    _assert_golden("milestone_statuses.yaml", _normalize(_dump(statuses), root))

    sessions = sorted(
        (yaml.safe_load(p.read_text(encoding="utf-8")) for p in (om / "sessions").glob("*.yaml")),
        key=lambda rec: rec["session_id"],
    )
    for rec in sessions:  # wall-clock fields are not behaviour
        rec.pop("created_at")
        rec.pop("updated_at")
        rec["metadata"].pop("duration_ms", None)
    _assert_golden("sessions.yaml", _normalize(_dump(sessions), root))

    _assert_golden("runtime_calls.yaml", _normalize(_dump(calls), root))

    # Design §12 / MAE-113: each REPL turn also writes a completed run record.
    # Asserted here rather than snapshotted, so the golden files stay unchanged.
    runs = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in (om / "runs").glob("*.yaml")]
    assert len(runs) == 2, "expected one run record per scripted turn"
    assert {(r["status"], r["surface"]) for r in runs} == {("completed", "repl")}
    # MAE-116: each turn releases the project run lock when it ends.
    assert not (om / "run.lock").exists(), "run.lock left behind after the turns"


@pytest.mark.parametrize(
    ("env", "refused"),
    [
        ({"CI": "1", UPDATE_ENV: "1"}, True),
        ({"CI": "true", UPDATE_ENV: "1"}, True),
        ({UPDATE_ENV: "1"}, False),
        ({"CI": "1"}, False),
        ({"CI": "0", UPDATE_ENV: "1"}, False),
        ({}, False),
    ],
)
def test_golden_update_refused_under_ci(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], refused: bool
) -> None:
    """Why: goldens must never be silently regenerated in CI (MAE-145).
    What: the guard fails only when both GOLDEN_UPDATE and CI are truthy.
    Test: this parametrized table; no golden file is touched.
    """
    for key in ("CI", UPDATE_ENV):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    if refused:
        with pytest.raises(pytest.fail.Exception, match="GOLDEN_UPDATE is not allowed under CI"):
            _refuse_update_under_ci()
    else:
        _refuse_update_under_ci()
