"""Review personas never read Maestro's review state (MAE-158).

A persona audits the document, never Maestro's record of earlier audits. A
live fidelity run opened the gate ledger (``.open-maestro/gates``) and prior
persona reports (``.open-maestro/reviews``) and reported their contents as
contradictions in the document under review.

The fix is the staged review root (``review.staging``): every persona runs
in a temporary copy of the project that has no ``.open-maestro/`` (nor
``.git/``), so there is nothing to reach whatever the tool or runtime. What
this module adds is defense in depth for the original project:

* Claude seats: ``Read``/``Grep``/``Glob`` deny rules for the state
  directories, relative and absolute (:func:`persona_state_read_deny`).
* Every other runtime: :func:`persona_tool_guard` refuses a tool call whose
  path, glob or shell command names or resolves into the state, and any
  recursive search rooted at or above the original project root.
"""

from __future__ import annotations

import glob as globmod
import logging
import re
import shlex
from collections.abc import Callable, Coroutine
from itertools import islice
from pathlib import Path
from typing import Any

from open_maestro.runtime.permissions import STATE_DIR_NAME

logger = logging.getLogger(__name__)

ToolGuard = Callable[[str, dict[str, Any]], Coroutine[Any, Any, bool]]

PERSONA_EXCLUDED_STATE: tuple[str, ...] = (
    f"{STATE_DIR_NAME}/gates",
    f"{STATE_DIR_NAME}/reviews",
)
_DENY_TOOLS: tuple[str, ...] = ("Read", "Grep", "Glob")
PERSONA_STATE_READ_DENY: tuple[str, ...] = tuple(
    f"{tool}({prefix}{state}/**)"
    for state in PERSONA_EXCLUDED_STATE
    for tool in _DENY_TOOLS
    for prefix in ("", "**/")
)

# The excluded directories as a path segment pair, a glob segment standing in
# for the subdirectory included (``.open-maestro/*/x.json``).
_EXCLUDED_REF_RE = re.compile(
    r"(?<![\w.-])\.open-maestro[/\\]+(?:gates|reviews|[^/\\\s]*[*?\[][^/\\\s]*)(?![\w.-])"
)
# The state directory named anywhere in a shell command (``cd .open-maestro``).
_STATE_DIR_RE = re.compile(r"(?<![\w.-])\.open-maestro(?![\w.-])")
_GLOB_CHARS_RE = re.compile(r"[*?\[]")
_SHELL_SPLIT_RE = re.compile(r"\|\||&&|[;|&\n]")
_GUARD_PATH_KEYS = frozenset({"file_path", "path", "paths", "notebook_path"})
_GUARD_COMMAND_KEYS = frozenset({"command", "cmd"})
_GREP_COMMANDS = frozenset({"grep", "egrep", "fgrep"})
_ALWAYS_RECURSIVE = frozenset({"find", "rg", "tree"})
# A glob expanding past this many matches is refused rather than walked.
_GLOB_EXPANSION_CAP = 5000


def persona_state_read_deny(project: Path | None = None) -> tuple[str, ...]:
    """Why: MAE-158: Claude deny rules are relative to the seat's cwd, which
    is now the staged root; the original project needs absolute rules.
    What: :data:`PERSONA_STATE_READ_DENY` plus ``Tool(//<abs>/.open-maestro/**)``
    for *project* (Claude Code's ``//`` absolute-path syntax).
    Test: persona_state_read_deny(Path("/p")) contains
    ``Read(//p/.open-maestro/**)`` and ``Read(.open-maestro/gates/**)``.
    """
    rules = list(PERSONA_STATE_READ_DENY)
    if project is not None:
        state = (project.resolve() / STATE_DIR_NAME).as_posix().lstrip("/")
        rules.extend(f"{tool}(//{state}/**)" for tool in _DENY_TOOLS)
    return tuple(rules)


def in_excluded_state(path: Path, project: Path, base: Path | None = None) -> bool:
    """Why: MAE-158: ``..`` segments and symlinks must not reach the state.
    What: True when *path* (relative paths taken from *base*, default
    *project*) resolves to the state directory itself or anywhere under an
    excluded directory of *project*.
    Test: ``docs/../.open-maestro/gates/x.json`` and a symlink to it -> True;
    ``src/app.py`` -> False.
    """
    try:
        target = path.expanduser()
        target = (target if target.is_absolute() else (base or project) / target).resolve()
        if target == (project / STATE_DIR_NAME).resolve():
            return True
        return any(
            target.is_relative_to((project / state).resolve()) for state in PERSONA_EXCLUDED_STATE
        )
    except (OSError, ValueError, RuntimeError):
        return False


def _at_or_above(root: Path, project: Path) -> bool:
    """Why/What: True when a search rooted at *root* covers *project* (root is
    the project or one of its ancestors).
    Test: (/p, /p) and (/, /p) -> True; (/p/src, /p) -> False.
    """
    try:
        return project.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError, RuntimeError):
        return True  # unresolvable: fail closed


def _wildcard_dir_segment(text: str) -> bool:
    """Why: ``.open-m*/gates/x.json`` dodges a name match; a wildcard in the
    first directory segment can pick the hidden state directory.
    What: True when the first segment of a relative multi-segment path has a
    glob character. Test: ".open-m*/x" and "**/gates/x" -> True; "*.md",
    "docs/*.md" -> False.
    """
    parts = Path(text.replace("\\", "/")).parts
    return (
        len(parts) > 1 and not text.startswith(("/", "~")) and bool(_GLOB_CHARS_RE.search(parts[0]))
    )


def _glob_reaches_state(pattern: str, base: Path, project: Path) -> bool:
    """Why: resolve a glob before matching, so no spelling of it reaches the state.
    What: True when *pattern* (relative to *base*) expands to a path in the
    excluded state, or expands past :data:`_GLOB_EXPANSION_CAP` matches.
    Test: ".open-m*/gates/x.json" on a seeded project -> True; "docs/*.md" -> False.
    """
    if not _GLOB_CHARS_RE.search(pattern):
        return False
    expanded = Path(pattern).expanduser()
    full = str(expanded if expanded.is_absolute() else base / expanded)
    try:
        hits = list(
            islice(
                globmod.iglob(full, recursive=True, include_hidden=True), _GLOB_EXPANSION_CAP + 1
            )
        )
    except (OSError, ValueError, RuntimeError):
        return True
    if len(hits) > _GLOB_EXPANSION_CAP:
        return True
    return any(in_excluded_state(Path(hit), project) for hit in hits)


def _path_refused(text: str, project: Path, base: Path) -> bool:
    """Why/What: one path-like operand: refused when it names, globs or
    resolves into the excluded state. Test: see :func:`names_excluded_state`.
    """
    return (
        bool(_EXCLUDED_REF_RE.search(text))
        or _wildcard_dir_segment(text)
        or _glob_reaches_state(text, base, project)
        or in_excluded_state(Path(text), project, base)
        or in_excluded_state(Path(text), project)  # as if run from the project itself
    )


def _search_roots(argv: list[str], base: Path) -> list[str] | None:
    """Why: a recursive search filters nothing; its root decides what it reads.
    What: the root operands of a recursive search command, or None when
    *argv* is not one. grep/rg take their first operand as the pattern unless
    ``-e``/``-f`` supplied it; find's roots are the operands before its
    expression. ``"."`` stands in when no root is given or an operand is not
    an existing path (a flag's argument misread as the pattern: fail closed).
    Test: ["grep", "-rn", "X", "."] -> ["."]; ["find", "-name", "x"] -> ["."];
    ["rg", "-g", "*.md", "X"] includes "."; ["grep", "X", "a.md"] -> None.
    """
    if not argv:
        return None
    cmd = Path(argv[0]).name
    flags = [a for a in argv[1:] if a.startswith("-")]
    operands = [a for a in argv[1:] if not a.startswith("-")]
    if cmd in _GREP_COMMANDS:
        recursive = any(
            f in ("--recursive", "--dereference-recursive")
            or (not f.startswith("--") and ("r" in f or "R" in f))
            for f in flags
        )
    elif cmd == "ls":
        recursive = any(f == "--recursive" or (not f.startswith("--") and "R" in f) for f in flags)
    else:
        recursive = cmd in _ALWAYS_RECURSIVE
    if not recursive:
        return None
    if cmd == "find":
        operands = []
        for arg in argv[1:]:
            if arg.startswith(("-", "(", "!")):
                break
            operands.append(arg)
    elif cmd in _GREP_COMMANDS or cmd == "rg":
        pattern_flag = any(f in ("-e", "-f", "--regexp", "--file") for f in flags)
        operands = operands if pattern_flag else operands[1:]
    roots = [r for r in operands if (base / Path(r).expanduser()).exists()]
    if not roots or len(roots) < len(operands):
        roots.append(".")
    return roots


def _command_refused(command: str, project: Path, base: Path) -> bool:
    """Why: a shell command can reach the state by name, glob or recursion.
    What: True when *command* names ``.open-maestro``, has an operand that
    :func:`_path_refused` flags, or runs a recursive search (``grep -r``,
    ``find``, ``rg``, ``ls -R``, ``tree``) rooted at or above *project*.
    Test: "grep -rn RESULT ." and "cat .open-m*/gates/x.json" -> True (base =
    project); "sed -n 1p src/app.py" -> False.
    """
    if _STATE_DIR_RE.search(command):
        return True
    for segment in _SHELL_SPLIT_RE.split(command):
        try:
            argv = shlex.split(segment)
        except ValueError:
            return True  # unparseable: fail closed
        if any(_path_refused(arg, project, base) for arg in argv[1:] if not arg.startswith("-")):
            return True
        roots = _search_roots(argv, base)
        if roots and any(_at_or_above(base / Path(r).expanduser(), project) for r in roots):
            return True
    return False


def _input_strings(value: Any) -> list[str]:
    """Why/What: the strings in a tool-input value (a string or a list of them).
    Test: "a" -> ["a"]; ["a", 1, "b"] -> ["a", "b"]; 3 -> [].
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple):
        return [item for item in value if isinstance(item, str)]
    return []


def _tool_search_refused(
    tool_name: str, tool_input: dict[str, Any], project: Path, base: Path
) -> bool:
    """Why: the Grep and Glob tools search recursively from their ``path``.
    What: True for a Grep on a directory, or a Glob with a recursive or
    first-segment-wildcard pattern, whose root is at or above *project*.
    Test: Grep(path=".") and Glob("**/gates/*.json") with base = project -> True;
    Grep(path="src") -> False.
    """
    if tool_name not in ("Grep", "Glob"):
        return False
    raw = tool_input.get("path")
    root = base / Path(raw).expanduser() if isinstance(raw, str) and raw else base
    if not _at_or_above(root, project):
        return False
    if tool_name == "Grep":
        return not root.is_file()
    pattern = tool_input.get("pattern")
    return isinstance(pattern, str) and ("**" in pattern or _wildcard_dir_segment(pattern))


def names_excluded_state(
    tool_name: str, tool_input: dict[str, Any], project: Path, base: Path | None = None
) -> bool:
    """Why: MAE-158: the guard's decision, testable without a runtime.
    What: True when a path-like input (``file_path``, ``path``, ``paths``,
    ``notebook_path``, a Glob ``pattern``) names, globs or resolves into an
    excluded directory; a shell command names ``.open-maestro``, globs into
    it or searches recursively from *project* or above; or a Grep/Glob
    searches recursively from there. Relative paths resolve from *base* (the
    seat's cwd, default *project*). A Grep ``pattern`` is search text and
    never refused by itself.
    Test: ("Read", {"file_path": ".open-maestro/gates/x.json"}) -> True;
    ("Grep", {"pattern": ".open-maestro/gates", "path": "src"}) -> False.
    """
    base = base or project
    glob_pattern = tool_name == "Glob"
    for key, value in tool_input.items():
        for text in _input_strings(value):
            if key in _GUARD_COMMAND_KEYS:
                if _command_refused(text, project, base):
                    return True
            elif key == "pattern" and glob_pattern:
                if _EXCLUDED_REF_RE.search(text):
                    return True
                raw = tool_input.get("path")
                root = base / raw if isinstance(raw, str) and raw else base
                if _glob_reaches_state(text, root, project):
                    return True
            elif key in _GUARD_PATH_KEYS and _path_refused(text, project, base):
                return True
    return _tool_search_refused(tool_name, tool_input, project, base)


def persona_tool_guard(project: Path, base: Path | None = None) -> ToolGuard:
    """Why: MAE-158: runtimes without Claude's deny rules need a tool guard.
    What: an async ``tool_guard`` that refuses (False) any call
    :func:`names_excluded_state` flags for *project* (relative paths from
    *base*, the staged root in a review), and allows the rest.
    Test: persona_tool_guard(p)("Read", {"file_path": ".open-maestro/gates/x.json"})
    -> False; ("Read", {"file_path": "docs/blueprint-a.md"}) -> True.
    """

    async def guard(tool_name: str, tool_input: dict[str, Any]) -> bool:
        if names_excluded_state(tool_name, tool_input or {}, project, base):
            logger.info("review persona refused %s into Maestro state: %s", tool_name, tool_input)
            return False
        return True

    return guard


def scrub_state_refs(kwargs: dict[str, str]) -> dict[str, str]:
    """Why: MAE-158: a persona prompt never names the excluded state, even
    when a caller's input points there (naming a path invites the read).
    What: *kwargs* with every line naming an excluded directory dropped; a
    value left empty becomes ``(none available)``.
    Test: {"inputs": "- a.md\\n- .open-maestro/reviews/x.md"} -> {"inputs": "- a.md"}.
    """
    out: dict[str, str] = {}
    for key, value in kwargs.items():
        if not _EXCLUDED_REF_RE.search(value):
            out[key] = value
            continue
        kept = [line for line in value.splitlines() if not _EXCLUDED_REF_RE.search(line)]
        out[key] = "\n".join(kept) if kept else "(none available)"
    return out
