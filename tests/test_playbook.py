"""Tests for milestone prompt playbook support.

Why: The playbook is a new surface for milestone guidance; these tests prove
that prompts load, render placeholders, and integrate with command handlers.
What: Tests ``load_playbook``, ``get_prompts_for_milestone``, and command
formatting.
Test: ``uv run pytest tests/test_playbook.py``
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from open_maestro.agents.loader import AgentLoader
from open_maestro.milestones.commands import get_current_or_next_milestone_prompts
from open_maestro.milestones.models import MilestoneStatus
from open_maestro.milestones.playbook import (
    PromptPlaybook,
    PromptTemplate,
    format_prompt_list,
    get_prompts_for_milestone,
    load_playbook,
)
from open_maestro.milestones.prompt_history import PromptHistoryStore
from open_maestro.milestones.store import MilestoneStore


@pytest.fixture()
def tmp_project(tmp_path: Path) -> Path:
    """Return a temporary project path."""
    return tmp_path


def test_load_default_playbook(tmp_project: Path) -> None:
    """Loading a project without an override returns the bundled playbook."""
    playbook = load_playbook(tmp_project)
    assert playbook.playbook_id == "software-consulting"
    assert "intake-discovery" in playbook.decks
    assert "implementation" in playbook.decks


def test_load_playbook_parses_inputs(tmp_project: Path) -> None:
    """PromptTemplate.inputs round-trips from the bundled playbook."""
    playbook = load_playbook(tmp_project)
    template = next(
        t for deck in playbook.decks.values() for t in deck.prompts if t.id == "build-004"
    )
    assert [i["name"] for i in template.inputs] == ["dev_env"]
    assert "question" in template.inputs[0]


def test_apply_input_answers_substitutes(tmp_project: Path) -> None:
    """Answers replace {name} tokens; unrelated tokens are untouched."""
    from open_maestro.milestones.playbook import apply_input_answers

    playbook = load_playbook(tmp_project)
    template = next(
        t for deck in playbook.decks.values() for t in deck.prompts if t.id == "build-004"
    )
    text = template.render({"date": "2026-10-23", "epic_name": "Default Track"})
    out = apply_input_answers(text, template.inputs, {"dev_env": "https://preview.example.com"})
    assert "{dev_env}" not in out
    assert "https://preview.example.com" in out
    assert "{epic_name}" not in out  # rendered before substitution


def test_apply_input_answers_blank_answer_falls_back(tmp_project: Path) -> None:
    """A blank answer with no default becomes a discover-from-repo marker."""
    from open_maestro.milestones.playbook import apply_input_answers

    playbook = load_playbook(tmp_project)
    template = next(
        t for deck in playbook.decks.values() for t in deck.prompts if t.id == "build-004"
    )
    out = apply_input_answers(template.prompt, template.inputs, {"dev_env": ""})
    assert "{dev_env}" not in out
    assert "discover it from the repo" in out


async def _ask_inputs(root: Path, read_line, prompt_id: str, text: str) -> str:
    """Why/What: the REPL's playbook-input flow for *prompt_id* under *root*,
    reading answers from *read_line* (non-TTY path). Test: the two tests below."""
    from open_maestro.turns.flows import ask_playbook_inputs
    from open_maestro.turns.prompting import _playbook_template
    from open_maestro.turns.terminal_io import TerminalIO

    async def no_rulings(batch):
        raise AssertionError("unexpected rulings")

    io = TerminalIO(read_line=read_line, read_simple=input, ask_rulings=no_rulings)
    template = _playbook_template(prompt_id, root)
    return await ask_playbook_inputs(io, root, prompt_id, template, text)


async def test_ask_playbook_inputs_prompts_and_substitutes(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ask_playbook_inputs asks declared questions and substitutes answers."""
    answers = iter(["https://preview.example.com"])

    async def fake_read_line(prompt: str = "> ") -> str:
        return next(answers)

    out = await _ask_inputs(
        tmp_project, fake_read_line, "build-004", "Smoke-test the environment at {dev_env}."
    )
    assert "https://preview.example.com" in out
    assert "{dev_env}" not in out


async def test_ask_playbook_inputs_no_inputs_passthrough(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prompts without declared inputs pass through unchanged."""
    called = False

    async def fake_read_line(prompt: str = "> ") -> str:
        nonlocal called
        called = True
        return "oops"

    out = await _ask_inputs(tmp_project, fake_read_line, "intake-001", "Read the PRD.")
    assert out == "Read the PRD."
    assert not called


def test_default_playbook_agent_hints_resolve_in_registry(tmp_project: Path) -> None:
    """Every agent_hint in the bundled playbook must name a registered agent.

    A hint that misses the registry falls back to LLM routing (see the
    researcher/research miss), silently defeating the hint's purpose.
    """
    repo = Path(__file__).resolve().parent.parent
    registry = AgentLoader.load_tiered_dirs(None, None, repo / "agents")
    playbook = load_playbook(tmp_project)
    unknown = []
    for deck in playbook.decks.values():
        for template in deck.prompts:
            hint = template.agent_hint
            if not hint:
                continue
            try:
                registry.get(hint)
            except KeyError:
                unknown.append(f"{template.id}: {hint}")
    assert unknown == []


def test_playbook_prompts_for_milestone_sorted() -> None:
    """prompts_for returns prompts sorted by order."""
    playbook = PromptPlaybook(
        playbook_id="test",
        version="1.0.0",
        source_project="",
        decks={
            "m1": type(
                "Deck",
                (),
                {
                    "milestone_id": "m1",
                    "prompts": [
                        PromptTemplate(id="p2", title="Second", order=2, prompt="b"),
                        PromptTemplate(id="p1", title="First", order=1, prompt="a"),
                    ],
                },
            )()
        },
        placeholders={},
    )
    prompts = playbook.prompts_for("m1")
    assert [p.id for p in prompts] == ["p1", "p2"]


def test_prompt_template_renders_placeholders() -> None:
    """Prompt placeholders are replaced at render time."""
    template = PromptTemplate(
        id="t1",
        title="Test",
        order=1,
        prompt="Write {artifact_target} for {epic_name} on {date}.",
        artifact_target="docs/out-{date}.md",
    )
    rendered = template.render(
        {
            "epic_name": "Import Flow",
            "date": "2026-08-22",
            "artifact_target": "docs/out-2026-08-22.md",
        }
    )
    assert "Import Flow" in rendered
    assert "2026-08-22" in rendered


def test_get_prompts_for_milestone(tmp_project: Path) -> None:
    """get_prompts_for_milestone returns rendered (template, prompt) pairs."""
    pairs = get_prompts_for_milestone(
        tmp_project, "intake-discovery", plan=None, epic_id="import-flow"
    )
    assert len(pairs) > 0
    template, rendered = pairs[0]
    assert isinstance(template, PromptTemplate)
    assert isinstance(rendered, str)
    # artifact_target placeholder should be resolved in the rendered text.
    assert "{artifact_target}" not in rendered
    assert "{date}" not in rendered


def test_default_track_only_prompts_hidden_for_work_epics(tmp_project: Path) -> None:
    """Project-wide prompts are not offered under a work epic track."""
    pairs = get_prompts_for_milestone(
        tmp_project, "design-blueprint", plan=None, epic_id="ce1-data-foundation"
    )
    assert pairs == []

    # execution-planning keeps its per-epic prompt but hides plan-002.
    pairs = get_prompts_for_milestone(
        tmp_project, "execution-planning", plan=None, epic_id="ce1-data-foundation"
    )
    ids = [template.id for template, _ in pairs]
    assert "plan-001" in ids
    assert "plan-002" not in ids


def test_default_track_only_prompts_kept_for_default_track(tmp_project: Path) -> None:
    """The default track still sees every prompt, including flagged ones."""
    pairs = get_prompts_for_milestone(tmp_project, "design-blueprint", plan=None, epic_id="default")
    ids = [template.id for template, _ in pairs]
    assert ids == [
        "design-001",
        "design-002",
        "design-003",
        "design-004",
        "design-005",
        "design-006",
    ]


def test_default_track_only_prompts_kept_without_epic(tmp_project: Path) -> None:
    """No epic context means no filtering."""
    pairs = get_prompts_for_milestone(tmp_project, "design-blueprint", plan=None)
    ids = [template.id for template, _ in pairs]
    assert "design-001" in ids


def test_format_prompt_list_caps_and_shows_preview() -> None:
    """format_prompt_list respects max_prompts and includes a preview."""
    pairs = [
        (
            PromptTemplate(id=f"p{i}", title=f"T{i}", order=i, prompt=f"Do thing {i}."),
            f"Do thing {i}.",
        )
        for i in range(1, 5)
    ]
    output = format_prompt_list(pairs, max_prompts=2)
    assert "1. T1" in output
    assert "2. T2" in output
    assert "and 2 more" in output


def test_format_prompt_list_empty() -> None:
    """format_prompt_list returns a friendly message when no prompts exist."""
    assert "No suggested prompts" in format_prompt_list([])


PLAYBOOK_WITH_AFTER = """\
playbook_id: test-after
version: 1.0.0
milestone_prompts:
  design-blueprint:
    - id: design-001
      title: Draft contract
      order: 1
      artifact_target: docs/blueprint-design-and-data-contract.md
      prompt: |
        Draft the contract.
    - id: design-002
      title: Adversarially verify the drafted contract
      order: 2
      after: design-001
      artifact_target: docs/adversarial-review.md
      prompt: |
        Review the contract.
"""


@pytest.fixture()
def gated_project(tmp_path: Path) -> Path:
    """Tmp project whose design milestone has an ``after``-gated prompt."""
    config_dir = tmp_path / ".open-maestro"
    config_dir.mkdir()
    (config_dir / "playbook.yaml").write_text(PLAYBOOK_WITH_AFTER, encoding="utf-8")
    store = MilestoneStore(tmp_path)
    plan = store.load()
    _epic, milestone = plan.find_milestone("design-blueprint")
    assert milestone is not None
    milestone.status = MilestoneStatus.IN_PROGRESS
    store.update(plan)
    return tmp_path


def test_load_playbook_populates_after_field(tmp_project: Path) -> None:
    """The optional ``after`` field populates PromptTemplate.after; default is None."""
    config_dir = tmp_project / ".open-maestro"
    config_dir.mkdir()
    (config_dir / "playbook.yaml").write_text(PLAYBOOK_WITH_AFTER, encoding="utf-8")
    playbook = load_playbook(tmp_project)
    prompts = {p.id: p for p in playbook.prompts_for("design-blueprint")}
    assert prompts["design-001"].after is None
    assert prompts["design-002"].after == "design-001"


def test_after_gated_prompt_hidden_until_prerequisite_runs(gated_project: Path) -> None:
    """No run record and no artifact: the gated prompt is excluded from /next."""
    prompts, epic_id, milestone_id = get_current_or_next_milestone_prompts(gated_project)
    assert epic_id == "default"
    assert milestone_id == "design-blueprint"
    assert [template.id for template, _ in prompts] == ["design-001"]


def test_after_gated_prompt_shown_with_run_record(gated_project: Path) -> None:
    """A run record for the prerequisite prompt ungates the gated prompt."""
    history = PromptHistoryStore(gated_project)
    history.record("default", "design-blueprint", "design-001", "Draft contract")
    prompts, _epic_id, _milestone_id = get_current_or_next_milestone_prompts(
        gated_project, prompt_history=history
    )
    assert [template.id for template, _ in prompts] == ["design-001", "design-002"]


def test_after_gated_prompt_shown_with_existing_artifact(gated_project: Path) -> None:
    """An existing artifact file for the prerequisite prompt ungates the gated prompt."""
    (gated_project / "docs").mkdir()
    (gated_project / "docs" / "blueprint-design-and-data-contract.md").write_text(
        "contract", encoding="utf-8"
    )
    history = PromptHistoryStore(gated_project)
    prompts, _epic_id, _milestone_id = get_current_or_next_milestone_prompts(
        gated_project, prompt_history=history
    )
    assert [template.id for template, _ in prompts] == ["design-001", "design-002"]


PLAYBOOK_WITH_AFTER_LIST = """\
playbook_id: test-after-list
version: 1.0.0
milestone_prompts:
  design-blueprint:
    - id: design-001
      title: Draft contract
      order: 1
      artifact_target: docs/blueprint-design-and-data-contract.md
      prompt: |
        Draft the contract.
    - id: design-002
      title: Diagram the blueprint
      order: 2
      artifact_target: docs/diagrams/blueprint-user-journey.md
      prompt: |
        Diagram it.
    - id: design-006
      title: Adversarially verify all drafted design artifacts
      order: 6
      after: [design-001, design-002]
      artifact_target: docs/adversarial-review.md
      prompt: |
        Review whichever artifacts exist.
"""


@pytest.fixture()
def gated_list_project(tmp_path: Path) -> Path:
    """Tmp project whose final adversarial step uses an ANY-list ``after`` gate."""
    config_dir = tmp_path / ".open-maestro"
    config_dir.mkdir()
    (config_dir / "playbook.yaml").write_text(PLAYBOOK_WITH_AFTER_LIST, encoding="utf-8")
    store = MilestoneStore(tmp_path)
    plan = store.load()
    _epic, milestone = plan.find_milestone("design-blueprint")
    assert milestone is not None
    milestone.status = MilestoneStatus.IN_PROGRESS
    store.update(plan)
    return tmp_path


def test_load_playbook_populates_after_list(tmp_path: Path) -> None:
    """An ``after`` list loads as a list (ANY semantics for the gated prompt)."""
    config_dir = tmp_path / ".open-maestro"
    config_dir.mkdir()
    (config_dir / "playbook.yaml").write_text(PLAYBOOK_WITH_AFTER_LIST, encoding="utf-8")
    playbook = load_playbook(tmp_path)
    prompts = {p.id: p for p in playbook.prompts_for("design-blueprint")}
    assert prompts["design-006"].after == ["design-001", "design-002"]


def test_after_list_hidden_until_any_prerequisite_runs(gated_list_project: Path) -> None:
    """ANY-list gate: no listed prerequisite has run -> stays hidden."""
    prompts, _epic_id, _milestone_id = get_current_or_next_milestone_prompts(gated_list_project)
    assert [template.id for template, _ in prompts] == ["design-001", "design-002"]


def test_after_list_ungates_when_any_prerequisite_ran(gated_list_project: Path) -> None:
    """ANY semantics: a run record for design-002 alone ungates design-006."""
    history = PromptHistoryStore(gated_list_project)
    history.record("default", "design-blueprint", "design-002", "Diagram the blueprint")
    prompts, _epic_id, _milestone_id = get_current_or_next_milestone_prompts(
        gated_list_project, prompt_history=history
    )
    assert [template.id for template, _ in prompts] == [
        "design-001",
        "design-002",
        "design-006",
    ]


PLAYBOOK_WITH_READ_ONLY = """\
playbook_id: test-read-only
version: 1.0.0
milestone_prompts:
  design-blueprint:
    - id: design-002
      title: Adversarially verify the drafted contract
      order: 1
      read_only: true
      prompt: |
        Review the contract.
  implementation:
    - id: impl-001
      title: Scaffold endpoints
      order: 1
      prompt: |
        Implement the endpoints.
"""


def test_load_playbook_populates_read_only_field(tmp_project: Path) -> None:
    """The optional ``read_only`` field loads; default is False (MSTRO-109)."""
    config_dir = tmp_project / ".open-maestro"
    config_dir.mkdir()
    (config_dir / "playbook.yaml").write_text(PLAYBOOK_WITH_READ_ONLY, encoding="utf-8")
    playbook = load_playbook(tmp_project)
    design = {p.id: p for p in playbook.prompts_for("design-blueprint")}
    impl = {p.id: p for p in playbook.prompts_for("implementation")}
    assert design["design-002"].read_only is True
    assert impl["impl-001"].read_only is False


def test_default_playbook_artifact_prompts_are_not_read_only(tmp_project: Path) -> None:
    """The bundled playbook's artifact-producing prompts may write."""
    playbook = load_playbook(tmp_project)
    by_id = {p.id: p for deck in playbook.decks.values() for p in deck.prompts}
    # MAE-202: the intake prompts must write their artifact (synthesis, reuse
    # assessment, risk register), so they are not read-only (as design-002).
    assert by_id["intake-001"].read_only is False  # PRD synthesis
    assert by_id["intake-002"].read_only is False  # reuse assessment
    assert by_id["intake-003"].read_only is False  # risk register
    # MAE-218: plan-001 writes docs/execution-plan-{date}.md, Execution
    # Planning's only required artifact; nested repo clones stay protected by
    # the clone guard.
    assert by_id["plan-001"].read_only is False  # verify architecture
    assert by_id["design-002"].read_only is False  # blueprint diagram (writes docs/diagrams/)
    # Build/implementation/QA prompts stay mutating.
    assert by_id["intake-004"].read_only is False
    assert by_id["impl-001"].read_only is False
    assert by_id["qa-001"].read_only is False


def test_bundle_execution_prompts(tmp_project: Path) -> None:
    """The bundle-execution feature ships in the bundled playbook.

    Why: bundling is a first-class process (skill + prompts); these assertions
    keep the prompts from silently disappearing from the playbook.
    """
    playbook = load_playbook(tmp_project)

    build = playbook.decks["build-planning"]
    b5 = next(t for t in build.prompts if t.id == "build-005")
    assert "bundle-execution skill" in b5.prompt
    assert "every build plan and product epic" in b5.prompt
    assert b5.artifact_target == "docs/build-plan-bundles-{date}.md"

    impl = playbook.decks["implementation"]
    ordered = [t.id for t in sorted(impl.prompts, key=lambda p: p.order)]
    assert ordered[0] == "impl-000"  # kickoff runs before any build prompt
    kickoff = next(t for t in impl.prompts if t.id == "impl-000")
    assert "decision-register row" in kickoff.prompt
    assert "entry gate" in kickoff.prompt
    assert "project lead" in kickoff.prompt  # questions are asked synchronously
    assert "[client/M3]" in kickoff.prompt  # all questions come to the lead, tagged

    impl4 = next(t for t in impl.prompts if t.id == "impl-004")
    assert "bundle-execution skill" in impl4.prompt


def test_bundle_execution_skill_exists() -> None:
    """The bundle-execution skill ships in the bundled skills."""
    skills_dir = Path(__file__).parent.parent / "skills" / "universal" / "process"
    skill = skills_dir / "bundle-execution" / "SKILL.md"
    assert skill.exists()
    text = skill.read_text()
    assert "1,500 production lines" in text
    assert "questions before coding" in text
    assert "product epic" in text


def test_dev_env_smoke_test_skill_exists() -> None:
    """The dev-env-smoke-test skill ships and build-004 wires to it."""
    skills_dir = Path(__file__).parent.parent / "skills" / "universal" / "process"
    skill = skills_dir / "dev-env-smoke-test" / "SKILL.md"
    assert skill.exists()
    text = skill.read_text()
    assert "Liveness rules" in text
    assert "BLOCKED" in text
    # 3.7.7: the routing config may never be silently omitted — the smoke
    # doc contract carries a Deploy path section and the checklist a
    # settle-it item (author docs/delivery-routing.md or record "not
    # git-backed" as an explicit verdict).
    assert "**Deploy path**" in text
    assert "docs/delivery-routing.md" in text
    assert "not git-backed" in text

    plan = load_playbook(Path(__file__).parent.parent)
    build = next(p for d in plan.decks.values() for p in d.prompts if p.id == "build-004")
    assert "dev-env-smoke-test skill" in build.prompt


def test_branch_delivery_skill_exists() -> None:
    """The branch-delivery skill ships and bundle-execution defers to it."""
    skills_dir = Path(__file__).parent.parent / "skills" / "universal" / "process"
    skill = skills_dir / "branch-delivery" / "SKILL.md"
    assert skill.exists()
    text = skill.read_text()
    assert "standing" in text
    assert "relay" in text
    assert "delivery-routing" in text

    bundle = skills_dir / "bundle-execution" / "SKILL.md"
    assert "branch-delivery" in bundle.read_text()


_REPO = Path(__file__).resolve().parents[1]
_PLAYBOOK_COPIES = [
    _REPO / "src/open_maestro/milestones/playbooks/software-consulting.yaml",
    _REPO / "docs/playbooks/internal-engineering.yaml",
    _REPO / "src/open_maestro/ui/demo/fixture-project/dot-open-maestro/playbook.yaml",
]


@pytest.mark.parametrize("path", _PLAYBOOK_COPIES, ids=lambda p: p.name)
@pytest.mark.parametrize("prompt_id", ["intake-001", "intake-002", "intake-003"])
def test_intake_prompts_may_write_their_artifact(path: Path, prompt_id: str) -> None:
    """MAE-202 (UAT qa-003 D-2): a prompt whose artifact_target is its required
    output must not be read-only, or every agent refuses to write it."""
    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    prompts = {p["id"]: p for p in raw["milestone_prompts"]["intake-discovery"]}
    prompt = prompts[prompt_id]
    assert prompt["artifact_target"].startswith("docs/intake/")
    assert prompt.get("read_only", False) is False


# MAE-218 (UAT qa-003 round 2, D-14): an instruction to write, save, create or
# produce a file under docs/ or src/, or any ``.md`` file, on one line. Matched
# on the *rendered* prompt, which ends "Write the output to <artifact_target>."
# for every prompt that has one, so a read-only prompt with an artifact_target
# always trips it.
_WRITES_A_FILE = re.compile(
    r"\b(write|save|create|produce)\b.*?(\b(docs|src)/\S+|\S+\.md\b)",
    re.IGNORECASE,
)


def _templates(path: Path) -> list[PromptTemplate]:
    """Every prompt of the playbook file at ``path`` (loaded as a project override)."""
    import shutil
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        override = Path(tmp) / ".open-maestro" / "playbook.yaml"
        override.parent.mkdir()
        shutil.copyfile(path, override)
        playbook = load_playbook(Path(tmp))
    return [p for deck in playbook.decks.values() for p in deck.prompts]


def _read_only_writers(templates: list[PromptTemplate]) -> list[str]:
    return [
        t.id
        for t in templates
        if t.read_only and _WRITES_A_FILE.search(t.render({"date": "2026-12-01"}))
    ]


@pytest.mark.parametrize("path", _PLAYBOOK_COPIES, ids=lambda p: p.name)
def test_no_read_only_prompt_must_write_a_file(path: Path) -> None:
    """MAE-218 (UAT qa-003 round 2, D-14): plan-001 was read_only yet its only
    required artifact is docs/execution-plan-*.md; it spent ~$1.46 and wrote
    nothing. A read-only prompt must not instruct a file write."""
    assert _read_only_writers(_templates(path)) == []


def test_lint_catches_the_round_two_plan_001() -> None:
    """The lint fails on plan-001 as it shipped in round 2 (read_only + artifact)."""
    round_two = PromptTemplate(
        id="plan-001",
        title="Verify architecture against real repos",
        order=1,
        prompt="Produce an execution plan with the corrected architecture.\n",
        read_only=True,
        artifact_target="docs/execution-plan-{date}.md",
    )
    explicit = PromptTemplate(
        id="x",
        title="x",
        order=1,
        prompt="Save the findings in `docs/review.md`.\n",
        read_only=True,
    )
    analysis = PromptTemplate(
        id="y",
        title="y",
        order=1,
        prompt="Report findings in your response; do not write files.\n",
        read_only=True,
    )
    produce = PromptTemplate(
        id="z",
        title="z",
        order=1,
        prompt="Produce the plan as execution-plan.md at the repo root.\n",
        read_only=True,
    )
    assert _read_only_writers([round_two, explicit, analysis, produce]) == [
        "plan-001",
        "x",
        "z",
    ]


@pytest.mark.parametrize("path", _PLAYBOOK_COPIES, ids=lambda p: p.name)
def test_every_artifact_prompt_can_write(path: Path) -> None:
    """MAE-218: no prompt that owns an artifact_target is read-only (plan-001
    is the only producer of Execution Planning's required artifact)."""
    assert [t.id for t in _templates(path) if t.read_only and t.artifact_target] == []


@pytest.mark.parametrize("path", _PLAYBOOK_COPIES, ids=lambda p: p.name)
def test_v1_verification_ledger_wired_into_prompts(path: Path) -> None:
    """MAE-317 (X-PV-1/X-PV-5): intake/design record verify-X risks, build
    planning refuses orphans, kickoff checks the entry gate, and QA tests the
    recurring defect categories plus the shared M3 UI checklist."""
    by_id = {t.id: t for t in _templates(path)}
    ledger = "docs/intake/verification-ledger.yaml"
    assert ledger in by_id["intake-003"].prompt
    assert ledger in by_id["design-005"].prompt
    for prompt_id in ("build-001", "build-005"):
        assert ledger in by_id[prompt_id].prompt
        assert "--verify-ledger" in by_id[prompt_id].prompt
    assert ledger in by_id["impl-000"].prompt
    assert "transaction" in by_id["qa-001"].prompt
    assert "timezone" in by_id["qa-001"].prompt
    assert "rollback test" in by_id["qa-001"].prompt
    assert ledger in by_id["qa-001"].prompt
    assert "m3-ui-checklist" in by_id["qa-002"].prompt
    assert "icon-only button" in by_id["qa-002"].prompt
    assert ledger in by_id["qa-002"].prompt


def test_class_b_rules_in_critic_rubric_and_agent() -> None:
    """MAE-317 (X-PV-5): the critic rubric and agent carry the five recurring
    implementation-defect checks."""
    repo = Path(__file__).resolve().parents[1]
    rubric = (repo / "skills/universal/process/code-review-standards/SKILL.md").read_text()
    agent = (repo / "agents/code-critic.md").read_text()
    assert "## Recurring Implementation Defects (verify-X checklist)" in rubric
    for phrase in ("stopEditing", "rollback test", "timezone", "overlay", "overflow-wrap"):
        assert phrase in rubric
    assert "Recurring Defect Checklist" in agent
    assert "docs/intake/verification-ledger.yaml" in agent


@pytest.mark.parametrize("path", _PLAYBOOK_COPIES, ids=lambda p: p.name)
def test_v2_prototype_authority_wired_into_prompts(path: Path) -> None:
    """MAE-318: design-003 and impl-000 read prototype_authority from context
    and require a D-n ruling for divergences (binding) or before UI work (vision)."""
    by_id = {t.id: t for t in _templates(path)}
    for prompt_id in ("design-003", "impl-000"):
        assert "{prototype_authority}" in by_id[prompt_id].prompt
        assert "{common_components}" in by_id[prompt_id].prompt
        assert "D-n" in by_id[prompt_id].prompt
    assert "blocks coding" in by_id["impl-000"].prompt


@pytest.mark.parametrize("path", _PLAYBOOK_COPIES, ids=lambda p: p.name)
def test_v3_ui_conformance_step_wired(path: Path) -> None:
    """MAE-319 (X-PV-2): implementation carries a UI-conformance step that
    writes the element map, captures per-state renders, and runs --review-ui."""
    by_id = {t.id: t for t in _templates(path)}
    step = by_id["impl-006"]
    assert step.artifact_target == "docs/ui-conformance-{epic_id}.md"
    assert step.read_only is False
    assert "--review-ui" in step.prompt
    assert "missing_components" in step.prompt
    assert "Not applicable: no screens" in step.prompt


@pytest.mark.parametrize("path", _PLAYBOOK_COPIES, ids=lambda p: p.name)
def test_v4_demo_smoke_gate_wired(path: Path) -> None:
    """MAE-320 (X-PV-4): qa-000 produces a commit-stamped smoke report;
    demo-002 gates on --demo-readiness and demo-003 stamps Pre-QA waivers
    (where the fork ships a demo-003 step)."""
    by_id = {t.id: t for t in _templates(path)}
    qa0 = by_id["qa-000"]
    assert qa0.artifact_target == "docs/qa/{epic_id}-smoke-report.md"
    assert "rev-parse HEAD" in qa0.prompt
    assert "demo-002" in by_id
    d2 = by_id["demo-002"].prompt
    assert "--demo-readiness {epic_id}" in d2
    assert "awaiting-input.yaml" in d2
    if "demo-003" in by_id:
        assert "Pre-QA demo — not UAT-tested" in by_id["demo-003"].prompt
