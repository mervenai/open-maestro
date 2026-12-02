"""Permission policy and tool-guard evaluation for Open Maestro.

The policy engine is intentionally fail-open by default, matching the behavior
of `claude-mpm`.  Explicit agent `blocked_tools`, CLI flags, and dangerous
command patterns can turn individual checks on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from open_maestro.agents.definition import AgentDefinition
from open_maestro.runtime.stream_parse import SUBAGENT_TOOL_NAMES
from open_maestro.security.shell_match import (
    is_git_write,
    names_state_dir,
    path_is_protected_state,
)

# Tools that mutate the filesystem or execute arbitrary shell commands.
_MUTATING_TOOLS: set[str] = {
    "Write",
    "Edit",
    "MultiEdit",
    "NotebookEdit",
    "Bash",
    "CreateTerminal",
    "WriteFile",
    "ApplyPatch",
}

# MAE-217: tools that start a nested agent (Claude Code's subagent tool; ``Task``
# is its legacy name). A subagent runs with its own tools and model, so a
# read-only step that can delegate is not read-only.
SUBAGENT_TOOLS: frozenset[str] = SUBAGENT_TOOL_NAMES

# Tools that edit files; an agent that blocks any of them must not delegate.
_FILE_EDIT_TOOLS: frozenset[str] = frozenset(
    {"Write", "Edit", "MultiEdit", "NotebookEdit", "WriteFile", "ApplyPatch"}
)

# Agent roles that should never be allowed to mutate state.
_READ_ONLY_ROLES: set[str] = {
    "research",
    "qa",
    "documentation-reviewer",
    "code-reviewer",
    "ticketing",
    "reviewer",
}

# Dangerous shell command patterns.  These are matched against the full command
# string, not individual tokens, so whitespace variations are tolerated.
_DEFAULT_DANGEROUS_PATTERNS: list[str] = [
    r"rm\s+-rf\s+/",
    r"sudo\s+rm",
    r"\bmkfs\b",
    r"\bdd\s+if=.+\s+of=/dev/",
    r"\bshutdown\b",
    r"\breboot\b",
    r":\(\)\s*\{\s*:\|:\s*\&\s*\}",  # fork bomb
]

# Tools whose input should be scanned for dangerous patterns.
_DANGEROUS_TOOL_NAMES: set[str] = {"Bash", "CreateTerminal"}

# MAE-234 (qa-003 D-25): no agent writes Maestro's state files; the plan
# changes only through the mutation API. Claude steps get deny rules for this
# (``runtime.permissions.CLAUDE_STATE_DIR_DENY``); this is the same rule for
# runtimes that call :func:`evaluate` as their tool guard: file tools are
# refused the files in ``security.shell_match.PROTECTED_STATE_PATHS`` (not
# ``.open-maestro/awaiting-input.yaml``, the kickoff handoff), and shell
# commands naming the directory are refused outright. MAE-235 (D-26):
# history-changing git commands likewise, unless the agent declares
# ``allow_git_write`` (mirrors ``CLAUDE_GIT_WRITE_DENY``). Both shell checks
# look at the program each simple command runs (``security.shell_match``),
# so text that only mentions git or the directory is not refused.
_PATH_KEYS: tuple[str, ...] = ("file_path", "path", "notebook_path", "filename")


@dataclass
class PermissionPolicy:
    """A configurable permission policy for tool calls.

    Fields:
        mode: ``allow`` (default), ``auto``, ``yolo``, or ``read-only``.
            ``yolo`` skips policy checks but still honours explicit
            ``blocked_tools``.  ``read-only`` denies all mutating tools.
        dangerous_checks_enabled: If True, scan Bash/terminal commands for
            dangerous patterns and deny them.
        blocked_tools: Explicitly blocked tool names.
        safe_tools: Tools that are always allowed, even in read-only mode.
        read_only_roles: Agent roles that are denied mutating tools.
        dangerous_patterns: Regex patterns used when dangerous checks are on.
    """

    mode: str = "allow"
    dangerous_checks_enabled: bool = False
    blocked_tools: set[str] = field(default_factory=set)
    allowed_tools: set[str] | None = None
    safe_tools: set[str] = field(
        default_factory=lambda: {
            "Read",
            "Glob",
            "Grep",
            "WebSearch",
            "WebFetch",
            "TodoRead",
            "TodoWrite",
            "NotebookRead",
            "LS",
        }
    )
    read_only_roles: set[str] = field(default_factory=lambda: set(_READ_ONLY_ROLES))
    dangerous_patterns: list[re.Pattern[str]] = field(
        default_factory=lambda: [re.compile(p, re.IGNORECASE) for p in _DEFAULT_DANGEROUS_PATTERNS]
    )

    def __post_init__(self) -> None:
        self.mode = (self.mode or "allow").lower()
        if self.mode not in {"allow", "auto", "yolo", "read-only"}:
            raise ValueError(f"Invalid permission mode: {self.mode!r}")

    def is_active(self) -> bool:
        """Return True if the policy would ever deny a tool call."""
        if self.mode == "yolo":
            return False
        if self.blocked_tools:
            return True
        if self.mode == "read-only":
            return True
        if self.read_only_roles and self.dangerous_checks_enabled:
            return True
        if self.dangerous_checks_enabled:
            return True
        return False

    def guard_text(self, extra_blocked: set[str] | None = None) -> str:
        """Return a short system-prompt guard describing active restrictions."""
        parts: list[str] = []
        blocked = self.blocked_tools | (extra_blocked or set())
        if self.allowed_tools is not None:
            parts.append(
                "You may only use these tools: " + ", ".join(sorted(self.allowed_tools)) + "."
            )
        if blocked:
            parts.append(
                "You are forbidden from using these tools under any circumstances: "
                + ", ".join(sorted(blocked))
                + "."
            )
        if self.mode == "read-only":
            parts.append(
                "You are operating in read-only mode. Do not modify files, "
                "create or edit notebooks, or execute shell commands."
            )
        elif self.dangerous_checks_enabled:
            parts.append(
                "Never execute destructive system commands such as reformatting "
                "disks, deleting system directories, rebooting, or fork bombs."
            )
        return " ".join(parts)


async def evaluate(
    tool_name: str,
    tool_input: dict[str, Any],
    agent: AgentDefinition | None,
    policy: PermissionPolicy,
) -> bool:
    """Return True if the tool call is allowed under *policy*.

    Evaluation order:
    1. Explicit allow-list, if set, denies anything not listed (safe tools excepted).
    2. Explicit blocked tools are always denied; so are writes under
       Maestro's state files under ``.open-maestro/`` and, unless ``agent.allow_git_write``, history
       changes (``git commit``/``push``/``merge``/``rebase``/..., ``gh pr``/
       ``gh api``; see ``security.shell_match.is_git_write``) (MAE-234, MAE-235).
    3. Safe tools are always allowed.
    4. ``yolo`` mode allows everything else.
    5. Read-only mode denies mutating tools.
    6. Read-only agent roles deny mutating tools.
    7. Dangerous command patterns deny Bash/terminal commands.
    """
    # 1. Explicit allow-list: if set, deny anything not allowed (except safe tools).
    if policy.allowed_tools is not None and tool_name not in policy.allowed_tools:
        if tool_name in policy.safe_tools:
            return True
        return False

    # 2. Explicit block list.
    if tool_name in policy.blocked_tools:
        return False

    # 2b. MAE-234/MAE-235: never Maestro's state directory; git history only
    # for an agent that declares it. Applies in every mode, yolo included.
    if _touches_state_dir(tool_name, tool_input):
        return False
    if tool_name in _DANGEROUS_TOOL_NAMES and not (agent is not None and agent.allow_git_write):
        if is_git_write(_extract_command_text(tool_input)):
            return False

    # 3. Safe-tool allowlist.
    if tool_name in policy.safe_tools:
        return True

    # 4. Yolo bypasses policy checks (but not explicit blocked_tools or allowed_tools).
    if policy.mode == "yolo":
        return True

    # 5. Global read-only mode.
    if policy.mode == "read-only" and tool_name in _MUTATING_TOOLS:
        return False

    # 6. Read-only agent role.
    if (
        agent is not None
        and agent.role.lower() in {r.lower() for r in policy.read_only_roles}
        and tool_name in _MUTATING_TOOLS
    ):
        return False

    # 7. Dangerous command patterns.
    if policy.dangerous_checks_enabled and tool_name in _DANGEROUS_TOOL_NAMES:
        command_text = _extract_command_text(tool_input)
        for pattern in policy.dangerous_patterns:
            if pattern.search(command_text):
                return False

    return True


def _touches_state_dir(tool_name: str, tool_input: dict[str, Any]) -> bool:
    """Why: MAE-234: an agent must not write Maestro's state by any tool, but
    may write the awaiting-input marker the kickoff handoff relies on.
    What: True for a mutating file tool whose path is a protected state file
    (:func:`~open_maestro.security.shell_match.path_is_protected_state`) or a
    shell command naming ``.open-maestro`` (reads through ``Read`` are fine).
    Test: ("Edit", {"file_path": "/p/.open-maestro/milestones.yaml"}) -> True;
    ("Write", {"file_path": ".open-maestro/awaiting-input.yaml"}) -> False;
    ("Bash", {"command": "cat .open-maestro/x"}) -> True; ("Read", same) ->
    False; ("Edit", {"file_path": "docs/open-maestro.md"}) -> False.
    """
    if tool_name in _DANGEROUS_TOOL_NAMES:
        return names_state_dir(_extract_command_text(tool_input))
    if tool_name not in _MUTATING_TOOLS:
        return False
    for key in _PATH_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str) and path_is_protected_state(value):
            return True
    return False


def _extract_command_text(tool_input: dict[str, Any]) -> str:
    """Flatten a tool-input dict into a single command string for matching."""
    for key in ("command", "cmd", "script", "input"):
        value = tool_input.get(key)
        if isinstance(value, str):
            return value
    # Fallback: concatenate any string values.
    return " ".join(str(v) for v in tool_input.values() if isinstance(v, (str, int, float)))


def subagent_block(agent: AgentDefinition) -> frozenset[str]:
    """Why: MAE-217 (qa-003 D-13): a read-only Maestro role (research, critic,
    planner, ...) delegated to a Claude Code subagent that wrote the file its
    own Write was denied for.
    What: ``SUBAGENT_TOOLS`` when ``agent`` may not edit files: a read-only
    role (``research``, ``qa`` such as code-critic, reviewers, ...), a
    declared tool list with no usable mutating tool, or blocked file-edit
    tools with none left usable (``security`` and ``clerk-ops`` keep Bash but
    block Write/Edit; a subagent would get around that). An agent that
    declares no tools is not treated as read-only here (it may use every
    tool). Else an empty set.
    Test: research, or tools [Read, Bash] with Write blocked -> {"Agent",
    "Task"}; an engineer with Write, documentation (Write kept, Edit
    blocked), or no tool list -> frozenset().
    """
    from open_maestro.agents.registry import _READ_ONLY_ROLES as _REGISTRY_READ_ONLY
    from open_maestro.agents.registry import _agent_can_mutate

    role = agent.role.lower()
    if role in _READ_ONLY_ROLES or role in _REGISTRY_READ_ONLY:
        return SUBAGENT_TOOLS
    if agent.tools and not _agent_can_mutate(agent):
        return SUBAGENT_TOOLS
    blocked = set(agent.blocked_tools or ())
    usable_edits = (_FILE_EDIT_TOOLS & set(agent.tools or ())) - blocked
    if _FILE_EDIT_TOOLS & blocked and not usable_edits:
        return SUBAGENT_TOOLS
    return frozenset()


def step_permission_mode(
    agent: AgentDefinition, permission_mode: str | None, *, read_only_turn: bool = False
) -> str | None:
    """Why: MAE-228 (qa-003 D-22): a read-only ``research`` step blocked Write
    and Edit but kept Bash, and wrote four files (one of them Maestro's plan)
    through heredocs. Policy: a read-only step cannot modify project files by
    any tool.
    What: ``"read-only"`` for a read-only turn or a read-only agent: a
    read-only role (``research``, ``qa`` such as code-critic, reviewers, ...)
    or a declared tool list with no mutating tool (Bash counts as mutating),
    whatever mode the turn asked for; each runtime then enforces it (Claude:
    an allowlist with no bare Bash plus deny rules, see
    ``runtime.permissions``) or records that it cannot. The QA family
    (:data:`QA_EXEMPT_AGENT_IDS`) is not read-only. Agents
    that block Write/Edit but write through Bash or MCP by design (``ops``,
    ``clerk-ops``, ``imagemagick``, ``ticketing``, ``security``) keep
    ``permission_mode``: they are not read-only, only edit-restricted.
    Test: research with "allow" -> "read-only"; qa, imagemagick or an engineer
    with "allow" -> "allow", with None -> None; an engineer on a read-only
    turn -> "read-only".
    """
    if read_only_turn or is_read_only_agent(agent):
        return "read-only"
    return permission_mode


# MAE-228 review: agents with role ``qa`` that must run commands (pytest,
# ``npm test``, curl, Playwright MCP) are not read-only steps: they keep bare
# Bash and their own Write/Edit rules. They stay subagent-blocked
# (:func:`subagent_block` goes by role). ``code-critic`` (also role ``qa``)
# only reads and stays read-only.
QA_EXEMPT_AGENT_IDS: frozenset[str] = frozenset({"qa", "api-qa", "web-qa", "real-user"})


def is_read_only_agent(agent: AgentDefinition) -> bool:
    """Why/What: MAE-228: True for a read-only role (this module's or the
    registry's list) or a declared tool list with no usable mutating tool,
    except the QA family (:data:`QA_EXEMPT_AGENT_IDS`), which runs tests.
    An agent that declares no tools is not read-only (it may use every tool).
    Test: research, code-critic -> True; qa, web-qa -> False; tools [Read,
    Grep] -> True; tools [Read, Bash] with Write blocked (imagemagick) ->
    False; no tool list -> False.
    """
    from open_maestro.agents.registry import _READ_ONLY_ROLES as _REGISTRY_READ_ONLY
    from open_maestro.agents.registry import _agent_can_mutate

    if agent.id.lower() in QA_EXEMPT_AGENT_IDS:
        return False
    role = agent.role.lower()
    if role in _READ_ONLY_ROLES or role in _REGISTRY_READ_ONLY:
        return True
    return bool(agent.tools) and not _agent_can_mutate(agent)
