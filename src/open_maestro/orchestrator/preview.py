"""Rule-based turn preview: what a turn will run, decided before approval (e2.1 S1).

Why: the Launch confirm sheet said "Chain off: one agent" while the PM then ran a
research -> writer hand-off (MAE-199, the 2026-12-03 rehearsal). The hand-off
and writer-selection rules are plain rules with no model call, so they can be
predicted for free (DN-e2.1-4). They live here, once: ``ProjectManager``
delegates to them and ``POST /api/runs/preview`` calls :func:`preview_turn`.

What: the hand-off rules (:func:`handoff_wanted`, :func:`needs_handoff`,
:func:`select_writer_agent`), the reasons a turn may not chain
(:func:`chain_forced_reason`), and :func:`preview_turn`, which returns a
:class:`TurnPreview` (mode ``single`` | ``handoff`` | ``chain``, one step per
agent call with its role, runtime and model). A chain's steps are chosen by the
planner (an LLM call) when the run starts, so a ``chain`` preview names no
step: it says the planner decides. An unpinned agent is the registry's heuristic pick, which an
LLM router may override, so that preview is ``expected``.

Test: tests/test_pm_handoff_characterization.py (rules unchanged by the move),
tests/test_turn_preview.py (chain off: preview = executed agents for every playbook
prompt; chain on: mode ``chain`` and a planner row, for every playbook prompt).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from open_maestro.agents.definition import AgentDefinition
from open_maestro.agents.registry import (
    AgentRegistry,
    _agent_can_mutate,
    _agent_is_read_only,
    _current_task,
    _task_requests_write,
    _task_requires_writing,
)
from open_maestro.orchestrator.chain import is_direct_action
from open_maestro.runtime.scripted import RUNTIME_NAME as SCRIPTED_RUNTIME
from open_maestro.runtime.scripted import script_supports_chain

Mode = Literal["single", "handoff", "chain"]
StepRole = Literal["research", "writer", "single"]

#: Why chain is off although the operator may ask for it (shown on the sheet).
#: #53: a replayed turn would be consumed as the chain plan unless the script
#: declares ``supports_chain``; operator-facing text names neither.
SCRIPTED_CHAIN_REASON = "This console replays a recorded script, which cannot plan a chain."
DIRECT_ACTION_REASON = "direct action: one agent performs it, a chain would only verify it"


def handoff_wanted(prompt: str, *, agent_pinned: bool) -> bool:
    """Why: MAE-225 narrowed the read-only -> writer handoff to explicit write
    requests (``_task_requests_write``); a pinned read-only agent (a playbook
    ``agent_hint``) that misses one would be back to D-2/D-14 (artifact never
    written).
    What: True for a write request; for a pinned agent, also when the older,
    broader ``_task_requires_writing`` finds a write keyword in the current
    task (safety net; a bare file name does not count, or D-19's question
    about a ``.md`` file would run two agents again).
    Test: tests/test_handoff_cost.py test_pinned_read_only_agent_keeps_the_safety_net.
    """
    if _task_requests_write(prompt):
        return True
    return agent_pinned and _task_requires_writing(_current_task(prompt), file_mentions=False)


def needs_handoff(
    agent: AgentDefinition, prompt: str, *, agent_pinned: bool, dry_run: bool = False
) -> bool:
    """Why: the single-agent branch of a turn runs a read-only agent first and
    hands the write to a writer; the sheet must predict exactly that.
    What: True when not a dry run, ``agent`` is read-only and
    :func:`handoff_wanted` holds.
    Test: tests/test_pm_handoff_characterization.py::test_handle_decision.
    """
    return (
        not dry_run
        and _agent_is_read_only(agent)
        and handoff_wanted(prompt, agent_pinned=agent_pinned)
    )


def select_writer_agent(
    registry: AgentRegistry, task_description: str = ""
) -> AgentDefinition | None:
    """Pick the best agent to receive a write-step handoff.

    Candidates are mutating, non-read-only agents. When the task text has
    usable keywords, rank candidates with the same scoring registry.select
    uses so the writer matches the task (previously the first engineer-role
    agent in load order won regardless of the task, which handed an
    architecture write-up to visual-basic-engineer). Falls back to the
    first engineer, then any mutating agent, in id order (ties never follow
    the registry's load order).

    Test: tests/test_pm_handoff_characterization.py::test_writer_fallbacks,
    ::test_writer_pick_ignores_registry_order.
    """
    # MAE-171 class: candidates in id order, so the fallback picks are the same
    # on every machine (the loader's order follows the filesystem).
    candidates = sorted(
        (a for a in registry.list() if _agent_can_mutate(a) and not _agent_is_read_only(a)),
        key=lambda a: a.id,
    )
    if not candidates:
        return None
    if task_description:
        ranked = [a for a in registry.select(task_description) if a in candidates]
        if ranked:
            return ranked[0]
    for agent in candidates:
        if agent.role.lower() == "engineer":
            return agent
    return candidates[0]


def chain_forced_reason(runtime: str | None, *, demo: bool = False) -> str | None:
    """Why: #53: a scripted turn replays a whole turn, so chain planning would
    consume it as the plan; a script written for chains (``supports_chain``,
    e2 B1.4a) answers the planner, each step and each critic pass itself.
    What: :data:`SCRIPTED_CHAIN_REASON` for a scripted ``runtime`` (or a demo
    console) unless the script (``OPEN_MAESTRO_SCRIPT``) declares
    ``supports_chain``; else None.
    Test: tests/test_scripted_chain.py::test_models_default_chain_follows_supports_chain.
    """
    if (demo or runtime == SCRIPTED_RUNTIME) and not script_supports_chain():
        return SCRIPTED_CHAIN_REASON
    return None


@dataclass(frozen=True)
class PreviewPins:
    """Why/What: what the turn is held to: ``runtime``/``model`` (None = the
    router decides), and whether it is a ``dry_run`` (which never hands off).
    Test: PreviewPins().runtime is None."""

    runtime: str | None = None
    model: str | None = None
    dry_run: bool = False


@dataclass(frozen=True)
class PreviewStep:
    """One agent call the turn will make (a chain lists none: the planner decides)."""

    agent: str
    role: StepRole
    runtime: str | None = None
    model: str | None = None


@dataclass(frozen=True)
class TurnPreview:
    """Why/What: the free, rule-based answer to "what will this turn run?".
    ``chain`` is the effective setting; ``chain_forced_off`` with its reason
    says why a requested chain cannot run here; ``expected`` marks a preview
    whose agent nobody pinned (the LLM router, where on, may pick another).
    Test: tests/test_turn_preview.py."""

    mode: Mode
    chain: bool
    chain_forced_off: bool
    chain_forced_reason: str | None
    steps: tuple[PreviewStep, ...] = field(default_factory=tuple)
    expected: bool = False


def _first_agent(
    text: str, agent_hint: str | None, registry: AgentRegistry
) -> tuple[AgentDefinition | None, bool]:
    """Why/What: the agent the PM would select and whether it is pinned: the
    hint when the registry knows it, else the registry's top pick for the
    current task (what ``ProjectManager.handle`` does without a router).
    Test: an unknown hint -> (registry pick, False)."""
    if agent_hint:
        try:
            return registry.get(agent_hint), True
        except KeyError:
            pass
    candidates = registry.select(_current_task(text))
    return (candidates[0] if candidates else None), False


def preview_turn(
    text: str,
    agent_hint: str | None,
    read_only: bool,
    chain: bool | None,
    registry: AgentRegistry,
    pins: PreviewPins,
) -> TurnPreview:
    """Why: MAE-201/MAE-199: the operator's approval must cover every agent the
    turn will call, without a paid planning call (DN-e2.1-4).
    What: the :class:`TurnPreview` for ``text`` with the pinned agent
    ``agent_hint`` (playbook hint or explicit agent; None = routed).
    ``chain`` None means the REPL default (on unless ``read_only``). A chain
    that is forced off (:func:`chain_forced_reason`, or a direct action) runs
    as a single turn; an effective chain lists no steps (the planner decides
    when the run starts); a single turn whose read-only agent is asked to write
    previews as ``handoff`` (research, then writer).
    Test: tests/test_turn_preview.py::test_preview_matches_the_executed_run.
    """
    requested = (not read_only) if chain is None else chain
    reason = chain_forced_reason(pins.runtime)
    if reason is None and is_direct_action(text):
        reason = DIRECT_ACTION_REASON
    # Only a requested chain is "forced" off; an unrequested one just is off.
    reason = reason if requested else None
    effective = requested and reason is None
    agent, pinned = _first_agent(text, agent_hint, registry)
    expected = not pinned

    def step(agent_id: str, role: StepRole) -> PreviewStep:
        return PreviewStep(agent=agent_id, role=role, runtime=pins.runtime, model=pins.model)

    def made(mode: Mode, *steps: PreviewStep) -> TurnPreview:
        return TurnPreview(mode, effective, reason is not None, reason, steps, expected)

    if agent is None:
        return made("chain" if effective else "single")
    if effective:
        # DN-e2.1-4: the planner (an LLM call at run time) picks every step;
        # the free preview cannot name one, so it names none.
        return made("chain")
    if needs_handoff(agent, text, agent_pinned=pinned, dry_run=pins.dry_run):
        writer = select_writer_agent(registry, text)
        if writer is not None:
            return made("handoff", step(agent.id, "research"), step(writer.id, "writer"))
    return made("single", step(agent.id, "single"))
