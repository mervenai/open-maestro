"""Built-UI conformance persona and runner (MAE-319, X-PV-3).

Why: the ui-conformance profile audits rendered screens against the prototype
under its own gate — it must run in the staged root without seeing prior gate
state, fail on unapproved divergences or missing evidence, and never make a
doc look ``deep-review``-passed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from open_maestro import cli
from open_maestro.project_config import ProjectConfig, save_project_config
from open_maestro.review.gate import CARRY, PROFILES, THRESHOLDS, GateLedger
from open_maestro.review.personas import PERSONAS, render
from open_maestro.review.ui_screen import review_ui_conformance
from open_maestro.runtime.base import AgentConfig, AgentResult, AgentRuntime

PASS_REPORT = "All regions match.\nRESULT blockers=0 should_fix=1 missing_components=0\n"
FAIL_REPORT = (
    "Footer toggle instead of below-grid toggle.\n"
    "RESULT blockers=1 should_fix=0 missing_components=0\n"
)
MISSING_REPORT = (
    "No narrow screenshot supplied.\nRESULT blockers=0 should_fix=0 missing_components=2\n"
)


class _Seat(AgentRuntime):
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.prompts: list[str] = []
        self.cwds: list[str] = []

    @property
    def runtime_name(self) -> str:
        return "fake"

    async def run(self, prompt: str, config: AgentConfig | None = None) -> AgentResult:
        self.prompts.append(prompt)
        self.cwds.append(config.cwd or "")
        return AgentResult(text=self.reply)

    async def run_with_hooks(self, prompt, tool_guard=None, blocked_tools=None, config=None):
        return await self.run(prompt, config)

    async def resume(self, session_id, prompt, config=None):
        return await self.run(prompt, config)


def _project(tmp_path: Path) -> Path:
    (tmp_path / "docs" / "ui-conformance").mkdir(parents=True)
    (tmp_path / ".open-maestro" / "gates").mkdir(parents=True)
    (tmp_path / ".open-maestro" / "gates" / "existing.json").write_text("[]")
    (tmp_path / "docs" / "blueprint-x.md").write_text("# Blueprint X\n")
    shots = tmp_path / "docs" / "ui-conformance" / "claims"
    shots.mkdir()
    (shots / "grid-populated.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (shots / "dom.html").write_text("<button aria-label='Export'></button>")
    save_project_config(
        tmp_path,
        ProjectConfig(
            prototype_authority="binding",
            common_components=["CoreSelect", "SlideToggle"],
            prototype_frames="docs/prototype",
        ),
    )
    (tmp_path / "docs" / "prototype").mkdir()
    (tmp_path / "docs" / "prototype" / "claims.png").write_bytes(b"\x89PNG\r\n\x1a\nref")
    (tmp_path / "docs" / "ui-conformance-claims.md").write_text(
        "# UI conformance\n"
        "| Screen | Frame | Component |\n"
        "|---|---|---|\n"
        "| Claims | docs/prototype/claims.png | GridSelectRenderComponent |\n"
    )
    return tmp_path


def _map_path(project: Path) -> Path:
    return project / "docs" / "ui-conformance-claims.md"


def test_profile_thresholds_and_persona_contract() -> None:
    assert PROFILES["ui-conformance"] == ["ui-conformance"]
    assert "ui-conformance" not in PROFILES["deep-review"]
    assert THRESHOLDS["ui-conformance"] == {"blockers": ("==", 0), "missing_components": ("==", 0)}
    assert "ui-conformance" not in CARRY
    prompt = render(
        "ui-conformance",
        doc="map.md",
        prototype="frames.png",
        screenshots="shot.png",
        dom_snapshot="dom.html",
        prototype_authority="binding",
        common_components="CoreSelect",
    )
    for key in PERSONAS["ui-conformance"].result_keys:
        assert f"{key}=<n>" in prompt
    assert ".open-maestro" not in prompt
    assert "D-n" in prompt


async def test_runner_stages_gitignored_evidence_and_records_pass(tmp_path: Path) -> None:
    project = _project(tmp_path)
    seat = _Seat(PASS_REPORT)
    review = await review_ui_conformance(
        _map_path(project),
        project_path=project,
        screenshots=[project / "docs/ui-conformance/claims/grid-populated.png"],
        dom_snapshot=project / "docs/ui-conformance/claims/dom.html",
        runtime_factory=lambda _: seat,
    )
    assert review.persona_verdicts["ui-conformance"][0] == "pass"
    assert review.errors == {}
    (prompt,) = seat.prompts
    assert "Project prototype authority: binding" in prompt
    assert "CoreSelect, SlideToggle" in prompt
    assert ".open-maestro" not in prompt
    assert review.staged_root in prompt  # persona reads the staged copy
    assert review.staged_root not in review.persona_reports["ui-conformance"]
    # The staged copy (removed afterwards) never exposed .open-maestro.
    assert not Path(review.staged_root).exists()
    (cwd,) = seat.cwds
    assert cwd == review.staged_root
    # deep-review still has no doc personas recorded: ui-conformance did not pass it.
    problems = GateLedger().for_project(project).check(_map_path(project), profile="deep-review")
    assert problems


@pytest.mark.parametrize("report", [FAIL_REPORT, MISSING_REPORT])
async def test_runner_fails_on_blockers_or_missing_evidence(tmp_path: Path, report: str) -> None:
    project = _project(tmp_path)
    review = await review_ui_conformance(
        _map_path(project),
        project_path=project,
        runtime_factory=lambda _: _Seat(report),
    )
    verdict, fails = review.persona_verdicts["ui-conformance"]
    assert verdict == "fail" and fails


def test_missing_map_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="UI conformance map not found"):
        import asyncio

        asyncio.run(review_ui_conformance(tmp_path / "docs" / "missing.md"))


async def _run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    project: Path,
    argv: list[str],
) -> tuple[int, str, str]:
    from open_maestro.review import ui_screen

    real = ui_screen.review_ui_conformance

    async def with_fake_seat(*args, **kwargs):
        return await real(*args, runtime_factory=lambda _: _Seat(PASS_REPORT), **kwargs)

    monkeypatch.setattr(ui_screen, "review_ui_conformance", with_fake_seat)
    monkeypatch.chdir(project)
    monkeypatch.setattr(sys, "argv", ["maestro", *argv])
    code = await cli.main_async()
    captured = capsys.readouterr()
    return code, captured.out, captured.err


async def test_cli_review_ui_passes_and_validates_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path)
    code, out, _ = await _run_cli(
        monkeypatch,
        capsys,
        project,
        [
            "--review-ui",
            str(_map_path(project)),
            "--screenshots",
            "docs/ui-conformance/claims/grid-populated.png",
            "--dom-snapshot",
            "docs/ui-conformance/claims/dom.html",
        ],
    )
    assert code == 0
    assert "Gate: PASS (profile ui-conformance: ui-conformance)" in out

    code, _, err = await _run_cli(
        monkeypatch, capsys, project, ["--review-ui", "docs/missing-map.md"]
    )
    assert code == 2 and "not found" in err
