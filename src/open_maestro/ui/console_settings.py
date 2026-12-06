"""Console settings: the persisted default model (e3 S1, MAE-290, DN-e3.1).

S0 (MAE-288) creates this module and calls :func:`initial_default` from
``ui/bootstrap.py``, so S1 never edits the bootstrap. Owner: S1, which adds
loading and saving ``.open-maestro/console.yaml`` (through ``ui/safe_write.py``)
behind the same signature.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Literal

#: Where the console's default model came from: ``--model`` (``cli``), the
#: project's ``console.yaml`` (``file``, S1) or nowhere (``none``).
SettingsSource = Literal["cli", "file", "none"]
SOURCE_CLI: SettingsSource = "cli"
SOURCE_FILE: SettingsSource = "file"
SOURCE_NONE: SettingsSource = "none"


def initial_default(
    args: argparse.Namespace, project_root: Path
) -> tuple[str | None, SettingsSource]:
    """Why: the console's default model is read once at start-up (DN-e3.1).
    What: ``(model, source)``. S0 behaviour, unchanged from before e3:
    ``--model`` wins with source ``cli``, otherwise ``(None, "none")``. S1
    adds the saved ``console.yaml`` default (source ``file``) when ``--model``
    is absent; ``project_root`` is where S1 reads it.
    Test: tests/test_ui_admin_shell.py::test_initial_default_is_the_cli_flag.
    """
    model = getattr(args, "model", None)
    return (model, SOURCE_CLI) if model else (None, SOURCE_NONE)
