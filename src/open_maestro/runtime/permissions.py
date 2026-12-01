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
read-only     dontAsk              Anything not pre-approved is denied (not asked).
                                   The read-only allowlist and deny rules below do
                                   the enforcement; see "MAE-228" further down.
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
        "read-only": "dontAsk",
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
    Test: ``to_claude_cli_mode("read-only") == "dontAsk"``; ``to_claude_cli_mode("x")``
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
# Enforcement on Claude (claude-cli, claude-sdk) is the permission layer, not
# plan mode. ``--permission-mode plan`` only made the model *decline* writes
# (live probe: ``permission_denials: []`` with Bash allowlisted) and made it
# refuse even ``ls`` and offer ``ExitPlanMode``. A read-only step instead runs
# under ``dontAsk`` (anything not pre-approved is denied, never prompted) with:
#
# * no bare ``Bash`` (nor any caller-supplied ``Bash(...)`` rule) in
#   ``--allowedTools``; scoped read-only patterns (:data:`CLAUDE_READ_ONLY_BASH`)
#   instead, so research keeps ``git log``, ``ls``, ``grep`` and friends;
# * ``--disallowedTools`` naming the edit and delegation tools plus deny
#   patterns (:data:`CLAUDE_READ_ONLY_DENY`) for interpreters and in-place
#   writers that a scoped allow could otherwise reach.
#
# Caveat: the user's and the project's ``permissions.allow`` rules are still
# loaded (``dontAsk`` honours them), so a user-level ``Bash`` allow would
# pre-approve shell writes again. Deny rules are the counter: Claude evaluates
# deny before allow across every settings source and the CLI flags. Output
# redirection (``>``, ``>>``, ``2>``) and ``tee`` targets are checked by Claude
# Code as ``Edit`` calls, which the ``Edit`` deny refuses; Claude Code has no
# pattern syntax for a redirection itself, so there is no redirection rule.

READ_ONLY_MODE = "read-only"

# Tools a read-only Claude step may never call, whatever the agent declares.
CLAUDE_READ_ONLY_DISALLOWED: frozenset[str] = frozenset(
    {"Agent", "Task", "Edit", "Write", "NotebookEdit", "MultiEdit"}
)

# Shell commands a read-only Claude step may run without asking (MAE-228).
CLAUDE_READ_ONLY_BASH: tuple[str, ...] = (
    "Bash(git log:*)",
    "Bash(git diff:*)",
    "Bash(git show:*)",
    "Bash(git status:*)",
    "Bash(git blame:*)",
    "Bash(ls:*)",
    "Bash(find:*)",
    "Bash(grep:*)",
    "Bash(rg:*)",
    "Bash(cat:*)",
    "Bash(head:*)",
    "Bash(tail:*)",
    "Bash(wc:*)",
    "Bash(tree:*)",
    "Bash(file:*)",
)

# Deny rules for a read-only Claude step. They beat any allow rule, including
# the user's and the project's ``permissions.allow`` (see the caveat above).
# ``git ... --output=<file>`` and ``tree -o <file>`` write through an allowed
# prefix, so they are denied too.
CLAUDE_READ_ONLY_DENY: tuple[str, ...] = (
    "Bash(python*:*)",
    "Bash(node*:*)",
    "Bash(sed -i*)",
    "Bash(tee*)",
    "Bash(git *--output*)",
    "Bash(tree * -o *)",
    "Bash(tree -o *)",
)


def is_read_only(config: AgentConfig | None) -> bool:
    """Why: MAE-228: every runtime must recognise a read-only step the same way.
    What: True when ``config.permission_mode`` is Maestro's ``read-only``.
    Test: AgentConfig(permission_mode="read-only") -> True; "allow" or None -> False.
    """
    return config is not None and (config.permission_mode or "").lower() == READ_ONLY_MODE


def _is_bash_rule(name: str) -> bool:
    """Why/What: True for ``Bash`` and any ``Bash(...)`` rule (whitespace-tolerant).
    Test: "Bash", " Bash ", "Bash(*)" -> True; "BashOutput", "Read" -> False.
    """
    name = name.strip()
    return name == "Bash" or name.startswith("Bash(")


def read_only_allowed_tools(allowed: Iterable[str]) -> list[str]:
    """Why: ``--allowedTools Bash`` pre-approves every shell command, writes
    included (qa-003 D-22); a caller's ``Bash(...)`` rule may be just as broad
    (``Bash(*)``) or name a writer.
    What: *allowed* in order without any Bash rule; when the caller allowed
    Bash, or gave no allowlist (every tool), :data:`CLAUDE_READ_ONLY_BASH` is
    appended so read-only shell research still runs.
    Test: ["Bash", "Read", "Bash(rm:*)"] -> ["Read", *CLAUDE_READ_ONLY_BASH];
    ["Read", "Grep"] -> ["Read", "Grep"].
    """
    allowed = list(allowed)
    kept = [name for name in allowed if not _is_bash_rule(name)]
    if not allowed or len(kept) < len(allowed):
        kept.extend(CLAUDE_READ_ONLY_BASH)
    return kept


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
    """Why/What: *blocked* plus :data:`CLAUDE_READ_ONLY_DISALLOWED` and
    :data:`CLAUDE_READ_ONLY_DENY`.
    Test: read_only_disallowed_tools({"Bash"}) contains "Bash", "Write",
    "Agent" and "Bash(python*:*)".
    """
    return set(blocked or ()) | CLAUDE_READ_ONLY_DISALLOWED | set(CLAUDE_READ_ONLY_DENY)


def read_only_tool_flags(
    allowed: Iterable[str] | None,
    blocked: Iterable[str] | None,
    mcp_servers: dict[str, Any] | None,
) -> tuple[list[str], list[str]]:
    """Why: claude-cli and claude-sdk must build the same read-only tool rules.
    What: ``(allowed, disallowed)`` for a read-only step: the allowlist from
    :func:`read_only_allowed_tools` plus the vetted read-only MCP tools, and
    the sorted :func:`read_only_disallowed_tools`.
    Test: (["Bash", "Read"], None, None) -> allowed has "Bash(ls:*)" but not
    "Bash"; disallowed is sorted and contains "Edit" and "Bash(tee*)".
    """
    allowed_out = read_only_mcp_allowed(read_only_allowed_tools(allowed or ()), mcp_servers)
    return allowed_out, sorted(read_only_disallowed_tools(blocked))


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
