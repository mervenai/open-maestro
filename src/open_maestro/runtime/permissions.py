"""Translate Maestro's permission-mode vocabulary to Claude's (MAE-141).

Maestro's public ``--permission-mode`` vocabulary (``allow|auto|yolo|read-only``)
predates the Claude CLI's own names and is shared with the in-process
:class:`~open_maestro.security.policy.PermissionPolicy` and the Kimi runtime, so
it stays as-is. The ``claude`` CLI (and the Agent SDK, which forwards the value
to the CLI verbatim) only accepts its own names and rejects anything else::

    error: option '--permission-mode <mode>' argument 'allow' is invalid.
    Allowed choices are acceptEdits, auto, bypassPermissions, manual, dontAsk, plan.

Mapping (Maestro -> Claude), based on ``claude`` 2.1.292:

============  ===================  ==================================================
Maestro       Claude               Why
============  ===================  ==================================================
allow         acceptEdits          Maestro default: edits proceed; other tools follow
                                   the user's Claude permission rules.
auto          auto                 Same name and intent on both sides.
yolo          bypassPermissions    Skip all permission checks.
read-only     plan                 Claude refuses Write/Edit/Bash regardless of the
                                   user's allow rules. ``dontAsk`` was rejected
                                   because it still honours ``permissions.allow``
                                   entries, so it does not guarantee "no writes".
============  ===================  ==================================================
"""

from __future__ import annotations

from collections.abc import Iterable
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from open_maestro.runtime.base import AgentConfig

# Values the installed ``claude`` CLI accepts (``claude --help``).
CLAUDE_PERMISSION_MODES: frozenset[str] = frozenset(
    {"acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan"}
)

_MAESTRO_TO_CLAUDE = MappingProxyType(
    {
        "allow": "acceptEdits",
        "auto": "auto",
        "yolo": "bypassPermissions",
        "read-only": "plan",
    }
)

# Maestro's public vocabulary, in CLI help order.
MAESTRO_PERMISSION_MODES: tuple[str, ...] = tuple(_MAESTRO_TO_CLAUDE)


def to_claude_cli_mode(mode: str) -> str:
    """Map a Maestro permission mode to the value ``claude --permission-mode`` accepts.

    Why: ``claude`` rejects Maestro's names (``allow``, ``yolo``, ``read-only``),
    so passing them through unchanged made every non-``auto`` run fail.
    What: Returns the Claude value from the module-level table (case-insensitive);
    raises ``ValueError`` naming the valid Maestro modes for anything else.
    Test: ``to_claude_cli_mode("read-only") == "plan"``; ``to_claude_cli_mode("x")``
    raises ``ValueError`` whose message lists ``allow, auto, yolo, read-only``.
    """
    try:
        return _MAESTRO_TO_CLAUDE[mode.lower()]
    except KeyError:
        valid = ", ".join(MAESTRO_PERMISSION_MODES)
        raise ValueError(f"Invalid permission mode {mode!r}; expected one of: {valid}") from None


# --- MAE-228: read-only steps ------------------------------------------------
#
# Policy: a read-only step cannot modify project files by any tool. qa-003
# round 3 (D-22): a read-only ``research`` call had ``--disallowedTools
# Agent,Edit,Task,Write`` but also ``--allowedTools Bash,...``, so it wrote
# four files (and ``.open-maestro/milestones.yaml``) through Bash heredocs.
#
# Enforcement on Claude (claude-cli, claude-sdk): a read-only step runs under
# ``--permission-mode plan``. Plan mode still runs read-only shell commands
# (``ls``, ``cat``, history and status queries: the bundled research agents
# need them) and refuses anything that mutates. An ``--allowedTools Bash``
# entry pre-approves every shell command, so a bare ``Bash`` is dropped from
# the allowlist (scoped ``Bash(...)`` patterns stay), and the edit, delegation
# and plan-exit tools are disallowed outright.

READ_ONLY_MODE = "read-only"

# Tools a read-only Claude step may never call, whatever the agent declares.
CLAUDE_READ_ONLY_DISALLOWED: frozenset[str] = frozenset(
    {"Agent", "Task", "Edit", "Write", "NotebookEdit", "ExitPlanMode"}
)


def is_read_only(config: AgentConfig | None) -> bool:
    """Why: MAE-228: every runtime must recognise a read-only step the same way.
    What: True when ``config.permission_mode`` is Maestro's ``read-only``.
    Test: AgentConfig(permission_mode="read-only") -> True; "allow" or None -> False.
    """
    return config is not None and (config.permission_mode or "").lower() == READ_ONLY_MODE


def read_only_allowed_tools(allowed: Iterable[str]) -> list[str]:
    """Why: ``--allowedTools Bash`` pre-approves every shell command, writes
    included (qa-003 D-22); plan mode must judge each command instead.
    What: *allowed* in order without a bare ``Bash`` entry (``Bash(...)``
    patterns are kept).
    Test: ["Bash", "Read", "Bash(ls:*)"] -> ["Read", "Bash(ls:*)"].
    """
    return [name for name in allowed if name.strip() != "Bash"]


def read_only_mcp_allowed(allowed: list[str], mcp_servers: dict[str, Any] | None) -> list[str]:
    """Why: a read-only step gets no ``mcp__<server>__*`` wildcard (it would
    pre-approve ``index_project``/``save_report``), but must keep semantic
    search, in chain steps as in single-agent turns.
    What: *allowed* plus the vetted read-only MCP tool names for
    *mcp_servers* (``mcp.policy.readonly_mcp_tool_names``), deduplicated.
    Test: with a ``mcp-vector-search`` server the result contains
    ``mcp__mcp-vector-search__search_code`` and no ``*`` pattern.
    """
    from open_maestro.mcp.policy import readonly_mcp_tool_names

    out = list(allowed)
    for name in readonly_mcp_tool_names(mcp_servers):
        if name not in out:
            out.append(name)
    return out


def read_only_disallowed_tools(blocked: Iterable[str] | None) -> set[str]:
    """Why/What: *blocked* plus :data:`CLAUDE_READ_ONLY_DISALLOWED`.
    Test: read_only_disallowed_tools({"Bash"}) contains "Bash", "Write" and "Agent".
    """
    return set(blocked or ()) | CLAUDE_READ_ONLY_DISALLOWED


def read_only_unenforced_notice(runtime_name: str) -> str:
    """Why: MAE-228: a runtime with no read-only mode must say so in the run
    record rather than imply the step could not write.
    What: the operator-facing notice text naming *runtime_name*.
    Test: "kimi-cli" appears in read_only_unenforced_notice("kimi-cli").
    """
    return (
        f"read-only not enforceable on {runtime_name}: this read-only step was told "
        "not to write, but the runtime cannot refuse file or shell writes."
    )
