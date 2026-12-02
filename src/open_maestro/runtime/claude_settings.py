"""Which Claude Code settings a Maestro-spawned ``claude`` call loads (MAE-241).

Every Maestro agent call runs with ``--setting-sources=`` (the SDK's
``setting_sources=[]``): no user, project or local ``settings.json``. The
operator's ``~/.claude/settings.json`` carries an output style, hooks, a status
line and ``permissions.allow`` rules meant for their own interactive sessions.
In rehearsal D-31 an ``outputStyle`` persona made a writer step answer "I'm
operating in PM mode and cannot write files". Auth is not a setting: the
keychain/OAuth login and ``ANTHROPIC_API_KEY`` still work.

``--setting-sources`` also governs ``CLAUDE.md`` discovery. With no sources,
Claude Code reads no ``CLAUDE.md`` (live probe on 2.1.292: a project codeword
in ``CLAUDE.md`` came back "NONE"). Agents still need the project's
instructions, so a call also passes ``--add-dir <project>`` with
``CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1``. Claude Code then reads that
directory's ``CLAUDE.md`` natively (imports included) and no settings file
(probe: "PINEAPPLE-42"). The operator's ``~/.claude/CLAUDE.md`` stays out.

A project that needs its own ``.claude/settings.json`` (or
``.claude/settings.local.json``) opts in from ``.open-maestro/config.yaml``::

    settings_sources: [project]

``user`` is never honoured. The chain planner (``AgentConfig.no_tools``) loads
nothing, whatever the config says.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

#: Key in ``.open-maestro/config.yaml`` naming the opt-in setting sources.
SETTINGS_SOURCES_KEY = "settings_sources"
#: Sources a project may opt into. ``user`` is the operator's, never an agent's.
OPT_IN_SOURCES: tuple[str, ...] = ("project", "local")
#: Makes ``--add-dir`` directories contribute their ``CLAUDE.md``.
ADD_DIR_MEMORY_ENV = "CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"


@dataclass(frozen=True)
class ClaudeSettingsScope:
    """Why: one decision drives the CLI argv, the SDK options and the child env,
    so the two Claude runtimes cannot drift apart.
    What: the setting sources to load and the directory whose ``CLAUDE.md`` is
    added explicitly (None when ``project`` loads it already, or for the planner).
    Test: ``scope_for("/p").sources == ()`` and ``.memory_dir == "/p"``.
    """

    sources: tuple[str, ...] = ()
    memory_dir: str | None = None

    def cli_args(self) -> list[str]:
        """Why/What: the claude-cli flags for this scope: ``--setting-sources=``
        (comma-joined sources, empty by default) and ``--add-dir=<dir>``.
        Test: ``ClaudeSettingsScope((), "/p").cli_args() ==
        ["--setting-sources=", "--add-dir=/p"]``.
        """
        args = [f"--setting-sources={','.join(self.sources)}"]
        if self.memory_dir:
            # ``=`` form: --add-dir is variadic and must not swallow a later operand.
            args.append(f"--add-dir={self.memory_dir}")
        return args

    def env(self) -> dict[str, str]:
        """Why/What: the child env additions; the add-dir memory switch when a
        memory directory is set, else nothing.
        Test: ``ClaudeSettingsScope((), "/p").env() == {ADD_DIR_MEMORY_ENV: "1"}``.
        """
        return {ADD_DIR_MEMORY_ENV: "1"} if self.memory_dir else {}


def configured_sources(project_root: str | Path) -> tuple[str, ...]:
    """Why: the one opt-in a project has for its own Claude Code settings.
    What: the valid ``settings_sources`` entries of
    ``<root>/.open-maestro/config.yaml`` in ``OPT_IN_SOURCES`` order; anything
    else (``user``, typos, a missing or unreadable file) is dropped, with a
    warning for an invalid entry.
    Test: ``settings_sources: [user, project]`` -> ``("project",)``; no file -> ``()``.
    """
    path = Path(project_root) / ".open-maestro" / "config.yaml"
    if not path.is_file():
        return ()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Could not read %s: %s", path, exc)
        return ()
    value = raw.get(SETTINGS_SOURCES_KEY) if isinstance(raw, dict) else None
    if value is None:
        return ()
    entries = [value] if isinstance(value, str) else value
    if not isinstance(entries, list):
        logger.warning("%s: %s must be a list", path, SETTINGS_SOURCES_KEY)
        return ()
    wanted = {str(e).strip().lower() for e in entries}
    ignored = sorted(wanted - set(OPT_IN_SOURCES))
    if ignored:
        logger.warning(
            "%s: ignoring %s %s (allowed: %s)",
            path,
            SETTINGS_SOURCES_KEY,
            ", ".join(ignored),
            ", ".join(OPT_IN_SOURCES),
        )
    return tuple(s for s in OPT_IN_SOURCES if s in wanted)


def scope_for(cwd: str | None, *, no_tools: bool = False) -> ClaudeSettingsScope:
    """Why: MAE-241: every Maestro ``claude`` call must ignore the operator's
    settings yet keep the project's ``CLAUDE.md``.
    What: the planner (``no_tools``) gets nothing; any other call gets the
    project's opt-in sources and, unless ``project`` is among them, the project
    directory (``cwd``, else the process cwd) as an explicit memory directory.
    Test: ``scope_for("/p", no_tools=True) == ClaudeSettingsScope()``; with
    ``settings_sources: [project]`` -> ``(("project",), None)``.
    """
    if no_tools:
        return ClaudeSettingsScope()
    root = cwd or os.getcwd()
    sources = configured_sources(root)
    return ClaudeSettingsScope(sources, None if "project" in sources else root)
