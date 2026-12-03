"""Parallel multi-agent swarm execution for Open Maestro.

A swarm fans a single user request out to N specialist workers that run
concurrently — each with its own capability-aware runtime/model selection, so
workers may land on different vendors/models in the same swarm — and then
synthesizes a grouped final response.

Shape (see Jira MSTRO-95):

1. Leader (optional, cheap model): condenses the triggering evidence into a
   shared digest so every worker starts from the same understanding.
2. Fan-out: workers run in parallel under a concurrency semaphore, each with
   its own target. Workers never share a write target; the planner rejects any
   plan where two workers would write the same file (sequential chain
   fallback instead). One worker's failure does not kill the swarm.
3. Consistency pass (optional, cheap model): verifies cross-references among
   the produced artifacts. WARN-only.

The swarm fires automatically inside chain mode when the task names 3+
independent targets (files, repos, epics, angles). Otherwise the sequential
:class:`~open_maestro.orchestrator.chain.ChainPlanner` path handles the task.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from open_maestro.agents.registry import _agent_can_mutate
from open_maestro.config.capabilities import (
    CostLevel,
    TaskProfile,
    TaskProfiler,
)
from open_maestro.orchestrator import critic as critic_mod
from open_maestro.orchestrator.chain import (
    AGGREGATE_CRITIC_ROW,
    CONSISTENCY_ROW,
    LEADER_ROW,
    ChainExecutor,
    HandoffStep,
    StepResult,
    apply_step_totals,
    pass_result,
    step_record,
)
from open_maestro.runtime.base import ROLE_CRITIC, AgentConfig, AgentResult, CallSite
from open_maestro.security.policy import _MUTATING_TOOLS, SUBAGENT_TOOLS
from open_maestro.turns.critic_gates import CRITIC_GATE_EVENT

if TYPE_CHECKING:
    from open_maestro.agents.definition import AgentDefinition
    from open_maestro.agents.registry import AgentRegistry
    from open_maestro.runtime.base import AgentRuntime

logger = logging.getLogger(__name__)

MAX_SWARM_WORKERS = 6

# The minimal write capability an artifact-owning worker needs back when the
# turn is seeded read-only (issue #2). Edit alone can't create a new file, so
# Write is included; both are granted so the worker can create or amend.
_ARTIFACT_WRITE_TOOLS = ("Write", "Edit")


def _write_blocked(blocked_tools: list[str] | None) -> bool:
    """True when the seeded tool policy blocks file writes (issue #2).

    Swarm workers inherit the turn's ``blocked_tools``; during read-only
    (pre-implementation) phases that set contains the mutating tools, so a
    worker told to produce a file cannot actually write it. Detecting this up
    front lets the executor grant the artifact owner write access and lets
    reconciliation explain why a missing artifact was missing.
    """
    return bool(set(blocked_tools or ()) & _MUTATING_TOOLS)


def _artifact_exists(target_file: str | None) -> bool:
    """True when a worker's declared output artifact is present on disk.

    Relative targets resolve against the current working directory (the
    project root a turn runs in). Used by the executor to fail loud when a
    worker claimed a write target but produced nothing (issue #2).
    """
    if not target_file:
        return False
    path = Path(target_file)
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        return path.is_file()
    except OSError:
        return False


_FILE_PATH_RE = re.compile(r"[\w./-]+\.(?:md|py|ts|tsx|js|jsx|yaml|yml|json)")

# Path-ish tokens that may name a directory (at least one path separator).
# The is_dir() check in _extract_targets is the real gate; this only finds
# candidates such as "docs/", "/docs/intake", or "./docs".
_DIR_TOKEN_RE = re.compile(r"[./]?[\w-]+(?:/[\w.-]+)*/?")


# Directories that may hold generated artifacts; a not-yet-existing write
# target is only allowed when its first path segment lands under one of
# these (case-insensitive).
_ARTIFACT_DIRS = frozenset({"docs", "requirements", "prd", "tests", "scripts", "specs"})

# Marker written by interactive._assemble_prompt between the transcript and
# the actual user input.
_CURRENT_TASK_MARKER = "\nCurrent task: "

# Explicit single-file output instructions, e.g. "Write the output to
# docs/blueprint.md" (MSTRO-126). Conservative: the verb must name an
# output-ish object (output/result/document/...), so "update docs/a.md"
# and "cite docs/b.md" are not mistaken for output designations.
_EXPLICIT_OUTPUT_RES = (
    re.compile(
        r"(?:write|save|output|export|persist)\s+"
        r"(?:the\s+)?(?:output|result|document|file|report|contract|"
        r"summary|analysis|plan|spec)\s+"
        r"(?:to|as|into)\s+(`?)([./]?[\w.-]+(?:/[\w.-]+)*\.[A-Za-z0-9]{1,5})\1",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:output|save)\s+(?:file|path|location)\s*[:=]\s*"
        r"(`?)([./]?[\w.-]+(?:/[\w.-]+)*\.[A-Za-z0-9]{1,5})\1",
        re.IGNORECASE,
    ),
)


def detect_explicit_output(prompt: str) -> str | None:
    """The single file path the task explicitly designates as its output.

    Returns the first (most recent phrasing wins in practice — prompts put
    the binding instruction last) path that survives sanity filtering, or
    None. URLs and home-absolute paths are rejected; a leading ``/`` is
    kept as project-relative (``/docs/x.md``), matching the convention
    used elsewhere in the planner.
    """
    for regex in _EXPLICIT_OUTPUT_RES:
        for match in regex.finditer(prompt):
            path = match.group(2)
            if "://" in path or path.startswith("~"):
                continue
            return path.lstrip("./") if path.startswith("./") else path
    return None


def _current_task_text(prompt: str) -> str:
    """Strip any transcript prefix, keeping only the current user task.

    Interactive mode passes the assembled transcript ("Conversation so
    far:\nUser: ...\n\nCurrent task: <input>"), so file-path tokens from
    history would otherwise become write targets. The CLI path has no
    prefix and is returned unchanged.
    """
    idx = prompt.rfind(_CURRENT_TASK_MARKER)
    if idx == -1:
        return prompt
    return prompt[idx + len(_CURRENT_TASK_MARKER) :]


def _inside_nested_git_repo(path: Path, root: Path) -> bool:
    """True when *path* sits inside a directory that itself holds a .git
    entry (a cloned code repo). The project root itself does not count."""
    directory = path if path.is_dir() else path.parent
    for parent in (directory, *directory.parents):
        if parent == root:
            break
        if (parent / ".git").exists():
            return True
    return False


def _extract_dir_tokens(prompt: str) -> list[str]:
    """Directory-looking tokens from the prompt, stripped of punctuation."""
    tokens: list[str] = []
    for raw in _DIR_TOKEN_RE.findall(prompt):
        token = raw.strip().rstrip(".,;:!?)").lstrip("(")
        if not token or token in tokens:
            continue
        tokens.append(token)
    return tokens


def _resolve_dir(token: str) -> Path | None:
    """Resolve a directory token to an existing directory.

    Users naturally write "/docs" to mean "the docs folder here", so a
    leading-slash (or "./") token that doesn't exist as an absolute path is
    retried relative to the working directory.
    """
    path = Path(token)
    if path.is_dir():
        return path
    if token.startswith("/"):
        rel = Path(token.lstrip("/"))
        if rel.is_dir():
            return rel
    elif token.startswith("./"):
        rel = Path(token[2:])
        if rel.is_dir():
            return rel
    return None


_SWARM_PLANNER_SYSTEM_PROMPT = """You are a multi-agent swarm planner.

Given the user's task and the available specialist agents, decide whether the
task decomposes into independent parallel workstreams (different files to
update, repos to analyze, epics to assess, angles to evaluate). If it does,
respond with **only** a JSON object in this exact shape:

{
  "leader": true,
  "consistency": true,
  "workers": [
    {"agent_id": "<id>", "purpose": "<what this worker produces>", "target_file": "<path or omit>"},
    ...
  ]
}

Rules:
- Use a leader when the task carries shared evidence every worker needs
  condensed first; use a consistency pass when workers produce artifacts that
  cross-reference each other.
- Each worker must have a distinct write target (or no write target). Two
  workers writing the same file is forbidden — leave such work sequential.
- 3 to 6 workers. Fewer than 3 independent workstreams is not a swarm.
- Each worker must use one of the listed agent IDs.
- If the task explicitly names an output file (e.g. "Write the output to
  <path>"), that file MUST be produced: either target it directly with a
  worker, or produce fragments under your own layout and add a final merge
  worker whose target_file is exactly that path. The fragment layout itself
  is yours to choose.
- Do not include markdown fences or any text outside the JSON.
"""  # noqa: E501


@dataclass
class SwarmWorker:
    """A single parallel worker in a swarm plan."""

    agent_id: str
    purpose: str
    target_file: str | None = None
    task_profile: TaskProfile | None = None


@dataclass
class SwarmPlan:
    """Planned decomposition of a user request into parallel workers."""

    workers: list[SwarmWorker]
    original_prompt: str
    use_leader: bool = False
    consistency_check: bool = False


class SwarmPlanner:
    """Plan a parallel swarm for a user task, or decline (return None).

    Tries an LLM-driven planner first; if that declines or fails, falls back
    to a file-path heuristic that catches the canonical "update these N docs"
    shape without needing a planner LLM.
    """

    def __init__(
        self,
        runtime: AgentRuntime,
        registry: AgentRegistry,
        model: str = "fast",
    ):
        self.runtime = runtime
        self.registry = registry
        self.model = model
        #: The planning call's result (usage counted as a ``planner`` row).
        self.last_result: AgentResult | None = None

    async def plan(
        self,
        prompt: str,
        *,
        first_agent: AgentDefinition | None = None,
        profile: TaskProfile | None = None,
    ) -> SwarmPlan | None:
        """Return a swarm plan for *prompt*, or None if the task isn't a swarm."""
        llm_plan = await self._llm_plan(prompt, profile=profile)
        planned = (
            llm_plan
            if llm_plan is not None
            else self._heuristic_plan(prompt, first_agent=first_agent)
        )
        if planned is None:
            return None
        self._ensure_explicit_output(planned, prompt)
        # Issue #2: a decomposition that collapses to a single output file is
        # not a swarm — fanning out fragment-workers that all feed one merged
        # artifact just multiplies token spend (each re-ingests the same
        # sources) and, under read-only seeding, silently loses the fragments.
        # Route these to a single agent instead.
        if self._collapses_to_single_deliverable(planned, prompt):
            logger.info(
                "Swarm declined: decomposition collapses to a single output "
                "deliverable; routing to a single agent (issue #2)"
            )
            return None
        return planned

    @staticmethod
    def _collapses_to_single_deliverable(plan: SwarmPlan, prompt: str) -> bool:
        """True when the request's real output is a single file (issue #2).

        Two shapes qualify:

        1. The task explicitly names exactly one output file ("Write the
           output to ``X``", "Save the report as ``Y``") and the prompt does
           *not* itself name any other distinct file to produce/update. ``X``
           is then the lone user-visible deliverable; any per-topic fragments
           the planner invented to feed a merge step are overhead, not
           independent deliverables. A single agent writing the one file is
           cheaper and sidesteps the read-only fragment-loss trap, so decline
           the swarm. (When the prompt also names other targets — e.g. "update
           a.md, b.md, c.md; write the combined output to out.md" — those are
           genuine independent deliverables and the swarm stands.)
        2. At most one worker in the whole plan declares a write target. With
           zero or one real artifact there is nothing to parallelize across
           distinct files; a swarm only adds fan-out cost.

        Genuine multi-target swarms ("update docs/a.md, docs/b.md, docs/c.md",
        "audit repos A/B/C") name 2+ distinct files in the prompt, so they are
        left untouched.
        """
        task = _current_task_text(prompt)
        explicit = detect_explicit_output(task)
        if explicit:
            # Other distinct file paths the *prompt itself* names (not planner-
            # invented fragments) are independent deliverables that justify a
            # swarm even when a combined output is also requested.
            prompt_named = {p for p in _FILE_PATH_RE.findall(task) if p != explicit}
            if not prompt_named:
                return True
        distinct_targets = {w.target_file for w in plan.workers if w.target_file}
        return len(distinct_targets) <= 1

    def _ensure_explicit_output(self, plan: SwarmPlan, prompt: str) -> None:
        """Guarantee the task's explicit output file is a write target (MSTRO-126).

        The planner may freely invent a fragment layout (per-topic files in a
        working folder), but an explicit instruction like "Write the output to
        docs/blueprint.md" is binding: if no worker targets that exact path,
        append a final merge worker whose job is to read every fragment,
        resolve cross-references, and write the complete merged document to
        the required path. Deterministic — does not rely on planner-LLM
        compliance. Targets inside nested git repos (code clones) are
        unwritable and skipped.
        """
        explicit = detect_explicit_output(_current_task_text(prompt))
        if not explicit:
            return
        if any(w.target_file == explicit for w in plan.workers):
            return
        target = Path(explicit)
        if target.is_absolute() or _inside_nested_git_repo(
            target.resolve() if target.exists() else (Path.cwd() / target).resolve(),
            Path.cwd(),
        ):
            return
        writer = self._agent_for_target(explicit)
        if writer is None:
            return
        plan.workers.append(
            SwarmWorker(
                agent_id=writer.id,
                purpose=(
                    f"Merge the workers' per-topic fragments into the single "
                    f"document the task requires at `{explicit}`. Read every "
                    "fragment the other workers produced, resolve "
                    "cross-references and contradictions, and write the "
                    "complete merged document to that exact path."
                ),
                target_file=explicit,
            )
        )

    async def _llm_plan(
        self,
        prompt: str,
        profile: TaskProfile | None = None,
    ) -> SwarmPlan | None:
        agents = self.registry.list()
        if not agents:
            return None

        lines = ["Available agents:", ""]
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

        config = AgentConfig(
            system_prompt=_SWARM_PLANNER_SYSTEM_PROMPT,
            model=self.model,
            max_turns=1,
            # MAE-217: planning never delegates to a subagent (D-17).
            blocked_tools=set(SUBAGENT_TOOLS),
            task_profile=profile,
            # MAE-228: planning only reads; it runs as a read-only step.
            permission_mode="read-only",
        )
        try:
            result = await self.runtime.run("\n".join(lines), config=config)
        except Exception as exc:
            logger.warning("LLM swarm planning failed: %s", exc)
            return None
        self.last_result = result

        if result.is_error:
            logger.warning("LLM swarm planning returned error: %s", result.text)
            return None

        try:
            data = json.loads(
                result.text.strip()
                .removeprefix("```json")
                .removeprefix("```")
                .removesuffix("```")
                .strip()
            )
        except json.JSONDecodeError:
            logger.warning("Swarm planner returned non-JSON response: %s", result.text[:500])
            return None
        if not isinstance(data, dict):
            return None

        raw_workers = data.get("workers")
        if not isinstance(raw_workers, list):
            return None

        workers: list[SwarmWorker] = []
        for item in raw_workers[:MAX_SWARM_WORKERS]:
            if not isinstance(item, dict):
                continue
            agent_id = item.get("agent_id")
            if not isinstance(agent_id, str) or not agent_id:
                continue
            try:
                self.registry.get(agent_id)
            except KeyError:
                logger.warning(
                    "LLM swarm planner chose unknown agent_id '%s'; skipping",
                    agent_id,
                )
                continue
            target = item.get("target_file")
            workers.append(
                SwarmWorker(
                    agent_id=agent_id,
                    purpose=str(item.get("purpose", "")),
                    target_file=str(target) if isinstance(target, str) else None,
                )
            )

        return self._validate(
            workers,
            use_leader=bool(data.get("leader")),
            consistency=bool(data.get("consistency")),
            prompt=prompt,
        )

    def _heuristic_plan(
        self,
        prompt: str,
        first_agent: AgentDefinition | None = None,
    ) -> SwarmPlan | None:
        """One worker per distinct target when the prompt names 3+.

        Targets come from explicit file paths in the prompt and from
        *folder expansion*: directories named in the prompt are scanned for
        markdown artifacts (docs folders), so "update whatever needs updating
        in docs/" fans out without the user listing every file.

        Extraction runs on the current task only (an interactive transcript
        prefix, if present, is stripped first), and each target is validated
        before a worker is created: paths inside nested git repos (code
        clones) and not-yet-existing paths outside the artifact directories
        are rejected.
        """
        targets = self._extract_targets(_current_task_text(prompt))
        targets = targets[:MAX_SWARM_WORKERS]
        valid: list[str] = []
        for target in targets:
            if self._is_allowed_write_target(target):
                valid.append(target)
            else:
                logger.warning(
                    "Swarm heuristic: rejecting write target %r "
                    "(inside a code clone or outside artifact dirs)",
                    target,
                )
        if len(valid) < 3:
            return None

        workers: list[SwarmWorker] = []
        for target in valid:
            agent = self._agent_for_target(target) or first_agent
            if agent is None:
                continue
            workers.append(
                SwarmWorker(
                    agent_id=agent.id,
                    purpose=f"Update {target} per the task below.",
                    target_file=target,
                )
            )
        return self._validate(workers, prompt=prompt)

    def _extract_targets(self, prompt: str) -> list[str]:
        """Distinct update targets: explicit file paths plus markdown files
        found inside directories named in the prompt (folder expansion)."""
        targets: list[str] = []
        for match in _FILE_PATH_RE.findall(prompt):
            if match not in targets:
                targets.append(match)
        for directory in _extract_dir_tokens(prompt):
            path = _resolve_dir(directory)
            if path is None:
                continue
            for child in sorted(path.rglob("*.md")):
                rel = child.as_posix()
                if rel not in targets:
                    targets.append(rel)
        return targets

    @staticmethod
    def _is_allowed_write_target(target: str) -> bool:
        """Gate a heuristic write target before a worker is created for it.

        - Existing paths are allowed unless they sit inside a nested git
          repository (a cloned code repo); the project root doesn't count.
        - Not-yet-existing paths are allowed only under a known artifact
          directory (first path segment, case-insensitive): docs/,
          requirements/, PRD/, prd/, tests/, scripts/, specs/.
        - Everything else is rejected.
        """
        root = Path.cwd().resolve()
        path = Path(target)
        if not path.is_absolute():
            path = root / path
        resolved = path.resolve()
        if _inside_nested_git_repo(resolved, root):
            return False
        if resolved.exists():
            return True
        try:
            relative = resolved.relative_to(root)
        except ValueError:
            return False
        parts = relative.parts
        return bool(parts) and parts[0].lower() in _ARTIFACT_DIRS

    def _agent_for_target(self, target: str) -> AgentDefinition | None:
        """Pick an agent for a heuristic worker: documentation for existing
        docs, otherwise the first mutating agent."""
        agents = self.registry.list()
        if not agents:
            return None
        if Path(target).exists():
            for agent in agents:
                if agent.role.lower() == "documentation":
                    return agent
        for agent in agents:
            if _agent_can_mutate(agent):
                return agent
        return agents[0]

    @staticmethod
    def _validate(
        workers: list[SwarmWorker],
        *,
        use_leader: bool = False,
        consistency: bool = False,
        prompt: str,
    ) -> SwarmPlan | None:
        """Enforce swarm invariants; return None (→ chain fallback) if violated."""
        if len(workers) < 3:
            return None
        targets = [w.target_file for w in workers if w.target_file]
        if len(targets) != len(set(targets)):
            logger.info(
                "Swarm plan rejected: two workers share a write target; "
                "falling back to sequential chain"
            )
            return None
        return SwarmPlan(
            workers=workers,
            original_prompt=prompt,
            use_leader=use_leader,
            consistency_check=consistency,
        )

    @staticmethod
    def format_plan(plan: SwarmPlan) -> str:
        """Return a human-readable rendering of a swarm plan."""
        lines = [
            "Open Maestro swarm plan",
            "",
            f"Original task: {plan.original_prompt}",
            f"Leader digest: {'yes' if plan.use_leader else 'no'} | "
            f"Consistency pass: {'yes' if plan.consistency_check else 'no'}",
            "",
            f"Workers ({len(plan.workers)}, parallel):",
        ]
        for idx, worker in enumerate(plan.workers, start=1):
            target = f" -> {worker.target_file}" if worker.target_file else ""
            lines.append(f"  {idx}. {worker.agent_id}: {worker.purpose}{target}")
        return "\n".join(lines)


class SwarmExecutor(ChainExecutor):
    """Execute a swarm plan: optional leader, parallel fan-out, synthesis.

    Reuses :class:`ChainExecutor`'s per-agent runtime/model selection
    (:meth:`_run_agent`) so each worker independently lands on the cheapest
    capable runtime and model — workers may run on different vendors/models
    concurrently. There is deliberately no per-worker critic gate (parallel
    diffs can't be attributed to one worker); one aggregate critic pass runs
    after the fan-out when the critic gate is enabled.
    """

    async def execute(
        self,
        plan: SwarmPlan,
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
        await self._emit(
            "swarm.started",
            {
                "workers": len(plan.workers),
                "leader": plan.use_leader,
                "consistency": plan.consistency_check,
            },
        )
        # MAE-200 review (HIGH-2): every paid pass besides the workers (leader,
        # aggregate critic, consistency) and every failed worker attempt is
        # counted as its own ``steps[]`` row, so totals are not a silent
        # lower bound.
        passes: list[StepResult] = []
        digest = await self._run_leader(plan, base_profile=base_profile, passes=passes)

        # Critic baseline before fan-out so the aggregate pass can attribute
        # the combined delta (per-worker attribution is impossible in parallel).
        baseline: dict[str, int] | None = None
        before_ref: str | None = None
        if self.critic_gate:
            before_ref = critic_mod.snapshot_head(Path.cwd())
            baseline = dict(critic_mod.detect_source_changes(Path.cwd(), None))

        max_concurrent = max(1, int(os.environ.get("MAESTRO_SWARM_MAX_WORKERS", "4")))
        semaphore = asyncio.Semaphore(max_concurrent)

        # Issue #2: when the turn is seeded read-only, a worker that owns an
        # output artifact would be unable to write it and fail silently. Grant
        # the write tools back to artifact-owning workers only — fragment-less
        # analysis workers stay read-only, preserving clone-guard for everyone
        # else.
        writes_blocked = _write_blocked(blocked_tools)

        def _worker_blocked_tools(worker: SwarmWorker) -> list[str] | None:
            if not writes_blocked or not worker.target_file:
                return blocked_tools
            unblocked = sorted(set(blocked_tools or ()) - set(_ARTIFACT_WRITE_TOOLS))
            logger.info(
                "Swarm worker (%s) owns artifact %s; granting write access "
                "under an otherwise read-only policy (issue #2)",
                worker.agent_id,
                worker.target_file,
            )
            return unblocked

        async def _run_one(idx: int, worker: SwarmWorker, attempt: int = 1) -> StepResult:
            async with semaphore:
                await self._emit(
                    "swarm.worker_started",
                    {
                        "worker": idx,
                        "total": len(plan.workers),
                        "agent_id": worker.agent_id,
                        "purpose": worker.purpose,
                        "attempt": attempt,
                        # Known up front only for a pinned turn (MAE-191);
                        # worker_completed always carries what ran.
                        "runtime": self.pin.runtime if self.pin else None,
                        "model": self.pin.model if self.pin else None,
                    },
                )
                try:
                    agent = self.registry.get(worker.agent_id)
                    step = HandoffStep(
                        agent_id=worker.agent_id,
                        purpose=worker.purpose,
                        task_profile=worker.task_profile,
                    )
                    profile = self._step_profile(step, agent, base_profile)
                    prompt = self._build_worker_prompt(
                        worker,
                        agent,
                        original_prompt,
                        digest,
                        memories=memories,
                        code_results=code_results,
                    )
                    try:
                        runtime_name, config, result = await self._run_agent(
                            agent,
                            prompt,
                            idx=idx,
                            profile=profile,
                            blocked_tools=_worker_blocked_tools(worker),
                            allowed_tools=allowed_tools,
                            permission_mode=permission_mode,
                            deny_dangerous=deny_dangerous,
                            max_turns=max_turns,
                            mcp_servers=mcp_servers,
                        )
                    except Exception as exc:
                        logger.exception("Swarm worker %s failed", idx)
                        result = AgentResult(
                            text=f"Worker failed: {exc}",
                            is_error=True,
                        )
                        runtime_name, config = "unknown", AgentConfig()
                except Exception as exc:  # registry/planning-level failure
                    logger.exception("Swarm worker %s setup failed", idx)
                    agent = None
                    result = AgentResult(text=f"Worker failed: {exc}", is_error=True)
                    runtime_name, config = "unknown", AgentConfig()

                # Issue #2 — fail loud: a worker that declared an output
                # artifact but left no file on disk did NOT do its job, even if
                # the model returned prose. Mark it an error so re-seating and
                # the degraded-run signalling treat it as a real failure
                # instead of silent success.
                if (
                    not result.is_error
                    and worker.target_file
                    and not _artifact_exists(worker.target_file)
                ):
                    logger.warning(
                        "Swarm worker %s (%s) declared artifact %s but wrote "
                        "no file; marking FAILED (issue #2)",
                        idx,
                        worker.agent_id,
                        worker.target_file,
                    )
                    result = replace(
                        result,
                        is_error=True,
                        text=(
                            f"Artifact not written — declared output "
                            f"`{worker.target_file}` is absent after the worker "
                            "ran. The run did not produce this deliverable "
                            "(likely a read-only tool policy or a model that "
                            "narrated instead of writing).\n\n"
                            "--- worker output follows ---\n"
                            f"{result.text}"
                        ),
                        metadata={
                            **result.metadata,
                            "artifact_missing": worker.target_file,
                        },
                    )

                await self._emit(
                    "swarm.worker_completed",
                    {
                        "worker": idx,
                        "total": len(plan.workers),
                        "agent_id": worker.agent_id,
                        "is_error": result.is_error,
                        "runtime": runtime_name,
                        "model": config.model,
                    },
                )
                return StepResult(
                    step=HandoffStep(agent_id=worker.agent_id, purpose=worker.purpose),
                    agent=agent if agent is not None else self._fallback_agent(worker),
                    runtime_name=runtime_name,
                    model=config.model,
                    result=result,
                )

        step_results: list[StepResult] = await asyncio.gather(
            *[_run_one(idx, worker) for idx, worker in enumerate(plan.workers, start=1)]
        )

        # MSTRO-125: re-seat each failed worker's slice once, on a live
        # model. _run_agent marks quota-exhausted models as workers fail,
        # so by retry time the dead seat is excluded from selection and the
        # slice lands on the next capable model. Without this a failed
        # worker's slice silently evaporates and only the end-of-run
        # consistency pass notices — after the money is spent.
        for idx, sr in enumerate(step_results):
            if not sr.result.is_error:
                continue
            worker = plan.workers[idx]
            logger.warning(
                "Swarm worker %s (%s) failed; re-seating its slice once",
                idx + 1,
                worker.agent_id,
            )
            retry = await _run_one(idx + 1, worker, attempt=2)
            if not retry.result.is_error:
                logger.info("Swarm worker %s re-seated successfully", idx + 1)
            # The failed attempt was paid for too: keep it as an error row.
            passes.append(sr)
            step_results[idx] = retry

        extras: list[str] = []

        if self.critic_gate and baseline is not None:
            current = dict(critic_mod.detect_source_changes(Path.cwd(), before_ref))
            changes = [
                (path, lines - baseline.get(path, 0))
                for path, lines in current.items()
                if lines - baseline.get(path, 0) > 0
            ]
            if changes and critic_mod.should_trigger(changes):
                extras.append(
                    await self._aggregate_critic(
                        original_prompt=original_prompt,
                        changes=changes,
                        base_profile=base_profile,
                        blocked_tools=blocked_tools,
                        allowed_tools=allowed_tools,
                        permission_mode=permission_mode,
                        deny_dangerous=deny_dangerous,
                        max_turns=max_turns,
                        mcp_servers=mcp_servers,
                        passes=passes,
                    )
                )

        if plan.consistency_check:
            targets = [w.target_file for w in plan.workers if w.target_file]
            if len(targets) >= 2:
                check = await self._consistency_pass(
                    targets,
                    base_profile=base_profile,
                    blocked_tools=blocked_tools,
                    allowed_tools=allowed_tools,
                    permission_mode=permission_mode,
                    deny_dangerous=deny_dangerous,
                    max_turns=max_turns,
                    mcp_servers=mcp_servers,
                    passes=passes,
                )
                if check:
                    extras.append(check)

        return self._synthesize(plan, step_results, extras=extras, passes=passes)

    def _fallback_agent(self, worker: SwarmWorker) -> AgentDefinition:
        """Best-effort agent object for synthesis when setup failed."""
        try:
            return self.registry.get(worker.agent_id)
        except KeyError:
            agents = self.registry.list()
            if agents:
                return agents[0]
            raise

    async def _run_leader(
        self,
        plan: SwarmPlan,
        *,
        base_profile: TaskProfile | None = None,
        passes: list[StepResult] | None = None,
    ) -> str:
        """Condense the triggering evidence into a shared digest. Empty on failure.

        The call is appended to ``passes`` as a ``swarm.leader`` row.
        """
        if not plan.use_leader:
            return ""
        leader = self._agent_by_role("research") or self._agent_by_role("researcher")
        if leader is None:
            agents = self.registry.list()
            leader = agents[0] if agents else None
        if leader is None:
            return ""

        profile = (
            replace(base_profile, cost_preference=CostLevel.LOW)
            if base_profile is not None
            else TaskProfiler.from_prompt(plan.original_prompt, cost_preference=CostLevel.LOW)
        )
        prompt = (
            "Condense the task/evidence below into a brief digest for a team of "
            "agents working on it in parallel. Cover: what changed, what is "
            "superseded, and the key facts each worker must know. Be concise.\n\n"
            f"{plan.original_prompt}"
        )
        try:
            runtime_name, config, result = await self._run_agent(
                leader, prompt, idx=0, profile=profile
            )
        except Exception as exc:
            logger.warning("Swarm leader digest failed: %s", exc)
            return ""
        if passes is not None:
            passes.append(pass_result(LEADER_ROW, leader, runtime_name, config.model, result))
        if result.is_error:
            logger.warning("Swarm leader digest returned error: %s", result.text)
            return ""
        return result.text

    def _agent_by_role(self, role: str) -> AgentDefinition | None:
        candidates = [a for a in self.registry.list() if a.role.lower() == role.lower()]
        return candidates[0] if candidates else None

    async def _aggregate_critic(
        self,
        *,
        original_prompt: str,
        changes: list[tuple[str, int]],
        base_profile: TaskProfile | None,
        blocked_tools: list[str] | None,
        allowed_tools: list[str] | None,
        permission_mode: str | None,
        deny_dangerous: bool,
        max_turns: int | None,
        mcp_servers: dict[str, Any] | None,
        passes: list[StepResult] | None = None,
    ) -> str:
        """One review pass over the swarm's combined diff. WARN/BLOCK surfaced.

        The call is appended to ``passes`` as a ``swarm.aggregate-critic`` row
        whose ``verdict`` (parsed from the critic's text) reaches the record's
        ``critic_verdict``.
        """
        try:
            critic = self.registry.get("code-critic")
        except KeyError:
            logger.warning("Swarm critic gate: 'code-critic' agent not in registry; skipping")
            return ""
        change_lines = "\n".join(f"- {path} ({lines} lines)" for path, lines in changes)
        prompt = (
            "Review the combined changes produced by a swarm of agents working "
            "in parallel. Judge the code in the repository against the original "
            "task only.\n\n"
            f"Original task:\n{original_prompt}\n\n"
            f"Files changed across all workers:\n{change_lines}"
        )
        try:
            runtime_name, config, critic_result = await self._run_agent(
                critic,
                prompt,
                idx=0,
                # e2 B1.4a: a critic pass over every worker's diff (no step).
                call_site=CallSite(ROLE_CRITIC, critic.id),
                profile=self._step_profile(
                    HandoffStep(agent_id=critic.id, purpose="code review"),
                    critic,
                    base_profile,
                ),
                blocked_tools=blocked_tools,
                allowed_tools=allowed_tools,
                permission_mode=permission_mode,
                deny_dangerous=deny_dangerous,
                max_turns=max_turns,
                mcp_servers=mcp_servers,
            )
        except Exception as exc:
            logger.warning("Swarm critic gate failed: %s", exc)
            return ""
        if critic_result.is_error:
            if passes is not None:
                passes.append(
                    pass_result(
                        AGGREGATE_CRITIC_ROW, critic, runtime_name, config.model, critic_result
                    )
                )
            return ""
        verdict = critic_mod.parse_verdict(critic_result.text) or "WARN"
        critic_result.metadata["critic_verdict"] = verdict
        if passes is not None:
            passes.append(
                pass_result(AGGREGATE_CRITIC_ROW, critic, runtime_name, config.model, critic_result)
            )
        # DN-e2-5: the aggregate critic is a gate too (scope swarm, advisory);
        # it takes the run's next gate number (R3) though it never pauses.
        self.gate_counter.take()
        await self._emit(
            CRITIC_GATE_EVENT,
            critic_mod.gate_event(
                verdict=verdict,
                scope="swarm",
                step_agent=None,
                files=[path for path, _ in changes],
                review_text=critic_result.text,
            ),
        )
        findings = critic_mod.extract_findings(critic_result.text)
        header = (
            "\n\n---\n⚠️ SWARM CODE REVIEW BLOCK (code-critic)"
            if verdict == "BLOCK"
            else f"\n\n---\nSwarm code review (code-critic): {verdict}"
        )
        return header + ("\n" + "\n".join(findings) if findings else "")

    async def _consistency_pass(
        self,
        targets: list[str],
        *,
        base_profile: TaskProfile | None,
        blocked_tools: list[str] | None,
        allowed_tools: list[str] | None,
        permission_mode: str | None,
        deny_dangerous: bool,
        max_turns: int | None,
        mcp_servers: dict[str, Any] | None,
        passes: list[StepResult] | None = None,
    ) -> str:
        """Verify cross-references among worker artifacts. WARN-only.

        The call is appended to ``passes`` as a ``swarm.consistency`` row.
        """
        agent = self._agent_by_role("documentation") or self._agent_by_role("research")
        if agent is None:
            agents = self.registry.list()
            agent = agents[0] if agents else None
        if agent is None:
            return ""
        profile = (
            replace(base_profile, cost_preference=CostLevel.LOW)
            if base_profile is not None
            else TaskProfile(cost_preference=CostLevel.LOW)
        )
        file_list = "\n".join(f"- {t}" for t in targets)
        prompt = (
            "The artifacts below were just updated in parallel by different "
            "agents. Check that cross-references between them still hold "
            "(IDs cited in one file exist and agree in the other, terminology "
            "is consistent, no contradictions). Report only real mismatches; "
            "say 'consistent' if everything checks out.\n\n"
            f"Artifacts:\n{file_list}"
        )
        try:
            runtime_name, config, result = await self._run_agent(
                agent,
                prompt,
                idx=0,
                profile=profile,
                blocked_tools=blocked_tools,
                allowed_tools=allowed_tools,
                permission_mode=permission_mode,
                deny_dangerous=deny_dangerous,
                max_turns=max_turns,
                mcp_servers=mcp_servers,
            )
        except Exception as exc:
            logger.warning("Swarm consistency pass failed: %s", exc)
            return ""
        if passes is not None:
            passes.append(pass_result(CONSISTENCY_ROW, agent, runtime_name, config.model, result))
        if result.is_error or not result.text.strip():
            return ""
        return f"\n\n---\nSwarm consistency check ({agent.id}):\n{result.text.strip()}"

    @staticmethod
    def _build_worker_prompt(
        worker: SwarmWorker,
        agent: AgentDefinition,
        original_prompt: str,
        digest: str,
        *,
        memories: list[str] | None = None,
        code_results: list[dict[str, Any]] | None = None,
    ) -> str:
        """Assemble the prompt for one parallel worker."""
        parts: list[str] = [
            f"Original task: {original_prompt}",
            "",
            f"Your worker assignment: {worker.purpose}",
            "",
            f"You are the '{agent.name}' specialist. {agent.role}",
        ]
        if worker.target_file:
            parts.append(f"\nYour write target: {worker.target_file}")
            parts.append(
                "No other agent is writing this file, but others are updating "
                "related artifacts in parallel — stay inside your target."
            )
        if digest:
            parts.append("\nShared evidence digest (from lead agent):")
            parts.append(digest)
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
            "- Keep your response focused on your assigned worker task.\n"
            "- If you write an artifact, confirm the file path at the end."
        )
        return "\n".join(parts)

    @staticmethod
    def _reconcile_artifacts(plan: SwarmPlan) -> dict[str, list[str]]:
        """Compare planned output artifacts against what exists on disk.

        Returns ``{"planned": [...], "produced": [...], "missing": [...]}``
        using the distinct ``target_file`` of every worker (issue #2). A
        planned artifact counts as produced only when a file is actually
        present at its path; everything else is missing. The lists drive both
        the user-facing summary and the run metadata so a partial run can
        never masquerade as complete.
        """
        planned: list[str] = []
        for worker in plan.workers:
            if worker.target_file and worker.target_file not in planned:
                planned.append(worker.target_file)
        produced = [p for p in planned if _artifact_exists(p)]
        missing = [p for p in planned if p not in produced]
        return {"planned": planned, "produced": produced, "missing": missing}

    @staticmethod
    def _synthesize(
        plan: SwarmPlan,
        step_results: list[StepResult],
        *,
        extras: list[str] | None = None,
        passes: list[StepResult] | None = None,
    ) -> AgentResult:
        """Combine all worker outputs into a single grouped response.

        ``metadata["workers"]`` lists the final worker results; ``steps`` adds
        one row per entry of ``passes`` (failed attempts, leader, aggregate
        critic, consistency) and the totals cover all of them.
        """
        if not step_results:
            return AgentResult(text="No swarm workers were executed.", is_error=True)

        failed_count = sum(1 for sr in step_results if sr.result.is_error)
        is_error = failed_count == len(step_results)
        # MSTRO-125: a partially failed swarm is NOT a success. Without
        # this flag the session record shows is_error=false and the run
        # looks complete in dashboards even though slices are missing.
        degraded = failed_count > 0 and not is_error
        consistency_failed = any(
            "not consistent" in (extra or "").lower() for extra in extras or []
        )
        # Issue #2 — post-run reconciliation of planned vs produced artifacts.
        recon = SwarmExecutor._reconcile_artifacts(plan)

        lines: list[str] = [
            f"# Swarm result ({len(step_results)} workers)",
            "",
        ]
        if recon["missing"]:
            lines.append(
                "⚠️ ARTIFACTS MISSING: "
                f"{len(recon['produced'])} of {len(recon['planned'])} planned "
                "output files were written. Missing: "
                + ", ".join(f"`{p}`" for p in recon["missing"])
                + ". A planned deliverable did not land — the run is NOT "
                "complete. Re-run the owning worker(s) with write access, or "
                "invoke a single agent: `maestro --no-chain --no-swarm "
                '--agent <id> "...one file; do not split it..."`.'
            )
            lines.append("")
        if degraded:
            lines.append(
                f"⚠️ SWARM DEGRADED: {failed_count} of {len(step_results)} "
                "workers failed — its slices are missing from this result. "
                "Do not treat this run as complete; re-run the failed slices "
                "before relying on it."
            )
            lines.append("")
        if consistency_failed:
            lines.append(
                "⚠️ CONSISTENCY CHECK DID NOT PASS: worker artifacts "
                "contradict each other or are missing. Treat the content "
                "below as unverified."
            )
            lines.append("")
        for sr in step_results:
            lines.append(f"## {sr.agent.name} ({sr.agent.role})")
            lines.append(f"Runtime: {sr.runtime_name} | Model: {sr.model or 'unspecified'}")
            lines.append("")
            lines.append(sr.result.text)
            lines.append("")
        for extra in extras or []:
            if extra:
                lines.append(extra)
                lines.append("")

        final_result = step_results[-1].result

        # Aggregate metrics across all workers and passes for context
        # monitoring and the run record (MAE-200): entries share the chain
        # step shape.
        workers = [step_record(i, sr) for i, sr in enumerate(step_results, start=1)]
        entries = list(workers)
        for sr in passes or []:
            entries.append(step_record(len(entries) + 1, sr))
        total_tokens = sum(sr.result.tokens_used or 0 for sr in step_results)
        total_duration_ms = sum(sr.result.duration_ms or 0 for sr in step_results)

        metadata: dict[str, Any] = {"swarm": True, "workers": workers}
        if degraded:
            metadata["swarm_degraded"] = True
            metadata["swarm_failed_workers"] = [
                {
                    "agent_id": sr.step.agent_id,
                    "runtime": sr.runtime_name,
                    "model": sr.model,
                    "error": sr.result.text[:200],
                }
                for sr in step_results
                if sr.result.is_error
            ]
        if consistency_failed:
            metadata["swarm_consistency"] = "failed"
        # Issue #2: expose the reconciliation so dashboards/logs can show
        # produced-vs-planned without re-deriving it.
        if recon["planned"]:
            metadata["swarm_artifacts_planned"] = recon["planned"]
            metadata["swarm_artifacts_produced"] = recon["produced"]
            if recon["missing"]:
                metadata["swarm_artifacts_missing"] = recon["missing"]
        # Propagate quota exhaustion from any failing worker (not only
        # when the whole swarm died) so pm.handle can fall back instead of
        # dead-ending the turn — and so later selections skip the seat.
        for sr in step_results:
            if sr.result.is_error and sr.result.metadata.get("quota_exhausted"):
                metadata["quota_exhausted"] = sr.result.metadata["quota_exhausted"]
                metadata["quota_exhausted_model"] = sr.result.metadata.get("quota_exhausted_model")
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
