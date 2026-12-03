"""Who answers a paused critic gate (e2 B1.4; spec ``docs/spec-critic-blocking.md`` §4.1, §4.2).

Why: ``--critic-blocking`` pauses a chain on a per-step BLOCK. In the console
the browser answers (``WebIO``), a headless caller answers from its seeded
answers (``HeadlessIO``), and the REPL and the one-shot CLI never prompt
(DN-e2-3): a ``TerminalIO`` prompt would run under the spinner and fight the
Esc-Esc reader the golden pins.

What: ``resolve_gate_hook`` (precedence explicit > io-derived > None, never
from an IO that owns the terminal), ``io_gate_hook`` (asks
``confirm("critic.gate", ...)`` and maps the answer, DN-e2-2 / R2) and
``gate_message`` (the confirm's text, CB-1).

Test: tests/test_turn_service.py (precedence, TerminalIO, HeadlessIO seeded
and unseeded, None and OperatorCancelled) and tests/test_ui_critic_gate.py.
"""

from __future__ import annotations

from open_maestro.orchestrator.gate_hook import CriticGateAnswer, CriticGateHook, CriticGateInfo
from open_maestro.turns.io import CRITIC_GATE, HeadlessIO, OperatorIO, esc_as_none

#: Files named in a gate's confirm message before "and N more".
MESSAGE_FILES = 5


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def gate_message(info: CriticGateInfo, timeout_seconds: float | None) -> str:
    """Why: CB-1: ``confirm`` carries only a message, so the operator must read
    the gate's verdict, step, files and deadline there.
    What: "Critic BLOCK (gate n) after step s/t (agent): k findings in files.
    Approve (Yes) to continue with step s+1; reject (No) stops the chain. No
    answer in m minutes = reject." ``files`` names at most ``MESSAGE_FILES``
    (then "and N more"), so the deadline stays visible and last; it is only
    there when the IO has a timeout (``m`` from it, not hard-coded).
    Test: gate_message(info, 1800) ends "No answer in 30 minutes = reject."
    """
    files = ", ".join(info.files[:MESSAGE_FILES]) or "the step's changes"
    if len(info.files) > MESSAGE_FILES:
        files += f" and {len(info.files) - MESSAGE_FILES} more"
    text = (
        f"Critic {info.verdict} (gate {info.gate}) after step {info.step}/{info.total} "
        f"({info.agent_id}): {_plural(len(info.findings), 'finding')} in {files}. "
        f"Approve (Yes) to continue with step {info.step + 1}; reject (No) stops the chain."
    )
    if timeout_seconds:
        minutes = round(timeout_seconds / 60, 2)
        text += f" No answer in {minutes:g} minute{'' if minutes == 1 else 's'} = reject."
    return text


def answers_without_terminal(io: OperatorIO) -> bool:
    """Why: DN-e2-3: a hook is derived only for an IO that can answer without
    owning the terminal (``WebIO``, ``HeadlessIO``), never for ``TerminalIO``.
    What: the IO class's opt-in ``answers_without_terminal`` flag (False when absent).
    Test: HeadlessIO() -> True; a TerminalIO -> False.
    """
    return bool(getattr(io, "answers_without_terminal", False))


def io_gate_hook(io: OperatorIO) -> CriticGateHook:
    """Why: the console card and a headless caller's seeded answer decide a
    paused gate (spec §4.1, §4.2 steps 4-6).
    What: asks ``confirm("critic.gate", gate_message(...), default=False)``
    through ``esc_as_none``; ``True`` -> approve/operator; ``False`` ->
    reject/operator, except an unseeded ``HeadlessIO``'s ``False`` ->
    reject/auto (R2); ``None`` or ``OperatorCancelled`` -> reject/auto.
    Test: HeadlessIO() -> CriticGateAnswer("reject", "auto").
    """

    async def hook(info: CriticGateInfo) -> CriticGateAnswer:
        # Read before asking: the seeded answer is the caller's decision (R2).
        seeded = not isinstance(io, HeadlessIO) or CRITIC_GATE in io.answers
        message = gate_message(info, getattr(io, "timeout", None))
        answer = await esc_as_none(io.confirm(CRITIC_GATE, message, default=False))
        if answer is True:
            return CriticGateAnswer("approve", "operator")
        if answer is False and seeded:
            return CriticGateAnswer("reject", "operator")
        return CriticGateAnswer("reject", "auto")

    return hook


def resolve_gate_hook(
    explicit: CriticGateHook | None, *, blocking: bool, io: OperatorIO
) -> CriticGateHook | None:
    """Why: DN-e2-3: one precedence rule for every surface, and no path that
    could put a terminal prompt under the REPL's spinner.
    What: ``explicit`` when given; else, with ``blocking`` on and an IO that
    answers without the terminal, ``io_gate_hook(io)``; else None (flag off ->
    no hook -> the chain's control path is today's).
    Test: tests/test_turn_service.py TestCriticGateHook.
    """
    if explicit is not None:
        return explicit
    if blocking and answers_without_terminal(io):
        return io_gate_hook(io)
    return None
