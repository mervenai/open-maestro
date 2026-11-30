"""Tests for source-load estimation and profile augmentation."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from open_maestro.config.capabilities import ReasoningLevel, TaskProfile
from open_maestro.config.models import ModelResolver
from open_maestro.orchestrator.load import (
    LoadLevel,
    SourceLoad,
    apply_source_load,
    estimate_source_load,
)


def _profile(**kwargs) -> TaskProfile:
    return TaskProfile(**kwargs)


def _write_milestones(project: Path, num_artifacts: int) -> None:
    artifacts = "\n".join(
        f"          - path: docs/artifact-{i}.md\n"
        f"            required: true\n"
        f"            detected: true"
        for i in range(num_artifacts)
    )
    (project / ".open-maestro").mkdir(parents=True, exist_ok=True)
    (project / ".open-maestro" / "milestones.yaml").write_text(
        "schema_version: '2.0'\n"
        "project_id: test\n"
        "project_path: /tmp/test\n"
        "epics:\n"
        "  - id: default\n"
        "    name: Default\n"
        "    order: 1\n"
        "    milestones:\n"
        "      - id: intake\n"
        "        name: Intake\n"
        "        order: 1\n"
        "        weight: 10\n"
        "        status: in_progress\n"
        f"        artifacts:\n{artifacts}\n"
    )


def _make_repo(project: Path, name: str) -> None:
    (project / name / ".git").mkdir(parents=True)


def test_prompt_paths_counted(tmp_path: Path) -> None:
    load = estimate_source_load("Compare docs/a.md with docs/b.md and src/x.py", tmp_path)
    assert load.artifacts == 3
    assert load.level == LoadLevel.MEDIUM  # medium_artifacts default is 3


def test_prose_without_paths_is_low(tmp_path: Path) -> None:
    load = estimate_source_load("what is the status of the project?", tmp_path)
    assert load.artifacts == 0
    assert load.level == LoadLevel.LOW


def test_milestone_artifacts_counted(tmp_path: Path) -> None:
    _write_milestones(tmp_path, num_artifacts=3)
    load = estimate_source_load("check the artifacts for consistency", tmp_path)
    assert load.artifacts == 3
    assert load.level == LoadLevel.MEDIUM


def test_milestones_ignored_when_absent(tmp_path: Path) -> None:
    load = estimate_source_load("check the artifacts for consistency", tmp_path)
    assert load.level == LoadLevel.LOW


def test_repos_counted(tmp_path: Path) -> None:
    _make_repo(tmp_path, "repo-one")
    _make_repo(tmp_path, "repo-two")
    load = estimate_source_load("summarize the repos", tmp_path)
    assert load.repos == 2
    assert load.level == LoadLevel.MEDIUM


def test_high_load_combined(tmp_path: Path) -> None:
    _write_milestones(tmp_path, num_artifacts=3)
    _make_repo(tmp_path, "repo-one")
    _make_repo(tmp_path, "repo-two")
    load = estimate_source_load("check the artifacts", tmp_path)
    assert load.level == LoadLevel.HIGH


def test_high_load_from_memories(tmp_path: Path) -> None:
    load = estimate_source_load("any prompt", tmp_path, memories=25)
    assert load.level == LoadLevel.HIGH


def test_apply_low_is_noop() -> None:
    profile = _profile()
    out = apply_source_load(profile, SourceLoad())
    assert out is profile


def test_apply_medium_never_bumps_reasoning() -> None:
    profile = _profile(context_tokens_estimate=8000)
    out = apply_source_load(profile, SourceLoad(artifacts=3, level=LoadLevel.MEDIUM))
    assert out.reasoning_depth == ReasoningLevel.LIGHT
    assert out.context_tokens_estimate == 64000


def test_apply_high_bumps_reasoning_and_context() -> None:
    profile = _profile(context_tokens_estimate=8000)
    out = apply_source_load(profile, SourceLoad(artifacts=6, level=LoadLevel.HIGH))
    assert out.reasoning_depth == ReasoningLevel.DEEP
    assert out.context_tokens_estimate == 128000


def test_apply_never_lowers() -> None:
    profile = _profile(reasoning_depth=ReasoningLevel.DEEP, context_tokens_estimate=256000)
    out = apply_source_load(profile, SourceLoad(artifacts=6, level=LoadLevel.HIGH))
    assert out.reasoning_depth == ReasoningLevel.DEEP
    assert out.context_tokens_estimate == 256000


def test_apply_respects_reasoning_override() -> None:
    profile = _profile()
    out = apply_source_load(
        profile,
        SourceLoad(artifacts=6, level=LoadLevel.HIGH),
        reasoning_overridden=True,
    )
    assert out.reasoning_depth == ReasoningLevel.LIGHT
    assert out.context_tokens_estimate == 128000


def test_thresholds_user_editable(tmp_path: Path, monkeypatch) -> None:
    cfg_dir = tmp_path / ".open-maestro"
    cfg_dir.mkdir()
    (cfg_dir / "capabilities.yaml").write_text(
        "routing:\n  load_thresholds:\n    medium_artifacts: 2\n"
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    load = estimate_source_load("see docs/a.md and docs/b.md", tmp_path)
    assert load.level == LoadLevel.MEDIUM  # would be LOW with defaults


def test_gpt4o_mini_excluded_under_high_load() -> None:
    from open_maestro.config.capabilities import _score_model

    resolver = ModelResolver()
    mini = next(
        (m for m in resolver._registry.list_models() if m.id == "openai-gpt4o-mini"),
        None,
    )
    assert mini is not None

    # Light profile: gpt-4o-mini passes the capability bar.
    assert _score_model(mini, _profile()) is not None

    # High-load profile: the deep-reasoning hard bar excludes it outright.
    high = apply_source_load(_profile(), SourceLoad(artifacts=6, level=LoadLevel.HIGH))
    assert high.reasoning_depth == ReasoningLevel.DEEP
    assert _score_model(mini, high) is None


_OLD_ARTIFACT_PATH_RE = re.compile(
    r"[\w./-]+\.(?:md|markdown|ya?ml|json|jsonl|pdf|html?|txt|docx?|csv|"
    r"py|pyi|ts|tsx|js|jsx|vb|cs|sql|sh)",
    re.IGNORECASE,
)


def test_prompt_artifact_paths_is_linear_on_a_huge_paste() -> None:
    """Why: the regex was quadratic on long tokens (8k chars ~74 ms, 1 MB ~20
    min) and runs on the console's event loop, so one large paste froze every
    console route, the SSE stream and Cancel (Slice B integration QA).
    What: a 1 MB unbroken token and 1 MB of words with a path at the end are
    scanned in well under a second, and the path is still found.
    Test: this test."""
    import time

    from open_maestro.orchestrator.load import _prompt_artifact_paths

    started = time.perf_counter()
    assert _prompt_artifact_paths("x" * 1_048_576) == set()
    assert _prompt_artifact_paths("word " * 200_000 + "docs/brief.md") == {"docs/brief.md"}
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize(
    "prompt",
    [
        "Read docs/brief.md and src/api/claims.py, then write docs/blueprint-x.md.",
        "a.mdx b.json.zz c.JSON ./x/y.yaml ../up.yml path/to/file.tsx.bak",
        "foo.md.txt bar/baz.md, (see notes.txt) `cfg.yaml` x.md/y.json end.sh",
        "no paths here, just prose. And a trailing dot.",
        "README.MD_old weird-name.v2.md under_score.py -dash.ts .hidden.md",
    ],
)
def test_prompt_artifact_paths_matches_the_previous_pattern(prompt: str) -> None:
    """Why: the linear pattern must find exactly what the old one found.
    What: same set of matches as the pre-fix regex on mixed samples.
    Test: this test."""
    from open_maestro.orchestrator.load import _prompt_artifact_paths

    expected = {m.group(0) for m in _OLD_ARTIFACT_PATH_RE.finditer(prompt)}
    assert _prompt_artifact_paths(prompt) == expected
