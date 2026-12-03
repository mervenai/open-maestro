"""Critic gates on a run record (e2 slice B1.2; build plan DN-e2-4, DN-e2-5).

Why: every critic pass (the chain's per-step code critic, the single-agent
code critic, the artifact critic and the swarm aggregate critic) emits one
``chain.critic_gate`` event, and the run record keeps one ``CriticGate`` row
per event, so the console can list findings and files per gate (MAE-132/AC1)
and a chained run's record no longer loses its verdict (MAE-204).

What: the verdict vocabulary (``PASS | WARN | BLOCK``; the critic's own
``APPROVE`` is normalised to ``PASS`` at the event, record and API boundary,
DN-e2-5, while terminal text keeps ``APPROVE``), ``normalize_verdict``,
``verdict_rank``, ``worst_verdict``, and the ``CriticFinding``/``CriticGate`` models.
A gate's ``decisions`` (``CriticDecision``) hold the post-hoc
``acknowledged``/``overridden`` decisions (B1.3, DN-e2-4) and, from B1.4, the
live ``approved``/``rejected`` answers; each decision is also a
``critic.decision`` event (spec §5.2).

This module imports pydantic and ``turns.models`` only: ``turns/records.py`` uses it and
``ui/contract.py`` re-exports it (``turns/`` never imports ``open_maestro.ui``).

Test: tests/test_run_records.py (gates collected from events, APPROVE → PASS
on read) and tests/test_critic_findings.py.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from open_maestro.turns.models import Surface

logger = logging.getLogger(__name__)

#: The ``chain.critic_gate`` event: one per critic pass, every critic path.
CRITIC_GATE_EVENT = "chain.critic_gate"
#: One per decision on a gate, live (B1.4) or post hoc (B1.3); spec §5.2.
CRITIC_DECISION_EVENT = "critic.decision"

Verdict = Literal["PASS", "WARN", "BLOCK"]
CriticScope = Literal["chain", "turn", "swarm"]
CriticMode = Literal["advisory", "blocking"]
CriticName = Literal["code-critic", "artifact-critic"]
#: ``approved``/``rejected``: live answers to a paused gate (B1.4);
#: ``acknowledged``/``overridden``: post-hoc decisions on an ended run (B1.3).
DecisionWord = Literal["approved", "rejected", "acknowledged", "overridden"]
#: The decisions ``POST /api/runs/{id}/critic-gates/{n}/decision`` accepts.
POST_HOC_DECISIONS: tuple[str, ...] = ("acknowledged", "overridden")
#: ``operator`` when a person answered; ``auto`` for a timeout, Esc or a fail-closed stop.
DecidedBy = Literal["operator", "auto"]

#: ``GET /api/project`` ``critic_mode`` (e2 B1.4, DN-e2-3).
CriticModeSetting = Literal["off", "advisory", "blocking"]
#: ``--no-critic-gate`` exports this as ``off`` (cli.py).
CRITIC_GATE_ENV = "MAESTRO_CRITIC_GATE"
#: ``--critic-blocking`` exports this as ``1``, so switcher-spawned consoles
#: (fixed argv, ui/consoles.py) inherit the flag (e2 B1.4, DN-e2-3).
CRITIC_BLOCKING_ENV = "MAESTRO_CRITIC_BLOCKING"
_OFF_WORDS = frozenset({"off", "0", "false", "no"})
_ON_WORDS = frozenset({"1", "true", "yes", "on"})

_RANK: dict[str, int] = {"PASS": 0, "WARN": 1, "BLOCK": 2}
_WORDS: dict[str, Verdict] = {"APPROVE": "PASS", "PASS": "PASS", "WARN": "WARN", "BLOCK": "BLOCK"}


def normalize_verdict(value: Any) -> Verdict | None:
    """Why: the critic says ``APPROVE``; the console, records and events say
    ``PASS`` (design D-8, DN-e2-5). Records written before e2 hold the raw word.
    What: upper-cases and strips ``value``; ``APPROVE`` -> ``PASS``; returns
    ``PASS``/``WARN``/``BLOCK``, or None for anything else (None, "", garbage).
    Test: normalize_verdict("approve") == "PASS"; ("Block") == "BLOCK"; ("maybe") is None.
    """
    if not isinstance(value, str):
        return None
    return _WORDS.get(value.strip().upper())


def verdict_rank(value: Any) -> int:
    """Why: one severity order for every verdict comparison (the chain's
    ``worst_verdict`` and the record's), so the two can never disagree.
    What: PASS/APPROVE 0, WARN 1, BLOCK 2; an unknown word ranks as WARN (the
    chain's default for an unparsed verdict).
    Test: verdict_rank("approve") == 0; ("BLOCK") == 2; ("maybe") == 1.
    """
    return _RANK[normalize_verdict(value) or "WARN"]


def worst_verdict(verdicts: list[Any]) -> Verdict | None:
    """Why: a run has one record-level ``critic_verdict`` though several gates ran.
    What: the most severe normalised verdict (BLOCK > WARN > PASS), None if none.
    Test: worst_verdict(["APPROVE", None, "WARN"]) == "WARN"; [] -> None.
    """
    known = [v for v in (normalize_verdict(x) for x in verdicts) if v is not None]
    return max(known, key=_RANK.__getitem__) if known else None


def critic_gate_enabled() -> bool:
    """Why: ``--no-critic-gate`` (and the demo) turn every critic pass off
    through ``MAESTRO_CRITIC_GATE``; ``ProjectManager`` and ``critic_mode`` must agree.
    What: False when the variable is ``off``/``0``/``false``/``no`` (any case), else True.
    Test: with MAESTRO_CRITIC_GATE=off -> False; unset -> True.
    """
    return os.environ.get(CRITIC_GATE_ENV, "").strip().lower() not in _OFF_WORDS


def critic_blocking_from_env() -> bool:
    """Why: a console spawned from the project switcher gets a fixed argv, so
    it learns ``--critic-blocking`` from the environment (DN-e2-3).
    What: True when ``MAESTRO_CRITIC_BLOCKING`` is ``1``/``true``/``yes``/``on``.
    Test: with MAESTRO_CRITIC_BLOCKING=1 -> True; unset or "0" -> False.
    """
    return os.environ.get(CRITIC_BLOCKING_ENV, "").strip().lower() in _ON_WORDS


def critic_mode(blocking: bool) -> CriticModeSetting:
    """Why: the Launch sheet shows "Critic: blocking/advisory/off" read-only
    (DN-e2-3); the demo sets the gate off, so it reads ``off``.
    What: ``off`` when the critic gate is disabled, else ``blocking`` when
    ``blocking``, else ``advisory``.
    Test: critic_mode(True) == "blocking"; with MAESTRO_CRITIC_GATE=off -> "off".
    """
    if not critic_gate_enabled():
        return "off"
    return "blocking" if blocking else "advisory"


class CriticFinding(BaseModel):
    """Why/What: one finding of a critic pass: an optional ``loc`` (``path:line``
    or a path) and its ``text`` (DN-e2-4).
    Test: CriticFinding(text="x").loc is None."""

    # ``loc`` stays optional in the schema: an event omits it when unknown.
    model_config = ConfigDict(extra="ignore")

    loc: str | None = None
    text: str


class CriticGatePayload(BaseModel):
    """Why: one payload contract for every critic path (DN-e2-5), the shape the
    demo script already emits (``ui/demo/script.yaml`` design-001).
    What: ``{verdict, critic, scope, mode, step?, total?, step_agent, files,
    findings, review_path?}``. ``step``/``total`` are set for chain gates;
    ``review_path`` for the artifact critic's written review. Unknown keys
    (the bus's ``run_id``) are ignored.
    Test: CriticGatePayload(verdict="APPROVE").verdict == "PASS".
    """

    # Defaulted keys stay optional in the schema: an event omits ``step``,
    # ``total`` and ``review_path`` when they do not apply.
    model_config = ConfigDict(extra="ignore")

    verdict: Verdict
    critic: CriticName = "code-critic"
    scope: CriticScope = "turn"
    mode: CriticMode = "advisory"
    step: int | None = None
    total: int | None = None
    step_agent: str | None = None
    files: list[str] = Field(default_factory=list)
    findings: list[CriticFinding] = Field(default_factory=list)
    review_path: str | None = None

    @field_validator("verdict", mode="before")
    @classmethod
    def _normalise(cls, value: Any) -> Any:
        return normalize_verdict(value) or value


class CriticDecision(BaseModel):
    """Why: MAE-132/AC3: an acknowledge or override is recorded on the run
    record with who, when and the note (DN-e2-4, spec §5.3); not in the
    GateLedger, whose ``check()`` drives milestone completion.
    What: ``{decision, decided_by, note, at, surface}``. A post-hoc override of
    a BLOCK changes nothing downstream (OQ-e2-2); it is only recorded.
    Decisions are appended, never edited.
    Test: CriticDecision(decision="acknowledged", at=now, surface="ui").decided_by == "operator".
    """

    model_config = ConfigDict(extra="ignore", json_schema_serialization_defaults_required=True)

    decision: DecisionWord
    decided_by: DecidedBy = "operator"
    note: str | None = None
    at: datetime
    # Where it was decided: the run's ``RunRecord.surface`` for a live answer
    # (B1.4), ``ui`` for a post-hoc decision.
    surface: Surface


class CriticGate(CriticGatePayload):
    """Why: the run record keeps every gate of the run (DN-e2-4), so the Gates
    screen can list findings and files per gate and record decisions on it.
    What: a ``CriticGatePayload`` plus ``n``, its 1-based order in the run, and
    ``decisions`` (oldest first; empty in records written before B1.3).
    Test: CriticGate.from_event(1, {"verdict": "WARN"}).n == 1.
    """

    #: A record row always carries every key (response schema, DN-e2-10).
    model_config = ConfigDict(extra="ignore", json_schema_serialization_defaults_required=True)

    n: int
    # e2 B1.3 (DN-e2-4, additive): records written before it load with [].
    decisions: list[CriticDecision] = Field(default_factory=list)

    @classmethod
    def from_event(cls, n: int, payload: dict[str, Any]) -> CriticGate | None:
        """Why/What: the ``n``-th ``chain.critic_gate`` payload as a gate, or None
        (logged) when it does not validate; a bad event never breaks a record.
        Test: from_event(1, {"verdict": "nope"}) is None."""
        try:
            return cls.model_validate({**payload, "n": n})
        except Exception as exc:
            logger.debug("Skipping malformed critic gate %r: %s", payload, exc)
            return None
