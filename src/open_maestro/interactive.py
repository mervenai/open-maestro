"""Interactive / chat mode for Open Maestro.

Loads the project context once and then loops on user input, maintaining
conversation history and a single session across turns.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from open_maestro.agents.loader import AgentLoader
from open_maestro.agents.registry import AgentRegistry
from open_maestro.awaiting_input import (
    DEFER,
    AwaitingInputBatch,
    normalize_answer,
    parse_bulk_answers,
)
from open_maestro.config.models import models_yaml_warning
from open_maestro.context.budget import ContextBudget
from open_maestro.events.bus import EventBus
from open_maestro.events.progress import InteractiveProgressHandler, ProgressIndicator
from open_maestro.events.stream import StreamingHandler
from open_maestro.mcp.config import load_mcp_config
from open_maestro.memory import MemoryClient, create_memory_client
from open_maestro.milestones import (
    DashboardPublishHistoryStore,
    MilestoneDetector,
    MilestoneStatus,
    MilestoneStore,
    PromptHistoryStore,
    format_run_indicator,
    get_current_or_next_milestone_prompts,
    get_prompts_for_milestone,
    handle_add_epic_command,
    handle_blocker_command,
    handle_complete_command,
    handle_next_command,
    handle_prompts_command,
    handle_track_command,
)
from open_maestro.milestones.commands import format_load_warnings, plan_unreadable_message
from open_maestro.milestones.models import MilestonePlan
from open_maestro.milestones.store import PlanUnreadableError
from open_maestro.monitor.live import Monitor
from open_maestro.orchestrator.gate_hook import CriticGateHook, fail_closed_hook
from open_maestro.runtime.base import AgentResult
from open_maestro.runtime.factory import (
    create_runtime,
    runtime_for_model,
)
from open_maestro.search.vector_client import VectorSearchClient
from open_maestro.session.store import SessionRecord, SessionStore
from open_maestro.sources.config import SourceRegistry
from open_maestro.sources.sync import sync_source
from open_maestro.todos.commands import handle_todo_command
from open_maestro.turns.models import (
    ConversationState,
    TUICancelled,
    TurnOutcome,
    TurnRequest,
    TurnSettings,
)
from open_maestro.turns.prompting import (  # noqa: F401 - re-exported for callers/tests
    _assemble_prompt,
    _handoff_excerpt,
    _is_execution_follow_up,
    _looks_like_decision,
    _turn_includes_history,
    _warn_if_artifact_missing,
)
from open_maestro.turns.service import TurnCall, TurnService
from open_maestro.turns.terminal_io import TerminalIO, _add_escape_binding

logger = logging.getLogger(__name__)

try:
    import readline
except ImportError:  # pragma: no cover
    readline = None  # type: ignore[assignment]

_HISTORY_FILE = Path.home() / ".open-maestro" / "interactive_history"


def _repl_gate_hook(
    args: Any,
    indicator: ProgressIndicator | None = None,
    bus: EventBus | None = None,
) -> CriticGateHook | None:
    """Why: DN-e2-3: the REPL never prompts at a critic gate (a questionary
    prompt would fight the spinner and the Esc-Esc reader), yet
    ``--critic-blocking`` must stop the chain before more code is written.
    What: with the flag set, ``fail_closed_hook`` whose notice is printed
    through the spinner (``indicator.print_line``; stderr without one) and
    emitted as a warning ``notice`` on ``bus`` (the run record keeps it);
    without the flag None (no hook: the golden's path).
    Test: tests/test_turn_service.py::test_repl_gate_hook_is_fail_closed_only_with_the_flag.
    """
    if not getattr(args, "critic_blocking", False):
        return None

    async def notify(message: str) -> None:
        if indicator is not None:
            await indicator.print_line(message)
        else:
            print(message, file=sys.stderr)
        if bus is not None:
            await bus.emit("notice", {"level": "warning", "message": message})

    return fail_closed_hook(notify)


def _setup_readline() -> None:
    """Enable line editing and history for the non-TTY input fallback.

    In TTY mode input goes through prompt_toolkit (which keeps its own
    persistent history), so GNU readline must stay untouched — writing its
    empty in-memory history at exit would truncate that file.
    """
    if readline is None or sys.stdin.isatty():
        return
    try:
        if _HISTORY_FILE.exists():
            readline.read_history_file(str(_HISTORY_FILE))
    except Exception as exc:
        logger.debug("Failed to load interactive history: %s", exc)
    try:
        readline.set_history_length(1000)
    except Exception:
        pass


def _save_readline_history() -> None:
    """Persist interactive command history for the next session.

    Only used by the non-TTY fallback; the TTY path saves via
    prompt_toolkit's FileHistory on every accepted prompt.
    """
    if readline is None or sys.stdin.isatty():
        return
    try:
        _HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        readline.write_history_file(str(_HISTORY_FILE))
    except Exception as exc:
        logger.debug("Failed to save interactive history: %s", exc)


@dataclass
class InteractiveState(ConversationState):
    """Mutable state for an interactive Maestro session.

    The conversation fields a turn advances live on ``ConversationState``
    (MAE-110); the rest are REPL toggles and prompt-picker state.
    """

    agent_id: str | None = None
    model: str | None = None
    show_plan_next: bool = False
    dry_run_next: bool = False
    reasoning: bool = False
    fast: bool = False
    chain: bool = True
    swarm: bool = True
    prefer_local: bool = False
    # Prompts most recently shown by /next or /prompts, available for selection
    # by typing their number (1-indexed). Each tuple is (prompt_id, title, rendered_text).
    suggested_prompts: list[tuple[str, str, str]] = field(default_factory=list)
    # Prompts queued by /select for execution in subsequent turns.
    # Each tuple is (prompt_id, rendered_text, edited, title, read_only).
    pending_prompts: list[tuple[str, str, bool, str, bool]] = field(default_factory=list)
    # read_only flags by prompt_id for the most recently suggested prompts,
    # so queued playbook turns can forbid mutating code repos (MSTRO-109).
    suggested_prompt_read_only: dict[str, bool] = field(default_factory=dict)


def _banner(
    session_id: str | None = None,
    publish_line: str | None = None,
) -> str:
    session_line = f"[session: {session_id}]\n" if session_id else ""
    publish_section = f"{publish_line}\n" if publish_line else ""
    return (
        "Open Maestro interactive mode\n"
        + session_line
        + publish_section
        + "Type a task and press Enter (Ctrl+J or Option+Enter for a new line, Ctrl+C to cancel).\n"
        + "Arrows move within a multi-line draft and recall history at its edges. Commands:\n"
        "  /agent <id>       pin an agent for the next turn(s)\n"
        "  /model <model>    override the model for the next turn(s)\n"
        "  /plan             show the execution plan for the next prompt only\n"
        "  /dry              dry-run the next prompt only\n"
        "  /milestones       show project milestone progress\n"
        "  /status, /where   where you left off: milestones, recent activity, handoff\n"
        "  /next             suggest the next milestone action\n"
        "  /previous         revisit a completed or in-progress milestone\n"
        "  /select           open a TUI to select and edit suggested prompts\n"
        "  /prompts <milestone> [epic]  list playbook prompts for a milestone\n"
        "  /complete <id>    mark a milestone complete (add --force <reason> to override)\n"
        "  /blocker <id> <reason>  record a milestone blocker\n"
        "  /track <id> <status>    update a milestone status inside an epic\n"
        "  /remember <text>  store a key decision or finding to project memory\n"
        "  /memory <query>   recall relevant memories from project memory\n"
        "  /todo ...         manage project todos (add/list/done/block/delete/clear)\n"
        "  /reasoning        toggle reasoning preference\n"
        "  /fast             toggle fast/cheap preference\n"
        "  /local            prefer local models; ask before escalating to frontier\n"
        "  /chain            toggle multi-agent chain mode (default: on)\n"
        "  /swarm            toggle parallel swarm mode inside chain mode (default: on)\n"
        "  /reset            clear conversation history\n"
        "  /help             show this message\n"
        "  /exit, /quit      leave interactive mode\n"
        "\nProject memory is enabled by default in interactive mode."
    )


def _restore_latest_session(state: InteractiveState, store: SessionStore) -> SessionRecord | None:
    """Restore the most recent project session into *state* (MSTRO-111).

    The backend session id otherwise lives only in memory, so restarting
    maestro between turns silently dropped continuity — a follow-up like
    "proceed from the last session" started a fresh backend session with no
    transcript.  Returns the restored record, or None when there is nothing
    to restore.
    """
    try:
        recent = store.list_recent(limit=1)
    except Exception as exc:
        logger.warning("Failed to list recent sessions: %s", exc)
        return None
    if not recent:
        return None
    record = recent[0]
    state.prior_turn_output = record.last_output
    if record.metadata.get("orchestration"):
        # MAE-203: a chain/swarm record holds a step's session, not the
        # conversation's; resuming it fails ("No conversation found").
        return record
    state.session_id = record.session_id
    state.session_runtime = record.runtime_name
    return record


def _strip_plan_prefix(user_input: str, state: InteractiveState) -> str | None:
    """Handle one-line "/plan <prompt>" and "/dry <prompt>" forms.

    Arms the corresponding flag and returns the remainder to process as the
    prompt this turn. Returns None when the input doesn't start with one of
    those prefixes (including a bare "/plan" with no text, which stays a
    next-turn flag).
    """
    text = user_input.strip()
    for prefix, attr in (("/plan", "show_plan_next"), ("/dry", "dry_run_next")):
        if text[: len(prefix)].lower() != prefix:
            continue
        if len(text) > len(prefix) and not text[len(prefix)].isspace():
            continue  # e.g. "/planx" — not this command
        remainder = text[len(prefix) :].strip()
        if not remainder:
            return None  # bare "/plan": let _handle_command acknowledge it
        setattr(state, attr, True)
        return remainder
    return None


async def _handle_command(
    raw: str,
    state: InteractiveState,
    registry: AgentRegistry,
    memory: MemoryClient | None,
) -> str | None:
    """Parse a slash command and update state.

    Returns a message to print, or None if the input should be processed as a
    normal prompt. One-line forms "/plan <prompt>" and "/dry <prompt>" are
    handled by the loop via _strip_plan_prefix before this is called.
    """
    raw = raw.strip()
    if not raw.startswith("/"):
        return None

    parts = shlex.split(raw[1:])
    if not parts:
        return None

    cmd = parts[0].lower()
    args = parts[1:]

    if cmd in ("exit", "quit"):
        return "__EXIT__"

    if cmd == "help":
        return _banner()

    if cmd == "reset":
        state.history.clear()
        state.session_id = None
        return "Conversation history and session cleared."

    if cmd == "plan":
        state.show_plan_next = True
        return "Next response will show the execution plan."

    if cmd == "dry":
        state.dry_run_next = True
        return "Next response will be a dry run."

    if cmd == "reasoning":
        state.reasoning = not state.reasoning
        return f"Reasoning preference: {'on' if state.reasoning else 'off'}."

    if cmd == "fast":
        state.fast = not state.fast
        return f"Fast/cheap preference: {'on' if state.fast else 'off'}."

    if cmd == "local":
        state.prefer_local = not state.prefer_local
        return f"Local preference: {'on' if state.prefer_local else 'off'}." + (
            " Maestro will ask before escalating to a frontier model." if state.prefer_local else ""
        )

    if cmd == "chain":
        state.chain = not state.chain
        return f"Multi-agent chain mode: {'on' if state.chain else 'off'}."

    if cmd == "swarm":
        state.swarm = not state.swarm
        return f"Parallel swarm mode: {'on' if state.swarm else 'off'}."

    if cmd == "agent":
        if not args:
            available = ", ".join(sorted(a.id for a in registry.list()))
            return f"Usage: /agent <id>. Available agents: {available}"
        agent_id = args[0]
        try:
            found = registry.get(agent_id)
        except KeyError:
            found = None
        if found is None:
            available = ", ".join(sorted(a.id for a in registry.list()))
            return f"Unknown agent '{agent_id}'. Available: {available}"
        state.agent_id = agent_id
        return f"Agent pinned to '{agent_id}' for this session."

    if cmd == "model":
        if not args:
            return "Usage: /model <model-alias>"
        state.model = args[0]
        rt = runtime_for_model(state.model)
        if rt:
            return f"Model override set to '{state.model}' (runtime {rt}) for this session."
        return f"Model override set to '{state.model}' for this session."

    if cmd == "remember":
        if not args:
            return "Usage: /remember <key decision or finding>"
        if memory is None:
            return "Memory is not available (no memory backend installed)."
        note = " ".join(args)
        try:
            await memory.store(
                note,
                memory_type="decision",
                metadata={"source": "interactive", "turn": state.turn},
            )
            return "Stored to project memory."
        except Exception as exc:
            logger.debug("Failed to store memory: %s", exc)
            return "Memory storage failed (run with --verbose for details)."

    if cmd == "memory":
        if memory is None:
            return "Memory is not available (no memory backend installed)."
        query = (
            " ".join(args)
            if args
            else " ".join(turn["content"] for turn in state.history[-6:] if turn["role"] == "user")
        )
        try:
            memories = await memory.recall(query)
        except Exception as exc:
            logger.debug("Failed to recall memory: %s", exc)
            return "Memory recall failed (run with --verbose for details)."
        if not memories:
            return "No relevant memories found."
        return "Relevant memories:\n" + "\n".join(f"  - {m}" for m in memories)

    if cmd == "milestones":
        return _handle_milestones_command(Path.cwd())

    if cmd in ("status", "where"):
        return _handle_status_command(Path.cwd())

    if cmd == "next":
        project_root = Path.cwd()
        prompts, epic_id, milestone_id = get_current_or_next_milestone_prompts(
            project_root,
            project_root=project_root,
            prompt_history=PromptHistoryStore(project_root),
        )
        state.current_epic_id = epic_id
        state.current_milestone_id = milestone_id
        state.suggested_prompts = [(t.id, t.title, rendered) for t, rendered in prompts]
        state.suggested_prompt_read_only = {t.id: t.read_only for t, _ in prompts}
        # Show milestone context without the prompt list; the TUI will present
        # the prompts and let the user pick, edit, or skip them in one step.
        info = handle_next_command(Path.cwd(), include_prompts=False)
        print(info)
        if not state.suggested_prompts:
            return "No suggested prompts for this milestone."
        history_store = PromptHistoryStore(Path.cwd())
        history_store.backfill_from_artifacts()
        run_history = history_store.load()
        try:
            selected = await _select_prompts_tui(
                state.suggested_prompts,
                run_history=run_history,
                epic_id=epic_id,
                milestone_id=milestone_id,
            )
        except TUICancelled:
            state.suggested_prompts = []
            state.pending_prompts = []
            return "Cancelled."
        state.suggested_prompts = []
        if not selected:
            return "No prompts selected."
        pending: list[tuple[str, str, bool, str, bool]] = []
        for prompt_id, title, rendered in selected:
            try:
                action = await _prompt_action_tui(title)
            except TUICancelled:
                state.pending_prompts = []
                return "Cancelled."
            if action == "skip":
                continue
            edited = False
            if action == "edit":
                try:
                    rendered = await _edit_prompt_tui(rendered)
                    edited = True
                except TUICancelled:
                    state.pending_prompts = []
                    return "Cancelled."
            text = rendered.strip()
            if text:
                pending.append(
                    (
                        prompt_id,
                        text,
                        edited,
                        title,
                        state.suggested_prompt_read_only.get(prompt_id, False),
                    )
                )
        if not pending:
            return "No prompts selected for execution."
        state.pending_prompts = pending
        return f"Selected prompt: {selected[0][1]}"

    if cmd == "previous":
        store = MilestoneStore(Path.cwd())
        plan = store.load()
        candidates: list[tuple[str, Any]] = []
        for epic in sorted(plan.epics, key=lambda e: e.order):
            for milestone in sorted(epic.milestones, key=lambda m: m.order):
                if milestone.status in (
                    MilestoneStatus.COMPLETED,
                    MilestoneStatus.IN_PROGRESS,
                ):
                    candidates.append((epic.id, milestone))
        if not candidates:
            return "No completed or in-progress milestones to revisit."

        try:
            epic_id, milestone = await _select_previous_milestone_tui(candidates)
        except TUICancelled:
            return "Cancelled."

        prompts = get_prompts_for_milestone(Path.cwd(), milestone.id, plan=plan, epic_id=epic_id)
        if not prompts:
            return f"No prompts available for '{milestone.name}' in {epic_id}."

        state.current_epic_id = epic_id
        state.current_milestone_id = milestone.id
        state.suggested_prompts = [
            (template.id, template.title, rendered) for template, rendered in prompts
        ]
        state.suggested_prompt_read_only = {
            template.id: template.read_only for template, _ in prompts
        }
        history_store = PromptHistoryStore(Path.cwd())
        history_store.backfill_from_artifacts()
        run_history = history_store.load()
        try:
            selected = await _select_prompts_tui(
                state.suggested_prompts,
                run_history=run_history,
                epic_id=epic_id,
                milestone_id=milestone.id,
            )
        except TUICancelled:
            state.suggested_prompts = []
            state.pending_prompts = []
            return "Cancelled."
        state.suggested_prompts = []
        if not selected:
            return "No prompts selected."

        pending: list[tuple[str, str, bool, str, bool]] = []
        for prompt_id, title, rendered in selected:
            try:
                action = await _prompt_action_tui(title)
            except TUICancelled:
                state.pending_prompts = []
                return "Cancelled."
            if action == "skip":
                continue
            edited = False
            if action == "edit":
                try:
                    rendered = await _edit_prompt_tui(rendered)
                    edited = True
                except TUICancelled:
                    state.pending_prompts = []
                    return "Cancelled."
            text = rendered.strip()
            if text:
                pending.append(
                    (
                        prompt_id,
                        text,
                        edited,
                        title,
                        state.suggested_prompt_read_only.get(prompt_id, False),
                    )
                )
        if not pending:
            return "No prompts selected for execution."
        state.pending_prompts = pending
        return f"Selected prompt: {selected[0][1]}"

    if cmd == "prompts":
        result = handle_prompts_command(Path.cwd(), args)
        if args:
            milestone_id = args[0]
            epic_id = args[1] if len(args) > 1 else None
            state.current_epic_id = epic_id
            state.current_milestone_id = milestone_id
            store = MilestoneStore(Path.cwd())
            plan = store.load()
            prompts = get_prompts_for_milestone(
                Path.cwd(), milestone_id, plan=plan, epic_id=epic_id
            )
            state.suggested_prompts = [(t.id, t.title, rendered) for t, rendered in prompts]
            state.suggested_prompt_read_only = {t.id: t.read_only for t, _ in prompts}
        return result

    if cmd == "select":
        if not state.suggested_prompts:
            return "No suggested prompts to select. Run /next or /prompts first."
        # Run questionary asynchronously so it does not start a nested event loop.
        history_store = PromptHistoryStore(Path.cwd())
        history_store.backfill_from_artifacts()
        run_history = history_store.load()
        try:
            selected = await _select_prompts_tui(
                state.suggested_prompts,
                run_history=run_history,
                epic_id=state.current_epic_id,
                milestone_id=state.current_milestone_id,
            )
        except TUICancelled:
            state.suggested_prompts = []
            state.pending_prompts = []
            return "Cancelled."
        if not selected:
            return "No prompts selected."
        # For each selected prompt, ask execute/edit/skip and queue for execution.
        pending: list[tuple[str, str, bool, str, bool]] = []
        for prompt_id, title, rendered in selected:
            try:
                action = await _prompt_action_tui(title)
            except TUICancelled:
                state.suggested_prompts = []
                state.pending_prompts = []
                return "Cancelled."
            if action == "skip":
                continue
            edited = False
            if action == "edit":
                try:
                    rendered = await _edit_prompt_tui(rendered)
                    edited = True
                except TUICancelled:
                    state.suggested_prompts = []
                    state.pending_prompts = []
                    return "Cancelled."
            text = rendered.strip()
            if text:
                pending.append(
                    (
                        prompt_id,
                        text,
                        edited,
                        title,
                        state.suggested_prompt_read_only.get(prompt_id, False),
                    )
                )
        state.suggested_prompts = []
        if not pending:
            return "No prompts selected for execution."
        state.pending_prompts = pending
        return f"Selected prompt: {selected[0][1]}"

    if cmd == "complete":
        return handle_complete_command(Path.cwd(), args)

    if cmd == "blocker":
        return handle_blocker_command(Path.cwd(), args)

    if cmd == "track":
        return handle_track_command(Path.cwd(), args)

    if cmd == "add-epic":
        return handle_add_epic_command(Path.cwd(), args)

    if cmd == "todo":
        return handle_todo_command(Path.cwd(), args)

    return f"Unknown command '/{cmd}'. Type /help for available commands."


async def _ask_awaiting_questions(
    batch: AwaitingInputBatch,
    read_line: Any = None,
) -> dict[str, str] | None:
    """Collect the lead's rulings on an agent's awaiting-input questions.

    Three ways to answer: one-by-one, a bulk paste (``Q1: a; 3: defer``), or
    decline all. Returns {question_id: answer-or-DEFER}; None when the lead
    postpones (the marker stays in place and nothing is sent back). The
    ``read_line`` callable is injectable for tests.
    """
    if read_line is None:
        read_line = _read_line

    def _recap() -> None:
        print(
            f"\n[maestro] AGENT AWAITING INPUT — {len(batch.questions)} question(s)"
            + (f" from {batch.source}:" if batch.source else ":")
        )
        for idx, question in enumerate(batch.questions, 1):
            detail = f" ({question.id}, {question.audience})"
            print(f"  {idx}{detail} {question.question}")
            if question.recommendation:
                extra = f" | blocks: {question.blocks}" if question.blocks else ""
                print(f"      rec: {question.recommendation}{extra}")

    def _summary(answers: dict[str, str]) -> None:
        print("\nYour rulings:")
        for question in batch.questions:
            answer = answers.get(question.id, DEFER)
            shown = "DEFER" if answer == DEFER else answer
            print(f"  {question.id} → {shown}")

    while True:
        _recap()
        try:
            mode = (
                (await read_line("[o]ne-by-one / [b]ulk paste / [d]ecline all / [s]kip now: "))
                .strip()
                .lower()
            )
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if mode in {"s", "skip", ""}:
            return None
        if mode in {"d", "decline", "all"}:
            answers = {question.id: DEFER for question in batch.questions}
            _summary(answers)
            try:
                confirm = (
                    (await read_line("Send 'declined to rule' for all? [Y/n]: ")).strip().lower()
                )
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            return answers if confirm in {"", "y", "yes"} else None
        if mode not in {"o", "one", "one-by-one", "b", "bulk"}:
            print("Please answer o, b, d, or s.")
            continue

        answers: dict[str, str] = {}
        if mode in {"b", "bulk"}:
            print(
                "Paste rulings, one per line or separated by ';' —\n"
                "  Q1: store GUID, email fallback\n"
                "  2: defer\n"
                "finish with an empty line or 'done'."
            )
            while True:
                try:
                    block = await read_line("bulk> ")
                except (EOFError, KeyboardInterrupt):
                    print()
                    return None
                if block.strip().lower() in {"", "done", "."}:
                    break
                parsed, unparsed = parse_bulk_answers(block)
                for num, answer in parsed.items():
                    if 1 <= num <= len(batch.questions):
                        answers[batch.questions[num - 1].id] = answer
                    else:
                        unparsed.append(f"Q{num} (only {len(batch.questions)} questions)")
                if unparsed:
                    print("  unrecognized (retype or continue): " + " | ".join(unparsed))
        else:
            for idx, question in enumerate(batch.questions, 1):
                print(f"\n── {idx}/{question.id} [{question.audience}] ──")
                print(question.question)
                if question.recommendation:
                    extra = f" | blocks: {question.blocks}" if question.blocks else ""
                    print(f"rec: {question.recommendation}{extra}")
                for option in question.options:
                    print(f"  {option}")
                try:
                    answer = (await read_line("answer (empty = defer): ")).strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return None
                if answer:
                    answers[question.id] = normalize_answer(answer)

        # Unanswered questions are explicit deferrals, so callers and the
        # summary never have to distinguish "missing" from "declined".
        for question in batch.questions:
            answers.setdefault(question.id, DEFER)

        _summary(answers)
        try:
            confirm = (await read_line("Send these rulings to the agent? [Y/n]: ")).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if confirm in {"", "y", "yes"}:
            return answers
        # Declined confirmation: offer the mode menu again.


def _resolve_suggested_prompt(
    user_input: str,
    suggested_prompts: list[tuple[str, str, str]],
) -> tuple[str, str | None, str | None]:
    """If user_input is a number matching a suggested prompt, return its text.

    Returns (resolved_input, selected_title, prompt_id). If the input is not a
    selection, returns (user_input, None, None).
    """
    if not user_input.isdigit() or not suggested_prompts:
        return user_input, None, None
    idx = int(user_input) - 1
    if 0 <= idx < len(suggested_prompts):
        prompt_id, title, selected_prompt = suggested_prompts[idx]
        return selected_prompt, title, prompt_id
    return user_input, None, None


def _format_choice_title(
    title: str,
    rendered: str,
    run_record: Any | None = None,
) -> str:
    """Return a TUI choice title that includes the full prompt body.

    The body lines are indented to align under the title text after the
    checkbox/pointer prefix (5 columns). If *run_record* is provided, a
    "Ran" indicator is appended to the title.
    """
    indicator = format_run_indicator(run_record)
    display_title = f"{title}{indicator}" if indicator else title
    body = rendered.strip()
    if not body:
        return display_title
    indented = "\n".join(f"     {line}" for line in body.splitlines())
    return f"{display_title}\n{indented}"


async def _run_with_interrupt(coro: Any, indicator: ProgressIndicator | None = None) -> Any:
    """Run *coro* and allow the user to cancel it with two Escape presses.

    On Unix TTYs a background thread listens for raw keystrokes. The first Esc
    shows a "press again to cancel" hint; a second Esc within one second cancels
    the task. On non-TTY or Windows platforms the coroutine runs normally.
    """
    if sys.platform == "win32" or not sys.stdin.isatty():
        return await coro

    try:
        import select
        import termios
        import tty
    except ImportError:
        return await coro

    task: asyncio.Task[Any] = asyncio.create_task(coro)
    cancelled_by_user = False
    stop_event = threading.Event()

    def _keyboard_listener() -> None:
        nonlocal cancelled_by_user
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            esc_count = 0
            last_esc = 0.0
            # Stop on the event (set in the finally below) as well as on
            # task completion: relying on task.done() alone leaves the
            # thread alive after the turn, and its deferred termios restore
            # then lands inside the NEXT prompt session's raw-mode setup —
            # the terminal flips to cooked mode under prompt_toolkit and
            # the prompt never reappears until the user presses Enter.
            while not stop_event.is_set() and not task.done():
                ready, _, _ = select.select([fd], [], [], 0.2)
                if not ready:
                    continue
                try:
                    ch = sys.stdin.read(1)
                except Exception:
                    continue
                if not ch:
                    continue
                if ch == "\x1b":
                    now = time.monotonic()
                    if now - last_esc > 1.0:
                        esc_count = 1
                    else:
                        esc_count += 1
                    last_esc = now
                    if esc_count == 1:
                        print(
                            "\n→ Press Esc again within 1 second to cancel",
                            file=sys.stderr,
                            flush=True,
                        )
                    elif esc_count >= 2:
                        cancelled_by_user = True
                        task.cancel()
                        break
                else:
                    esc_count = 0
        finally:
            try:
                # TCSANOW, not TCSADRAIN: DRAIN blocks behind any pending
                # output drain, which after a long task can postpone this
                # restore into the next prompt session (same race as above).
                termios.tcsetattr(fd, termios.TCSANOW, old)
            except Exception:
                pass

    listener_thread = threading.Thread(
        target=_keyboard_listener, name="maestro-esc-listener", daemon=True
    )
    listener_thread.start()
    try:
        return await task
    except asyncio.CancelledError:
        if cancelled_by_user:
            raise TUICancelled("Execution cancelled")
        raise
    finally:
        stop_event.set()
        # Wait until the listener has actually exited AND restored the
        # terminal before returning control to the prompt loop.
        await asyncio.to_thread(listener_thread.join, 5.0)


async def _select_prompts_tui(
    suggested_prompts: list[tuple[str, str, str]],
    *,
    run_history: Any | None = None,
    epic_id: str | None = None,
    milestone_id: str | None = None,
) -> list[tuple[str, str, str]]:
    """Show a checkbox TUI to select one or more suggested prompts.

    Returns the list of selected (prompt_id, title, rendered) tuples. Raises
    :class:`TUICancelled` if the user presses Escape.
    """
    import questionary

    run_history = run_history or None
    choices = []
    for prompt_id, title, rendered in suggested_prompts:
        record = None
        if run_history is not None and epic_id and milestone_id:
            record = run_history.get(epic_id, milestone_id, prompt_id)
        choices.append(
            questionary.Choice(
                title=_format_choice_title(title, rendered, run_record=record),
                value=(prompt_id, title, rendered),
            )
        )
    question = questionary.checkbox(
        "Select prompts (Space to check, Enter to confirm, Esc to cancel):",
        choices=choices,
    )
    _add_escape_binding(question)
    selected = await question.application.run_async()
    return selected if selected else []


async def _edit_prompt_tui(prompt_text: str) -> str:
    """Show a multi-line text prompt pre-filled with prompt_text for editing.

    Raises :class:`TUICancelled` if the user presses Escape.
    """
    import questionary

    question = questionary.text(
        "Edit the prompt (Esc to cancel, Ctrl+J for new line, Enter to submit):",
        default=prompt_text.replace("\n", " "),
        multiline=False,
    )
    _add_escape_binding(question)
    edited = await question.application.run_async()
    return edited if edited is not None else prompt_text


async def _prompt_action_tui(title: str) -> str:
    """Ask whether to execute, edit, or skip a selected prompt.

    Raises :class:`TUICancelled` if the user presses Escape.
    """
    import questionary

    question = questionary.select(
        f"Selected: {title} (Esc to cancel)",
        choices=[
            questionary.Choice("Execute as-is", value="execute"),
            questionary.Choice("Edit before executing", value="edit"),
            questionary.Choice("Skip", value="skip"),
        ],
    )
    _add_escape_binding(question)
    action = await question.application.run_async()
    return action if action else "skip"


async def _select_previous_milestone_tui(
    candidates: list[tuple[str, Any]],
) -> tuple[str, Any]:
    """Show a TUI list of completed/in-progress milestones to revisit.

    *candidates* is a list of ``(epic_id, milestone)`` tuples.  Returns the
    selected tuple.  Raises :class:`TUICancelled` if the user presses Escape.
    """
    import questionary

    if len(candidates) == 1:
        return candidates[0]

    choices = []
    for epic_id, milestone in candidates:
        status_label = milestone.status.value.replace("_", " ")
        title = f"{milestone.name} ({epic_id}) — {status_label} ({milestone.completion()}%)"
        choices.append(questionary.Choice(title=title, value=(epic_id, milestone)))

    question = questionary.select(
        "Select a milestone to revisit (Esc to cancel):",
        choices=choices,
    )
    _add_escape_binding(question)
    result = await question.application.run_async()
    if result is None:
        raise TUICancelled("No milestone selected")
    return result


class TerminalRenderer:
    """Why: TurnService is headless; the REPL keeps its progress spinner,
    ``--monitor`` view, Esc-Esc cancel and result printing without the service
    knowing. Operator questions go through ``TerminalIO`` instead (MAE-111).
    What: runs ``pm.handle`` under the spinner (or ``--monitor``) inside
    ``_run_with_interrupt``; prints the finished turn.
    Test: tests/test_interactive_golden.py drives a full REPL turn through it.
    """

    def __init__(self, indicator: ProgressIndicator, event_bus: EventBus, monitor: bool = False):
        """Why/What: holds the REPL's spinner, bus (for --monitor) and monitor flag.
        Test: TerminalRenderer(ProgressIndicator(), EventBus()).monitor is False."""
        self.indicator = indicator
        self.event_bus = event_bus
        self.monitor = monitor

    async def execute(self, turn: TurnCall, *, turn_number: int) -> AgentResult:
        """Why: the spinner, --monitor view and Esc-Esc cancel wrap only the
        agent run, never the questionary prompts before it.
        What: starts the spinner (unless --monitor), runs ``turn`` under
        ``_run_with_interrupt``, prints the cancel/error line and re-raises.
        Test: Esc Esc -> "Cancelled by user." and TUICancelled propagates.
        """

        async def _body() -> Any:
            if self.monitor:
                async with Monitor(self.event_bus) as monitor:
                    monitor.state.turn = turn_number
                    return await turn()
            return await turn()

        self.indicator.set_message("Thinking")
        if not self.monitor:
            self.indicator.start()
        try:
            return await _run_with_interrupt(_body(), indicator=self.indicator)
        except TUICancelled:
            print("Cancelled by user.")
            raise
        except Exception as exc:
            logger.exception("Task handling failed")
            print(f"Error: {exc}", file=sys.stderr)
            raise
        finally:
            if not self.monitor:
                await self.indicator.stop()

    async def present(self, outcome: TurnOutcome, state: ConversationState) -> None:
        """Why: the REPL prints the turn before the awaiting-input rulings and
        the turn's memory write (which can take seconds).
        What: separator, result text, artifact warning, session line, milestone
        message. (The service then asks the rulings through ``TerminalIO``.)
        Test: tests/test_interactive_golden.py transcript (turn blocks).
        """
        assert outcome.result is not None
        _echo_turn_separator(state.turn)
        print(f"{outcome.result.text}\n")
        if outcome.artifact_warning:
            print(outcome.artifact_warning + "\n")
        if outcome.session_id:
            print(f"[session: {outcome.session_id}]")
        if outcome.milestone_update:
            print(outcome.milestone_update)


def _read_input_with_paste(prompt: str = "> ") -> str:
    """Read a line, then drain any immediately-pending stdin bytes.

    Why: When a user pastes multi-line text into an interactive terminal,
    each newline would otherwise be consumed as a separate prompt. By
    checking stdin for more data right after the first line, we can collect
    the whole paste into a single prompt.

    The short timeout (50ms) means normal typing still gets one line at a
    time, while a paste (which arrives as a burst) is captured in full.
    """
    import select
    import sys

    first = input(prompt)
    lines = [first]

    # Drain pasted lines for up to ~50ms after the first newline.
    while True:
        try:
            ready, _, _ = select.select([sys.stdin], [], [], 0.05)
        except (OSError, ValueError):
            break
        if not ready:
            break
        line = sys.stdin.readline()
        if not line:
            break
        lines.append(line.rstrip("\n"))

    # Remove a single trailing blank line that some terminals inject.
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()

    return "\n".join(lines)


def _echo_user_prompt(text: str) -> None:
    """Echo a user prompt in bold warm color so it stands out in scrollback.

    Falls back to plain ``print`` when stdout is not a TTY or NO_COLOR is
    set. MAESTRO_PROMPT_COLOR overrides the default color (e.g. "ansigreen").
    """
    import html

    color = os.environ.get("MAESTRO_PROMPT_COLOR", "ansiyellow")
    if sys.stdout.isatty() and "NO_COLOR" not in os.environ:
        from prompt_toolkit import HTML, print_formatted_text

        print_formatted_text(HTML(f"<{color}><b>&gt; {html.escape(text)}</b></{color}>"))
        return
    print(f"> {text}")


def _echo_turn_separator(turn: int) -> None:
    """Print the post-turn separator, dimmed on a TTY."""
    if sys.stdout.isatty() and "NO_COLOR" not in os.environ:
        from prompt_toolkit import HTML, print_formatted_text

        print_formatted_text(HTML(f"\n<dim>─── Turn {turn} ───</dim>\n"))
        return
    print(f"\n─── Turn {turn} ───\n")


def _read_input_tui(prompt: str = "> ") -> str:
    """Read multi-line input via prompt_toolkit.

    Enter submits. Ctrl+J or Option/Alt+Enter inserts a newline — the
    portable equivalent of kimi-cli's Shift+Return. Up/Down move the
    cursor within a multi-line draft and fall back to history navigation
    at the first/last line. Ctrl+C (or Ctrl+D) cancels the current input.
    History persists across sessions via
    ``~/.open-maestro/interactive_history``.

    There is deliberately no lone-Escape binding: with an Escape-prefixed
    sequence registered (Esc+Enter for Option+Enter), a lone Escape must
    wait out the sequence-timeout, and a binding firing after that timeout
    both delays cancel and swallows the next typed character. Ctrl+C
    cancels immediately and reliably instead.
    """
    from prompt_toolkit import HTML, PromptSession
    from prompt_toolkit.history import FileHistory
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.keys import Keys

    bindings = KeyBindings()

    @bindings.add(Keys.Enter)
    def submit(event):
        event.current_buffer.validate_and_handle()

    # Ctrl+J and Alt/Option+Enter insert a newline. Alt+Enter is
    # represented as Escape followed by Enter in most terminal emulators
    # (iTerm2, VS Code, Ghostty). A stray Option press swallows one
    # character while prompt_toolkit waits out the sequence timeout —
    # inherent to any Escape-prefixed binding.
    @bindings.add(Keys.ControlJ)
    @bindings.add(Keys.Escape, Keys.Enter)
    def insert_newline(event):
        event.current_buffer.insert_text("\n")

    @bindings.add(Keys.Up)
    def cursor_or_history_up(event):
        buf = event.current_buffer
        if buf.document.cursor_position_row == 0:
            buf.history_backward()
        else:
            buf.cursor_up()

    @bindings.add(Keys.Down)
    def cursor_or_history_down(event):
        buf = event.current_buffer
        if buf.document.cursor_position_row == buf.document.line_count - 1:
            buf.history_forward()
        else:
            buf.cursor_down()

    color = os.environ.get("MAESTRO_PROMPT_COLOR", "ansiyellow")
    label = HTML(f"<b><{color}>&gt;</{color}></b> ") if prompt == "> " else prompt
    from prompt_toolkit.styles import Style

    session = PromptSession(
        label,
        style=Style([("", f"bold {color}")]),
        key_bindings=bindings,
        multiline=True,
        history=FileHistory(str(_HISTORY_FILE)),
        enable_suspend=True,
    )
    try:
        return session.prompt()
    except (EOFError, KeyboardInterrupt):
        return ""


def _read_input_simple(prompt: str) -> str:
    """Read one line with the terminal's native cooked-mode input.

    Used for playbook input questions (single-line answers such as URLs and
    paths). Unlike the prompt_toolkit TUI, cooked mode echoes paste
    immediately and cannot wedge between back-to-back prompt sessions —
    pasted text that a TUI buffer accepts invisibly is always visible here.
    """
    return input(prompt)


async def _read_line(prompt: str = "> ") -> str:
    """Read a line (or multi-line block) from stdin.

    Uses a TUI input with Shift+Enter support when stdin is a TTY; otherwise
    falls back to plain input with paste draining.
    """
    import sys

    loop = asyncio.get_event_loop()
    if sys.stdin.isatty():
        return await loop.run_in_executor(None, _read_input_tui, prompt)
    return await loop.run_in_executor(None, _read_input_with_paste, prompt)


def _format_milestone_status(plan: Any) -> str:
    """Return a concise text rendering of milestone progress."""
    lines = [
        f"Project: {plan.project_id}",
        f"Overall: {plan.summary.overall_completion}% complete",
    ]
    if plan.summary.current_milestone_ids:
        lines.append("Current: " + ", ".join(plan.summary.current_milestone_ids))
    if plan.summary.next_milestone_ids:
        lines.append("Next: " + ", ".join(plan.summary.next_milestone_ids))
    if plan.summary.active_blockers:
        lines.append(f"Blockers: {len(plan.summary.active_blockers)} active")
    lines.append("")
    for epic in sorted(plan.epics, key=lambda x: x.order):
        lines.append(f"Epic: {epic.name} ({epic.completion()}%)")
        for m in sorted(epic.milestones, key=lambda x: x.order):
            marker = "✓" if m.status == MilestoneStatus.COMPLETED else "○"
            lines.append(f"  {marker} {m.name}: {m.status.value} ({m.completion()}%)")
        lines.append("")
    return "\n".join(lines)


def _register_project() -> None:
    """Why: the console's project picker should list projects used from the REPL (DN-15).
    What: best-effort registry upsert of the cwd, only if it has a milestone plan; silent.
    Test: tests/test_project_registry.py drives run_interactive and reads the registry.
    """
    try:
        from open_maestro.ui.registry import register_cwd_if_initialized

        register_cwd_if_initialized(Path.cwd())
    except Exception:
        logger.debug("project registration skipped", exc_info=True)


async def _discover_milestones_interactive(project_path: Path) -> str:
    """Detect milestones on first launch and ask for confirmation.

    Returns a status message to display to the user.
    """
    store = MilestoneStore(project_path)
    plan = store.load()

    if store.exists():
        return _format_milestone_status(plan)

    detector = MilestoneDetector(project_path)
    suggestions = detector.detect(plan)

    print("\nNo milestone plan found. Scanning project artifacts...")
    for s in suggestions:
        print(
            f"  {s.epic_id}/{s.milestone_id}: {s.suggested_status.value} "
            f"(confidence {s.confidence:.0%}) — {s.reason}"
        )

    try:
        answer = await _read_line(
            "\nAccept these suggestions and initialize the milestone plan? [y/N] "
        )
    except (EOFError, KeyboardInterrupt):
        answer = "n"

    if answer.strip().lower() == "y":
        confirmed = {f"{s.epic_id}/{s.milestone_id}" for s in suggestions}
        detector.apply_suggestions(plan, suggestions, confirmed_ids=confirmed)
        store.update(plan)
        return "Milestone plan initialized.\n\n" + _format_milestone_status(plan)

    # Save the empty template so we do not ask again next launch.
    store.save(plan)
    return "Milestone plan initialized empty. Use /milestones to view or update it."


def _handle_milestones_command(project_path: Path) -> str:
    """Handle the /milestones slash command.

    MAE-228: the store's load warnings (a plan served from, or restored
    from, its backup) come first, only when there are any; an unreadable plan
    with no usable backup is a message, not a traceback.
    """
    store = MilestoneStore(project_path)
    try:
        plan = store.load()
    except PlanUnreadableError as exc:
        return plan_unreadable_message(exc)
    return format_load_warnings(store) + _format_milestone_status(plan)


def _handle_status_command(project_path: Path) -> str:
    """Render a deterministic "where did we leave off" summary.

    Reads the milestone plan, session store, and any resume-log handoff
    straight from disk — no LLM call on this code path.
    """
    lines: list[str] = ["# Where you left off", ""]

    store = MilestoneStore(project_path)
    plan: MilestonePlan | None = None
    if store.exists():
        try:
            plan = store.load()
        except PlanUnreadableError as exc:  # MAE-228: say why, not a traceback
            lines.extend([plan_unreadable_message(exc), ""])
    if plan is not None:
        # MAE-228: only when the plan came from (or back from) its backup.
        lines.extend(f"Warning: {warning}" for warning in store.load_warnings)
        lines.append(f"Progress: {plan.summary.overall_completion}% complete")
        if plan.summary.current_milestone_ids:
            lines.append("Current: " + ", ".join(plan.summary.current_milestone_ids))
        if plan.summary.next_milestone_ids:
            lines.append("Next: " + ", ".join(plan.summary.next_milestone_ids))
        for blocker in plan.summary.active_blockers:
            scope = (
                f"{blocker.epic_id}/{blocker.milestone_id}"
                if blocker.milestone_id
                else blocker.epic_id
            )
            lines.append(f"Blocker [{scope}]: {blocker.description}")
        lines.append("")
    elif not store.exists():
        lines.append("No milestone plan found (milestones.yaml missing).")
        lines.append("")

    sessions = SessionStore().list_recent(limit=5)
    if sessions:
        lines.append("## Recent activity")
        for rec in sessions:
            when = rec.updated_at.strftime("%m-%d %H:%M")
            summary = (rec.prompt_summary or rec.session_id).replace("\n", " ")
            if len(summary) > 90:
                summary = summary[:90] + "..."
            via = rec.agent_id or "unknown"
            if rec.model:
                via += f"/{rec.model}"
            lines.append(f"- {when}  {summary}  [{via}]")
        lines.append("")
    else:
        lines.append("No prior sessions recorded.")
        lines.append("")

    resume_path = project_path / ".open-maestro" / "resume-log.md"
    if resume_path.exists():
        when = datetime.fromtimestamp(resume_path.stat().st_mtime)
        lines.append(f"## Handoff ({when.strftime('%Y-%m-%d %H:%M')})")
        try:
            text = resume_path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        mission: list[str] = []
        in_mission = False
        for ln in text.splitlines():
            if ln.startswith("## "):
                if in_mission:
                    break
                in_mission = ln.strip() == "## Mission"
                continue
            if in_mission and ln.strip():
                mission.append(ln.strip())
        if mission:
            excerpt = " ".join(mission)
            if len(excerpt) > 200:
                excerpt = excerpt[:200] + "..."
            lines.append(f"Task: {excerpt}")
        lines.append(f"Full log: {resume_path}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


async def run_interactive(args: Any) -> int:
    """Run the interactive Open Maestro loop."""
    _setup_readline()

    # Make OpenAI-compatible endpoint credentials visible to availability checks
    # and runtime creation.
    if args.base_url:
        os.environ["OPENAI_BASE_URL"] = args.base_url
    if args.api_key:
        os.environ["OPENAI_API_KEY"] = args.api_key

    if ignored := models_yaml_warning(Path.cwd()):
        print(f"Warning: {ignored}", file=sys.stderr)

    source_registry = SourceRegistry.load()
    if not args.skip_sync:
        for source in source_registry.sources:
            try:
                sync_source(source, force=args.sync_sources)
            except Exception as exc:
                print(
                    f"Warning: failed to sync source '{source.name}': {exc}",
                    file=sys.stderr,
                )
        source_registry.save()

    project_dir, user_dir, bundled_dir = _resolve_agent_tiers(args.agents_dir)
    registry = AgentLoader.load_tiered_dirs(
        project_dir,
        user_dir,
        bundled_dir,
        project_skills_dir=args.skills_dir,
        agent_sources=source_registry.list("agents"),
        skill_sources=source_registry.list("skills"),
    )
    if not registry.list():
        print("No agent definitions found.", file=sys.stderr)
        _save_readline_history()
        return 1

    session_base_dirs = [args.session_dir] if args.session_dir else None
    session_store = SessionStore(base_dirs=session_base_dirs)

    # Interactive mode always tries to use memory for recall and storage.
    # Bind to the project directory where maestro was launched and ensure a
    # project-specific memory database exists.
    memory = create_memory_client(project_root=str(Path.cwd()))
    if memory is not None:
        try:
            if not await memory.ensure_initialized():
                logger.warning("Project memory could not be initialized for %s", Path.cwd())
        except Exception as exc:
            logger.warning("memory backend unavailable: %s", exc)
            memory = None
    elif os.environ.get("MAESTRO_MEMORY_BACKEND", "").lower() not in {"", "none"}:
        logger.warning("requested memory backend is not installed")

    search = VectorSearchClient() if args.search else None

    context_budget = ContextBudget(
        max_context_tokens=args.max_context_tokens,
        warning_threshold=args.warning_threshold,
        critical_threshold=args.critical_threshold,
    )

    event_bus = EventBus()
    indicator = ProgressIndicator(message="Thinking")
    event_bus.on("*", InteractiveProgressHandler(indicator=indicator))
    if args.stream:
        event_bus.on("*", StreamingHandler(format=args.stream_format))

    service = TurnService(
        Path.cwd(),
        TurnSettings.from_args(args, mcp_servers=load_mcp_config(args.mcp_config)),
        registry,
        memory,
        session_store,
        search,
        context_budget,
        event_bus,
        # Late-binding wrappers: the helpers are looked up at call time, as
        # before MAE-111, so tests can patch them on this module.
        io=TerminalIO(
            read_line=lambda prompt: _read_line(prompt),
            read_simple=lambda prompt: _read_input_simple(prompt),
            ask_rulings=lambda batch: _ask_awaiting_questions(batch),
        ),
        renderer=TerminalRenderer(indicator, event_bus, monitor=args.monitor),
        runtime_factory=create_runtime,
        # DN-e2-3: never a terminal prompt under the spinner; with
        # --critic-blocking a BLOCK between steps stops the chain instead.
        critic_gate_hook=_repl_gate_hook(args, indicator, event_bus),
    )

    # Chain mode defaults to ON in interactive (the /chain toggle and swarm
    # mode live inside it); argparse uses None as "not specified" because
    # store_true's default False would silently disable it here.
    chain_default = getattr(args, "chain", None)
    state = InteractiveState(
        agent_id=args.agent,
        model=args.model,
        reasoning=args.reasoning,
        fast=args.fast,
        chain=True if chain_default is None else chain_default,
        swarm=getattr(args, "swarm", True),
        prefer_local=args.prefer_local or getattr(args, "ask_escalate", False),
    )

    # MSTRO-111: resume the most recent *project-scoped* backend session so
    # turns stay continuous across maestro restarts.  The user-level session
    # dir is deliberately excluded — it aggregates sessions from every
    # project and resuming one of those here would pull in the wrong context.
    restore_dirs = (
        [args.session_dir] if args.session_dir else [Path.cwd() / ".open-maestro" / "sessions"]
    )
    restored = _restore_latest_session(state, SessionStore(base_dirs=restore_dirs))

    publish_line = DashboardPublishHistoryStore(Path.cwd()).format_last()
    print(_banner(session_id=state.session_id, publish_line=publish_line))
    if restored is not None and state.session_id:
        print(
            f"Resuming session {restored.session_id} "
            f"({restored.runtime_name}); /reset to start fresh."
        )

    milestone_msg = await _discover_milestones_interactive(Path.cwd())
    if milestone_msg:
        print("\n" + milestone_msg)
    _register_project()

    while True:
        pending_prompt_id: str | None = None
        pending_edited = False
        pending_read_only = False
        selected_title: str | None = None
        synthesized_input = False
        from_playbook = False
        if state.pending_user_message is not None:
            # Rulings queued by the awaiting-input handshake; delivered as a
            # normal turn (same session) without touching the TUI.
            user_input = state.pending_user_message
            state.pending_user_message = None
            synthesized_input = True
            _echo_user_prompt(user_input)
        elif state.pending_prompts:
            from_playbook = True
            (
                pending_prompt_id,
                user_input,
                pending_edited,
                selected_title,
                pending_read_only,
            ) = state.pending_prompts.pop(0)
            _echo_user_prompt(user_input)
        else:
            try:
                user_input = await _read_line("> ")
            except (EOFError, KeyboardInterrupt):
                print("\nExiting.")
                _save_readline_history()
                return 0

        user_input = user_input.strip()
        if not user_input:
            continue

        resolved_input, selected_title, selected_prompt_id = _resolve_suggested_prompt(
            user_input, state.suggested_prompts
        )
        if selected_title is not None:
            print(f"Selected prompt {user_input}: {selected_title}")
            # Use questionary's async API; the sync .ask() tries asyncio.run()
            # which fails when an event loop is already running.
            try:
                action = await _prompt_action_tui(selected_title)
            except TUICancelled:
                state.suggested_prompts = []
                state.pending_prompts = []
                print("Cancelled.")
                continue
            if action == "skip":
                state.suggested_prompts = []
                continue
            if action == "edit":
                try:
                    resolved_input = await _edit_prompt_tui(resolved_input)
                    pending_edited = True
                except TUICancelled:
                    state.suggested_prompts = []
                    state.pending_prompts = []
                    print("Cancelled.")
                    continue
            user_input = resolved_input.strip()
            pending_prompt_id = selected_prompt_id
            # Clear suggestions so a later bare number is not misinterpreted.
            state.suggested_prompts = []
            if not user_input:
                continue

        plan_remainder = _strip_plan_prefix(user_input, state)
        if plan_remainder is not None:
            user_input = plan_remainder

        cmd_result = await _handle_command(user_input, state, registry, memory)
        if cmd_result == "__EXIT__":
            print("Exiting.")
            _save_readline_history()
            return 0
        if cmd_result is not None:
            print(cmd_result)
            continue

        outcome = await service.run(
            TurnRequest(
                text=user_input,
                prompt_id=pending_prompt_id,
                prompt_title=selected_title,
                edited=pending_edited,
                read_only=pending_read_only,
                agent_id=state.agent_id,
                model=state.model,
                runtime=args.runtime,
                chain=state.chain,
                swarm=state.swarm,
                dry_run=state.dry_run_next,
                show_plan=state.show_plan_next,
                prefer_local=state.prefer_local,
                reasoning=state.reasoning,
                fast=state.fast,
                synthesized=synthesized_input,
                from_playbook=from_playbook,
                surface="repl",  # MAE-164: TurnRequest defaults to "headless"
            ),
            state,
        )
        # The one-shot /dry and /plan flags clear once the agent run was attempted.
        if outcome.executed:
            state.dry_run_next = False
            state.show_plan_next = False

    _save_readline_history()
    return 0


def _resolve_agent_tiers(explicit: Path | None) -> tuple[Path | None, Path | None, Path]:
    """Return (project_dir, user_dir, bundled_dir) for tiered agent loading."""
    project_dir = explicit or (Path.cwd() / ".open-maestro" / "agents")
    user_dir = Path.home() / ".open-maestro" / "agents"
    # Installed wheel layout: open_maestro/_bundled_agents/
    bundled_dir = (Path(__file__).resolve().parent / "_bundled_agents").resolve()
    if not bundled_dir.exists():
        # Development layout: project-root/agents/
        bundled_dir = (Path(__file__).resolve().parent.parent.parent / "agents").resolve()

    if explicit is None and not project_dir.exists():
        project_dir = None
    if not user_dir.exists():
        user_dir = None

    return project_dir, user_dir, bundled_dir
