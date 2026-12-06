"""Vendor-neutral runtime abstraction.

The ``AgentRuntime`` ABC is the heart of Open Maestro.  Every concrete backend
(CLI subprocess, SDK, HTTP API) implements this interface so orchestration code
can remain independent of the underlying model provider.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, get_args

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from open_maestro.config.capabilities import RequiredCapabilities, TaskProfile


#: ``AgentResult.metadata`` key a runtime sets (to the session id) when a
#: resume or fork failed because the backend does not know that session, e.g.
#: claude's "No conversation found with session ID" (MAE-203). The turn layer
#: then drops the session and retries once as a fresh session.
SESSION_NOT_FOUND = "session_not_found"

#: MAE-249: ``AgentResult.metadata`` keys a Claude runtime copies from its
#: final result (claude-cli's result event, the SDK's ResultMessage).
#: ``subtype`` is ``success`` or ``error_*``; ``error_max_turns`` means the
#: turn cap stopped the session (its ``result`` text is then null).
RESULT_SUBTYPE = "subtype"
TERMINAL_REASON = "terminal_reason"
STOP_REASON = "stop_reason"
MAX_TURNS_SUBTYPE = "error_max_turns"
#: MAE-251: model responses in a claude-cli stream, the unit ``--max-turns``
#: caps. Its ``num_turns`` also counts each tool result (81 for 20 responses).
MODEL_TURNS = "model_turns"


def error_subtype_marker(runtime: str, subtype: object, is_error: bool) -> str | None:
    """Why: MAE-249: a turn-capped Claude result has no text, so text-only
    consumers saw an empty error ("fidelity: ").
    What: ``[<runtime>: <subtype>]`` for an error result whose subtype starts
    with ``error``; None otherwise.
    Test: ("claude-cli", "error_max_turns", True) -> "[claude-cli: error_max_turns]";
    ("claude-cli", "success", False) -> None.
    """
    if is_error and isinstance(subtype, str) and subtype.startswith("error"):
        return f"[{runtime}: {subtype}]"
    return None


#: MAE-219: bus event for a runtime call killed before it reported its usage
#: (a cancel, a stream failure). Payload: ``{runtime, model, input_tokens,
#: output_tokens, cost: None, partial: True, call_id}``.
RUNTIME_INTERRUPTED = "runtime.interrupted"
#: e2.1 S2: payload key (and ``AgentResult.metadata`` key) naming one runtime
#: call, on its ``runtime.usage`` estimates and its ``runtime.completed`` /
#: ``runtime.interrupted`` end, so concurrent calls (swarm workers) of one run
#: stay apart in ``turns/usage_meter.py``.
CALL_ID_KEY = "call_id"
#: e3 S4 (DN-e3.6): ``AgentResult.metadata`` key (and chain step key) saying how
#: the call's cost was obtained (``CostBasis``).
COST_BASIS_KEY = "cost_basis"
#: e3 S4 (DN-e3.6, MAE-295): how a step's cost was obtained. ``reported``: the
#: runtime billed it to an API key or cloud account; ``notional``: claude-cli
#: under a subscription login reports a cost nobody is billed per call;
#: ``estimated``: tokens times registry prices (openai-sdk); ``scripted``:
#: fixture numbers.
CostBasis = Literal["reported", "estimated", "notional", "scripted"]
COST_BASES: tuple[str, ...] = get_args(CostBasis)
#: The basis a runtime's cost always has; claude-cli says its own per call
#: (``AgentResult.metadata["cost_basis"]``, from the child's env and init frame).
_RUNTIME_BASIS: dict[str, CostBasis] = {"scripted": "scripted", "openai-sdk": "estimated"}


def cost_basis_of(runtime: str | None, reported: Any, cost: float | None) -> CostBasis | None:
    """Why: DN-e3.6: rollups must not read notional subscription costs or
    fixture numbers as billed spend.
    What: the basis of one call or step: ``reported`` (the runtime's own
    ``metadata["cost_basis"]``) when it is a known basis, else the fixed basis
    of ``runtime`` (scripted, openai-sdk), else None; always None when the
    call has no ``cost``.
    Test: cost_basis_of("scripted", None, 0.1) == "scripted";
    cost_basis_of("claude-cli", "notional", 0.1) == "notional";
    cost_basis_of("claude-cli", None, 0.1) is None; cost_basis_of("openai-sdk", None, None) is None.
    """
    if cost is None:
        return None
    if reported in COST_BASES:
        return reported  # type: ignore[no-any-return]
    return _RUNTIME_BASIS.get(runtime or "")


# MAE-217: True while a turn whose runtime/model the caller pinned is running.
# A context variable rather than an ``AgentConfig`` field because a pinned turn
# builds runtime configs in a dozen places (single agent, chain planner and
# steps, critic passes, swarm workers, review personas); every one of them runs
# inside ``ProjectManager.handle``, which sets this for the turn.
_PINNED_TURN: ContextVar[bool] = ContextVar("maestro_pinned_turn", default=False)


@contextmanager
def pinned_turn(pinned: bool) -> Iterator[None]:
    """Why: MAE-217: a runtime must know the turn is pinned to keep nested
    model calls it cannot see from Maestro (Claude Code subagents) on the pin.
    What: sets the turn-pinned flag for the ``with`` block (and the asyncio
    tasks created inside it), restoring the previous value on exit.
    Test: inside ``pinned_turn(True)`` ``turn_is_pinned()`` is True; after, False.
    """
    token = _PINNED_TURN.set(pinned)
    try:
        yield
    finally:
        _PINNED_TURN.reset(token)


def turn_is_pinned() -> bool:
    """Why/What: whether the current turn pinned its runtime/model (MAE-217).
    Test: False by default; True inside ``pinned_turn(True)``."""
    return _PINNED_TURN.get()


#: ``CallSite.role`` values (e2 B1.4a): a chain/swarm step, the per-step critic
#: pass, and the chain planner's one call; ``handoff`` is the writer call of a
#: read-only -> writer hand-off (e2.1 S1, MAE-199), which a replaying runtime
#: answers with the turn it just replayed.
ROLE_STEP = "step"
ROLE_CRITIC = "critic"
ROLE_PLANNER = "planner"
ROLE_HANDOFF = "handoff"


@dataclass(frozen=True)
class CallSite:
    """Which orchestration call a runtime call serves (e2 B1.4a).

    Why: the chain builds a fresh runtime for every step and critic pass, so a
    replaying runtime (``scripted``) cannot tell the calls apart by order; it
    needs to know who is calling. Real runtimes ignore it.
    What: ``role`` (``ROLE_STEP``/``ROLE_CRITIC``/``ROLE_PLANNER``), the agent
    id (None for the planner) and the 1-based chain step (a critic pass carries
    the step it reviews; None when unknown).
    Test: tests/test_scripted_runtime.py selector tests build these directly.
    """

    role: str
    agent_id: str | None = None
    step: int | None = None


@dataclass
class AgentResult:
    """Runtime-agnostic result from an agent execution."""

    text: str
    session_id: str | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float | None = None
    num_turns: int | None = None
    duration_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    tokens_used: int | None = None
    is_error: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentConfig:
    """Runtime-agnostic agent configuration.

    Fields are intentionally generic.  Each runtime adapter maps these to
    provider-specific options (``--model``, ``model=``, ``messages=``, etc.).
    """

    system_prompt: str | None = None
    model: str | None = None
    allowed_tools: list[str] | None = None
    blocked_tools: set[str] | None = None
    permission_mode: str | None = None
    cwd: str | None = None
    max_turns: int | None = None
    max_budget_usd: float | None = None
    mcp_servers: dict[str, Any] | None = None
    timeout_seconds: float | None = None
    task_profile: TaskProfile | None = None
    required_capabilities: RequiredCapabilities | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    # MAE-233: a pure-text call (the chain planner). The runtime exposes no
    # tools and no MCP servers, and a Claude runtime loads no settings or
    # CLAUDE.md (every other call still gets the project's CLAUDE.md, MAE-241),
    # so the model cannot answer with a tool call.
    no_tools: bool = False
    # MAE-235: the agent may commit/push (``allow_git_write: true`` in its
    # frontmatter); otherwise Claude steps deny ``git commit``/``push``/...
    allow_git_write: bool = False
    # MAE-158: a sealed seat (review personas). The runtime exposes exactly
    # these built-in tools (Claude ``--tools``; ``--allowedTools`` alone left
    # ToolSearch/TaskCreate callable under ``dontAsk``), no MCP servers, and a
    # Claude runtime loads no settings or CLAUDE.md at all (``scope_for``, as
    # for ``no_tools``) and confines the file tools to ``cwd``
    # (``--restricted``). None = unsealed.
    sealed_tools: tuple[str, ...] | None = None
    # e2 B1.4a: the chain call this config is for (planner, step, critic pass).
    # A dedicated field, not ``extra``: some runtimes forward ``extra`` to
    # their SDK verbatim. None outside chains.
    call_site: CallSite | None = None


class AgentRuntime(ABC):
    """Abstract interface for agent execution backends."""

    @property
    @abstractmethod
    def runtime_name(self) -> str:
        """Return the runtime identifier (e.g., ``'kimi-cli'``, ``'claude-cli'``)."""
        ...

    @abstractmethod
    async def run(
        self,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        """Execute a one-shot prompt."""
        ...

    @abstractmethod
    async def run_with_hooks(
        self,
        prompt: str,
        tool_guard: Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]] | None = None,
        blocked_tools: set[str] | None = None,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        """Execute with optional tool interception.

        Backends that cannot intercept tools should either raise
        ``NotImplementedError`` or fall back to ``run()`` while honouring
        ``blocked_tools`` via the system prompt or tool allow-list.
        """
        ...

    @abstractmethod
    async def resume(
        self,
        session_id: str,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        """Resume a previous session."""
        ...

    async def fork(
        self,
        session_id: str,
        prompt: str,
        config: AgentConfig | None = None,
    ) -> AgentResult:
        """Fork from a previous session.

        Default implementation raises ``NotImplementedError``; runtimes that
        support branching history can override.
        """
        raise NotImplementedError(f"{self.runtime_name} does not support fork()")

    def is_available(self) -> bool:
        """Return True if the backend binary/SDK is installed and usable."""
        return True
