"""Command-position matching of shell commands for the in-process tool guard.

Why: MAE-234/MAE-235 review: the guard's first regexes matched anywhere in the
command text, so ``grep -r "git push" docs/``, a heredoc body that mentions
``git commit`` and ``git log --grep commit`` were refused like real writes.
Claude Code's ``Bash(...)`` rules cannot be anchored (they match command
text), but this guard can: it looks at the program each simple command runs.

What: :func:`simple_commands` splits a command line into simple commands
(at ``;``, ``&&``, ``||``, ``|``, ``&``, newlines, subshell parentheses,
``$(...)`` and backticks), drops heredoc bodies and keeps redirection targets
apart. :func:`is_git_write` and :func:`names_state_dir` decide on those. A
command that does not tokenize (an unbalanced quote) falls back to the plain
regex, so the guard fails closed.

Not a security boundary: a script that runs ``git`` or opens the plan file
itself is not seen here (``MilestoneStore`` detects plan edits afterwards).

Test: tests/test_shell_match.py.
"""

from __future__ import annotations

import fnmatch
import os
import posixpath
import re
import shlex
from dataclasses import dataclass, field

STATE_DIR_NAME = ".open-maestro"

# Any mention of the state directory as a path component.
_STATE_DIR_RE = re.compile(r"(^|[^\w.-])\.open-maestro(/|$|[^\w-])")

# MAE-234 round 3: the Maestro-owned files under ``.open-maestro/`` that no
# agent may write, as paths relative to the directory ("X/**" is everything
# under X). ``awaiting-input.yaml`` is deliberately absent: the
# bundle-execution kickoff writes it with the Write tool so the REPL and the
# console Inbox can ask the questions. Other new files under the directory
# are not refused (no deny rule expresses "existing files only"); the plan
# itself is also covered by MilestoneStore's hash and backup.
# ``runtime.permissions.CLAUDE_STATE_DIR_DENY`` is built from this list.
PROTECTED_STATE_PATHS: tuple[str, ...] = (
    "milestones.yaml",
    "milestones.yaml.*",
    "milestones.state.json",
    "runs/**",
    "gates/**",
    "sessions/**",
    "reviews/**",
    "dashboards/**",
    "agents/**",
    "run.lock",
    "prompt_history.yaml",
    "prompt_inputs.yaml",
    "config.yaml",
    "playbook.yaml",
    "capabilities.yaml",
    "models.yaml",
    "mcp.json",
    "mcp.yaml",
    "dashboard_publish_history.yaml",
    "resume-log.md",
    ".gitignore",
    "todos.json",
)
# The part of a path below its last ``.open-maestro/`` component.
_STATE_REL_RE = re.compile(r"(?:^|/)\.open-maestro/(.+)$")
# Unanchored fallback for a command that does not tokenize.
_GIT_WRITE_FALLBACK_RE = re.compile(
    r"\bgit\b.*\b(commit|push|merge|rebase|cherry-pick|tag|reset\s+--hard|checkout\s+--)\b"
    r"|\bgh\s+(pr|api)\b"
)

_SEPARATORS = frozenset({";", ";;", "&", "&&", "|", "||", "|&", "(", ")"})
_REDIRECTS = frozenset({">", ">>", "<", "<<", "<<<", ">&", "<&", "&>", "&>>", ">|", "<>"})
# Words that run the command after them (their own options are skipped).
_WRAPPERS = frozenset(
    {"command", "builtin", "exec", "env", "sudo", "doas", "nohup", "time", "nice"}
)
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# git's global options that take a separate value (``git -C dir commit``).
_GIT_VALUE_OPTS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
)
_GIT_WRITE_SUBCOMMANDS = frozenset({"commit", "push", "merge", "rebase", "cherry-pick"})
_GH_WRITE_SUBCOMMANDS = frozenset({"pr", "api"})
# Search tools whose first positional argument is a pattern, not a path.
_PATTERN_TOOLS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack"})
# Commands whose arguments are text, not paths (their redirect targets still count).
_TEXT_TOOLS = frozenset({"echo", "printf"})
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
# A heredoc fed to an interpreter is code, not text: its body is kept.
_INTERPRETER_RE = re.compile(
    r"(^|[;&|(]\s*|\s)(\S*/)?(python[\d.]*|node|bash|sh|zsh|ruby|perl|php|deno|bun)(\s|$)"
)


@dataclass
class SimpleCommand:
    """One simple command: its words (redirections removed) and redirect targets."""

    words: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)


def _strip_heredoc_bodies(command: str) -> str:
    """What: *command* without the body lines of each ``<<WORD`` heredoc
    (the delimiter line is dropped too), except a heredoc read by an
    interpreter (``python3 - <<PY``), whose body is code and is kept.
    Test: "cat <<EOF > a\\ngit push\\nEOF" -> "cat <<EOF > a"."""
    out: list[str] = []
    pending: list[tuple[str, bool]] = []
    for line in command.split("\n"):
        if pending:
            delimiter, keep = pending[0]
            if line.strip() == delimiter:
                pending.pop(0)
            elif keep:
                out.append(line)
            continue
        out.append(line)
        for match in _HEREDOC_RE.finditer(line):
            keep = bool(_INTERPRETER_RE.search(line[: match.start()]))
            pending.append((match.group(2), keep))
    return "\n".join(out)


def _mark_separators(command: str) -> str:
    """What: *command* with unquoted newlines, backticks and ``$(`` replaced by
    `` ; `` so each becomes a command boundary (backslash-newline joins lines).
    Test: "a\\nb" -> "a ; b"; "'a\\nb'" is unchanged."""
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "\\" and quote != "'" and i + 1 < len(command):
            out.append(" " if command[i + 1] == "\n" else command[i : i + 2])
            i += 2
            continue
        if quote:
            if ch == quote:
                quote = ""
            out.append(ch)
        elif ch in "'\"":
            quote = ch
            out.append(ch)
        elif ch in "\n`":
            out.append(" ; ")
        elif ch == "$" and command[i + 1 : i + 2] == "(":
            out.append(" ; ")
            i += 1  # the "(" is replaced too
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _substitutions(token: str) -> list[str]:
    """What: the bodies of ``$(...)`` / backtick substitutions inside a quoted
    *token* (they run even inside double quotes). Test: '"$(git push)"' body
    -> ["git push"]."""
    bodies = re.findall(r"`([^`]*)`", token)
    start = token.find("$(")
    while start != -1:
        depth, end = 0, start + 1
        while end < len(token):
            if token[end] == "(":
                depth += 1
            elif token[end] == ")":
                depth -= 1
                if depth == 0:
                    break
            end += 1
        bodies.append(token[start + 2 : end])
        start = token.find("$(", end)
    return bodies


def simple_commands(command: str) -> list[SimpleCommand]:
    """Why: matching must look at what each simple command runs.
    What: the simple commands of *command*, substitutions inside quoted words
    included; raises ``ValueError`` when the text does not tokenize.
    Test: 'git add a && git commit -m "x; y"' -> words ["git","add","a"] and
    ["git","commit","-m","x; y"]."""
    lexer = shlex.shlex(
        _mark_separators(_strip_heredoc_bodies(command)), posix=True, punctuation_chars=True
    )
    lexer.whitespace_split = True
    commands: list[SimpleCommand] = [SimpleCommand()]
    nested: list[SimpleCommand] = []
    redirect = False
    for token in lexer:
        if token in _SEPARATORS:
            commands.append(SimpleCommand())
            redirect = False
            continue
        if token in _REDIRECTS:
            redirect = True
            continue
        if redirect:
            commands[-1].targets.append(token)
            redirect = False
            continue
        commands[-1].words.append(token)
        for body in _substitutions(token):
            nested.extend(simple_commands(body))
    return [c for c in commands + nested if c.words or c.targets]


def _program(words: list[str]) -> tuple[str, list[str]]:
    """What: ``(program basename, its arguments)`` after leading ``VAR=value``
    assignments and wrappers (``command``, ``env``, ``sudo``, ...) with their
    options. Test: ["FOO=1","command","/usr/bin/git","push"] -> ("git", ["push"])."""
    i = 0
    while i < len(words):
        word = words[i]
        if _ASSIGNMENT_RE.match(word):
            i += 1
        elif os.path.basename(word) in _WRAPPERS:
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
        else:
            return os.path.basename(word), words[i + 1 :]
    return "", []


def _git_subcommand(args: list[str]) -> tuple[str, list[str]]:
    """What: ``(subcommand, its arguments)`` after git's global options.
    Test: ["-C", ".", "commit", "-m", "x"] -> ("commit", ["-m", "x"])."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in _GIT_VALUE_OPTS else 1
    if i >= len(args):
        return "", []
    return args[i], args[i + 1 :]


def _is_git_write_command(cmd: SimpleCommand) -> bool:
    program, args = _program(cmd.words)
    if program == "gh":
        return bool(args) and args[0] in _GH_WRITE_SUBCOMMANDS
    if program != "git":
        return False
    sub, rest = _git_subcommand(args)
    if sub in _GIT_WRITE_SUBCOMMANDS:
        return True
    if sub == "tag":  # listing tags is a read
        return bool(rest) and rest[0] not in ("-l", "--list")
    if sub == "reset":
        return "--hard" in rest
    if sub == "checkout":
        return "--" in rest
    return False


def is_git_write(command: str) -> bool:
    """Why: MAE-235: a step must not change history unless its agent declares
    ``allow_git_write``; the check must not refuse text that only mentions git.
    What: True when a simple command runs ``git commit|push|merge|rebase|
    cherry-pick``, ``git tag <name>``, ``git reset --hard``, ``git checkout --``
    (global options such as ``-C dir`` allowed, ``/usr/bin/git`` and
    ``command git`` too) or ``gh pr|api``.
    Test: "git -C . commit -m x" -> True; 'grep -r "git push" docs/' -> False.
    """
    try:
        commands = simple_commands(command)
    except ValueError:
        return bool(_GIT_WRITE_FALLBACK_RE.search(command))
    return any(_is_git_write_command(cmd) for cmd in commands)


def _path_arguments(cmd: SimpleCommand) -> list[str]:
    """What: the words of *cmd* that may name files: everything but a search
    tool's pattern, ``--grep`` values, git ``-m`` messages and ``echo``/
    ``printf`` text, plus redirect targets.
    Test: ["grep","-r",".open-maestro","docs/"] -> ["grep","-r","docs/"]."""
    program, args = _program(cmd.words)
    if program in _TEXT_TOOLS:
        return cmd.targets
    words = list(cmd.words)
    skip: set[int] = set()
    offset = len(cmd.words) - len(args)
    pattern_taken = program not in _PATTERN_TOOLS
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-e", "--regexp", "--grep", "-m", "--message") and i + 1 < len(args):
            skip.update({offset + i + 1})
            pattern_taken = pattern_taken or arg in ("-e", "--regexp")
            i += 2
            continue
        if arg.startswith(("--grep=", "--message=", "--regexp=")):
            skip.add(offset + i)
        elif not arg.startswith("-") and not pattern_taken:
            skip.add(offset + i)
            pattern_taken = True
        i += 1
    return [w for n, w in enumerate(words) if n not in skip] + cmd.targets


def names_state_dir(command: str) -> bool:
    """Why: MAE-234: no shell command may touch ``.open-maestro/`` (agents read
    it with the Read tool), but a search pattern, a commit message or a heredoc
    body that only mentions it is not a file access.
    What: True when a word that can name a file (see :func:`_path_arguments`)
    or a redirect target mentions ``.open-maestro`` as a path component.
    Test: "cat .open-maestro/milestones.yaml" -> True; "echo x > .open-maestro/a"
    -> True; 'grep -rn ".open-maestro" docs/' -> False.
    """
    try:
        commands = simple_commands(command)
    except ValueError:
        return bool(_STATE_DIR_RE.search(command))
    return any(_STATE_DIR_RE.search(word) for cmd in commands for word in _path_arguments(cmd))


def path_is_protected_state(path: str) -> bool:
    """Why: MAE-234 round 3: agents must not write Maestro's own state, but
    the kickoff handoff writes ``.open-maestro/awaiting-input.yaml``.
    What: True when *path*, normalised (``..`` folded, backslashes as
    slashes), lies under a ``.open-maestro/`` component and matches
    :data:`PROTECTED_STATE_PATHS` (case-insensitively: macOS file systems are).
    Test: "/p/.open-maestro/milestones.yaml" -> True; ".open-maestro/runs/a.yaml"
    -> True; ".open-maestro/awaiting-input.yaml" -> False;
    "docs/milestones.yaml" -> False.
    """
    match = _STATE_REL_RE.search(posixpath.normpath(path.replace("\\", "/")))
    if match is None:
        return False
    rel = match.group(1).casefold()
    for pattern in PROTECTED_STATE_PATHS:
        if pattern.endswith("/**"):
            root = pattern[:-3]
            if rel == root or rel.startswith(f"{root}/"):
                return True
        elif fnmatch.fnmatchcase(rel, pattern):
            return True
    return False
