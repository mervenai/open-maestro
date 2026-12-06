"""Multi-agent chain execution for Open Maestro.

A chain decomposes a single user request into a sequence of specialist-agent
steps.  The planner can be LLM-driven or fall back to predefined common chains;
the executor runs each step sequentially, selects the cheapest capable model
for that step, and synthesizes a grouped final response.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from open_maestro.agents.registry import (
    _ABBREVIATION_RE,
    _PATH_RE,
    _SENTENCE_SPLIT_RE,
    _agent_can_mutate,
    _current_task,
    _sentence_requests_write,
    _task_requests_write,
)
from open_maestro.config.capabilities import (
    CostLevel,
    TaskProfile,
    TaskProfiler,
)
from open_maestro.orchestrator import critic as critic_mod
from open_maestro.orchestrator.engineer_pick import ENGINEER_ROLE, pick_engineer
from open_maestro.orchestrator.gate_hook import (
    CRITIC_REJECTED,
    CriticGateAnswer,
    CriticGateHook,
    CriticGateInfo,
    GateCounter,
)
from open_maestro.runtime import quota as quota_mod
from open_maestro.runtime.base import (
    CALL_ID_KEY,
    COST_BASIS_KEY,
    ROLE_CRITIC,
    ROLE_PLANNER,
    ROLE_STEP,
    AgentConfig,
    AgentResult,
    CallSite,
    cost_basis_of,
)
from open_maestro.runtime.permissions import is_read_only, with_state_dir_notice
from open_maestro.security.policy import SUBAGENT_TOOLS, is_read_only_agent
from open_maestro.turns.critic_gates import CRITIC_DECISION_EVENT, CRITIC_GATE_EVENT, verdict_rank
from open_maestro.turns.prompting import expected_artifact

if TYPE_CHECKING:
    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.events.bus import EventBus
    from open_maestro.runtime.base import AgentRuntime

logger = logging.getLogger(__name__)

MAX_CHAIN_STEPS = 5
#: MAE-221 (DN-e2.1-1): agents the planner prompt lists from ``select(task)``.
PLANNER_SHORTLIST_SIZE = 12

_CHAIN_KEYWORDS: dict[str, list[str]] = {
    "implement": ["implement", "build", "create", "write", "add feature", "develop"],
    "fix": ["fix", "debug", "repair", "resolve", "bug", "error", "broken"],
    "analyze": ["analyze", "analysis", "evaluate", "compare", "assess", "report"],
}

_DEFAULT_CHAIN_TEMPLATES: dict[str, list[str]] = {
    "implement": ["research", "engineer", "qa"],
    "fix": ["research", "engineer", "qa"],
    "analyze": ["research", "documentation"],
}

_DIRECT_ACTION_TOOL_RE = re.compile(r"\bmcp__[a-z0-9_]+", re.IGNORECASE)
_DIRECT_ACTION_VERB_RE = re.compile(
    r"\b(post|create|update|delete|file|submit|publish|"
    r"transition|close|comment|apply|push)\b",
    re.IGNORECASE,
)
_DIRECT_ACTION_SYSTEM_RE = re.compile(
    r"\b(linear|jira|confluence|slack|notion|github)\b", re.IGNORECASE
)


def is_direct_action(prompt: str) -> bool:
    """Detect prompts that name a concrete external action.

    Direct-action tasks ("post these comments to Linear via
    ``mcp__linear__save_comment``") need no multi-agent decomposition:
    planning only scatters them into recall/verification steps that never
    execute the action.  A prompt qualifies when it names an explicit MCP
    tool, or combines an imperative mutation verb with an external system
    name.  Conservative by design: a false positive merely means a single
    agent handles the task instead of a chain.  Only the current task counts
    (``_current_task``): an earlier turn in an injected transcript that
    posted to Linear does not make this turn's question a direct action.

    Test: tests/test_chain.py TestIsDirectAction.
    """
    task = _current_task(prompt)
    if _DIRECT_ACTION_TOOL_RE.search(task):
        return True
    return bool(_DIRECT_ACTION_VERB_RE.search(task) and _DIRECT_ACTION_SYSTEM_RE.search(task))


_PLANNER_SYSTEM_PROMPT = """You are a multi-agent workflow planner.

Given the user's task and the available specialist agents, break the task into a
short chain of agent steps (max 5). Each step must use one of the listed agent
IDs. Respond with **only** a JSON object in this exact shape:

{
  "steps": [
    {"agent_id": "<id>", "purpose": "<what this step should produce>"},
    ...
  ]
}

Keep the chain as short as possible while producing a complete result. If the
task can be handled well by a single agent, return one step. If the task is a
direct action on an external system (posting comments, creating or updating
tickets/documents, filing issues), return exactly ONE step for the most
appropriate agent — never add recall, verification, or ledger steps the user
did not ask for. Do not include
markdown fences or any text outside the JSON.

You have no tools. Do not call, search for or mention any tool, do not delegate,
and do not ask questions: respond with the JSON plan only, in this one reply.
"""  # noqa: E501
_PLANNER_REPLY_REMINDER = "Respond with the JSON plan only."
#: ``notice`` text when the LLM plan is unusable and the template runs (MAE-233).
PLANNER_FALLBACK_NOTICE = (
    "chain planner failed: {reason}; using default sequence "
    "(its engineer matches the language with the most source files, "
    "unless the task names a language)"
)
_REASON_MAX = 200
#: ``notice`` text when a read-only step is given the write (MAE-239).
WRITER_REASSIGNED_NOTICE = (
    "step {step}: {agent} is read-only; reassigned to {engineer} for the write"
)


@dataclass
class HandoffStep:
    """A single step in a multi-agent chain."""

    agent_id: str
    purpose: str
    task_profile: TaskProfile | None = None


@dataclass
class HandoffPlan:
    """Planned decomposition of a user request into agent steps."""

    steps: list[HandoffStep]
    original_prompt: str


@dataclass
class StepResult:
    """Result of executing one chain step."""

    step: HandoffStep
    agent: AgentDefinition
    runtime_name: str
    model: str | None
    result: AgentResult


@dataclass(frozen=True)
class RuntimePin:
    """Why: MAE-191: a turn pinned to a runtime/model (``--runtime``/``--model``,
    the console's pins, the REPL's ``/model``) must run every chain step, critic
    pass and swarm worker there, not on each agent's cost-selected backend.
    What: the pinned ``runtime`` and, optionally, ``model`` (None = pick the
    best model for each step *on that runtime*).
    Test: ChainExecutor(pin=RuntimePin("claude-cli", "claude-haiku")) calls
    create_runtime("claude-cli", ...) for every step and the critic.
    """

    runtime: str
    model: str | None = None


@dataclass
class _Selection:
    """Runtime/model chosen for one agent run; ``error`` = it must not run."""

    runtime_name: str
    model: str | None
    #: Why no runtime call may be made (pinned runtime unavailable, selection
    #: failed). ``_run_agent`` turns it into an ``is_error`` result.
    error: str | None = None


def worst_verdict(verdicts: list[str | None]) -> str | None:
    """Why: a chained run has one record-level critic verdict (D-4) though
    several steps may have been reviewed.
    What: the most severe of ``verdicts`` (BLOCK > WARN > APPROVE/PASS);
    None when there is none.
    Test: worst_verdict([None, "WARN", "APPROVE"]) == "WARN"; [] -> None.
    """
    known = [v.upper() for v in verdicts if v]
    if not known:
        return None
    return max(known, key=verdict_rank)


def _sum_known(values: list[Any]) -> Any:
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def step_usage(result: AgentResult) -> dict[str, Any]:
    """Why: MAE-200: per-step tokens and cost, including the step's critic pass,
    so a chained run's record is not ``tokens: null, cost: null`` (D-7).
    What: ``{"tokens": {"input", "output"} | None, "cost": float | None,
    "partial": bool}`` for ``result`` plus any ``critic_usage`` it carries;
    ``partial`` is True when a critic pass ran but reported no cost or no
    tokens, so its spend is missing from the sums (MAE-200 review round 2).
    Test: AgentResult(input_tokens=3, cost_usd=0.1, metadata={"critic_usage":
    {"input": 1, "output": 2, "cost": 0.05}}) -> tokens {4, 2}, cost 0.15;
    critic usage all None -> cost 0.1, partial True.
    """
    raw = result.metadata.get("critic_usage")
    critic = raw or {}
    tin = _sum_known([result.input_tokens, critic.get("input")])
    tout = _sum_known([result.output_tokens, critic.get("output")])
    tokens = None if tin is None and tout is None else {"input": tin, "output": tout}
    partial = raw is not None and (
        critic.get("cost") is None or (critic.get("input") is None and critic.get("output") is None)
    )
    return {
        "tokens": tokens,
        "cost": _sum_known([result.cost_usd, critic.get("cost")]),
        "partial": partial,
    }


#: ``agent`` labels of the orchestration passes counted as extra ``steps[]``
#: rows (MAE-200 review): chain/swarm planning, the swarm leader digest, the
#: swarm's aggregate critic and its consistency check, and (e2 B1.2, DN-e2-16)
#: the artifact critic run once after a chain's final step.
PLANNER_ROW = "planner"
ARTIFACT_CRITIC_ROW = "chain.artifact-critic"
LEADER_ROW = "swarm.leader"
AGGREGATE_CRITIC_ROW = "swarm.aggregate-critic"
CONSISTENCY_ROW = "swarm.consistency"


def step_record(index: int, sr: StepResult) -> dict[str, Any]:
    """Why: MAE-200: the run record and Run detail list what each step ran on.
    What: ``{index, agent, agent_id, runtime, model, tokens, cost, is_error,
    verdict?, skipped?}`` for one step or pass (``agent`` is ``sr.step.agent_id``,
    a pass label for orchestration passes; ``agent_id`` kept for older readers
    of ``metadata["steps"]``). A ``code-critic`` run's own verdict is parsed
    from its text; ``skipped`` marks a step that never reached a runtime.
    Test: tests/test_chain.py TestChainRuntimePin.
    """
    usage = step_usage(sr.result)
    verdict = sr.result.metadata.get("critic_verdict")
    if verdict is None and sr.agent.id == "code-critic" and not sr.result.is_error:
        verdict = critic_mod.parse_verdict(sr.result.text)
    entry: dict[str, Any] = {
        "index": index,
        "agent": sr.step.agent_id,
        "agent_id": sr.step.agent_id,
        "runtime": sr.runtime_name,
        "model": sr.model,
        "tokens": usage["tokens"],
        "cost": usage["cost"],
        "is_error": sr.result.is_error,
    }
    if verdict:
        entry["verdict"] = verdict
    if usage["partial"]:
        entry["partial"] = True
    if sr.result.metadata.get("not_run"):
        entry["skipped"] = True
    _copy_model_report(sr.result.metadata, entry)
    basis = step_basis(sr.runtime_name, sr.result)
    critic_cost = (sr.result.metadata.get("critic_usage") or {}).get("cost")
    if basis is not None or (critic_cost is not None and sr.result.cost_usd is not None):
        # An explicit null: the passes disagree, so the record must not
        # fall back to the step runtime's own basis.
        entry[COST_BASIS_KEY] = basis
    return entry


def step_basis(runtime: str | None, result: AgentResult) -> str | None:
    """Why: e3 S4 (DN-e3.6): a chain step's cost includes its code-critic pass
    (``step_usage``), which may have run on another runtime; labelling the
    sum with the step's own basis could call notional spend estimated.
    What: the basis of the step's own call (``cost_basis_of``) and of its
    critic pass (``metadata["critic_usage"]``): the one that has a cost, the
    shared value when both do and agree, else None (unknown).
    Test: tests/test_run_records.py TestCostBasis::test_critic_on_another_basis_is_unknown.
    """
    own = cost_basis_of(runtime, result.metadata.get(COST_BASIS_KEY), result.cost_usd)
    critic = result.metadata.get("critic_usage") or {}
    theirs = cost_basis_of(critic.get("runtime"), critic.get(COST_BASIS_KEY), critic.get("cost"))
    if critic.get("cost") is None:
        return own
    if result.cost_usd is None:
        return theirs
    return own if own == theirs else None


def call_usage(model: str | None, result: AgentResult) -> dict[str, Any]:
    """Why: MAE-219 (qa-003 D-15): a cancelled run never gets a turn result,
    so its record can only total the runtime calls that finished before the
    cancel; each ``runtime.completed`` event carries that call's usage.
    What: ``{model, input_tokens, output_tokens, cost}`` of one call, plus
    ``models_seen``/``off_pin_models`` when the runtime reported them and the
    runtime's ``call_id`` (e2.1 S2: the usage meter retires that call's
    estimate, not a concurrent worker's).
    Test: call_usage("m", AgentResult(text="", cost_usd=0.5, input_tokens=3))
    == {"model": "m", "input_tokens": 3, "output_tokens": None, "cost": 0.5}.
    """
    usage: dict[str, Any] = {
        "model": model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost": result.cost_usd,
    }
    _copy_model_report(result.metadata, usage)
    usage.pop("partial", None)
    if result.metadata.get(CALL_ID_KEY):
        usage[CALL_ID_KEY] = result.metadata[CALL_ID_KEY]
    return usage


def _copy_model_report(meta: dict[str, Any], entry: dict[str, Any]) -> None:
    """Why: MAE-217: a step's Claude Code subagents may have run on other
    models; the run record judges that per step.
    What: copies ``models_seen``, ``off_pin_models`` and (e3 S4)
    ``cost_basis`` from ``meta`` into the step ``entry``;
    ``subagent_models_unknown`` also marks the entry ``partial`` (its spend
    cannot be attributed to a model).
    Test: meta {"subagent_models_unknown": True} -> entry partial True.
    """
    for key in ("models_seen", "off_pin_models", COST_BASIS_KEY):
        if meta.get(key):
            entry[key] = meta[key]
    if meta.get("subagent_models_unknown"):
        entry["subagent_models_unknown"] = True
        entry["partial"] = True


def aggregate_steps(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Why: MAE-200 review (HIGH-2): totals must say when they are a lower
    bound rather than silently dropping unreported usage (qa-003 D-7).
    What: cumulative ``{"tokens": {...} | None, "cost": float | None,
    "usage_partial": bool}`` over ``step_record`` entries; ``usage_partial``
    is True when any entry that reached a runtime reported no cost or no
    tokens, or carries ``partial: True`` (an uncounted pass folded into it).
    Test: entries with cost 0.1 and None -> cost 0.1, usage_partial True;
    one entry with cost 0.1 and ``partial: True`` -> usage_partial True.
    """
    tin = _sum_known([(e.get("tokens") or {}).get("input") for e in entries])
    tout = _sum_known([(e.get("tokens") or {}).get("output") for e in entries])
    tokens = None if tin is None and tout is None else {"input": tin, "output": tout}
    partial = any(bool(e.get("partial")) for e in entries) or any(
        (e.get("cost") is None or e.get("tokens") is None)
        for e in entries
        if not e.get("skipped") and e.get("runtime") not in (None, "unknown")
    )
    return {
        "tokens": tokens,
        "cost": _sum_known([e.get("cost") for e in entries]),
        "usage_partial": partial,
    }


def usage_row(index: int, label: str, usage: dict[str, Any]) -> dict[str, Any]:
    """Why: a review persona is not a ``StepResult`` but its spend is real
    (MAE-191 review round 2); it must be a ``steps[]`` row like any pass.
    What: a ``step_record``-shaped row from a ``{"runtime", "model", "input",
    "output", "cost", "is_error"}`` usage dict, ``agent`` = ``label``, with
    the dict's ``models_seen`` / ``off_pin_models`` (MAE-229).
    Test: usage_row(2, "review.fidelity", {"runtime": "rt", "cost": 0.1,
    "input": 1, "output": None})["tokens"] == {"input": 1, "output": None}.
    """
    tin, tout = usage.get("input"), usage.get("output")
    row: dict[str, Any] = {
        "index": index,
        "agent": label,
        "agent_id": label,
        "runtime": usage.get("runtime"),
        "model": usage.get("model"),
        "tokens": None if tin is None and tout is None else {"input": tin, "output": tout},
        "cost": usage.get("cost"),
        "is_error": bool(usage.get("is_error")),
    }
    # MAE-229: a persona row names its models like any chain step.
    _copy_model_report(usage, row)
    return row


def apply_step_totals(result: AgentResult, entries: list[dict[str, Any]]) -> AgentResult:
    """Why: chain, swarm and the pm's planner rows must total usage the same way.
    What: stores ``entries`` as ``metadata["steps"]`` and sets ``result``'s
    cost/input/output tokens, ``critic_verdict`` (worst of the entries') and
    ``usage_partial`` from them. Returns ``result``.
    Test: tests/test_chain.py test_planner_usage_is_folded_into_the_totals.
    """
    totals = aggregate_steps(entries)
    tokens = totals["tokens"] or {}
    result.metadata["steps"] = entries
    result.cost_usd = totals["cost"]
    result.input_tokens = tokens.get("input")
    result.output_tokens = tokens.get("output")
    verdict = worst_verdict([e.get("verdict") for e in entries])
    if verdict:
        result.metadata["critic_verdict"] = verdict
    if totals["usage_partial"]:
        result.metadata["usage_partial"] = True
    else:
        result.metadata.pop("usage_partial", None)
    return result


def pass_result(
    label: str, agent: AgentDefinition, runtime_name: str, model: str | None, result: AgentResult
) -> StepResult:
    """Why/What: a ``StepResult`` for an orchestration pass, so it becomes a
    ``steps[]`` row whose ``agent`` is ``label`` (see ``PLANNER_ROW`` etc.).
    Test: step_record(1, pass_result("planner", a, "rt", "m", r))["agent"] == "planner".
    """
    return StepResult(
        step=HandoffStep(agent_id=label, purpose=label),
        agent=agent,
        runtime_name=runtime_name,
        model=model,
        result=result,
    )


def fold_passes(result: AgentResult, passes: list[StepResult]) -> AgentResult:
    """Why: planner calls run before the executor; their cost is real too.
    What: appends ``passes`` as rows after ``result``'s ``metadata["steps"]``
    (indices continue) and recomputes the totals. No-op without passes.
    Test: tests/test_chain.py test_planner_usage_is_folded_into_the_totals.
    """
    if not passes:
        return result
    entries = list(result.metadata.get("steps") or [])
    for sr in passes:
        entries.append(step_record(len(entries) + 1, sr))
    return apply_step_totals(result, entries)


class ChainPlanner:
    """Plan a multi-agent chain for a user task."""

    def __init__(
        self,
        runtime: AgentRuntime,
        registry: AgentRegistry,
        model: str = "fast",
        *,
        event_bus: EventBus | None = None,
        project_root: Path | None = None,
    ):
        self.runtime = runtime
        self.registry = registry
        self.model = model
        #: Receives the fallback ``notice`` (MAE-233); None in unit tests.
        self.event_bus = event_bus
        #: Where the fallback engineer's language is detected (MAE-208).
        self.project_root = project_root
        #: The planning call's result (usage counted as a ``planner`` row).
        self.last_result: AgentResult | None = None
        #: Why the LLM plan was unusable, when it was (MAE-233).
        self.failure: str | None = None

    async def plan(
        self,
        prompt: str,
        *,
        first_agent: AgentDefinition | None = None,
        profile: TaskProfile | None = None,
    ) -> HandoffPlan:
        """Return a chain plan for *prompt* whose writing steps have a writer.

        MAE-239 (D-29): a read-only agent given the write is swapped for the
        project's engineer (``assign_writers``), with a ``notice``, so the
        dry-run plan, the confirm sheet and the live log name the final agent.
        """
        plan = await self._plan(prompt, first_agent=first_agent, profile=profile)
        root = self.project_root or Path.cwd()
        for message in assign_writers(plan, self.registry, root):
            await self._notice(message)
        return plan

    async def _plan(
        self,
        prompt: str,
        *,
        first_agent: AgentDefinition | None = None,
        profile: TaskProfile | None = None,
    ) -> HandoffPlan:
        """Return a chain plan for *prompt*.

        Tries an LLM-driven planner first; if that fails or returns no usable
        steps, falls back to a keyword-driven predefined chain.

        Direct-action prompts skip decomposition entirely: planning would
        only scatter them into verification steps (see ``is_direct_action``).
        """
        # A reused planner must not report the previous plan's failure.
        self.failure = None
        if is_direct_action(prompt):
            agent = first_agent or self._pick_default_agent()
            if agent is not None:
                logger.info(
                    "Direct-action prompt detected; single-step chain via '%s'",
                    agent.id,
                )
                return HandoffPlan(
                    steps=[HandoffStep(agent_id=agent.id, purpose=prompt)],
                    original_prompt=prompt,
                )
        llm_plan = await self._llm_plan(prompt, profile=profile)
        if llm_plan is not None and llm_plan.steps:
            return llm_plan
        if llm_plan is not None and self.failure is None:
            self.failure = "the plan named no known agent"
        await self._fallback_notice()

        predefined = self._predefined_chain(prompt, first_agent=first_agent)
        if predefined.steps:
            return predefined

        # Last resort: run the first agent as a single-step chain.
        agent = first_agent or self._pick_default_agent()
        if agent is None:
            return HandoffPlan(steps=[], original_prompt=prompt)
        return HandoffPlan(
            steps=[HandoffStep(agent_id=agent.id, purpose=prompt)],
            original_prompt=prompt,
        )

    def shortlist(self, prompt: str) -> list[AgentDefinition]:
        """Why: MAE-221 (DN-e2.1-1): listing every registry agent made the
        planner prompt ~12 KB; the plan only needs the likely candidates.
        What: the top ``PLANNER_SHORTLIST_SIZE`` agents of ``registry.select``
        plus the agents the fallback template can name (every non-engineer
        template role, and the project's engineer), in registry order.
        Test: tests/test_chain_planner_cost.py.
        """
        keep = {a.id for a in self.registry.select(prompt)[:PLANNER_SHORTLIST_SIZE]}
        roles = {r for t in _DEFAULT_CHAIN_TEMPLATES.values() for r in t if r != ENGINEER_ROLE}
        keep.update(a.id for a in self.registry.list() if a.role.lower() in roles)
        engineer = pick_engineer(self.registry, prompt, self.project_root or Path.cwd())
        if engineer is not None:
            keep.add(engineer.id)
        return [a for a in self.registry.list() if a.id in keep]

    async def _llm_plan(
        self,
        prompt: str,
        profile: TaskProfile | None = None,
    ) -> HandoffPlan | None:
        agents = self.shortlist(prompt)
        if not agents:
            return None

        lines = [
            "Available agents:",
            "",
        ]
        for agent in agents:
            lines.append(f"- id: {agent.id}")
            lines.append(f"  name: {agent.name}")
            lines.append(f"  role: {agent.role}")
            lines.append(f"  description: {agent.description or agent.instructions[:200]}")
            lines.append("")
        lines.append(f"Task: {prompt}")
        if profile is not None:
            lines.append("")
            lines.append(
                f"Task profile: reasoning={profile.reasoning_depth.value}, "
                f"coding={profile.coding_strength.value}, "
                f"tools={profile.needs_tools}, vision={profile.needs_vision}"
            )
        lines.extend(["", _PLANNER_REPLY_REMINDER])

        config = AgentConfig(
            system_prompt=_PLANNER_SYSTEM_PROMPT,
            model=self.model,
            max_turns=1,
            # MAE-217: planning never delegates to a subagent (D-17).
            blocked_tools=set(SUBAGENT_TOOLS),
            task_profile=profile,
            # MAE-228: planning only reads; it runs as a read-only step.
            permission_mode="read-only",
            # MAE-233 (D-24): no tools, MCP servers or operator config at all,
            # so the one allowed turn cannot end on a tool call.
            no_tools=True,
            # e2 B1.4a: a replaying runtime answers the planner's own turn.
            call_site=CallSite(ROLE_PLANNER),
        )
        try:
            result = await self.runtime.run("\n".join(lines), config=config)
        except Exception as exc:
            logger.warning("LLM chain planning failed: %s", exc)
            self.failure = _short(str(exc) or type(exc).__name__)
            return None
        self.last_result = result

        if result.is_error:
            logger.warning("LLM chain planning returned error: %s", result.text)
            self.failure = f"the planner call returned an error ({_short(result.text)})"
            return None

        steps = _parse_plan_response(result.text)
        if not steps:
            self.failure = "the reply was not a JSON plan"
            return None

        # Validate and cap length.
        valid_steps: list[HandoffStep] = []
        for step in steps[:MAX_CHAIN_STEPS]:
            try:
                self.registry.get(step.agent_id)
                valid_steps.append(step)
            except KeyError:
                logger.warning(
                    "LLM chain planner chose unknown agent_id '%s'; skipping",
                    step.agent_id,
                )
        return HandoffPlan(steps=valid_steps, original_prompt=prompt)

    def _predefined_chain(
        self,
        prompt: str,
        first_agent: AgentDefinition | None = None,
    ) -> HandoffPlan:
        """Return a keyword-driven chain for common workflows."""
        lowered = prompt.lower()
        matched_template: list[str] | None = None
        for intent, keywords in _CHAIN_KEYWORDS.items():
            if any(kw in lowered for kw in keywords):
                matched_template = _DEFAULT_CHAIN_TEMPLATES.get(intent)
                break

        if not matched_template:
            # No common pattern matched; keep the single selected agent.
            agent = first_agent or self._pick_default_agent()
            if agent is None:
                return HandoffPlan(steps=[], original_prompt=prompt)
            return HandoffPlan(
                steps=[HandoffStep(agent_id=agent.id, purpose=prompt)],
                original_prompt=prompt,
            )

        steps: list[HandoffStep] = []
        engineer = pick_engineer(self.registry, prompt, self.project_root or Path.cwd())
        for role in matched_template:
            agent = engineer if role == ENGINEER_ROLE else self._agent_by_role(role)
            agent = agent or engineer
            if agent is None:
                continue
            purpose = self._purpose_for_role(role, prompt)
            steps.append(HandoffStep(agent_id=agent.id, purpose=purpose))

        # Deduplicate consecutive identical agents while preserving order.
        deduped: list[HandoffStep] = []
        for step in steps:
            if deduped and deduped[-1].agent_id == step.agent_id:
                continue
            deduped.append(step)

        return HandoffPlan(steps=deduped[:MAX_CHAIN_STEPS], original_prompt=prompt)

    async def _fallback_notice(self) -> None:
        """Why: MAE-233 (D-24): the template ran silently after a failed planner,
        so the operator never knew the specialists were not planned.
        What: one warning ``notice`` (recorded on the run) naming the failure;
        no-op without a failure or a bus.
        Test: tests/test_chain_planner_fallback.py failed-planner notice cases.
        """
        if self.failure is None:
            return
        await self._notice(PLANNER_FALLBACK_NOTICE.format(reason=self.failure))

    async def _notice(self, message: str) -> None:
        """Why/What: one warning ``notice`` on the bus (recorded on the run);
        no-op without a bus (unit tests).
        Test: ChainPlanner(event_bus=AsyncMock())._notice("x") emits notice "x".
        """
        if self.event_bus is not None:
            await self.event_bus.emit("notice", {"level": "warning", "message": message})

    def _pick_default_agent(self) -> AgentDefinition | None:
        agents = self.registry.list()
        if not agents:
            return None
        # Prefer a mutating engineer for writing tasks, researcher otherwise.
        for agent in agents:
            if agent.role.lower() == "engineer":
                return agent
        return agents[0]

    def _agent_by_role(self, role: str) -> AgentDefinition | None:
        candidates = [a for a in self.registry.list() if a.role.lower() == role.lower()]
        return candidates[0] if candidates else None

    @staticmethod
    def _purpose_for_role(role: str, prompt: str) -> str:
        role = role.lower()
        if role in {"research", "researcher"}:
            return f"Research and analyze the task: {prompt}"
        if role == "engineer":
            return f"Implement the requested changes for: {prompt}"
        if role == "qa":
            return f"Review, test, and verify the work for: {prompt}"
        if role == "documentation":
            return f"Document findings and produce the final output for: {prompt}"
        return prompt


def _short(text: str) -> str:
    """Why/What: a failure reason fit for a one-line notice: first line, capped.
    Test: _short("a\\nb") == "a"; a 500-char line ends with "…"."""
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else "no output"
    return line if len(line) <= _REASON_MAX else line[: _REASON_MAX - 1] + "…"


def _parse_plan_response(text: str) -> list[HandoffStep]:
    """Parse the LLM planner JSON response into HandoffStep objects."""
    text = text.strip()
    if text.startswith("```"):
        text = "\n".join(text.splitlines()[1:-1]).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Chain planner returned non-JSON response: %s", text[:500])
        return []

    steps = data.get("steps") if isinstance(data, dict) else None
    if not isinstance(steps, list):
        return []

    result: list[HandoffStep] = []
    for item in steps:
        if not isinstance(item, dict):
            continue
        agent_id = item.get("agent_id")
        purpose = item.get("purpose", "")
        if not isinstance(agent_id, str) or not agent_id:
            continue
        result.append(HandoffStep(agent_id=agent_id, purpose=str(purpose)))
    return result


def _is_read_only(registry: AgentRegistry, agent_id: str) -> bool:
    """Why/What: whether the plan's agent is read-only (``is_read_only_agent``);
    an id the registry does not know is not (the executor reports it).
    Test: "research" -> True; "engineer" -> False; "ghost" -> False.
    """
    try:
        return is_read_only_agent(registry.get(agent_id))
    except KeyError:
        return False


def _step_writes(step: HandoffStep, prompt: str) -> bool:
    """Why: review follow-up: the generic write test (``_task_requests_write``)
    swapped read-only steps that only mention a path ("identify which files to
    update, e.g. src/app.py"). A step needs a writer only when it is asked to
    write the artifact the prompt itself names; a template purpose ("Research
    and analyze the task: <prompt>") only wraps the prompt, whose write is the
    chain's (``assign_writers`` rule 2).
    What: True when *prompt* has an ``expected_artifact``, the purpose does not
    embed *prompt*, and one purpose sentence has an instruction write verb
    before a mention of that target (or a path matching its glob).
    Test: tests/test_chain_writer_assignment.py
    test_step_mentioning_a_path_is_not_a_writer, test_step_writing_the_artifact.
    """
    task = prompt.strip()
    target = expected_artifact(_current_task(prompt))
    if target is None or (task and task in step.purpose):
        return False
    purpose = _ABBREVIATION_RE.sub(lambda m: m.group(1).replace(".", ""), step.purpose)
    return any(
        _sentence_requests_write(sentence[:start] + target)
        for sentence in _SENTENCE_SPLIT_RE.split(purpose)
        for start in _target_mentions(sentence, target)
    )


def _target_mentions(sentence: str, target: str) -> list[int]:
    """Why/What: start offsets in *sentence* where *target* is named, literally
    or as a path matching it as a glob ("docs/plan-2026.md" for "docs/plan-*.md").
    Test: ("Write docs/a.md.", "docs/a.md") -> [6]; ("See b.md", "docs/a.md") -> [].
    """
    starts = [m.start() for m in re.finditer(re.escape(target), sentence)]
    for match in _PATH_RE.finditer(sentence):
        path = match.group().rstrip(".,;:")
        if path != target and fnmatch.fnmatchcase(path, target):
            starts.append(match.start())
    return sorted(starts)


def assign_writers(plan: HandoffPlan, registry: AgentRegistry, root: Path) -> list[str]:
    """Why: MAE-239 (D-29): the planner gave intake-001's write to read-only
    ``research``; its writes were denied and the run completed with nothing.
    What: swaps a read-only step for the project's engineer (``pick_engineer``)
    when (1) its purpose asks to write the prompt's own artifact
    (``_step_writes``; mentioning a path is not enough), or (2) the prompt
    asks for one (a playbook "Write the output to …" included) and no step can
    write: the last step is swapped. Replaces ``plan.steps``; returns one
    ``WRITER_REASSIGNED_NOTICE`` per swap (none without an engineer).
    Test: tests/test_chain_writer_assignment.py.
    """
    steps = list(plan.steps)
    engineer: AgentDefinition | None = None
    notices: list[str] = []

    def swap(index: int) -> None:
        nonlocal engineer
        engineer = engineer or pick_engineer(registry, plan.original_prompt, root)
        if engineer is None:
            logger.warning("step %d needs a writer but no engineer is registered", index + 1)
            return
        notices.append(
            WRITER_REASSIGNED_NOTICE.format(
                step=index + 1, agent=steps[index].agent_id, engineer=engineer.id
            )
        )
        steps[index] = replace(steps[index], agent_id=engineer.id)

    for index, step in enumerate(steps):
        if _is_read_only(registry, step.agent_id) and _step_writes(step, plan.original_prompt):
            swap(index)
    if (
        steps
        and _task_requests_write(plan.original_prompt)
        and all(_is_read_only(registry, s.agent_id) for s in steps)
    ):
        swap(len(steps) - 1)
    plan.steps = steps
    return notices


class ChainExecutor:
    """Execute a planned chain of agent steps sequentially."""

    def __init__(
        self,
        registry: AgentRegistry,
        event_bus: EventBus | None = None,
        base_config: AgentConfig | None = None,
        prefer_local: bool = False,
        critic_gate: bool = True,
        pin: RuntimePin | None = None,
        project_root: Path | None = None,
        critic_gate_hook: CriticGateHook | None = None,
        gate_counter: GateCounter | None = None,
    ):
        self.registry = registry
        self.project_root = project_root
        self.event_bus = event_bus
        self.base_config = base_config or AgentConfig()
        self.prefer_local = prefer_local
        self.critic_gate = critic_gate
        self.pin = pin
        # e2 B1.4 (spec §4.1): awaited on a per-step BLOCK before the next
        # step; None (no ``--critic-blocking``) = today's control path.
        self.critic_gate_hook = critic_gate_hook
        # The run's gate numbers (R3): ``ProjectManager`` shares its counter so
        # a quota re-run's new executor keeps counting; standalone, our own.
        self.gate_counter = gate_counter or GateCounter()
        # Pinned-runtime availability, checked once per executor (a turn).
        self._pin_status: tuple[str | None] | None = None
        # At most one pin ``notice`` per executor (a turn), not one per step.
        self._pin_notice_sent = False

    async def execute(
        self,
        plan: HandoffPlan,
        *,
        original_prompt: str,
        base_profile: TaskProfile | None = None,
        memories: list[str] | None = None,
        code_results: list[dict[str, Any]] | None = None,
        allowed_tools: list[str] | None = None,
        blocked_tools: list[str] | None = None,
        permission_mode: str | None = None,
        deny_dangerous: bool = False,
        max_turns: int | None = None,
        mcp_servers: dict[str, Any] | None = None,
    ) -> AgentResult:
        """Run each step of *plan* and return grouped output."""
        # MAE-239: no step runs a write on a read-only agent, whoever planned it.
        root = self.project_root or Path.cwd()
        for message in assign_writers(plan, self.registry, root):
            await self._emit("notice", {"level": "warning", "message": message})
        step_results: list[StepResult] = []
        prior_outputs: list[str] = []

        entries: list[dict[str, Any]] = []

        for idx, step in enumerate(plan.steps, start=1):
            agent = self.registry.get(step.agent_id)
            profile = self._step_profile(step, agent, base_profile)
            selection = await self._select(agent, profile, idx)
            await self._emit(
                "chain.step_started",
                {
                    "step": idx,
                    "total": len(plan.steps),
                    "agent_id": step.agent_id,
                    "purpose": step.purpose,
                    "runtime": selection.runtime_name,
                    "model": selection.model,
                },
            )

            # Per-step critic gate: capture a git baseline before mutating
            # steps so the post-step diff can be attributed to this step.
            # Read-only agents skip both the snapshot and the review.
            baseline: dict[str, int] | None = None
            before_ref: str | None = None
            if self.critic_gate and _agent_can_mutate(agent) and agent.id != "code-critic":
                before_ref = critic_mod.snapshot_head(Path.cwd())
                baseline = dict(critic_mod.detect_source_changes(Path.cwd(), None))

            step_prompt = self._build_step_prompt(
                step,
                agent,
                original_prompt,
                prior_outputs,
                memories=memories,
                code_results=code_results,
            )

            try:
                runtime_name, config, result = await self._run_agent(
                    agent,
                    step_prompt,
                    idx=idx,
                    profile=profile,
                    blocked_tools=blocked_tools,
                    allowed_tools=allowed_tools,
                    permission_mode=permission_mode,
                    deny_dangerous=deny_dangerous,
                    max_turns=max_turns,
                    mcp_servers=mcp_servers,
                    selection=selection,
                )
            except Exception as exc:
                logger.exception("Chain step %s failed", idx)
                result = AgentResult(
                    text=f"Step failed: {exc}",
                    is_error=True,
                )
                runtime_name, config = selection.runtime_name, AgentConfig(model=selection.model)

            # Per-step critic gate: review only the delta this step produced.
            gate: CriticGateInfo | None = None
            if self.critic_gate and baseline is not None and not result.is_error:
                current = dict(critic_mod.detect_source_changes(Path.cwd(), before_ref))
                step_changes = [
                    (path, lines - baseline.get(path, 0))
                    for path, lines in current.items()
                    if lines - baseline.get(path, 0) > 0
                ]
                if step_changes and critic_mod.should_trigger(step_changes):
                    result, gate = await self._run_critic_pass(
                        result,
                        step=step,
                        agent=agent,
                        position=(idx, len(plan.steps)),
                        original_prompt=original_prompt,
                        changes=step_changes,
                        base_profile=base_profile,
                        blocked_tools=blocked_tools,
                        allowed_tools=allowed_tools,
                        permission_mode=permission_mode,
                        deny_dangerous=deny_dangerous,
                        max_turns=max_turns,
                        mcp_servers=mcp_servers,
                    )

            # e2 B1.4: a BLOCK between two steps waits for the gate's answer.
            rejected = await self._await_gate(gate, idx, len(plan.steps))

            step_result = StepResult(
                step=step,
                agent=agent,
                runtime_name=runtime_name,
                model=config.model,
                result=result,
            )
            entry = step_record(idx, step_result)
            entries.append(entry)
            totals = aggregate_steps(entries)
            completed: dict[str, Any] = {
                "step": idx,
                "total": len(plan.steps),
                "agent_id": step.agent_id,
                "is_error": result.is_error,
                "runtime": runtime_name,
                "model": config.model,
                "step_tokens": entry["tokens"],
                "step_cost": entry["cost"],
                # Running totals: the live metric strip reads tokens/cost as
                # cumulative (ui/src/lib/events.ts usageOf).
                "tokens": totals["tokens"],
                "cost": totals["cost"],
            }
            if entry.get("verdict"):
                completed["verdict"] = entry["verdict"]
            await self._emit("chain.step_completed", completed)

            step_results.append(step_result)
            prior_outputs.append(f"## {agent.name} ({agent.role})\n\n{result.text}")

            if result.is_error:
                break
            if rejected is not None:
                return self._rejected(self._synthesize(plan, step_results), rejected)

        return self._synthesize(plan, step_results)

    async def _await_gate(
        self, gate: CriticGateInfo | None, step: int, total: int
    ) -> CriticGateInfo | None:
        """Why: DN-e2-1: with a hook, a per-step BLOCK pauses the chain before
        the next step starts; never after the last step, never on WARN/PASS,
        never without a gate (a failed critic pass, a planner-chosen
        ``code-critic`` step).
        What: when this step's ``gate`` (returned by ``_run_critic_pass``) is
        a BLOCK, a hook is set and ``step < total``, awaits the hook (an
        exception from it = reject, ``auto``: fail closed; cancellation
        propagates), emits one ``critic.decision`` and
        returns the gate when the answer is reject, else None.
        Test: tests/test_critic_blocking.py (approve, reject, WARN, last step).
        """
        hook = self.critic_gate_hook
        if hook is None or gate is None or gate.verdict != "BLOCK" or step >= total:
            return None
        try:
            answer = await hook(gate)
        except Exception as exc:
            logger.warning("Critic gate %d: the hook failed (%s); rejecting", gate.gate, exc)
            answer = CriticGateAnswer("reject", "auto")
        decision = {"n": gate.gate, "decision": answer.word, "note": None}
        await self._emit(CRITIC_DECISION_EVENT, {**decision, "decided_by": answer.decided_by})
        return gate if answer.decision == "reject" else None

    @staticmethod
    def _rejected(result: AgentResult, gate: CriticGateInfo) -> AgentResult:
        """Why: DN-e2-2: a rejected gate fails the run (``failed`` /
        ``critic_rejected``) while keeping the completed steps' output.
        What: marks the synthesized result ``is_error`` with ``metadata["error"]
        = "critic_rejected"`` and ``metadata["critic_rejected"] = {step, total, gate}``.
        Test: tests/test_critic_blocking.py::test_reject_stops_the_chain.
        """
        result.is_error = True
        result.metadata["error"] = CRITIC_REJECTED
        result.metadata[CRITIC_REJECTED] = {
            "step": gate.step,
            "total": gate.total,
            "gate": gate.gate,
        }
        return result

    async def _run_agent(
        self,
        agent: AgentDefinition,
        prompt: str,
        *,
        idx: int,
        profile: TaskProfile,
        blocked_tools: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        permission_mode: str | None = None,
        deny_dangerous: bool = False,
        max_turns: int | None = None,
        mcp_servers: dict[str, Any] | None = None,
        selection: _Selection | None = None,
        call_site: CallSite | None = None,
    ) -> tuple[str, AgentConfig, AgentResult]:
        """Run one agent on a prompt and return (runtime, config, result).

        Shared by the step loop, the per-step critic gate and swarm workers so
        all go through identical runtime/model selection (``_select``: the
        turn's pin when set, MAE-191), policy, and guard handling.
        ``call_site`` (e2 B1.4a) tells a replaying runtime which call this is;
        default: step ``idx`` by ``agent`` (no step for ``idx`` 0).
        """
        from open_maestro.security.policy import (
            PermissionPolicy,
            evaluate,
            step_permission_mode,
            subagent_block,
        )

        if selection is None:
            selection = await self._select(agent, profile, idx)
        runtime_name = selection.runtime_name
        resolved_model = selection.model
        if selection.error is not None:
            # MAE-191: never run elsewhere; the step fails here instead.
            return (
                runtime_name,
                AgentConfig(model=resolved_model),
                AgentResult(
                    text=f"Step failed: {selection.error}",
                    is_error=True,
                    metadata={
                        "selected_agent": agent.id,
                        "error": selection.error,
                        "not_run": True,
                    },
                ),
            )
        runtime = self._make_runtime(runtime_name)
        # Forward chain-level events to runtimes that emit them (openai-sdk).
        if hasattr(runtime, "_event_bus"):
            runtime._event_bus = self.event_bus

        agent_config = agent.to_config()
        agent_config["model"] = resolved_model
        # MAE-228: a read-only step (research, critic, ...) runs in the
        # runtime's read-only mode, so it cannot write through Bash either.
        step_mode = step_permission_mode(agent, permission_mode)
        if step_mode:
            agent_config["permission_mode"] = step_mode
        if max_turns is not None:
            agent_config["max_turns"] = max_turns
        if mcp_servers is not None:
            agent_config["mcp_servers"] = mcp_servers

        blocked = set(agent_config.get("blocked_tools") or set())
        if blocked_tools:
            blocked.update(blocked_tools)
        # MAE-217: a read-only step (research, critic, ...) must not delegate
        # to a writing Claude Code subagent.
        blocked.update(subagent_block(agent))
        if blocked:
            agent_config["blocked_tools"] = blocked

        allowed = set(agent_config.get("allowed_tools") or set())
        if allowed_tools:
            allowed.update(allowed_tools)
            agent_config["allowed_tools"] = sorted(allowed)

        config = AgentConfig(
            **agent_config,
            task_profile=profile,
            # idx 0 = an orchestration pass (swarm leader, consistency), no step.
            call_site=call_site or CallSite(ROLE_STEP, agent.id, idx or None),
        )
        if not is_read_only(config):
            # MAE-234: writers are told Maestro's state is off limits.
            config = replace(config, system_prompt=with_state_dir_notice(config.system_prompt))

        policy = PermissionPolicy(
            mode=permission_mode or "allow",
            dangerous_checks_enabled=deny_dangerous,
            blocked_tools=blocked,
            allowed_tools=allowed if allowed else None,
        )

        await self._emit(
            "agent.selected",
            {
                "agent_id": agent.id,
                "role": agent.role,
                "model": config.model,
            },
        )
        await self._emit(
            "runtime.started",
            {
                "runtime": runtime_name,
                "agent_id": agent.id,
                "model": config.model,
            },
        )

        if blocked or policy.is_active():
            guard_text = policy.guard_text(blocked)
            if guard_text:
                config = self._with_guard_text(config, guard_text)

            async def tool_guard(tool_name: str, tool_input: dict[str, Any]) -> bool:
                return await evaluate(tool_name, tool_input, agent, policy)

            result = await runtime.run_with_hooks(
                prompt,
                tool_guard=tool_guard,
                blocked_tools=blocked,
                config=config,
            )
        else:
            result = await runtime.run(prompt, config=config)

        result.metadata["selected_agent"] = agent.id
        # A quota failure here must be remembered for the rest of the
        # session: parallel workers that have not selected a model yet (and
        # the pm-level fallback loop) read this circuit.
        if result.metadata.get("quota_exhausted"):
            quota_mod.mark_exhausted(result.metadata.get("quota_exhausted_model"))
        await self._emit(
            "runtime.completed",
            {
                "runtime": runtime_name,
                "agent_id": agent.id,
                "is_error": result.is_error,
                # MAE-219: a cancelled turn's record sums these per-call rows.
                **call_usage(config.model, result),
            },
        )
        return runtime_name, config, result

    def _make_runtime(self, runtime_name: str) -> AgentRuntime:
        from open_maestro.runtime.factory import create_runtime

        return create_runtime(
            runtime_name,
            config=AgentConfig(
                extra={
                    "api_key": self.base_config.extra.get("api_key"),
                    "base_url": self.base_config.extra.get("base_url"),
                }
            ),
        )

    async def _select(self, agent: AgentDefinition, profile: TaskProfile, idx: int) -> _Selection:
        """Why: MAE-191: a pinned turn must not be re-routed per agent; an
        unpinned one keeps the cheapest-capable selection (and prefer-local).
        What: the pinned runtime with the pinned model, else the best model for
        ``profile`` on that runtime, else the agent's alias resolved there.
        A pinned runtime that cannot be used yields an ``error`` selection (the
        step fails; no other provider is tried) and one ``notice`` per turn.
        Never raises: a selection failure is an ``error`` selection too, so a
        chain cannot abort after paid steps.
        Test: tests/test_chain.py TestChainRuntimePin.
        """
        pin = self.pin
        if pin is not None:
            if self._pin_status is None:
                self._pin_status = (self._pin_unusable(pin.runtime),)
            error = self._pin_status[0]
            if error is not None:
                await self._pin_notice(error)
                return _Selection(pin.runtime, pin.model, error=error)
        try:
            if pin is not None:
                model = pin.model or self._model_on(pin.runtime, agent, profile)
                return _Selection(pin.runtime, model)
            return self._unpinned_select(agent, profile, idx)
        except Exception as exc:
            logger.warning("Chain step %s runtime selection failed: %s", idx, exc)
            fallback = pin.runtime if pin is not None else self._default_runtime()
            return _Selection(fallback, None, error=f"runtime selection failed: {exc}")

    def _unpinned_select(
        self, agent: AgentDefinition, profile: TaskProfile, idx: int
    ) -> _Selection:
        from open_maestro.config.models import ModelResolver

        runtime_name, model_id = self._cost_select(profile, idx)
        if model_id is None:
            model_id = ModelResolver().resolve(agent.model, runtime_name, profile=profile)
        return _Selection(runtime_name, model_id)

    def _default_runtime(self) -> str:
        return str(self.base_config.extra.get("runtime_name") or "unknown")

    async def _pin_notice(self, error: str) -> None:
        if self._pin_notice_sent:
            return
        self._pin_notice_sent = True
        logger.warning("%s", error)
        await self._emit("notice", {"level": "warning", "message": f"{error}; the run stops."})

    def _pin_unusable(self, runtime_name: str) -> str | None:
        """Why/What: the step error when the pinned runtime cannot be used, else None.
        Test: an unavailable runtime -> "pinned runtime claude-cli unavailable"."""
        try:
            available = self._make_runtime(runtime_name).is_available()
        except Exception as exc:
            return f"pinned runtime {runtime_name} unavailable: {exc}"
        return None if available else f"pinned runtime {runtime_name} unavailable"

    @staticmethod
    def _model_on(runtime_name: str, agent: AgentDefinition, profile: TaskProfile) -> str | None:
        from open_maestro.config.models import ModelResolver

        resolver = ModelResolver()
        chosen = resolver.select_for_task(runtime_name, profile, exclude=quota_mod.exhausted())
        return chosen or resolver.resolve(agent.model, runtime_name, profile=profile)

    def _cost_select(self, profile: TaskProfile, idx: int) -> tuple[str, str | None]:
        from open_maestro.runtime.factory import select_runtime_for_task

        # Pick the cheapest capable runtime/model for this run, skipping any
        # model whose quota died earlier in this session.
        try:
            return select_runtime_for_task(
                profile,
                # No cost floor: capability scoring enforces minimum bars,
                # so cheap capable models take routine steps.
                min_cost_level=CostLevel.LOW,
                prefer_local=self.prefer_local,
                exclude=quota_mod.exhausted(),
            )
        except Exception as exc:
            logger.warning("Chain step %s runtime selection failed: %s", idx, exc)
            return self.base_config.extra.get("runtime_name", "openai-sdk"), None

    async def _run_critic_pass(
        self,
        result: AgentResult,
        *,
        step: HandoffStep,
        agent: AgentDefinition,
        position: tuple[int, int],
        original_prompt: str,
        changes: list[tuple[str, int]],
        base_profile: TaskProfile | None,
        blocked_tools: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        permission_mode: str | None = None,
        deny_dangerous: bool = False,
        max_turns: int | None = None,
        mcp_servers: dict[str, Any] | None = None,
    ) -> tuple[AgentResult, CriticGateInfo | None]:
        """Review one chain step's changes with the code-critic agent.

        The step purpose is the spec (not the original prompt), preserving
        per-agent attribution. BLOCK verdicts are surfaced loudly but never
        auto-revert code. Returns the step result and the gate it emitted
        (None when no gate was emitted: no critic agent, a failed pass).
        """
        try:
            critic = self.registry.get("code-critic")
        except KeyError:
            logger.warning("Chain critic gate: 'code-critic' agent not in registry; skipping")
            return result, None

        change_lines = "\n".join(f"- {path} ({lines} lines)" for path, lines in changes)
        critic_prompt = (
            "Review the implementation that was just completed. Judge the code "
            "in the repository against the step's purpose only — do not look "
            "for commit messages or implementer rationale.\n\n"
            f"Original task:\n{original_prompt}\n\n"
            f"Step purpose:\n{step.purpose}\n\n"
            f"Implementing agent: {agent.id} ({agent.role})\n\n"
            f"Files changed in this step:\n{change_lines}"
        )

        profile = self._step_profile(
            HandoffStep(agent_id=critic.id, purpose="code review"),
            critic,
            base_profile,
        )
        critic_runtime, critic_config, critic_result = await self._run_agent(
            critic,
            critic_prompt,
            idx=0,
            profile=profile,
            blocked_tools=blocked_tools,
            allowed_tools=allowed_tools,
            permission_mode=permission_mode,
            deny_dangerous=deny_dangerous,
            max_turns=max_turns,
            mcp_servers=mcp_servers,
            call_site=CallSite(ROLE_CRITIC, critic.id, position[0]),
        )
        # The critic pass is paid for too: count it against this step (MAE-200).
        result.metadata["critic_usage"] = {
            "runtime": critic_runtime,
            "model": critic_config.model,
            "input": critic_result.input_tokens,
            "output": critic_result.output_tokens,
            "cost": critic_result.cost_usd,
            # e3 S4: the step's basis must cover this pass too (``step_basis``).
            COST_BASIS_KEY: critic_result.metadata.get(COST_BASIS_KEY),
        }
        if critic_result.is_error:
            logger.warning("Chain critic gate: critic pass failed: %s", critic_result.text)
            return result, None

        verdict = critic_mod.parse_verdict(critic_result.text) or "WARN"
        findings = critic_mod.extract_findings(critic_result.text)
        if verdict == "BLOCK":
            summary = "\n\n---\n⚠️ CODE REVIEW BLOCK (code-critic)"
        else:
            summary = f"\n\n---\nCode review (code-critic): {verdict}"
        if findings:
            summary += "\n" + "\n".join(findings)
        result.text += summary
        result.metadata["critic_verdict"] = verdict
        result.metadata["critic_agent"] = critic.id
        # One payload for every critic path (DN-e2-5): findings uncapped,
        # APPROVE normalised to PASS; the terminal text above keeps APPROVE.
        payload = critic_mod.gate_event(
            verdict=verdict,
            scope="chain",
            # Spec §2: a chain-step gate under ``--critic-blocking`` is blocking.
            mode="blocking" if self.critic_gate_hook is not None else "advisory",
            step=position[0],
            total=position[1],
            step_agent=agent.id,
            files=[path for path, _ in changes],
            review_text=critic_result.text,
        )
        # The run's gate number (R3), counted as the recorder counts the events.
        gate = CriticGateInfo(
            gate=self.gate_counter.take(),
            step=position[0],
            total=position[1],
            agent_id=agent.id,
            verdict=payload["verdict"],
            files=list(payload["files"]),
            findings=list(payload["findings"]),
            critic=critic.id,
        )
        await self._emit(CRITIC_GATE_EVENT, payload)
        logger.info(
            "Chain critic gate: verdict=%s (%d finding lines)",
            verdict,
            len(findings),
        )
        return result, gate

    def _step_profile(
        self,
        step: HandoffStep,
        agent: AgentDefinition,
        base_profile: TaskProfile | None,
    ) -> TaskProfile:
        """Build a task profile for a single chain step."""
        profile = step.task_profile or base_profile or TaskProfiler.from_prompt(step.purpose)
        if agent.required_capabilities is not None:
            profile = agent.required_capabilities.merge_into_profile(profile)
        return profile

    @staticmethod
    def _build_step_prompt(
        step: HandoffStep,
        agent: AgentDefinition,
        original_prompt: str,
        prior_outputs: list[str],
        memories: list[str] | None = None,
        code_results: list[dict[str, Any]] | None = None,
    ) -> str:
        """Assemble the prompt for one chain step."""
        parts: list[str] = [
            f"Original task: {original_prompt}",
            "",
            f"Your step: {step.purpose}",
            "",
            f"You are the '{agent.name}' specialist. {agent.role}",
        ]

        if prior_outputs:
            parts.append("\nOutputs from previous steps:\n")
            parts.append("\n\n".join(prior_outputs))

        if memories:
            parts.append("\nRelevant project context:")
            for memory in memories:
                parts.append(f"- {memory}")

        if code_results:
            parts.append("\nRelevant code snippets:")
            for result in code_results[:5]:
                path = result.get("file_path", "unknown")
                snippet = result.get("content", "")[:500]
                parts.append(f"\n{path}:\n{snippet}")

        parts.append(
            "\n# Output formatting rules\n"
            "- Use clear Markdown hierarchy.\n"
            "- Keep your response focused on your assigned step.\n"
            "- Include enough detail for the next step (if any) to continue."
        )
        return "\n".join(parts)

    @staticmethod
    def _with_guard_text(config: AgentConfig, guard_text: str) -> AgentConfig:
        from dataclasses import replace

        new_system_prompt = (f"{config.system_prompt or ''}\n\n{guard_text}").strip()
        return replace(config, system_prompt=new_system_prompt)

    async def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.event_bus is not None:
            await self.event_bus.emit(event_type, payload)

    @staticmethod
    def format_plan(plan: HandoffPlan) -> str:
        """Return a human-readable rendering of a chain plan."""
        lines = [
            "Open Maestro chain plan",
            "",
            f"Original task: {plan.original_prompt}",
            "",
            f"Steps ({len(plan.steps)}):",
        ]
        for idx, step in enumerate(plan.steps, start=1):
            lines.append(f"  {idx}. {step.agent_id}: {step.purpose}")
        return "\n".join(lines)

    @staticmethod
    def _synthesize(plan: HandoffPlan, step_results: list[StepResult]) -> AgentResult:
        """Combine all step outputs into a single grouped response."""
        if not step_results:
            return AgentResult(
                text="No chain steps were executed.",
                is_error=True,
            )

        lines: list[str] = [
            f"# Chain result ({len(step_results)} step(s))",
            "",
        ]
        for sr in step_results:
            lines.append(f"## {sr.agent.name} ({sr.agent.role})")
            lines.append(f"Runtime: {sr.runtime_name} | Model: {sr.model or 'unspecified'}")
            lines.append("")
            lines.append(sr.result.text)
            lines.append("")

        final_result = step_results[-1].result
        is_error = any(sr.result.is_error for sr in step_results)

        # Aggregate metrics across all steps (each step's critic pass
        # included) for context monitoring and the run record (MAE-200, D-7).
        entries = [step_record(i, sr) for i, sr in enumerate(step_results, start=1)]
        total_tokens = _sum_known([sr.result.tokens_used for sr in step_results])
        total_duration_ms = _sum_known([sr.result.duration_ms for sr in step_results])

        metadata: dict[str, Any] = {"chain": True}
        failed = next((sr for sr in step_results if sr.result.is_error), None)
        if failed is not None and failed.result.metadata.get("error"):
            metadata["error"] = failed.result.metadata["error"]
        # Propagate quota exhaustion from a failing step so pm.handle can
        # fall back to another model instead of dead-ending the turn.
        if is_error:
            for sr in step_results:
                if sr.result.metadata.get("quota_exhausted"):
                    metadata["quota_exhausted"] = sr.result.metadata["quota_exhausted"]
                    metadata["quota_exhausted_model"] = sr.result.metadata.get(
                        "quota_exhausted_model"
                    )
                    break

        result = AgentResult(
            text="\n".join(lines),
            session_id=final_result.session_id,
            tokens_used=total_tokens or None,
            duration_ms=total_duration_ms or None,
            is_error=is_error,
            metadata=metadata,
        )
        return apply_step_totals(result, entries)
