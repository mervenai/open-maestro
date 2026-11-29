"""TerminalIO: the REPL's ``OperatorIO`` (MAE-111, design §7.5).

Each primitive renders exactly what the REPL showed before the protocol
existed: questionary ``confirm``/``select``/``checkbox``/``text`` with the Esc
binding, cooked-mode line input for playbook answers, the existing
awaiting-input Q&A, and ``print`` for notices. The REPL's line readers and its
rulings dialogue are injected (they live in ``interactive``; the REPL passes
late-binding wrappers so patching them there keeps working), which keeps this
module free of an import cycle.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from open_maestro.awaiting_input import AwaitingInputBatch
from open_maestro.turns.io import PLAYBOOK_INPUT_PREFIX, Choice, NotifyLevel
from open_maestro.turns.models import TUICancelled

LineReader = Callable[[str], Awaitable[str]]
RulingsDialogue = Callable[[AwaitingInputBatch], Awaitable[dict[str, str] | None]]


def _add_escape_binding(question: Any) -> None:
    """Add an Escape key binding that cancels a questionary prompt."""
    from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
    from prompt_toolkit.keys import Keys

    existing = question.application.key_bindings

    new_kb = KeyBindings()

    @new_kb.add(Keys.Escape, eager=True)
    def _cancel(event: Any) -> None:
        event.app.exit(exception=TUICancelled, style="class:aborting")

    if existing is None:
        question.application.key_bindings = new_kb
    elif hasattr(existing, "add"):
        existing.add(Keys.Escape, eager=True)(_cancel)
    else:
        # prompt_toolkit may return a merged key bindings object; wrap it.
        question.application.key_bindings = merge_key_bindings([existing, new_kb])


async def _run_question(question: Any) -> Any:
    """Why/What: run a questionary prompt with the Esc binding; Esc -> None.
    Test: a fake question whose run_async raises TUICancelled returns None."""
    _add_escape_binding(question)
    try:
        return await question.application.run_async()
    except TUICancelled:
        return None


def _questionary_choices(choices: list[Choice]) -> list[Any]:
    """Why/What: protocol choices -> questionary.Choice (title, value).
    Test: [Choice("a", "1")] -> one questionary.Choice with value "1"."""
    import questionary

    return [questionary.Choice(title=c.title, value=c.value) for c in choices]


class TerminalIO:
    """Why: the REPL answers every turn interaction in the terminal, with the
    same prompts and transcript as before MAE-111.
    What: ``OperatorIO`` over questionary (Esc -> None). Playbook input keys
    use cooked-mode line input instead (``read_simple`` on a TTY, ``read_line``
    otherwise; EOF/Ctrl+C answer ""), so pasted answers stay visible and piped
    stdin works. ``rulings`` runs the injected awaiting-input dialogue.
    Test: tests/test_operator_io.py patches questionary and asserts pass-through;
    tests/test_interactive_golden.py pins the transcript.
    """

    def __init__(
        self,
        *,
        read_line: LineReader,
        read_simple: Callable[[str], str],
        ask_rulings: RulingsDialogue,
    ) -> None:
        self.read_line = read_line
        self.read_simple = read_simple
        self.ask_rulings = ask_rulings

    async def confirm(self, key: str, message: str, default: bool = False) -> bool | None:
        import questionary

        result = await _run_question(questionary.confirm(message, default=default))
        return None if result is None else bool(result)

    async def select(self, key: str, message: str, choices: list[Choice]) -> str | None:
        import questionary

        question = questionary.select(message, choices=_questionary_choices(choices))
        return await _run_question(question)

    async def checkbox(self, key: str, message: str, choices: list[Choice]) -> list[str] | None:
        import questionary

        question = questionary.checkbox(message, choices=_questionary_choices(choices))
        return await _run_question(question)

    async def text(
        self, key: str, message: str, default: str = "", multiline: bool = False
    ) -> str | None:
        if key.startswith(PLAYBOOK_INPUT_PREFIX):
            return await self._read_answer(f"? {message}{f' [{default}]' if default else ''}: ")
        import questionary

        question = questionary.text(message, default=default, multiline=multiline)
        return await _run_question(question)

    async def _read_answer(self, prompt: str) -> str:
        """Why/What: one cooked-mode line (EOF/Ctrl+C -> ""), as the playbook
        loop always read it. Test: read_line raising EOFError returns ""."""
        try:
            if sys.stdin.isatty():
                loop = asyncio.get_running_loop()
                return await loop.run_in_executor(None, self.read_simple, prompt)
            return await self.read_line(prompt)
        except (EOFError, KeyboardInterrupt):
            return ""

    async def rulings(self, batch: AwaitingInputBatch) -> dict[str, str] | None:
        return await self.ask_rulings(batch)

    async def notify(self, level: NotifyLevel, message: str) -> None:
        print(message, file=sys.stdout if level == "info" else sys.stderr)
