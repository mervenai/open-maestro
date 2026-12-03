"""Golden characterization of the one-shot CLI path (MAE-162 precondition).

Pins what ``maestro "<prompt>"`` does today, before it is changed to write run
records (design doc §12, "characterization first"; build plan B12). For each
case the golden holds the exit code, stdout, stderr (including the log lines
``main_async`` configures), every runtime call with the prompt the backend
received, the runtime-selection call, and every file the run left in the
project (``.open-maestro/runs/`` excepted: run records are what MAE-162 adds).

Seam: the real ``cli.main_async()`` runs in-process with ``sys.argv`` set; only
these edges are replaced:

* ``_resolve_agent_tiers``: the fixture agents of ``test_interactive_golden``,
  so edits to bundled agents can't shift routing.
* ``create_runtime``: a deterministic fake runtime (cases that pin
  ``--runtime scripted`` use the real scripted runtime instead).
* ``select_runtime_for_task``: records its arguments and returns the fake
  runtime, so the golden does not depend on which CLIs this machine has.

Regenerate with ``GOLDEN_UPDATE=1`` (refused under ``CI``, MAE-145).

MAE-162 (option A) keeps the goldens byte-identical and adds run records: each
case also asserts the ``runs/<id>.yaml`` (``surface: cli``) and its run-id
tagged ``.ndjson`` the one-shot path now writes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_interactive_golden import AGENTS, _dump, _env_truthy, _normalize

from open_maestro import cli
from open_maestro.events.bus import EventBus
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime
from open_maestro.turns.records import RunRecord, RunRecordStore, RunStatus

GOLDEN_DIR = Path(__file__).parent / "golden" / "cli"
UPDATE_ENV = "GOLDEN_UPDATE"
SCRIPTED_FIXTURE = Path(__file__).parent / "fixtures" / "scripted" / "minimal.yaml"
COMMON = ["--no-memory", "--no-llm-route", "--skip-sync"]


class OneShotFakeRuntime(AgentRuntime):
    """Why: the golden must not depend on a real backend or the network.
    What: logs (method, session_id, model, prompt) per call and returns a fixed
    reply with a session id; ``error=True`` marks the result as an error,
    ``available=False`` simulates a missing backend.
    Test: one call -> "Fake one-shot reply #1." and one ``calls`` row.
    """

    def __init__(
        self,
        calls: list[dict[str, Any]],
        *,
        error: bool,
        available: bool,
        raises: BaseException | None = None,
    ) -> None:
        self.calls = calls
        self.error = error
        self.available = available
        self.raises = raises

    @property
    def runtime_name(self) -> str:
        return "fake"

    def is_available(self) -> bool:
        return self.available

    def _result(self, method: str, prompt: str, session_id: str | None, config: Any):
        if self.raises is not None:
            raise self.raises
        self.calls.append(
            {
                "method": method,
                "session_id": session_id,
                "model": config.model if config else None,
                "prompt": prompt,
            }
        )
        return AgentResult(
            text=f"Fake one-shot reply #{len(self.calls)}.",
            session_id=session_id or "golden-cli-session-1",
            is_error=self.error,
            cost_usd=0.0125,
            num_turns=1,
            duration_ms=1234,
            input_tokens=100,
            output_tokens=40,
            tokens_used=140,
        )

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        return self._result("run", prompt, None, config)

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return self._result("run_with_hooks", prompt, None, config)

    async def resume(self, session_id: str, prompt: str, config=None) -> AgentResult:
        return self._result("resume", prompt, session_id, config)

    async def fork(self, session_id: str, prompt: str, config=None) -> AgentResult:
        return self._result("fork", prompt, session_id, config)


@pytest.fixture
def cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why: isolate the run from the repo, the real HOME, provider keys and
    whatever backends this machine has installed.
    What: an empty project dir (cwd), sandboxed HOME, fixture agents, memory
    off and no provider keys.
    Test: nothing is written outside ``tmp_path``.
    """
    project = tmp_path / "project"
    project.mkdir()
    agents = tmp_path / "agents"
    agents.mkdir()
    for agent_id, body in AGENTS.items():
        (agents / f"{agent_id}.md").write_text(body, encoding="utf-8")
    (tmp_path / "no-bundled").mkdir()
    home = tmp_path / "home"
    home.mkdir()

    for key in [k for k in os.environ if k.startswith(("MAESTRO_", "OPEN_MAESTRO_"))]:
        monkeypatch.delenv(key)
    for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "KIMI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("MAESTRO_MEMORY_BACKEND", "none")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.chdir(project)
    monkeypatch.setattr(
        cli, "_resolve_agent_tiers", lambda _explicit: (agents, None, tmp_path / "no-bundled")
    )
    EventBus._instance = None
    yield project
    EventBus._instance = None


def _assert_cli_golden(name: str, actual: str) -> None:
    """Why/What: compare-or-regenerate one ``tests/golden/cli`` file (MAE-145 rules).
    Test: change a golden by one byte -> this fails naming the file."""
    if _env_truthy(UPDATE_ENV) and _env_truthy("CI"):
        pytest.fail(f"{UPDATE_ENV} is not allowed under CI")
    path = GOLDEN_DIR / name
    if os.environ.get(UPDATE_ENV) == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(actual.encode("utf-8"))
        return
    assert path.exists(), f"missing golden {path}; run with {UPDATE_ENV}=1"
    assert actual == path.read_bytes().decode("utf-8"), (
        f"{name} drifted from golden; if intended, regenerate with {UPDATE_ENV}=1"
    )


def _project_files(root: Path) -> dict[str, Any]:
    """Why: files the run leaves behind are behaviour too (sessions, markers).
    What: {relative path: content} for every file under the project except
    ``.open-maestro/runs/`` (MAE-162 adds those); YAML files as parsed data
    with session wall-clock fields dropped, anything else as text.
    Test: an untouched project -> {}.
    """
    out: dict[str, Any] = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(".open-maestro/runs/"):
            continue
        text = path.read_text(encoding="utf-8")
        if path.suffix != ".yaml":
            out[rel] = text
            continue
        data = yaml.safe_load(text)
        if rel.startswith(".open-maestro/sessions/"):
            for key in ("created_at", "updated_at"):
                data.pop(key, None)
            data.get("metadata", {}).pop("duration_ms", None)
        out[rel] = data
    return out


async def _run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    *,
    fake: bool = True,
    error: bool = False,
    available: bool = True,
    raises: BaseException | None = None,
    calls: list[dict[str, Any]] | None = None,
    selections: list[dict[str, Any]] | None = None,
) -> tuple[int, str, str]:
    """Why/What: one real ``main_async`` run with ``argv``; returns
    (exit code, stdout, stderr). ``fake`` patches ``create_runtime``;
    ``calls``/``selections`` collect runtime calls and selection arguments.
    Test: _run_cli(..., ["x", "--dry-run", *COMMON]) -> exit 0, the plan on stdout.
    """
    calls = [] if calls is None else calls
    selections = [] if selections is None else selections
    if fake:

        def fake_create_runtime(name: str, config: AgentConfig | None = None) -> AgentRuntime:
            assert name == "fake", name
            return OneShotFakeRuntime(calls, error=error, available=available, raises=raises)

        monkeypatch.setattr(cli, "create_runtime", fake_create_runtime)

    def fake_select(profile: Any, **kwargs: Any) -> tuple[str, str]:
        selections.append(
            {
                "profile": {k: str(v) for k, v in sorted(vars(profile).items())},
                **{k: str(v) for k, v in sorted(kwargs.items())},
            }
        )
        return "fake", "fake-model"

    monkeypatch.setattr(cli, "select_runtime_for_task", fake_select)
    monkeypatch.setattr(sys, "argv", ["maestro", *argv])
    # main_async calls logging.basicConfig, a no-op while pytest's capture
    # handler is on the root logger; give it an empty root (restored at
    # teardown) so its log lines land on the captured stderr as in a terminal.
    root_logger = logging.getLogger()
    monkeypatch.setattr(root_logger, "handlers", [])
    monkeypatch.setattr(root_logger, "level", root_logger.level)
    EventBus._instance = None
    exit_code = await cli.main_async()
    captured = capsys.readouterr()
    return exit_code, captured.out, captured.err


def _report(
    root: Path,
    argv: list[str],
    exit_code: int,
    out: str,
    err: str,
    calls: list[dict[str, Any]],
    selections: list[dict[str, Any]],
) -> str:
    """Why/What: one normalised text per case, in a fixed section order.
    Test: the same run twice -> identical text."""
    body = (
        f"=== argv ===\n{argv}\n"
        f"=== exit code ===\n{exit_code}\n"
        f"=== stdout ===\n{out}\n"
        f"=== stderr ===\n{err}\n"
        f"=== runtime selection ===\n{_dump(selections)}"
        f"=== runtime calls ===\n{_dump(calls)}"
        f"=== project files ===\n{_dump(_project_files(root))}"
    )
    return _normalize(body, root)


def _run_records(root: Path) -> list[RunRecord]:
    """Why/What: the run records a CLI run left, oldest first.
    Test: an untouched project -> []."""
    return list(reversed(RunRecordStore(root).list_recent(limit=50)))


def _assert_cli_record(root: Path, record: RunRecord, status: RunStatus, *, dry: bool) -> None:
    """Why: MAE-162/DN-12: every one-shot run is a ``surface: cli`` record, and
    its events land in a sidecar tagged with that run's id.
    What: checks surface, status, dry_run, the raw YAML and the ``.ndjson``
    (non-empty, every line carrying ``record.id``).
    Test: a fake run -> completed, dry_run false, events all tagged.
    """
    assert record.surface == "cli"
    assert record.status is status, (record.status, record.error)
    assert record.dry_run is dry
    assert record.ended is not None
    raw = yaml.safe_load((root / ".open-maestro" / "runs" / f"{record.id}.yaml").read_text())
    assert raw["surface"] == "cli" and raw["status"] == status.value and raw["dry_run"] is dry
    lines = (root / ".open-maestro" / "runs" / f"{record.id}.ndjson").read_text().splitlines()
    assert lines, "no run_id-tagged events were logged"
    assert {json.loads(line)["run_id"] for line in lines} == {record.id}


CASES: dict[str, dict[str, Any]] = {
    # The command named in MAE-162's brief. "x" has no keywords, so
    # AgentRegistry.select returns the first agent *loaded*, and loading walks
    # rglob("*.md") in filesystem order (sorted on APFS, not on ext4): with two
    # fixture agents the choice differs between macOS and CI. That is main's
    # behaviour, not a golden; this case therefore loads one agent only.
    "dry_run": {
        "argv": ["x", "--dry-run", *COMMON],
        "only_agent": "analyst",
        "record": RunStatus.COMPLETED,
        "dry": True,
    },
    "show_plan": {
        "argv": ["Summarize README.md", "--show-plan", *COMMON],
        "record": RunStatus.COMPLETED,
        "dry": True,
    },
    "fake_run": {"argv": ["Reply OK", *COMMON], "record": RunStatus.COMPLETED},
    "fake_run_options": {
        "argv": [
            "Reply OK",
            "--model",
            "fake-model",
            "--agent",
            "engineer",
            "--no-chain",
            "--no-swarm",
            "--permission-mode",
            "read-only",
            "--max-turns",
            "3",
            *COMMON,
        ],
        "record": RunStatus.COMPLETED,
    },
    "error_result": {"argv": ["Reply OK", *COMMON], "error": True, "record": RunStatus.FAILED},
    "runtime_unavailable": {"argv": ["Reply OK", *COMMON], "available": False},
}


@pytest.mark.parametrize("case", sorted(CASES))
async def test_one_shot_golden(
    case: str,
    cli_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why: routing the one-shot path through TurnService (or wrapping it in a
    RunRecorder) must not change what ``maestro "<prompt>"`` prints, returns,
    sends to the backend or leaves on disk.
    What: runs one case and snapshots ``tests/golden/cli/<case>.txt``.
    Test: GOLDEN_UPDATE=1 regenerates; a second run is identical.
    """
    spec = CASES[case]
    if only := spec.get("only_agent"):
        agents = cli_project.parent / f"agents-{only}"
        agents.mkdir()
        (agents / f"{only}.md").write_text(AGENTS[only], encoding="utf-8")
        no_bundled = cli_project.parent / "no-bundled"
        monkeypatch.setattr(
            cli, "_resolve_agent_tiers", lambda _explicit: (agents, None, no_bundled)
        )
    calls: list[dict[str, Any]] = []
    selections: list[dict[str, Any]] = []
    exit_code, out, err = await _run_cli(
        monkeypatch,
        capsys,
        spec["argv"],
        error=spec.get("error", False),
        available=spec.get("available", True),
        calls=calls,
        selections=selections,
    )
    report = _report(cli_project, spec["argv"], exit_code, out, err, calls, selections)
    _assert_cli_golden(f"{case}.txt", report)
    assert not (cli_project / ".open-maestro" / "run.lock").exists()
    records = _run_records(cli_project)
    status: RunStatus | None = spec.get("record")
    if status is None:  # stopped before the lock: no run, no record
        assert records == []
        return
    assert len(records) == 1
    record = records[0]
    _assert_cli_record(cli_project, record, status, dry=spec.get("dry", False))
    assert record.prompt == spec["argv"][0]
    if spec.get("dry"):
        assert record.tokens is None and record.cost is None
        return
    assert record.runtime == "fake" and record.model == "fake-model"
    assert record.session_id == "golden-cli-session-1"
    assert record.tokens is not None and (record.tokens.input, record.tokens.output) == (100, 40)
    assert record.cost == 0.0125
    if status is RunStatus.FAILED:
        assert record.error == "Fake one-shot reply #1."


async def test_one_shot_resume_and_fork_golden(
    cli_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why: ``--resume <id>`` and ``--fork <id>`` decide which backend call a
    one-shot run makes; any refactor must keep that mapping.
    What: a first run saves session golden-cli-session-1; a second resumes it
    and a third forks it. One golden covers the three runs.
    Test: runtime calls are run, resume(<id>), fork(<id>).
    """
    calls: list[dict[str, Any]] = []
    parts: list[str] = []
    session_dir = ["--session-dir", str(cli_project / ".open-maestro" / "sessions")]
    for argv in (
        ["First", *session_dir, *COMMON],
        ["Second", "--resume", "golden-cli-session-1", *session_dir, *COMMON],
        ["Third", "--fork", "golden-cli-session-1", *session_dir, *COMMON],
    ):
        selections: list[dict[str, Any]] = []
        exit_code, out, err = await _run_cli(
            monkeypatch, capsys, argv, calls=calls, selections=selections
        )
        parts.append(
            _normalize(
                f"=== argv ===\n{argv}\n=== exit code ===\n{exit_code}\n"
                f"=== stdout ===\n{out}\n=== stderr ===\n{err}\n",
                cli_project,
            )
        )
    parts.append(_normalize(f"=== runtime calls ===\n{_dump(calls)}", cli_project))
    parts.append(
        _normalize(f"=== project files ===\n{_dump(_project_files(cli_project))}", cli_project)
    )
    _assert_cli_golden("resume_fork.txt", "".join(parts))
    assert [c["method"] for c in calls][1:] == ["resume", "fork"]
    records = _run_records(cli_project)
    assert [r.prompt for r in records] == ["First", "Second", "Third"]
    for record in records:
        _assert_cli_record(cli_project, record, RunStatus.COMPLETED, dry=False)
    assert [r.session_id for r in records] == ["golden-cli-session-1"] * 3


async def test_one_shot_scripted_golden(
    cli_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why: the scripted runtime is the token-free backend for demos and the
    MAE-162 artifact; its one-shot output, session and files are pinned too.
    What: ``maestro "Reply OK" --runtime scripted`` with the minimal fixture
    script (tool events, a written file, an awaiting-input marker).
    Test: exit 0, the canned result, docs/scripted-output.md and the marker on disk.
    """
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(SCRIPTED_FIXTURE))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    argv = ["Reply OK", "--runtime", "scripted", *COMMON]
    exit_code, out, err = await _run_cli(monkeypatch, capsys, argv, fake=False)
    report = _report(cli_project, argv, exit_code, out, err, [], [])
    _assert_cli_golden("scripted.txt", report)
    assert exit_code == 0
    [record] = _run_records(cli_project)
    _assert_cli_record(cli_project, record, RunStatus.COMPLETED, dry=False)
    assert record.runtime == "scripted"
    assert record.git_head is None  # not a git project (DN-e2-6)


async def test_one_shot_records_the_git_head(
    cli_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why: DN-e2-6 / OQ-e2-5: the one-shot CLI record carries HEAD at open,
    the artifact diff base, like a console or REPL run (e2 B1.6).
    What: the scripted one-shot run in a git project with one commit.
    Test: record.git_head equals ``git rev-parse HEAD``; outside git it is None
    (``test_one_shot_scripted_golden``'s project)."""
    from test_artifact_diff import commit, git, write

    git(cli_project, "init", "-q")
    write(cli_project, "README.md", "x\n")
    head = commit(cli_project, "baseline")
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(SCRIPTED_FIXTURE))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    exit_code, _out, _err = await _run_cli(
        monkeypatch, capsys, ["Reply OK", "--runtime", "scripted", *COMMON], fake=False
    )
    assert exit_code == 0
    [record] = _run_records(cli_project)
    assert record.git_head == head


async def test_one_shot_scripted_unavailable_golden(
    cli_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why/What: ``--runtime scripted`` with no script prints the setup hint and exits 1.
    Test: stderr names OPEN_MAESTRO_SCRIPT."""
    argv = ["Reply OK", "--runtime", "scripted", *COMMON]
    exit_code, out, err = await _run_cli(monkeypatch, capsys, argv, fake=False)
    report = _report(cli_project, argv, exit_code, out, err, [], [])
    _assert_cli_golden("scripted_unavailable.txt", report)
    assert exit_code == 1 and "OPEN_MAESTRO_SCRIPT" in err
    assert _run_records(cli_project) == []


async def test_one_shot_failing_backend_records_failed(
    cli_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why: a backend that raises must still leave a final record, not ``running``.
    What: the fake runtime raises RuntimeError; it propagates out of
    ``main_async`` unchanged (as before MAE-162), the record ends ``failed``
    with the error and the lock is gone.
    Test: record.status failed, record.error names "backend down".
    """
    with pytest.raises(RuntimeError, match="backend down"):
        await _run_cli(
            monkeypatch, capsys, ["Reply OK", *COMMON], raises=RuntimeError("backend down")
        )
    [record] = _run_records(cli_project)
    assert record.surface == "cli" and record.status is RunStatus.FAILED
    assert record.error == "RuntimeError: backend down"
    assert not (cli_project / ".open-maestro" / "run.lock").exists()


async def test_one_shot_cancellation_records_cancelled_and_releases_lock(
    cli_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Why: Ctrl+C / task cancellation must not leave a ``running`` record or a held lock.
    What: the backend call raises CancelledError; it propagates out of
    ``main_async`` unchanged, the record ends ``cancelled`` and run.lock is gone.
    Test: pytest.raises(CancelledError); record.status cancelled; no run.lock.
    """
    with pytest.raises(asyncio.CancelledError):
        await _run_cli(monkeypatch, capsys, ["Reply OK", *COMMON], raises=asyncio.CancelledError())
    [record] = _run_records(cli_project)
    assert record.surface == "cli" and record.status is RunStatus.CANCELLED
    assert record.ended is not None
    assert not (cli_project / ".open-maestro" / "run.lock").exists()
