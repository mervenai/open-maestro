"""Pure per-turn helpers, moved verbatim from ``interactive.py`` (MAE-110).

Task profiling, prompt assembly, resume/handoff decisions, the no-write
artifact check, turn memory and playbook lookups. No terminal I/O here;
``interactive`` re-exports these names for existing callers and tests.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from open_maestro.config.capabilities import (
    CodingStrength,
    CostLevel,
    LatencyHint,
    ReasoningLevel,
    TaskProfile,
    TaskProfiler,
)
from open_maestro.memory import MemoryClient
from open_maestro.milestones import load_playbook
from open_maestro.milestones.playbook import PromptTemplate
from open_maestro.turns.models import ConversationState, TurnRequest, TurnSettings

logger = logging.getLogger(__name__)


def _build_task_profile(
    prompt: str,
    state: TurnRequest,
    args: TurnSettings,
) -> TaskProfile:
    """Build a task profile from the current state and CLI defaults."""
    reasoning_depth = ReasoningLevel.DEEP if state.reasoning else None
    if state.fast:
        latency_preference = LatencyHint.LOW
        cost_preference = CostLevel.LOW
    else:
        latency_preference = (
            LatencyHint(args.latency_preference) if args.latency_preference else None
        )
        cost_preference = CostLevel(args.cost_preference) if args.cost_preference else None

    return TaskProfiler.from_prompt(
        prompt,
        reasoning_depth=reasoning_depth,
        coding_strength=CodingStrength(args.coding_strength) if args.coding_strength else None,
        context_tokens_estimate=args.context_tokens,
        latency_preference=latency_preference,
        cost_preference=cost_preference,
        needs_vision=args.vision or None,
    )


async def _store_turn_memory(
    state: ConversationState,
    result: Any,
    memory: MemoryClient,
) -> None:
    """Store a concise summary of the just-completed turn to project memory."""
    user_prompt = ""
    for turn in reversed(state.history):
        if turn["role"] == "user":
            user_prompt = turn["content"]
            break

    summary = result.text[:800].strip()
    content = (
        f"Turn {state.turn}: {user_prompt}\n"
        f"Agent: {result.metadata.get('selected_agent', 'unknown')}\n"
        f"Finding: {summary}"
    )
    memory_type = "decision" if _looks_like_decision(user_prompt) else "note"
    try:
        await memory.store(
            content,
            memory_type=memory_type,
            metadata={
                "source": "interactive",
                "turn": state.turn,
                "session_id": state.session_id or "",
            },
        )
    except Exception as exc:
        logger.warning("Failed to store turn memory: %s", exc)


def _looks_like_decision(prompt: str) -> bool:
    """Heuristic for whether a prompt produced a decision or finding."""
    keywords = {
        "decide",
        "decision",
        "conclude",
        "conclusion",
        "finding",
        "recommend",
        "choose",
        "select",
    }
    lowered = prompt.lower()
    return any(kw in lowered for kw in keywords)


def _assemble_prompt(prompt: str, history: list[dict[str, str]]) -> str:
    """Combine conversation history with the current user prompt."""
    parts: list[str] = []
    if history:
        parts.append("Conversation so far:")
        for turn in history:
            role = turn["role"].capitalize()
            parts.append(f"{role}: {turn['content']}")
        parts.append("")
    parts.append(f"Current task: {prompt}")
    return "\n".join(parts)


def _turn_includes_history(state: ConversationState, turn_runtime: str) -> bool:
    """False when the turn will natively resume a backend session.

    A resumed session (e.g. ``kimi -r <id> -p ...``) already carries the full
    conversation, so re-injecting the transcript would duplicate the entire
    history and models lose anchoring on recent turns.  The transcript is the
    continuity mechanism for fresh sessions only — including when resume is
    known-broken (kimi prompt-mode sessions can be ephemeral) or the session
    belongs to a different runtime.
    """
    if not state.session_id or state.session_runtime != turn_runtime:
        return True
    if turn_runtime == "kimi-cli":
        from open_maestro.runtime import kimi_cli

        return kimi_cli.resume_broken()
    return False


# Execution-intent phrasings for follow-ups that refer to the previous
# turn's output ("ok, proceed with the recommended next steps").  Distinct
# from _FOLLOW_UP_PHRASES, which matches *questions about* prior work.
_EXECUTION_FOLLOW_UP_RE = re.compile(
    r"(?i)\b("
    r"proceed|continue|go ahead|execute|follow up|next steps?|do (?:it|that|the)"
    r"|finish|complete the|apply the|run the|implement the|work on the"
    r")\b"
)

# Cap for the handoff block injected into execution-style follow-ups.
_HANDOFF_EXCERPT_CAP = 4000


def _is_execution_follow_up(prompt: str) -> bool:
    """True when *prompt* asks to act on the previous turn's output.

    Short prompts only: long prompts carry their own context and don't need
    a handoff injection.
    """
    text = prompt.strip()
    return len(text) <= 400 and bool(_EXECUTION_FOLLOW_UP_RE.search(text))


def _handoff_excerpt(prior_output: str) -> str:
    """Pick the most useful slice of the prior turn's text for a handoff.

    When the output has a Recommendations/Next steps section, hand off from
    there to the end; otherwise hand off the tail.
    """
    match = re.search(r"(?im)^#{1,4}\s.*(recommendations|next steps).*$", prior_output)
    if match:
        section = prior_output[match.start() :]
        if len(section) <= _HANDOFF_EXCERPT_CAP:
            return section
    return prior_output[-_HANDOFF_EXCERPT_CAP:]


def _chain_transcript(history: list[dict[str, str]], turns: int) -> list[dict[str, str]]:
    """Why: MAE-227 review: a console turn with chain on starts fresh and
    injects the conversation; a long console session would otherwise put
    every earlier output (often several thousand words each) into the chain
    planner and every step.
    What: the last ``turns`` exchanges (``2 * turns`` messages), each
    message's content cut to ``_handoff_excerpt`` (a Recommendations/Next
    steps section, else the last ``_HANDOFF_EXCERPT_CAP`` characters).
    Test: tests/test_chain_on_resume.py test_console_chain_transcript_is_capped.
    """
    recent = history[-2 * turns :] if turns > 0 else []
    return [{**msg, "content": _handoff_excerpt(msg["content"])} for msg in recent]


def console_pm_prompt(
    user_input: str,
    state: ConversationState,
    *,
    runtime: str | None,
    chain: bool,
    transcript_turns: int,
    dry_run: bool,
) -> str:
    """Why: e2.1 S1 (X-2): the Launch preview must rank the hand-off writer on
    the prompt the PM will receive, and a console turn's prompt carries the
    conversation: the transcript when no session is resumed (or a chain starts
    fresh, MAE-227) and the previous output for an execution-style follow-up
    (MSTRO-113). Both move ``registry.select``'s ranking.
    What: the prompt ``TurnService._run`` hands ``pm.handle`` for a console
    (``ui``) turn with this ``state``; ``runtime`` None (the router picks)
    counts as a fresh session. Mirrors ``_run`` without side effects.
    Test: tests/test_turn_preview.py::test_every_playbook_preview_equals_the_executed_run
    (one console, every prompt in turn: prior output and sessions accumulate).
    """
    chain_fresh = chain and bool(state.history)
    include_history = chain_fresh or runtime is None or _turn_includes_history(state, runtime)
    history = (
        _chain_transcript(state.history, transcript_turns)
        if chain_fresh
        else state.history
        if include_history
        else []
    )
    handoff_input = user_input
    if not dry_run and state.prior_turn_output and _is_execution_follow_up(user_input):
        handoff_input = (
            f"{user_input}\n\n[Previous turn's output — act on this]\n"
            f"{_handoff_excerpt(state.prior_turn_output)}"
        )
    return _assemble_prompt(handoff_input, history)


# Result phrasings that indicate the agent finished without writing and
# expected someone else to persist its output ("read-only worker" role-play).
_NO_WRITE_HANDOFF_PATTERN = re.compile(
    r"(?i)("
    r"hand(?:ing)? off to (?:the )?lead"
    r"|read[- ]only (?:worker|task|run|mode|step)"
    r"|no artifact written"
    r"|no files? (?:were )?(?:written|modified|created)"
    r"|nothing was written"
    r")"
)

_ARTIFACT_TARGET_RE = re.compile(r"^Write the output to (.+?)\.\s*$", re.MULTILINE)


def expected_artifact(prompt: str) -> str | None:
    """Why/What: the resolved "Write the output to <target>." path or glob of a
    playbook prompt; None without one or with an unresolved ``{placeholder}``.
    Test: "x\\nWrite the output to docs/a.md.\\n" -> "docs/a.md"; "{date}" -> None.
    """
    match = _ARTIFACT_TARGET_RE.search(prompt)
    target = match.group(1).strip() if match else ""
    return target if target and "{" not in target else None


_GLOB_CHARS = "*?["
_MULTI_PATH_RE = re.compile(r",|\s(?:and|&)\s", re.IGNORECASE)


def _checkable_target(cwd: Path, target: str) -> bool:
    """Why: review follow-up: ``Path.glob`` raises on an absolute pattern, and a
    target outside the project (``~/x.md``, ``../x``) or a list of paths
    ("docs/a.md, docs/b.md") is not one artifact this turn can be held to.
    What: True only for a single relative path or glob that stays inside *cwd*.
    Test: "docs/a*.md" -> True; "/etc/*.conf", "~/x.md", "../x/*.md",
    "docs/a.md, docs/b.md" -> False.
    """
    if target.startswith("~") or _MULTI_PATH_RE.search(target):
        return False
    path = Path(target)
    if path.is_absolute() or path.anchor or ".." in path.parts:
        return False
    try:
        return cwd.joinpath(*_static_prefix(path)).resolve().is_relative_to(cwd.resolve())
    except (ValueError, OSError):
        return False


def _static_prefix(path: Path) -> list[str]:
    """Why/What: the leading parts of *path* before its first glob part.
    Test: Path("docs/a*/b.md") -> ["docs"]."""
    prefix: list[str] = []
    for part in path.parts:
        if any(ch in part for ch in _GLOB_CHARS):
            break
        prefix.append(part)
    return prefix


def _artifact_exists(cwd: Path, target: str) -> bool | None:
    """Why/What: the target (file, directory or glob) exists under *cwd*; None
    when it cannot be checked (``_checkable_target`` or a pattern ``glob``
    rejects), which never warns.
    Test: "docs/blueprint*.md" with docs/blueprint-v1.md present -> True;
    "/etc/*.conf" -> None.
    """
    if not _checkable_target(cwd, target):
        return None
    try:
        if any(ch in target for ch in _GLOB_CHARS):
            return next(cwd.glob(target), None) is not None
        return (cwd / target).exists()
    except (NotImplementedError, ValueError, OSError):
        return None


def _warn_if_artifact_missing(
    prompt: str, result_text: str, cwd: Path, *, expect_written: bool = False
) -> str | None:
    """Return a warning string when a turn's artifact was not written.

    Playbook prompts end with "Write the output to <path>." — if the result
    reads like a read-only worker handing off to a lead, and the target file
    does not exist, the artifact was silently lost. The warning tells the user
    exactly what to ask for next. Returns None when there is nothing to warn
    about (no target, target written, or result looks like a normal
    completion).

    MAE-239 (D-29): with ``expect_written`` (a completed chain), a missing
    target warns whatever the result says: "WARNING: expected artifact
    <target> not written".
    """
    target = expected_artifact(prompt)
    if target is None or _artifact_exists(cwd, target) is not False:
        return None
    if expect_written:
        return f"WARNING: {missing_artifact_notice(target)}"
    if not _NO_WRITE_HANDOFF_PATTERN.search(result_text or ""):
        return None
    return (
        f"WARNING: the result reads like a no-write handoff, but "
        f"'{target}' was not created. The analysis is in this session's "
        f"context — reply with: write {target} with the content you drafted"
    )


def _playbook_template(prompt_id: str, project_root: Path) -> PromptTemplate | None:
    """Return the playbook's PromptTemplate for *prompt_id* (None if unknown)."""
    try:
        playbook = load_playbook(project_root)
    except Exception:
        return None
    for deck in playbook.decks.values():
        for template in deck.prompts:
            if template.id == prompt_id:
                return template
    return None


def _playbook_agent_hint(prompt_id: str, project_root: Path) -> str:
    """Return the playbook's agent_hint for *prompt_id* ('' if none/unknown).

    Playbook authors name the right agent for each prompt; honoring the hint
    avoids an LLM routing call that can drift to a plausible-sounding but
    nonexistent agent.
    """
    template = _playbook_template(prompt_id, project_root)
    return template.agent_hint if template is not None else ""


def missing_artifact_notice(target: str) -> str:
    """Why/What: MAE-239: the run-record notice for a chain that completed
    without writing its artifact.
    Test: missing_artifact_notice("docs/a.md") == "expected artifact docs/a.md not written".
    """
    return f"expected artifact {target} not written"
