"""Interactive slash-command handlers for milestone management."""

from __future__ import annotations

import functools
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, ParamSpec

from open_maestro.milestones import MilestoneStatus
from open_maestro.milestones.detector import MilestoneDetector
from open_maestro.milestones.models import Blocker, Milestone, MilestonePlan
from open_maestro.milestones.mutations import note_completion
from open_maestro.milestones.playbook import (
    PromptPlaybook,
    format_prompt_list,
    get_prompts_for_milestone,
    load_playbook,
)
from open_maestro.milestones.prompt_history import PromptHistoryStore
from open_maestro.milestones.store import MilestoneStore, PlanUnreadableError

_P = ParamSpec("_P")


def plan_unreadable_message(exc: PlanUnreadableError) -> str:
    """Why: MAE-228 review: a REPL command on an unreadable plan printed a
    traceback; the operator needs the reason and the way back.
    What: a short message naming the file, the YAML/validation detail and
    the restore path.
    Test: the message for PlanUnreadableError(path, "description missing")
    contains "milestone plan cannot be read" and "description missing".
    """
    return (
        f"The milestone plan cannot be read ({exc.path}): {exc.detail}\n"
        "Fix the file, or restore the last good plan with the console's "
        "'Restore last good plan' button (POST /api/milestones/restore)."
    )


def format_load_warnings(store: MilestoneStore) -> str:
    """Why: MAE-228 review: a plan served from the backup (or restored from
    it) must say so in the REPL, and only then (the goldens stay unchanged).
    What: one ``Warning: <warning>`` line per ``store.load_warnings`` entry,
    each newline-terminated; ``""`` when there are none.
    Test: a store with no warnings -> ""; ["plan_unreadable: x"] ->
    "Warning: plan_unreadable: x\n".
    """
    return "".join(f"Warning: {warning}\n" for warning in store.load_warnings)


def _plan_errors_as_message(fn: Callable[_P, str]) -> Callable[_P, str]:
    """Why/What: MAE-228 review: a slash command answers an unreadable plan
    (a failed load, or a save refused after a fallback load) with
    :func:`plan_unreadable_message` instead of raising.
    Test: /complete on a plan whose blocker lacks ``description`` returns the
    message and leaves the file unchanged.
    """

    @functools.wraps(fn)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> str:
        try:
            return fn(*args, **kwargs)
        except PlanUnreadableError as exc:
            return plan_unreadable_message(exc)

    return wrapper


def _single_prerequisite_ran(
    prereq_id: str,
    playbook: PromptPlaybook,
    milestone_id: str,
    epic_id: str,
    project_root: Path,
    prompt_history: PromptHistoryStore | None,
) -> bool:
    """Check one ``after`` id: run record in prompt history or artifact on disk."""
    if prompt_history is not None:
        history = prompt_history.load()
        if history.get(epic_id, milestone_id, prereq_id) is not None:
            return True
    referenced = next(
        (p for p in playbook.prompts_for(milestone_id) if p.id == prereq_id),
        None,
    )
    if referenced is None or not referenced.artifact_target:
        return True
    target = referenced.artifact_target
    for key, value in (("{date}", "*"), ("{epic_id}", epic_id or "*"), ("{epic_name}", "*")):
        target = target.replace(key, value)
    if list(project_root.glob(target)):
        return True
    return bool(list(project_root.rglob(target.lstrip("/"))))


def _prerequisite_prompt_ran(
    template: Any,
    playbook: PromptPlaybook,
    milestone_id: str,
    epic_id: str,
    project_root: Path,
    prompt_history: PromptHistoryStore | None,
) -> bool:
    """Check whether ``template.after`` is satisfied.

    A prompt counts as run when either a run record exists in the prompt
    history for (epic_id, milestone_id, after), or the referenced prompt's
    artifact_target file exists on disk under project_root (covering runs
    from before prompt history existed, same idea as
    ``PromptHistoryStore.backfill_from_artifacts``). When the referenced
    prompt has no artifact_target, there is nothing to check on disk, so it
    is treated as satisfied to avoid hiding prompts permanently.

    A single ``after`` id keeps those semantics. A list uses ANY semantics:
    the prompt ungates once at least one listed prerequisite has run — for
    prompts like the final adversarial review, whose real precondition is
    "some design artifact exists", not one specific prior step.
    """
    if not template.after:
        return True
    prerequisites = [template.after] if isinstance(template.after, str) else list(template.after)
    return any(
        _single_prerequisite_ran(
            prereq, playbook, milestone_id, epic_id, project_root, prompt_history
        )
        for prereq in prerequisites
    )


def next_milestone_target(plan: MilestonePlan) -> tuple[str, Milestone] | None:
    """Why: ``/next`` and the console's Launch screen (MAE-123) must focus on the
    same milestone, and the console must not create a plan to find it.
    What: (epic_id, milestone) of the first in-progress milestone by ``order``,
    else the first not-started one in epic then milestone order; None when
    every milestone is past. Pure: takes an already loaded plan.
    Test: a plan with one in-progress milestone returns it; all completed -> None.
    """
    current = [
        (epic.id, milestone)
        for epic in plan.epics
        for milestone in epic.milestones
        if milestone.status == MilestoneStatus.IN_PROGRESS
    ]
    if current:
        # If multiple milestones are in progress, use the first ordered one.
        return sorted(current, key=lambda x: x[1].order)[0]
    for epic in sorted(plan.epics, key=lambda e: e.order):
        for milestone in sorted(epic.milestones, key=lambda m: m.order):
            if milestone.status == MilestoneStatus.NOT_STARTED:
                return epic.id, milestone
    return None


def list_milestone_prompts(
    project_root: Path,
    plan: MilestonePlan,
    epic_id: str,
    milestone_id: str,
    prompt_history: PromptHistoryStore | None = None,
) -> list[tuple[Any, str, bool]]:
    """Why: the Launch screen shows gated prompts too, with what unlocks them
    (``/next`` hides them); it must read an already loaded plan, never create one.
    What: every (template, rendered text, after_satisfied) for the milestone,
    in playbook order, using the same ``after`` rule as ``/next``.
    Test: a prompt whose ``after`` never ran is listed with False.
    """
    prompts = get_prompts_for_milestone(project_root, milestone_id, plan=plan, epic_id=epic_id)
    playbook = load_playbook(project_root, plan=plan)
    return [
        (
            template,
            rendered,
            _prerequisite_prompt_ran(
                template, playbook, milestone_id, epic_id, project_root, prompt_history
            ),
        )
        for template, rendered in prompts
    ]


def get_current_or_next_milestone_prompts(
    project_path: Path,
    project_root: Path | None = None,
    prompt_history: PromptHistoryStore | None = None,
) -> tuple[list[tuple[Any, str]], str | None, str | None]:
    """Return prompts for the milestone /next would focus on, plus epic/milestone IDs.

    This is used by interactive mode to let users select a suggested prompt by
    number after running /next.

    Prompts whose template has ``after`` set are hidden until the referenced
    prompt has effectively run: either a run record exists in the prompt
    history, or the referenced prompt's artifact file exists on disk. Gating
    behavior when the new params are left as None (backwards compatible):
    ``project_root`` defaults to ``project_path``, and a ``None``
    ``prompt_history`` simply skips the run-record check, falling back to
    artifact-file existence alone.
    """
    store = MilestoneStore(project_path)
    plan = store.load()

    target = next_milestone_target(plan)
    if target is None:
        return [], None, None

    epic_id, milestone = target
    prompts = get_prompts_for_milestone(project_path, milestone.id, plan=plan, epic_id=epic_id)
    playbook = load_playbook(project_path, plan=plan)
    root = project_root if project_root is not None else project_path
    prompts = [
        pair
        for pair in prompts
        if _prerequisite_prompt_ran(pair[0], playbook, milestone.id, epic_id, root, prompt_history)
    ]
    return prompts, epic_id, milestone.id


def _resolve_milestone(plan: MilestonePlan, ref: str) -> tuple[str, Milestone] | None:
    """Resolve a milestone reference: ``epic_id/milestone_id`` or just ``milestone_id``."""
    if "/" in ref:
        epic_id, milestone_id = ref.split("/", 1)
        milestone = plan.get_milestone(epic_id, milestone_id)
        if milestone is not None:
            return epic_id, milestone
        return None

    found = plan.find_milestone(ref)
    if found is not None:
        return found[0].id, found[1]
    return None


#: Public name for the console's ``GET /api/prompts?milestone=`` (MAE-123).
resolve_milestone_ref = _resolve_milestone


def _format_missing(milestone: Milestone, suggestion: Any) -> str:
    """List missing required artifacts for a milestone."""
    if not suggestion or not suggestion.missing_required:
        return ""
    return "\nMissing required artifacts:\n" + "\n".join(
        f"  - {m}" for m in suggestion.missing_required
    )


def gate_advisory(project_path: Path) -> str:
    """Non-blocking advisories for in-progress milestones.

    Why: surface the review-gate state *and* the diagram decision-in-graph
    smell (#4) in the same non-blocking advisory block, so an agent sees both
    without either blocking milestone exit.
    What: concatenates the blueprint review-gate advisory with the diagram
    linter advisory (``docs/diagrams/*.md``); either may be empty.
    Test: a project with a passing gate but a parked-node diagram returns a
    string naming the diagram; a fully clean project returns ``""``.
    """
    from open_maestro.review.blueprint import gate_advisory as _advisory
    from open_maestro.review.diagram_lint import diagram_advisory as _diagram

    return _advisory(project_path) + _diagram(project_path)


@_plan_errors_as_message
def handle_next_command(project_path: Path, include_prompts: bool = True) -> str:
    """Suggest the next concrete action based on milestone state.

    Args:
        include_prompts: When False, only the milestone context is returned.
            The caller is responsible for presenting the prompts (e.g. via TUI).
    """
    store = MilestoneStore(project_path)
    plan = store.load()

    current: list[tuple[str, Milestone]] = []
    for epic in plan.epics:
        for milestone in epic.milestones:
            if milestone.status == MilestoneStatus.IN_PROGRESS:
                current.append((epic.id, milestone))

    detector = MilestoneDetector(project_path)
    suggestions = {(s.epic_id, s.milestone_id): s for s in detector.detect(plan)}

    if current:
        lines = ["Current milestones in progress:"]
        for epic_id, milestone in sorted(current, key=lambda x: x[1].order):
            lines.append(f"\n## {milestone.name} ({epic_id})")
            lines.append("Exit criteria:")
            for criterion in milestone.exit_criteria:
                lines.append(f"  - {criterion}")
            missing = _format_missing(milestone, suggestions.get((epic_id, milestone.id)))
            if missing:
                lines.append(missing)
            advisory = gate_advisory(project_path)
            if advisory:
                lines.append(advisory)
            if not include_prompts:
                continue
            prompt_pairs = get_prompts_for_milestone(
                project_path, milestone.id, plan=plan, epic_id=epic_id
            )
            if prompt_pairs:
                lines.append("")
                lines.append(format_prompt_list(prompt_pairs, max_prompts=3))
        return "\n".join(lines)

    next_item: tuple[str, Milestone] | None = None
    for epic in sorted(plan.epics, key=lambda e: e.order):
        for milestone in sorted(epic.milestones, key=lambda m: m.order):
            if milestone.status == MilestoneStatus.NOT_STARTED:
                next_item = (epic.id, milestone)
                break
        if next_item is not None:
            break

    if next_item is None:
        return "No remaining milestones. Project appears complete."

    epic_id, next_milestone = next_item
    lines = [
        f"Next milestone: {next_milestone.name} ({epic_id})",
        "",
        "Exit criteria:",
    ]
    for criterion in next_milestone.exit_criteria:
        lines.append(f"  - {criterion}")

    if include_prompts:
        prompt_pairs = get_prompts_for_milestone(
            project_path, next_milestone.id, plan=plan, epic_id=epic_id
        )
        if prompt_pairs:
            lines.append("")
            lines.append(format_prompt_list(prompt_pairs, max_prompts=3))
    return "\n".join(lines)


@_plan_errors_as_message
def handle_complete_command(project_path: Path, args: list[str]) -> str:
    """Mark a milestone as completed (with optional force override)."""
    if not args:
        return (
            "Usage: /complete <epic-id>/<milestone-id> [--force <reason>] "
            "or /complete <milestone-id> [--force <reason>]"
        )

    ref = args[0]
    force = "--force" in args[1:]
    # MAE-242/AC2: words after the ref (other than --force) are the force reason.
    reason = " ".join(a for a in args[1:] if a != "--force") if force else ""

    store = MilestoneStore(project_path)
    plan = store.load()
    resolved = _resolve_milestone(plan, ref)
    if resolved is None:
        return f"Unknown milestone '{ref}'. Type /milestones to see IDs."

    epic_id, milestone = resolved
    if force and not reason.strip():
        return (
            "--force needs a reason, recorded on the plan (MAE-242): "
            f"/complete {epic_id}/{milestone.id} --force <reason>"
        )
    detector = MilestoneDetector(project_path)
    suggestions = {(s.epic_id, s.milestone_id): s for s in detector.detect(plan)}
    suggestion = suggestions.get((epic_id, milestone.id))

    if not force and suggestion and suggestion.suggested_status != MilestoneStatus.COMPLETED:
        missing = ", ".join(suggestion.missing_required) or "some required artifacts"
        return (
            f"Not all required artifacts are detected for '{milestone.name}' in {epic_id}.\n"
            f"Missing: {missing}\n"
            f"Run `/complete {epic_id}/{milestone.id} --force <reason>` to mark it complete anyway."
        )

    if not force:
        from open_maestro.review.blueprint import milestone_review_problems

        review_problems = milestone_review_problems(project_path, milestone)
        if review_problems:
            listed = "\n".join(f"  - {p}" for p in review_problems)
            return (
                f"Adversarial review gate not passed for '{milestone.name}' in {epic_id}.\n"
                "The design artifacts below have no passing audit on their current bytes:\n"
                f"{listed}\n"
                f"Run `maestro --review <doc>` (then `/complete ... --force <reason>` to override)."
            )

    recorded = _mark_completed(milestone, reason)
    store.update(plan)
    return f"Marked '{milestone.name}' in {epic_id} as completed." + "".join(
        f"\nRecorded: {text}" for text in recorded
    )


def _mark_completed(milestone: Milestone, reason: str = "") -> list[str]:
    """Why: MAE-275/AC4: the REPL records a completion exactly as the console
    and the MCP server do. What: status completed, today's dates, and the
    ``mutations.note_completion`` notes (returned) on a fresh completion.
    Test: tests/test_milestones.py::TestExitCriteriaMet REPL case."""
    was_completed = milestone.status == MilestoneStatus.COMPLETED
    milestone.status = MilestoneStatus.COMPLETED
    milestone.completed_at = date.today()
    if milestone.started_at is None:
        milestone.started_at = milestone.completed_at
    if was_completed:
        return []
    return note_completion(milestone, milestone.completed_at.isoformat(), reason)


@_plan_errors_as_message
def handle_blocker_command(project_path: Path, args: list[str]) -> str:
    """Record a blocker against a milestone."""
    if len(args) < 2:
        return (
            "Usage: /blocker <epic-id>/<milestone-id> <reason> or /blocker <milestone-id> <reason>"
        )

    ref = args[0]
    reason = " ".join(args[1:])

    store = MilestoneStore(project_path)
    plan = store.load()
    resolved = _resolve_milestone(plan, ref)
    if resolved is None:
        return f"Unknown milestone '{ref}'. Type /milestones to see IDs."

    epic_id, milestone = resolved
    milestone.status = MilestoneStatus.BLOCKED
    milestone.blockers.append(
        Blocker(description=reason, epic_id=epic_id, milestone_id=milestone.id)
    )
    store.update(plan)
    return f"Recorded blocker on '{milestone.name}' in {epic_id}: {reason}"


@_plan_errors_as_message
def handle_track_command(project_path: Path, args: list[str]) -> str:
    """Update the status of a milestone inside an epic.

    This command previously updated a legacy ``Track`` inside a milestone. The
    taxonomy has changed: milestones now live inside epics, so this command
    updates a milestone status directly.
    """
    if len(args) < 2:
        return (
            "Usage: /track <epic-id>/<milestone-id> <status>\n"
            "Statuses: not_started, in_progress, blocked, completed, skipped"
        )

    ref = args[0]
    status_str = args[1]
    try:
        status = MilestoneStatus(status_str)
    except ValueError:
        return (
            f"Invalid status '{status_str}'. "
            "Use one of: not_started, in_progress, blocked, completed, skipped"
        )

    store = MilestoneStore(project_path)
    plan = store.load()
    resolved = _resolve_milestone(plan, ref)
    if resolved is None:
        return f"Unknown milestone '{ref}'. Type /milestones to see IDs."

    epic_id, milestone = resolved
    if status == MilestoneStatus.COMPLETED:
        _mark_completed(milestone)
    milestone.status = status
    if status == MilestoneStatus.IN_PROGRESS and milestone.started_at is None:
        milestone.started_at = date.today()
    store.update(plan)
    return f"Updated milestone '{milestone.name}' in {epic_id} to {status.value}."


@_plan_errors_as_message
def handle_prompts_command(project_path: Path, args: list[str]) -> str:
    """List all playbook prompts for a milestone.

    Usage: /prompts <milestone-id> [epic-id]
    """
    if not args:
        return "Usage: /prompts <milestone-id> [epic-id]"

    milestone_id = args[0]
    epic_id = args[1] if len(args) > 1 else None

    store = MilestoneStore(project_path)
    plan = store.load()

    prompt_pairs = get_prompts_for_milestone(project_path, milestone_id, plan=plan, epic_id=epic_id)
    if not prompt_pairs:
        return f"No prompts found for milestone '{milestone_id}'."

    lines = [f"Prompts for '{milestone_id}':"]
    for idx, (template, rendered) in enumerate(prompt_pairs, start=1):
        agent = f" [{template.agent_hint}]" if template.agent_hint else ""
        tags = f" ({', '.join(template.tags)})" if template.tags else ""
        lines.append(f"\n{idx}. {template.title}{agent}{tags}")
        lines.append(rendered)
    return "\n".join(lines)


def advance_milestone_on_prompt(
    project_path: Path,
    epic_id: str,
    milestone_id: str,
    *,
    auto_populate: bool = True,
) -> str | None:
    """Advance a milestone to in_progress after one of its prompts ran.

    Returns a human-readable message if the milestone was updated, or None if
    no change was needed. ``auto_populate`` is passed to
    :meth:`MilestoneStore.update` (False for console turns, MAE-205).
    """
    store = MilestoneStore(project_path)
    plan = store.load()
    milestone = plan.get_milestone(epic_id, milestone_id)
    if milestone is None:
        return None

    if milestone.status == MilestoneStatus.COMPLETED:
        return None
    if milestone.status == MilestoneStatus.IN_PROGRESS:
        return None

    milestone.status = MilestoneStatus.IN_PROGRESS
    if milestone.started_at is None:
        milestone.started_at = date.today()

    epic = plan.get_epic(epic_id)
    if epic is not None and epic.status not in (
        MilestoneStatus.IN_PROGRESS,
        MilestoneStatus.COMPLETED,
    ):
        epic.status = MilestoneStatus.IN_PROGRESS

    store.update(plan, auto_populate=auto_populate)
    return f"Updated milestone '{milestone.name}' in {epic_id} to in_progress."


def format_prompt_context(project_path: Path) -> str:
    """Return a concise milestone context string for agent prompts."""
    try:
        store = MilestoneStore(project_path)
        if not store.exists():
            return ""
        plan = store.load()
    except Exception:
        return ""

    current: list[tuple[str, Milestone]] = []
    for epic in plan.epics:
        for milestone in epic.milestones:
            if milestone.status == MilestoneStatus.IN_PROGRESS:
                current.append((epic.id, milestone))

    if not current:
        return ""

    lines = [
        "",
        "## Project milestone context",
        "Note: epic and milestone names below are delivery-process labels "
        "tracked in `.open-maestro/milestones.yaml` — they name the workflow "
        "stage, not the subject of your task. The deliverable concerns the "
        "project's own product, codebase, or business domain; never describe "
        "or design the milestone-tracking tooling itself.",
        f"Overall completion: {plan.summary.overall_completion}%",
        "Current milestone(s):",
    ]
    for epic_id, milestone in sorted(current, key=lambda x: x[1].order):
        lines.append(f"- {milestone.name} ({epic_id}, {milestone.completion()}% complete)")
        if milestone.exit_criteria:
            lines.append("  Exit criteria:")
            for criterion in milestone.exit_criteria:
                lines.append(f"    - {criterion}")

    if plan.summary.active_blockers:
        lines.append("Active blockers:")
        for blocker in plan.summary.active_blockers:
            lines.append(f"  - [{blocker.epic_id}/{blocker.milestone_id}] {blocker.description}")

    lines.append(
        "Produce artifacts appropriate for the current milestone and place them "
        "in the standard project subfolders."
    )
    return "\n".join(lines)


@_plan_errors_as_message
def handle_add_epic_command(project_path: Path, args: list[str]) -> str:
    """Add a work epic from the REPL: ``/add-epic <epic-id> <name> [--order N]``.

    Why: REPL parity with the MCP ``add_epic`` tool, so operators need not
    hand-edit ``milestones.yaml`` to add phase epics.
    What: parses args and calls the drift-guarded ``mutations.add_epic``;
    returns a one-line result or the validation error message.
    Test: ``/add-epic e1-x Console MVP`` on a default plan adds ``e1-x`` at
    order 2; repeating it returns "already exists".
    """
    from open_maestro.milestones import mutations

    usage = "Usage: /add-epic <epic-id> <name> [--order N]"
    order: int | None = None
    if "--order" in args:
        idx = args.index("--order")
        try:
            order = int(args[idx + 1])
        except (IndexError, ValueError):
            return usage
        args = args[:idx] + args[idx + 2 :]
    if len(args) < 2:
        return usage
    try:
        session = mutations.open_session(project_path)
        result = mutations.add_epic(session, args[0], " ".join(args[1:]), order=order)
        mutations.commit(session)
    except (mutations.NoPlanError, mutations.DriftError, mutations.InvalidEpicError) as exc:
        return str(exc)
    return (
        f"Added epic '{result['name']}' ({result['epic']}) at order {result['order']} "
        f"with {len(result['milestones'])} milestones."
    )
