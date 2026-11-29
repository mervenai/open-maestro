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

from types import MappingProxyType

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
