"""The blocking critic gate's hook contract (e2 B1.4; spec ``docs/spec-critic-blocking.md`` §4).

Why: with ``--critic-blocking`` a chain pauses between steps when the per-step
code critic says BLOCK, and asks someone (a browser card, a seeded headless
answer, or a fail-closed REPL/CLI stop) whether to continue. The orchestrator
must not know who answers, so it awaits an injected callable (DN-e2-1) and
never imports ``turns.io``.

What: ``CriticGateInfo`` (what the hook is told), ``CriticGateAnswer`` (what it
returns, R1), the ``CriticGateHook`` type, ``GateCounter`` (the run-level gate
number ``n``, R3 / D-B) and ``fail_closed_hook`` (the REPL's and one-shot CLI's
hook: reject without prompting, DN-e2-3).

Test: tests/test_critic_blocking.py.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from open_maestro.events.context import run_id

GateDecision = Literal["approve", "reject"]
GateDecidedBy = Literal["operator", "auto"]
#: The record and event words for the two live answers (spec §2).
DECISION_WORDS: dict[str, str] = {"approve": "approved", "reject": "rejected"}
#: ``metadata["error"]`` of a chain result stopped at a rejected gate (DN-e2-2).
CRITIC_REJECTED = "critic_rejected"


@dataclass(frozen=True)
class CriticGateInfo:
    """Why: the operator decides on a BLOCK with the gate's details in front of them (CB-1).
    What: gate number ``gate`` (the run's ``n``), the BLOCKed ``step`` of
    ``total``, the step's ``agent_id``, the ``verdict``, the reviewed
    ``files``, the parsed ``findings`` (``[{loc?, text}]``) and the ``critic`` agent.
    Test: CriticGateInfo(1, 1, 2, "engineer", "BLOCK").files == [].
    """

    gate: int
    step: int
    total: int
    agent_id: str
    verdict: str
    files: list[str] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    critic: str = "code-critic"


@dataclass(frozen=True)
class CriticGateAnswer:
    """Why: R1: the chain emits ``critic.decision`` itself, and DN-e2-2 needs
    ``decided_by`` on it, so the hook says who decided.
    What: ``decision`` (``approve`` continues, ``reject`` stops the chain) and
    ``decided_by`` (``operator`` when a person answered, else ``auto``).
    Test: CriticGateAnswer("reject", "auto").word == "rejected".
    """

    decision: GateDecision
    decided_by: GateDecidedBy = "operator"

    @property
    def word(self) -> str:
        """What: the record/event word, ``approved`` or ``rejected``."""
        return DECISION_WORDS[self.decision]


CriticGateHook = Callable[[CriticGateInfo], Awaitable[CriticGateAnswer]]


class GateCounter:
    """Why: R3 / D-B: a gate's number ``n`` must equal the recorder's numbering
    of the run's ``chain.critic_gate`` events, though a quota fallback re-runs
    ``_execute_once`` with a new ``ChainExecutor`` and a dead-session retry calls
    ``handle`` twice in one run.
    What: ``take()`` returns the next 1-based number for the bound run id
    (``events.context.run_id``), restarting at 1 when the run id changes.
    Invariant: ``take()`` is called exactly once per ``chain.critic_gate``
    event, and only by the code that emits it (the PM, chain and swarm critic
    paths), so ``n`` here equals ``RunRecorder``'s count of the run's gate
    events and a live ``critic.decision {n}`` lands on the right gate. An
    emitter that skips ``take()`` shifts every later number: a scripted
    runtime must therefore not replay ``chain.critic_gate`` itself in a run
    that has a gate hook (``--critic-blocking``); let the chain's critic pass
    emit it. (``n`` is not derived from the recorder: the orchestrator has no
    handle on it, and the advisory path must not depend on one.)
    Test: two takes in run A -> 1, 2; then one in run B -> 1.
    """

    def __init__(self) -> None:
        self._run: str | None = None
        self._count = 0

    def take(self) -> int:
        """What: the next gate number of the current run (see class docstring)."""
        current = run_id.get()
        if current != self._run:
            self._run, self._count = current, 0
        self._count += 1
        return self._count


def stop_message(info: CriticGateInfo) -> str:
    """Why/What: the REPL's and CLI's notice when a fail-closed hook stops a
    chain (spec §4.1): "Chain stopped after step s/t: critic BLOCK (--critic-blocking)".
    Test: stop_message(CriticGateInfo(1, 1, 2, "engineer", "BLOCK")) names "step 1/2".
    """
    return f"Chain stopped after step {info.step}/{info.total}: critic BLOCK (--critic-blocking)"


def fail_closed_hook(
    notify: Callable[[str], Awaitable[None] | None] | None = None,
) -> CriticGateHook:
    """Why: DN-e2-3: the REPL and the one-shot CLI never prompt (a questionary
    prompt would fight the spinner), yet ``--critic-blocking`` must still stop
    the chain before more code is written.
    What: a hook that calls ``notify(stop_message(info))`` (sync or async) when
    given and returns ``CriticGateAnswer("reject", "auto")``.
    Test: await fail_closed_hook()(info) == CriticGateAnswer("reject", "auto").
    """

    async def hook(info: CriticGateInfo) -> CriticGateAnswer:
        if notify is not None:
            pending = notify(stop_message(info))
            if pending is not None:
                await pending
        return CriticGateAnswer("reject", "auto")

    return hook
