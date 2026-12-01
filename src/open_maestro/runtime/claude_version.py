"""The installed ``claude`` version, probed once per process (MAE-217)."""

from __future__ import annotations

import functools
import logging
import re
import subprocess

logger = logging.getLogger(__name__)

# The subagent pin env vars are not honoured by older claude builds.
_PIN_MIN_CLAUDE = (2, 1, 0)
_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


@functools.cache
def _claude_version() -> tuple[int, int, int] | None:
    """Why/What: the installed ``claude --version`` as a tuple, probed once
    per process (None when claude is missing, slow or prints no version).
    Test: stub subprocess.run to print "2.1.292 (Claude Code)" -> (2, 1, 292).
    """
    try:
        proc = subprocess.run(
            ["claude", "--version"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION_RE.search(proc.stdout or "")
    if match is None:
        return None
    major, minor, patch = (int(g) for g in match.groups())
    return (major, minor, patch)


@functools.cache
def warn_if_claude_predates_pin() -> None:
    """Why: MAE-217: claude builds before 2.1.0 may ignore
    CLAUDE_CODE_SUBAGENT_MODEL{,_FORCE}, so a pinned turn's subagents could
    leave the pin silently.
    What: logs one WARNING per process when ``claude --version`` parses below
    2.1.0; silent when it is newer or cannot be read. Only pinned claude-cli
    turns call it, so unpinned and fake-runtime runs never probe.
    Test: tests/test_subagent_pin.py test_old_claude_warns_once.
    """
    version = _claude_version()
    if version is not None and version < _PIN_MIN_CLAUDE:
        logger.warning(
            "claude %s is older than 2.1.0: subagents of a pinned turn may not stay on "
            "the pinned model; upgrade Claude Code.",
            ".".join(map(str, version)),
        )
