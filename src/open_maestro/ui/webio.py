"""``WebIO``: the console's ``OperatorIO`` (MAE-128, design §7.5).

The Launch screen collects playbook inputs before a run starts, so ``WebIO``
only answers the mid-turn surprises (escalation confirm, repo clarification).
Each ``confirm``/``select``/``checkbox``/``text`` call:

1. creates a :class:`PendingInteraction` (id, the turn's ``run_id``, key, kind,
   message, choices, default) and a Future;
2. emits ``interaction.requested`` on the bus (so SSE and the run's ``.ndjson``
   sidecar see it);
3. waits up to 30 minutes for ``POST /api/interactions/{id}`` to resolve it.

A timeout, ``{"value": null}`` or a cancelled run answer ``None`` (Esc), and
``interaction.resolved`` is emitted in every case. ``rulings`` returns ``None``:
awaiting-input questions are answered in the Inbox from the marker, never
mid-turn. ``notify`` emits a ``notice {level, message}`` event for a toast.
``gh`` cloning is disabled in the web flow (design §7.5), so the clone and
GitHub-org choices of ``repo.clarify`` are filtered out.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from open_maestro.awaiting_input import AwaitingInputBatch
from open_maestro.events.bus import EventBus
from open_maestro.events.context import run_id as run_id_var
from open_maestro.turns.io import Choice, NotifyLevel

logger = logging.getLogger(__name__)

INTERACTION_TIMEOUT_SECONDS = 30 * 60
REQUESTED = "interaction.requested"
RESOLVED = "interaction.resolved"
NOTICE = "notice"
#: ``repo.clarify`` choice values that start a ``gh`` clone (disabled in v1).
_CLONE_VALUES = ("__clone__", "__clone_prompt__", "__org__")
_RESOLVED_MEMORY = 256

Kind = Literal["confirm", "select", "checkbox", "text"]


class InteractionNotFound(KeyError):  # noqa: N818 - reads as a status
    """Why/What: ``resolve`` on an id this console never issued (404).
    Test: WebIO(bus).resolve("nope", 1) raises it."""


class InteractionAlreadyResolved(RuntimeError):  # noqa: N818 - reads as a status
    """Why/What: ``resolve`` on an id that was answered, timed out or cancelled (409).
    Test: resolving the same id twice raises it the second time."""


class InvalidInteractionValue(ValueError):  # noqa: N818 - reads as a status
    """Why/What: the value does not fit the interaction's kind or choices (422).
    Test: a select answered with a value outside its choices raises it."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class PendingInteraction:
    """Why: the Inbox lists open questions and the POST route answers them by id.
    What: one outstanding operator question and the Future its turn awaits.
    Test: to_json() has id, run_id, key, kind, message, choices, default, created.
    """

    id: str
    run_id: str | None
    key: str
    kind: Kind
    message: str
    choices: list[Choice] | None = None
    default: Any = None
    created: str = field(default_factory=_now)
    future: asyncio.Future[Any] = field(
        default_factory=lambda: asyncio.get_running_loop().create_future()
    )

    def to_json(self) -> dict[str, Any]:
        """What: the ``GET /api/interactions`` item; ``choices`` (select/checkbox
        only) are ``{value, label}``, the shape the console SPA reads.
        Test: a confirm has no "choices" key."""
        body: dict[str, Any] = {
            "id": self.id,
            "run_id": self.run_id,
            "key": self.key,
            "kind": self.kind,
            "message": self.message,
            "default": self.default,
            "created": self.created,
        }
        if self.choices is not None:
            body["choices"] = [{"value": c.value, "label": c.title} for c in self.choices]
        return body

    def coerce(self, value: Any) -> Any:
        """Why: a browser can send anything; the turn must get the primitive's type.
        What: validates ``value`` for this kind (None is always allowed: Esc).
        Test: confirm accepts True; select rejects a value outside its choices.
        """
        if value is None:
            return None
        allowed = {c.value for c in self.choices or []}
        if self.kind == "confirm" and isinstance(value, bool):
            return value
        if self.kind == "text" and isinstance(value, str):
            return value
        if self.kind == "select" and isinstance(value, str) and value in allowed:
            return value
        if (
            self.kind == "checkbox"
            and isinstance(value, list)
            and all(isinstance(v, str) and v in allowed for v in value)
        ):
            return list(value)
        raise InvalidInteractionValue(f"value {value!r} is not valid for a {self.kind} interaction")


def _web_choices(key: str, choices: list[Choice]) -> list[Choice]:
    """Why: ``gh`` cloning is disabled in the web flow (design §7.5, build plan B9).
    What: drops clone/org choices from ``repo.clarify`` selects; other keys untouched.
    Test: [Choice("Clone", "__clone__:x"), Choice("Here", "/p")] -> only "/p" kept.
    """
    if not key.startswith("repo.clarify"):
        return list(choices)
    return [c for c in choices if not c.value.startswith(_CLONE_VALUES)]


class WebIO:
    """Why: a turn launched from the browser must be answerable from the browser.
    What: ``OperatorIO`` whose blocking primitives become pending interactions
    resolved through ``resolve(id, value)``; see the module docstring.
    Test: tests/test_ui_interactions.py (escalation confirm round trip, timeout,
    double resolve, value validation).
    """

    #: Answers from the browser, never the terminal, so ``--critic-blocking``
    #: asks it ``critic.gate`` (e2 B1.4, DN-e2-3).
    answers_without_terminal = True

    def __init__(self, bus: EventBus, *, timeout: float = INTERACTION_TIMEOUT_SECONDS) -> None:
        self.bus = bus
        self.timeout = timeout
        self._pending: dict[str, PendingInteraction] = {}
        self._resolved: OrderedDict[str, None] = OrderedDict()

    def pending(self) -> list[PendingInteraction]:
        """What: open interactions, oldest first. Test: empty when nothing is asked."""
        return sorted(self._pending.values(), key=lambda p: p.created)

    def resolve(self, interaction_id: str, value: Any) -> None:
        """Why: ``POST /api/interactions/{id}`` answers a waiting turn.
        What: validates and sets the Future's result (the waiter emits
        ``interaction.resolved``). Raises InteractionNotFound (unknown id),
        InteractionAlreadyResolved (answered before) or InvalidInteractionValue.
        Test: resolve(id, True) makes the awaiting confirm() return True.
        """
        item = self._pending.get(interaction_id)
        if item is None:
            if interaction_id in self._resolved:
                raise InteractionAlreadyResolved(interaction_id)
            raise InteractionNotFound(interaction_id)
        answer = item.coerce(value)
        if item.future.done():
            raise InteractionAlreadyResolved(interaction_id)
        item.future.set_result(answer)
        self._forget(item.id)  # a second POST before the waiter wakes is a 409, not a 202

    def _forget(self, interaction_id: str) -> None:
        self._pending.pop(interaction_id, None)
        self._resolved[interaction_id] = None
        while len(self._resolved) > _RESOLVED_MEMORY:
            self._resolved.popitem(last=False)

    async def _ask(
        self,
        kind: Kind,
        key: str,
        message: str,
        *,
        choices: list[Choice] | None = None,
        default: Any = None,
    ) -> Any:
        """Why: one code path for the four blocking primitives.
        What: registers, announces, waits (timeout -> None), always cleans up and
        emits ``interaction.resolved``; a cancelled turn re-raises CancelledError,
        also when the cancel lands while ``interaction.resolved`` is being emitted.
        Test: timeout=0.01 and no answer -> None and the item is gone.
        """
        item = PendingInteraction(
            id=secrets.token_hex(8),
            run_id=run_id_var.get(),
            key=key,
            kind=kind,
            message=message,
            choices=choices,
            default=default,
        )
        self._pending[item.id] = item
        outcome = "cancelled"
        try:
            await self.bus.emit(REQUESTED, item.to_json())
            try:
                answer = await asyncio.wait_for(asyncio.shield(item.future), self.timeout)
            except TimeoutError:
                logger.info("Interaction %s (%s) timed out; cancelling", item.id, key)
                return None
            outcome = "answered" if answer is not None else "cancelled"
            return answer
        finally:
            if not item.future.done():
                item.future.cancel()
            self._forget(item.id)
            payload = {"id": item.id, "key": key, "outcome": outcome}
            # Shielded, so the announcement completes; a cancel of this turn
            # that lands meanwhile propagates (it must not be lost).
            await asyncio.shield(self.bus.emit(RESOLVED, payload))

    async def confirm(self, key: str, message: str, default: bool = False) -> bool | None:
        answer: bool | None = await self._ask("confirm", key, message, default=default)
        return answer

    async def select(self, key: str, message: str, choices: list[Choice]) -> str | None:
        answer: str | None = await self._ask(
            "select", key, message, choices=_web_choices(key, choices)
        )
        return answer

    async def checkbox(self, key: str, message: str, choices: list[Choice]) -> list[str] | None:
        answer: list[str] | None = await self._ask(
            "checkbox", key, message, choices=_web_choices(key, choices), default=[]
        )
        return answer

    async def text(
        self, key: str, message: str, default: str = "", multiline: bool = False
    ) -> str | None:
        answer: str | None = await self._ask("text", key, message, default=default)
        return answer

    async def rulings(self, batch: AwaitingInputBatch) -> dict[str, str] | None:
        """Why/What: postpone; the Inbox answers from the marker after the run.
        Test: returns None and leaves the marker in place."""
        return None

    async def notify(self, level: NotifyLevel, message: str) -> None:
        """Why/What: a ``notice {level, message}`` bus event the UI shows as a toast.
        Test: notify("warning", "x") emits notice with level "warning"."""
        await self.bus.emit(NOTICE, {"level": level, "message": message.strip()})

    def cancel_all(self) -> None:
        """Why: shutdown must not leave a turn waiting 30 minutes.
        What: every pending Future gets ``None`` (Esc). Test: pending() is empty after."""
        for item in list(self._pending.values()):
            if not item.future.done():
                item.future.set_result(None)
