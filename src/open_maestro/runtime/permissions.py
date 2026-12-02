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

from open_maestro.security.shell_match import PROTECTED_STATE_PATHS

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
# Settings files: since MAE-241 every Maestro call runs with
# ``--setting-sources=`` (runtime.claude_settings), so the operator's
# ``~/.claude/settings.json`` ``permissions.allow`` rules no longer load and a
# user-level ``Bash`` allow cannot pre-approve shell writes. A project that opts
# into ``settings_sources: [project]`` brings its own allow rules back; deny
# rules are the counter there: Claude evaluates deny before allow across every
# settings source and the CLI flags. Output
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
# an opted-in project's ``permissions.allow`` (see "Settings files" above).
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


def tool_guard_unenforced_notice(runtime_name: str) -> str:
    """Why: MAE-158: kimi-cli without ACP dropped a caller's ``tool_guard``
    with only a debug log line.
    What: the operator-facing notice text naming *runtime_name*.
    Test: "tool guard not enforceable on kimi-cli" starts
    tool_guard_unenforced_notice("kimi-cli").
    """
    return (
        f"tool guard not enforceable on {runtime_name}: tool calls in this step "
        "were not checked; blocked tools were only asked for in the prompt."
    )


# --- MAE-234 / MAE-235: every Claude agent step, writers included -------------
#
# Policy (MAE-234, qa-003 D-25): agents never write Maestro's state files
# under ``.open-maestro/``; the plan and the rest of Maestro's state change
# only through Maestro's own mutation API (REPL commands, MCP tools, the
# console), which validates, writes atomically and keeps
# ``milestones.yaml.bak``. design-001's writer subagent ``Edit``ed
# ``milestones.yaml`` directly and left it unreadable.
#
# The deny is a named list (``security.shell_match.PROTECTED_STATE_PATHS``),
# not the whole directory (MAE-234 round 3): the bundle-execution kickoff has
# the agent write ``.open-maestro/awaiting-input.yaml`` with the Write tool so
# the REPL and the console Inbox ask its questions, and that file must stay
# writable. Consequence: an agent may create other new files under
# ``.open-maestro/`` (no rule says "existing files only"); Maestro reads none
# of them, and the plan is also covered by ``MilestoneStore``'s hash and
# backup.
#
# Claude Code 2.1.292 rule syntax (https://code.claude.com/docs/en/permissions):
#
# * "`Edit` rules apply to all built-in tools that edit files." ``Write``,
#   ``NotebookEdit`` and ``MultiEdit`` rules with a path are accepted but "don't
#   match" ("use `Edit(docs/**)` in place of `Write(docs/**)`"). ``Edit`` is the
#   rule that enforces; the other three are listed so the intent reads plainly.
# * Paths use gitignore syntax relative to the agent's cwd (the project root),
#   so ``Edit(.open-maestro/milestones.yaml)`` is the plan and
#   ``Edit(.open-maestro/runs/**)`` everything under ``runs/``.
# * Output redirections and ``tee``/``sed`` targets are checked against the
#   ``Edit`` rules, so ``> .open-maestro/milestones.yaml`` is refused by the
#   ``Edit`` deny.
# * Bash rules "match the whole command text, with `*` standing in for any
#   text" and "A `*` can go anywhere in the rule"; deny rules "apply when any
#   subcommand matches". ``Bash(*.open-maestro*)`` therefore refuses any shell
#   command naming the directory (``cp``, ``mv``, ``python -c ...``, a
#   heredoc into ``awaiting-input.yaml`` too), reads through
#   ``cat``/``ls``/``grep`` included; agents read the state with the
#   ``Read``/``Grep``/``Glob`` tools and write the awaiting-input marker with
#   ``Write``. An allow rule cannot carve shell reads back out: Claude Code
#   evaluates deny before allow. It is not a boundary: "a deny or ask rule
#   covers the invocation Claude usually produces and isn't a security
#   boundary around the program" (a script that opens the file itself is not
#   matched). ``MilestoneStore`` detects such an edit after the fact
#   (``plan_externally_modified``).
# * Subagents run "with your permission rules", so these session rules reach
#   the writer's Claude Code subagents as well (D-25 was a subagent).

STATE_DIR_NAME = ".open-maestro"

CLAUDE_STATE_DIR_DENY: tuple[str, ...] = (
    *(
        f"{tool}({STATE_DIR_NAME}/{path})"
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit")
        for path in PROTECTED_STATE_PATHS
    ),
    f"Bash(*{STATE_DIR_NAME}*)",
)

# MAE-235 (qa-003 D-26): a writer subagent ran ``git add && git commit`` in
# the client repository unasked. Steps do not change history unless the agent
# declares ``allow_git_write: true`` (``version-control``, ``ops``,
# ``vercel-ops``). ``:*`` is the trailing-wildcard form ("`Bash(ls:*)` matches
# the same commands as `Bash(ls *)`", bare command included); ``git * commit*``
# and ``*/git commit*`` add ``git -C dir commit`` and ``/usr/bin/git commit``,
# ``command git*`` the ``command`` builtin. These rules deny the common
# invocation forms; they are not a security boundary (Claude Code docs: "a
# deny or ask rule covers the invocation Claude usually produces and isn't a
# security boundary around the program"): an alias, a script or ``sh -c`` that
# runs git is not matched. Bash rules cannot be anchored to the program, so
# ``git log --grep commit`` is refused too; the in-process guard
# (``security.shell_match``) is anchored and allows it.
CLAUDE_GIT_WRITE_DENY: tuple[str, ...] = (
    "Bash(git commit:*)",
    "Bash(git push:*)",
    "Bash(git * commit*)",
    "Bash(git * push*)",
    "Bash(*/git commit*)",
    "Bash(*/git push*)",
    "Bash(command git*)",
    "Bash(git merge:*)",
    "Bash(git rebase:*)",
    "Bash(git cherry-pick:*)",
    "Bash(git tag:*)",
    "Bash(git reset --hard*)",
    "Bash(git checkout -- *)",
    "Bash(gh pr:*)",
    "Bash(gh api:*)",
)

# MAE-234 (c): what a writer step is told, so a denied write is not retried.
STATE_DIR_NOTICE = (
    "Never edit Maestro's state files under .open-maestro/ (the plan, runs, sessions, "
    "config); use the milestone commands/tools. Only .open-maestro/awaiting-input.yaml "
    "may be written, with the Write tool."
)


def allows_git_write(config: AgentConfig | None) -> bool:
    """Why: MAE-235: only an agent that declares it may commit or push.
    What: True when ``config.allow_git_write`` is set.
    Test: AgentConfig(allow_git_write=True) -> True; AgentConfig() or None -> False.
    """
    return config is not None and bool(config.allow_git_write)


def agent_step_deny_rules(config: AgentConfig | None) -> list[str]:
    """Why: MAE-234/MAE-235: every Claude step (read-only and writer, chain
    and single-agent, claude-cli and claude-sdk) gets the same deny rules.
    What: :data:`CLAUDE_STATE_DIR_DENY`, plus :data:`CLAUDE_GIT_WRITE_DENY`
    unless :func:`allows_git_write`.
    Test: agent_step_deny_rules(None) contains "Edit(.open-maestro/milestones.yaml)" and
    "Bash(git commit:*)"; with allow_git_write=True no ``git`` rule.
    """
    rules = list(CLAUDE_STATE_DIR_DENY)
    if not allows_git_write(config):
        rules.extend(CLAUDE_GIT_WRITE_DENY)
    return rules


def with_step_denies(disallowed: Iterable[str] | None, config: AgentConfig | None) -> list[str]:
    """Why: claude-cli and claude-sdk must add the same rules to whatever the
    step already disallows.
    What: sorted union of *disallowed* and :func:`agent_step_deny_rules`.
    Test: with_step_denies(["Agent"], None) is sorted and holds "Agent" and
    "Bash(*.open-maestro*)".
    """
    return sorted(set(disallowed or ()) | set(agent_step_deny_rules(config)))


def with_state_dir_notice(system_prompt: str | None) -> str:
    """Why: MAE-234 (c): a writer step should know the state directory is
    off limits, not discover it through a denied call.
    What: *system_prompt* with :data:`STATE_DIR_NOTICE` appended once. An
    empty prompt is returned as is: on claude-cli any system prompt replaces
    Claude Code's default one (``--system-prompt-file``), so a prompt-less
    agent keeps the default (the deny rules still apply).
    Test: applying it twice yields the notice once; None -> "".
    """
    base = system_prompt or ""
    if not base.strip() or STATE_DIR_NOTICE in base:
        return base
    return f"{base}\n\n{STATE_DIR_NOTICE}"
