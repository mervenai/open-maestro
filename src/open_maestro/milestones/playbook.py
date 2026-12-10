"""Prompt playbook schema and loader for milestone-guided experiences.

Why: A playbook is a reusable set of prompt templates tied to lifecycle
milestones. It lets Maestro suggest the next prompt for the current milestone
instead of leaving the user to remember what to ask.
What: ``PromptPlaybook`` models, ``load_playbook()``, and placeholder
resolution.
Test: ``load_playbook(project_path)`` returns a playbook with resolved defaults.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath

import yaml

from open_maestro.milestones.detector import match_artifact
from open_maestro.milestones.models import MilestonePlan
from open_maestro.project_config import ProjectConfig, load_project_config


@dataclass
class PromptTemplate:
    """A single reusable prompt inside a playbook."""

    id: str
    title: str
    order: int
    prompt: str
    agent_hint: str = ""
    tags: list[str] = None  # type: ignore[assignment]
    artifact_target: str = ""
    example_from: str = ""
    default_track_only: bool = False
    # MSTRO-109: prompt must not mutate cloned code repos (analysis/pre-dev
    # turns). Docs/artifact writes under the project stay allowed.
    read_only: bool = False
    # Prompt(s) that must have effectively run before this one is offered by
    # /next. A single id keeps sequential semantics; a list uses ANY semantics
    # — the prompt ungates once at least one listed prerequisite has run
    # (used by the end-of-milestone adversarial review so it appears after
    # whichever artifact-producing step ran, even when review/sign-off steps
    # were skipped).
    after: str | list[str] | None = None
    # Follow-up questions the interactive REPL asks before delegating the
    # prompt. Each entry is {"name": ..., "question": ...}; answers replace
    # ``{name}`` tokens in the prompt text (see apply_input_answers).
    inputs: list[dict[str, str]] | None = None

    def __post_init__(self) -> None:
        if self.tags is None:
            self.tags = []
        if self.inputs is None:
            self.inputs = []

    def render(self, context: dict[str, str]) -> str:
        """Resolve placeholders in the prompt text.

        Prompts with a non-empty ``artifact_target`` automatically end with an
        instruction to write the output there, unless the prompt text already
        contains that line (e.g. older project playbook overrides).
        """
        text = self.prompt
        target = self.artifact_target
        for key, value in context.items():
            text = text.replace(f"{{{key}}}", value)
            target = target.replace(f"{{{key}}}", value)
        artifact_line = "Write the output to {artifact_target}."
        if target and artifact_line not in self.prompt:
            text = text.rstrip("\n") + f"\nWrite the output to {target}.\n"
        return text


@dataclass
class MilestonePromptDeck:
    """All prompts for one milestone."""

    milestone_id: str
    prompts: list[PromptTemplate]


@dataclass
class PromptPlaybook:
    """Full prompt playbook for a project type."""

    playbook_id: str
    version: str
    source_project: str
    decks: dict[str, MilestonePromptDeck]
    placeholders: dict[str, str]

    def prompts_for(self, milestone_id: str) -> list[PromptTemplate]:
        """Return prompts for a milestone, sorted by order."""
        deck = self.decks.get(milestone_id)
        if deck is None:
            return []
        return sorted(deck.prompts, key=lambda p: p.order)


def _default_context(
    plan: MilestonePlan | None,
    epic_id: str | None = None,
    project_path: Path | None = None,
) -> dict[str, str]:
    """Build default placeholder values from the milestone plan and project config."""
    today = date.today().isoformat()
    cfg = load_project_config(project_path) if project_path is not None else ProjectConfig()
    context: dict[str, str] = {
        "date": today,
        "epic_id": epic_id or "default",
        "epic_name": "Default Track",
        "prototype_authority": cfg.prototype_authority,
        "common_components": ", ".join(cfg.common_components) or "(none listed)",
    }
    if plan is not None:
        context["project_id"] = plan.project_id
        if epic_id:
            epic = plan.get_epic(epic_id)
            if epic is not None:
                context["epic_name"] = epic.name
    return context


def _resolve_artifact_target(prompt: PromptTemplate, context: dict[str, str]) -> dict[str, str]:
    """Add artifact_target to the context if the prompt defines one."""
    ctx = dict(context)
    target = prompt.artifact_target
    if target:
        for key, value in ctx.items():
            target = target.replace(f"{{{key}}}", value)
        ctx["artifact_target"] = target
    return ctx


def apply_input_answers(
    text: str,
    inputs: list[dict[str, str]],
    answers: dict[str, str],
) -> str:
    """Substitute user answers for declared ``inputs`` placeholders.

    An unanswered input (no answer, no default) becomes a discover-from-repo
    marker so no raw ``{name}`` token ever reaches the agent. Tokens without a
    declared input are left untouched.
    """
    for item in inputs:
        name = item.get("name", "")
        if not name:
            continue
        token = f"{{{name}}}"
        if token not in text:
            continue
        value = answers.get(name, "").strip() or item.get("default", "")
        if not value:
            value = "(not specified — discover it from the repo: CI config, deploy scripts, docs)"
        text = text.replace(token, value)
    return text


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-") or "epic"


def playbook_source(project_path: Path) -> Path:
    """Why: callers that cache by the playbook's mtime need the same file
    ``load_playbook`` reads. What: the project override, else the bundled one.
    Test: tests/test_milestones.py::TestProducersCache."""
    override = project_path / ".open-maestro" / "playbook.yaml"
    if override.exists():
        return override
    return Path(__file__).parent / "playbooks" / "software-consulting.yaml"


def load_playbook(
    project_path: Path,
    plan: MilestonePlan | None = None,
) -> PromptPlaybook:
    """Load the prompt playbook for a project.

    Priority:
    1. ``.open-maestro/playbook.yaml`` inside the project.
    2. The bundled default ``software-consulting`` playbook.
    """
    source = playbook_source(project_path)
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))

    decks: dict[str, MilestonePromptDeck] = {}
    for milestone_id, prompts in raw.get("milestone_prompts", {}).items():
        templates = []
        for item in prompts:
            templates.append(
                PromptTemplate(
                    id=item["id"],
                    title=item["title"],
                    order=item.get("order", 0),
                    prompt=item["prompt"],
                    agent_hint=item.get("agent_hint", ""),
                    tags=item.get("tags", []),
                    inputs=item.get("inputs") or [],
                    artifact_target=item.get("artifact_target", ""),
                    example_from=item.get("example_from", ""),
                    default_track_only=item.get("default_track_only", False),
                    read_only=item.get("read_only", False),
                    after=item.get("after"),
                )
            )
        decks[milestone_id] = MilestonePromptDeck(
            milestone_id=milestone_id,
            prompts=templates,
        )

    placeholders = {p["name"]: p.get("description", "") for p in raw.get("placeholders", [])}

    return PromptPlaybook(
        playbook_id=raw.get("playbook_id", "unknown"),
        version=raw.get("version", "0.0.0"),
        source_project=raw.get("source_project", ""),
        decks=decks,
        placeholders=placeholders,
    )


def get_prompts_for_milestone(
    project_path: Path,
    milestone_id: str,
    plan: MilestonePlan | None = None,
    epic_id: str | None = None,
) -> list[tuple[PromptTemplate, str]]:
    """Return rendered prompts for a milestone/epic.

    Returns a list of (template, rendered_prompt) tuples.

    Prompts flagged ``default_track_only`` are omitted when a concrete
    non-default ``epic_id`` is requested — their artifacts are project-wide,
    and running them under a work epic would overwrite the default-track
    output. ``epic_id=None`` (no track context) keeps every prompt.
    """
    playbook = load_playbook(project_path, plan=plan)
    context = _default_context(plan, epic_id=epic_id, project_path=project_path)
    result: list[tuple[PromptTemplate, str]] = []
    for template in playbook.prompts_for(milestone_id):
        if template.default_track_only and epic_id not in (None, "default"):
            continue
        ctx = _resolve_artifact_target(template, context)
        rendered = template.render(ctx)
        result.append((template, rendered))
    return result


def artifact_producers(
    project_path: Path,
    plan: MilestonePlan,
    epic_id: str,
    milestone_id: str,
    globs: list[str],
    playbook: PromptPlaybook | None = None,
) -> dict[str, list[str]]:
    """Name the playbook prompts that write each artifact glob of a milestone.

    Why: MAE-242: a missing required artifact must say which prompt produces
    it, so the operator can launch it instead of being stuck at "N required
    artifacts missing". The answer must use the detector's matching rules, or
    the board could name a prompt whose output the gate then does not accept.
    What: renders each ``artifact_target`` of the milestone's deck (as
    ``/api/prompts`` offers it for *epic_id*), creates those paths empty in a
    scratch directory and runs ``detector.match_artifact`` there for every
    glob; returns ``{glob: [prompt id, ...]}`` in playbook order (``[]`` when
    no prompt writes it). A caller answering many milestones passes the
    already-loaded *playbook* so the YAML is parsed once. Targets and globs
    that are absolute or climb out with ``..`` are ignored (such a glob gets ``[]``).
    Test: tests/test_ui_milestones.py
    ``test_get_names_the_prompt_producing_each_missing_artifact``.
    """
    if not globs:
        return {}
    context = _default_context(plan, epic_id=epic_id, project_path=project_path)
    targets: dict[str, list[str]] = {}
    playbook = playbook or load_playbook(project_path, plan=plan)
    for template in playbook.prompts_for(milestone_id):
        if template.default_track_only and epic_id != "default":
            continue
        target = _resolve_artifact_target(template, context).get("artifact_target", "")
        if _inside(target):
            targets.setdefault(target, []).append(template.id)
    with tempfile.TemporaryDirectory(prefix="maestro-producers-") as tmp:
        root = Path(tmp)
        for target in targets:
            path = root / target
            try:
                if target.endswith("/"):  # a directory target: non-empty, as the detector wants
                    path.mkdir(parents=True, exist_ok=True)
                    (path / ".keep").touch()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
            except OSError:  # a target that collides with another one's directory
                continue
        return {
            glob: _producers_of(match_artifact(root, glob), targets) if _inside(glob) else []
            for glob in globs
        }


def _inside(path: str) -> bool:
    """What: True for a relative path or glob that does not climb out with ``..``."""
    pure = PurePosixPath(path)
    return bool(path) and not pure.is_absolute() and ".." not in pure.parts


def _producers_of(matched: list[str], targets: dict[str, list[str]]) -> list[str]:
    """What: prompt ids whose target is a matched path, or lies under / above one."""
    ids: list[str] = []
    for target, prompt_ids in targets.items():
        t = target.rstrip("/")
        if any(m == t or m.startswith(f"{t}/") or t.startswith(f"{m}/") for m in matched):
            ids.extend(i for i in prompt_ids if i not in ids)
    return ids


def format_prompt_list(
    prompts: list[tuple[PromptTemplate, str]],
    max_prompts: int = 3,
    preview_chars: int | None = None,
) -> str:
    """Format a list of prompts for display in interactive mode.

    By default the full rendered prompt is shown so the user can see exactly
    what they are selecting. Pass ``preview_chars`` to truncate to a one-line
    preview instead.
    """
    if not prompts:
        return "No suggested prompts for this milestone."
    lines = ["Suggested prompts:"]
    for idx, (template, rendered) in enumerate(prompts[:max_prompts], start=1):
        title = template.title
        agent = f" [{template.agent_hint}]" if template.agent_hint else ""
        lines.append(f"\n  {idx}. {title}{agent}")
        if preview_chars:
            preview = " ".join(rendered.split())[:preview_chars]
            if len(rendered) > preview_chars:
                preview += "..."
            lines.append(f"     {preview}")
        else:
            for rendered_line in rendered.splitlines():
                lines.append(f"     {rendered_line}")
    if len(prompts) > max_prompts:
        lines.append(f"\n  ...and {len(prompts) - max_prompts} more. Use /prompts to browse.")
    lines.append("\n  Tip: type a number to run that prompt, or run /select to open a cursor menu.")
    return "\n".join(lines)
