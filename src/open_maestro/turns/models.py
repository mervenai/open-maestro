"""Value types for one REPL/API turn (MAE-110, design doc §7.4).

Dataclasses, matching ``InteractiveState`` and ``AgentConfig``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Literal, get_args

from open_maestro.awaiting_input import AwaitingInputBatch
from open_maestro.runtime.base import AgentResult
from open_maestro.turns.io import OperatorCancelled

# Which surface started a turn (MAE-164, DN-13; design Appendix B). The REPL,
# the one-shot CLI and the web UI declare themselves; anything else that drives
# TurnService (scripts, tests, future APIs) is ``headless``. ``cli-review``
# is ``maestro --review`` (MAE-248): its record carries the personas' spend.
Surface = Literal["repl", "cli", "ui", "headless", "cli-review"]
SURFACES: frozenset[str] = frozenset(get_args(Surface))


def check_surface(surface: str) -> str:
    """Why: a typo'd surface would silently mislabel every run record and lock.
    What: returns ``surface`` when it is one of ``SURFACES``, else raises ValueError.
    Test: check_surface("ui") == "ui"; check_surface("web") raises ValueError.
    """
    if surface not in SURFACES:
        raise ValueError(f"Unknown surface {surface!r}: expected one of {sorted(SURFACES)}")
    return surface


class TUICancelled(OperatorCancelled):
    """Raised when the user cancels a questionary TUI with Escape (or Esc Esc
    during the agent run); an ``OperatorCancelled``, so the turn treats it as Esc."""


@dataclass
class ConversationState:
    """Why: the part of a conversation a turn reads and advances, independent
    of any terminal, so the REPL and a future API share one turn pipeline.
    What: session continuity, transcript, handoff tail, turn counter,
    milestone context and the queued awaiting-input rulings.
    Test: ``TurnService.run`` on a fresh state bumps ``turn`` to 1 and appends
    two history entries.
    """

    history: list[dict[str, str]] = field(default_factory=list)
    session_id: str | None = None
    # Runtime that produced session_id (e.g. "kimi-cli", "claude-cli").
    # Used to avoid resuming a session on a different backend.
    session_runtime: str | None = None
    # Tail of the previous turn's final text, used to hand execution-style
    # follow-ups ("ok, proceed with the next steps") to the next turn
    # explicitly even when native backend resume is active (MSTRO-113).
    prior_turn_output: str | None = None
    turn: int = 0
    # Epic/milestone context for the most recently shown suggested prompts.
    current_epic_id: str | None = None
    current_milestone_id: str | None = None
    # A synthesized user message queued by the awaiting-input handshake and
    # consumed as the next turn's input (the lead's rulings on an agent's
    # questions, sent back into the same backend session when there is one;
    # after a chain/swarm turn there is none and the transcript carries it).
    pending_user_message: str | None = None


@dataclass(frozen=True)
class Attribution:
    """Why: DN-e3.6 (MAE-295): a follow-up's spend belongs to the milestone of
    the run it continues, or per-milestone rollups miss it.
    What: the source run's id and its ``epic_id``/``milestone_id`` (either may
    be None: the source was unattributed too).
    Test: tests/test_ui_followup.py (a follow-up of a design run records
    ``milestone_id: design-blueprint`` and ``attributed_from: <source id>``).
    """

    source_run_id: str
    epic_id: str | None = None
    milestone_id: str | None = None


@dataclass
class TurnRequest:
    """Why: one explicit description of a turn instead of locals scattered
    through ``run_interactive``.
    What: the task text plus per-turn pins and toggles. ``input_answers`` set
    means playbook inputs are pre-supplied and not asked; ``permission_mode``
    overrides ``TurnSettings.permission_mode`` for this turn only. ``surface``
    defaults to ``headless``; the REPL, CLI and UI pass their own (MAE-164).
    Test: ``TurnRequest(text="x")`` is a free-form turn with every toggle at its
    default; ``TurnRequest(text="x", surface="web")`` raises ValueError.
    """

    text: str
    prompt_id: str | None = None
    prompt_title: str | None = None
    edited: bool = False
    read_only: bool = False
    agent_id: str | None = None
    model: str | None = None
    runtime: str | None = None
    chain: bool = True
    swarm: bool = True
    dry_run: bool = False
    show_plan: bool = False
    prefer_local: bool = False
    reasoning: bool = False
    fast: bool = False
    permission_mode: str | None = None
    input_answers: dict[str, str] | None = None
    synthesized: bool = False
    from_playbook: bool = False
    # Which surface started the turn; recorded on the run record and the run
    # lock (MAE-113, MAE-116). Headless unless the caller says otherwise (MAE-164).
    surface: Surface = "headless"
    # e2.1 S3 (H-2, MAE-213): ``(session_id, runtime)`` of an earlier run this
    # turn continues (the Run detail follow-up box): resumed instead of the
    # conversation's own ``state.session_id``; None = the usual continuity.
    resume: tuple[str, str] | None = None
    # The prompt for a fresh session when ``resume``'s session is rejected as
    # unknown (a seeded prompt carrying the source's result); None = the
    # transcript, as for any rejected resume (e2.1 S3 critique, HIGH 2). With no
    # ``resume`` it is the first prompt itself (a seeded follow-up), so
    # ``text`` stays the user's words in the run record.
    resume_fallback: str | None = None
    # e3 S4 (DN-e3.6): a follow-up's source run, whose epic/milestone the
    # record takes instead of the conversation's playbook context; None =
    # attributed as before (playbook prompts only).
    attribution: Attribution | None = None

    def __post_init__(self) -> None:
        check_surface(self.surface)


@dataclass
class TurnSettings:
    """Why: the turn reads ~20 parsed CLI flags; naming them decouples the
    service from ``argparse``.
    What: process-wide turn options; ``from_args`` copies same-named attributes.
    Test: ``TurnSettings.from_args(Namespace(max_turns=3)).max_turns == 3``.
    """

    permission_mode: str | None = None
    allowed_tools: list[str] | None = None
    block_tools: list[str] | None = None
    deny_dangerous: bool = False
    max_turns: int | None = None
    latency_tolerance: str | None = None
    max_cost_level: str | None = None
    latency_preference: str | None = None
    cost_preference: str | None = None
    coding_strength: str | None = None
    context_tokens: int | None = None
    vision: bool = False
    reasoning: bool = False
    prefer_local: bool = False
    dry_run: bool = False
    show_plan: bool = False
    no_llm_route: bool = False
    no_memory: bool = False
    api_key: str | None = None
    base_url: str | None = None
    mcp_servers: dict[str, Any] | None = None
    #: e2 B1.4 (``--critic-blocking``, DN-e2-3): a per-step critic BLOCK
    #: pauses the chain before the next step (console/headless) or stops it
    #: (REPL/one-shot CLI); off = no hook, chains never pause.
    critic_blocking: bool = False
    #: MAE-227 review: a console turn with chain on starts fresh and carries
    #: at most this many recent exchanges (user + assistant) as its
    #: transcript, each message cut to a ``_handoff_excerpt``.
    chain_transcript_turns: int = 6

    @classmethod
    def from_args(cls, args: Any, **overrides: Any) -> TurnSettings:
        """Why/What: build settings from an ``argparse.Namespace`` (missing
        attributes keep their defaults), then apply ``overrides``.
        Test: from_args(Namespace(vision=True), max_turns=2) -> vision=True, max_turns=2.
        """
        values = {f.name: getattr(args, f.name) for f in fields(cls) if hasattr(args, f.name)}
        return cls(**{**values, **overrides})


@dataclass
class TurnOutcome:
    """Why: callers render or serialize a turn without re-deriving its effects.
    What: the result (None when the turn stopped early), ids, the selected
    runtime/model, user-facing notices, the awaiting-input batch (returned,
    never asked) and cancel/error status. ``executed`` is True once
    ``pm.handle`` was attempted; ``session_id`` is set only when this turn
    updated it.
    Test: a cancelled turn has ``cancelled=True``, ``result=None``, ``executed=True``.
    """

    run_id: str
    result: AgentResult | None = None
    session_id: str | None = None
    runtime: str | None = None
    model: str | None = None
    artifact_warning: str | None = None
    milestone_update: str | None = None
    awaiting: AwaitingInputBatch | None = None
    cancelled: bool = False
    error: str | None = None
    executed: bool = False
