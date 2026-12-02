#!/usr/bin/env python3
"""Dump the console's OpenAPI document (DN-e2-10, e2 slice B1.0).

Writes ``create_app().openapi()`` to ``docs/api/openapi.json`` (or the path
given), the committed contract that ``npm run gen:api`` turns into
``ui/src/api/schema.d.ts``. CI re-runs both and fails on ``git diff``::

    uv run --all-extras python scripts/dump_openapi.py [OUTPUT]

The output is deterministic: keys sorted, two-space indent, a trailing
newline, and ``info.version`` pinned to ``"0"`` (``create_app`` stamps the
package version there, so every release bump would otherwise fail the drift
check). The app is built for a placeholder project directory and never served,
so nothing is read from or written to any project.

Needs the ``[ui]`` extra (FastAPI).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "docs" / "api" / "openapi.json"
PINNED_VERSION = "0"


def build_schema() -> dict[str, Any]:
    """Why: one place defines what the committed contract contains.
    What: the app's OpenAPI dict with ``info.version`` pinned to ``"0"``.
    Test: build_schema()["info"]["version"] == "0" and "/api/runs" in its paths.
    """
    from open_maestro.ui.app import create_app

    app = create_app(REPO_ROOT, token="openapi-dump", port=0, static_dir=REPO_ROOT / "_none")
    schema: dict[str, Any] = app.openapi()
    schema["info"]["version"] = PINNED_VERSION
    return schema


def render(schema: dict[str, Any]) -> str:
    """Why: byte-stable output, so a regenerate with no contract change is no diff.
    What: sorted-key, 2-space JSON (non-ASCII kept) plus a trailing newline.
    Test: render({"b": 1, "a": 2}) == '{\\n  "a": 2,\\n  "b": 1\\n}\\n'.
    """
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Why/What: CLI entry: writes the document, prints the path. Test: run twice -> no diff."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", nargs="?", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    output: Path = args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(build_schema()), encoding="utf-8")
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
