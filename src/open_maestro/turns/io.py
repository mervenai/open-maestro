"""OperatorIO: every blocking operator interaction in a turn (MAE-111, design §7.5).

A turn asks the operator only through these primitives, so the terminal
(``turns.terminal_io.TerminalIO``), headless callers (``HeadlessIO``) and the
Phase 1 web console (``WebIO``) each answer in their own way. The higher-level
dialogues (playbook inputs, repo clarification, awaiting-input rulings) live in
``turns.flows`` and ``turns.repo_clarify`` and are written against this protocol.

Each interaction has a stable ``key``. Returning ``None`` or raising
``OperatorCancelled`` means the operator pressed Esc. What Esc does depends on
the interaction: at ``repo.clarify*`` it skips the clarification, at
``awaiting.rulings`` it postpones the rulings, at ``critic.gate`` it rejects
the paused chain step (the run ends ``failed`` / ``critic_rejected``, e2
B1.4), and everywhere else it cancels the turn (``TurnOutcome.cancelled``).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypeVar

from open_maestro.awaiting_input import AwaitingInputBatch

logger = logging.getLogger(__name__)

T = TypeVar("T")
NotifyLevel = Literal["info", "warning", "error"]

# Interaction keys (stable: the web console and recorded answers address them).
ESCALATION_CONFIRM = "escalation.confirm"
REPO_CLARIFY = "repo.clarify"  # which repository to analyze (select)
REPO_CLARIFY_PATH = "repo.clarify.path"  # "Other local path..." (text)
REPO_CLARIFY_URL = "repo.clarify.url"  # "Clone remote repo..." URL (text)
REPO_CLARIFY_CLONE_PATH = "repo.clarify.clone_path"  # clone destination (text)
REPO_CLARIFY_ORG = "repo.clarify.org"  # GitHub organization (text)
REPO_CLARIFY_ORG_REPOS = "repo.clarify.org_repos"  # repos to clone (checkbox)
REPO_CLARIFY_ORG_DIR = "repo.clarify.org_dir"  # folder for the org clones (text)
AWAITING_RULINGS = "awaiting.rulings"  # the ``rulings`` primitive
PLAYBOOK_INPUT_PREFIX = "playbook.input:"  # + "<prompt_id>:<input name>" (text)
# REPL pre-turn pickers (before a TurnRequest exists; the web Launch screen
# collects these itself). Reserved so both surfaces use the same names.
PROMPTS_SELECT = "prompts.select"
PROMPT_ACTION = "prompt.action"
PROMPT_EDIT = "prompt.edit"
MILESTONE_REVISIT = "milestone.revisit"
# e2 B1.4 (spec §4.2): a paused chain's BLOCK gate (confirm; Esc/None = reject).
CRITIC_GATE = "critic.gate"


def playbook_input_key(prompt_id: str, name: str) -> str:
    """Why/What: the key of one playbook input question.
    Test: playbook_input_key("golden-001", "client") == "playbook.input:golden-001:client".
    """
    return f"{PLAYBOOK_INPUT_PREFIX}{prompt_id}:{name}"


class OperatorCancelled(Exception):  # noqa: N818 - design §7.5 name
    """Why/What: raised by an OperatorIO primitive when the operator cancels
    (Esc, a web timeout); handled exactly like a ``None`` answer.
    Test: a stub raising it from ``text`` gives ``TurnOutcome(cancelled=True)``.
    """


@dataclass(frozen=True)
class Choice:
    """Why/What: one option of a ``select``/``checkbox``: shown ``title``,
    returned ``value``. Test: Choice("Skip", "skip").value == "skip"."""

    title: str
    value: str


class OperatorIO(Protocol):
    """Why: a turn must be answerable from a terminal, a browser or a script.
    What: the six primitives a turn uses; ``None`` = Esc (see module docstring).
    Test: tests/test_operator_io.py records every call of a stub implementation.
    """

    async def confirm(self, key: str, message: str, default: bool = False) -> bool | None:
        """Yes/no question; ``default`` is the Enter answer."""
        ...

    async def select(self, key: str, message: str, choices: list[Choice]) -> str | None:
        """Pick one ``Choice.value``."""
        ...

    async def checkbox(self, key: str, message: str, choices: list[Choice]) -> list[str] | None:
        """Pick any number of ``Choice.value``s."""
        ...

    async def text(
        self, key: str, message: str, default: str = "", multiline: bool = False
    ) -> str | None:
        """Free text; ``default`` is prefilled (or shown) as the Enter answer."""
        ...

    async def rulings(self, batch: AwaitingInputBatch) -> dict[str, str] | None:
        """Rulings on an agent's awaiting-input questions ({question id: answer})."""
        ...

    async def notify(self, level: NotifyLevel, message: str) -> None:
        """Non-blocking notice to the operator."""
        ...


async def esc_as_none(answer: Awaitable[T]) -> T | None:
    """Why: callers treat ``None`` and ``OperatorCancelled`` the same (Esc).
    What: awaits ``answer``; returns None when it raises ``OperatorCancelled``.
    Test: await esc_as_none(raises_cancelled()) is None; a plain value passes through.
    """
    try:
        return await answer
    except OperatorCancelled:
        return None


class HeadlessIO:
    """Why: tests and headless callers need a turn that never blocks on a human.
    What: answers from ``answers`` ({key: value}) when the key is seeded; else
    ``confirm`` -> False (never approve a frontier escalation unattended),
    ``select``/``checkbox``/``text``/``rulings`` -> None (Esc). ``rulings`` uses
    the ``awaiting.rulings`` key. ``notify`` logs. ``asked`` lists every key asked.
    Test: HeadlessIO(answers={"playbook.input:golden-001:client": "Acme"}) drives
    the golden playbook turn without a terminal.
    """

    #: Answers without owning a terminal, so ``--critic-blocking`` may ask it
    #: ``critic.gate`` (e2 B1.4, DN-e2-3; unseeded = reject, R2).
    answers_without_terminal = True

    def __init__(self, answers: Mapping[str, Any] | None = None) -> None:
        self.answers = dict(answers or {})
        self.asked: list[str] = []

    def _answer(self, key: str, fallback: Any = None) -> Any:
        self.asked.append(key)
        return self.answers.get(key, fallback)

    async def confirm(self, key: str, message: str, default: bool = False) -> bool | None:
        return self._answer(key, False)

    async def select(self, key: str, message: str, choices: list[Choice]) -> str | None:
        return self._answer(key)

    async def checkbox(self, key: str, message: str, choices: list[Choice]) -> list[str] | None:
        return self._answer(key)

    async def text(
        self, key: str, message: str, default: str = "", multiline: bool = False
    ) -> str | None:
        return self._answer(key)

    async def rulings(self, batch: AwaitingInputBatch) -> dict[str, str] | None:
        return self._answer(AWAITING_RULINGS)

    async def notify(self, level: NotifyLevel, message: str) -> None:
        logger.log(logging.INFO if level == "info" else logging.WARNING, "%s", message)
