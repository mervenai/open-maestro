#!/usr/bin/env python3
"""Check a built open-maestro wheel before it ships (MAE-131, build plan X-4, C4).

Used by the CI ``package`` job after ``uv build``::

    python scripts/check_wheel.py dist/open_maestro-*.whl

Checks, each reported on its own line; exit 0 only when all pass:

- the wheel file is at most ``--max-wheel-bytes`` (default 3 MiB);
- the bundled SPA (``open_maestro/ui/static/**``, uncompressed) is at most
  ``--max-spa-bytes`` (default 3 MiB, design §10 "SPA under 3 MB");
- required entries are present: the SPA ``index.html`` and a JS bundle, and the
  demo package (``open_maestro/ui/demo/``: ``__init__.py``, ``script.yaml``,
  the fixture plan under ``dot-open-maestro/``, DN-10);
- nothing from a dev tree leaks in: no ``node_modules`` path, no source maps
  (``*.map``), no literal ``.open-maestro/`` state directory;
- fonts are the Latin subset only (``@fontsource`` ``*-latin-*`` files; no
  ``latin-ext``, Cyrillic, Greek or Vietnamese subsets).

Standard library only, so it runs in any Python on the CI runner.
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MIB = 1024 * 1024
DEFAULT_MAX_WHEEL_BYTES = 3 * MIB
DEFAULT_MAX_SPA_BYTES = 3 * MIB

STATIC_PREFIX = "open_maestro/ui/static/"
DEMO_PREFIX = "open_maestro/ui/demo/"
REQUIRED_ENTRIES = (
    f"{STATIC_PREFIX}index.html",
    f"{DEMO_PREFIX}__init__.py",
    f"{DEMO_PREFIX}script.yaml",
    f"{DEMO_PREFIX}fixture-project/dot-open-maestro/milestones.yaml",
    f"{DEMO_PREFIX}fixture-project/dot-open-maestro/capabilities.yaml",
    f"{DEMO_PREFIX}fixture-project/dot-open-maestro/mcp.json",
)
FONT_SUFFIXES = (".woff2", ".woff", ".ttf", ".otf")
NON_LATIN_SUBSETS = ("latin-ext", "cyrillic", "greek", "vietnamese")


@dataclass(frozen=True)
class Check:
    """Why: CI output must say which rule failed, not only that one did.
    What: one rule's name, verdict and human-readable detail.
    Test: str(Check("size", False, "x")) starts with "FAIL size".
    """

    name: str
    ok: bool
    detail: str

    def __str__(self) -> str:
        return f"{'ok  ' if self.ok else 'FAIL'} {self.name}: {self.detail}"


def _human(n: int) -> str:
    """Why/What: bytes as "2.11 MiB (2,208,751 bytes)" for the CI log.
    Test: _human(1048576) starts with "1.00 MiB"."""
    return f"{n / MIB:.2f} MiB ({n:,} bytes)"


def _font_problems(names: Sequence[str]) -> list[str]:
    """Why: the SPA bundles only the Latin subset of Geist (ui/README.md); a
    wildcard @fontsource import would silently add ~1 MB of other scripts.
    What: font entries under the static dir that are not a plain ``-latin-`` file.
    Test: ["a/geist-latin-400.woff2"] -> []; ["a/geist-cyrillic-400.woff2"] -> that name.
    """
    bad = []
    for name in names:
        base = PurePosixPath(name).name.lower()
        if not base.endswith(FONT_SUFFIXES):
            continue
        if "-latin-" not in base or any(s in base for s in NON_LATIN_SUBSETS):
            bad.append(name)
    return bad


def check_wheel(
    wheel: Path,
    *,
    max_wheel_bytes: int = DEFAULT_MAX_WHEEL_BYTES,
    max_spa_bytes: int = DEFAULT_MAX_SPA_BYTES,
) -> list[Check]:
    """Why: one place for every rule the ``package`` job enforces (X-4).
    What: opens ``wheel`` and returns one :class:`Check` per rule.
    Test: tests/test_check_wheel.py builds synthetic wheels that pass and that
    break each rule in turn.
    """
    with zipfile.ZipFile(wheel) as zf:
        infos = zf.infolist()
    names = [i.filename for i in infos if not i.is_dir()]
    present = set(names)
    wheel_bytes = wheel.stat().st_size
    static = [i for i in infos if i.filename.startswith(STATIC_PREFIX) and not i.is_dir()]
    spa_bytes = sum(i.file_size for i in static)
    js = [n for n in names if n.startswith(f"{STATIC_PREFIX}assets/") and n.endswith(".js")]
    missing = [e for e in REQUIRED_ENTRIES if e not in present]
    node_modules = [n for n in names if "node_modules" in PurePosixPath(n).parts]
    maps = [n for n in names if n.endswith(".map")]
    state_dirs = [n for n in names if ".open-maestro" in PurePosixPath(n).parts]
    fonts = _font_problems([n for n in names if n.startswith(STATIC_PREFIX)])

    def listing(items: list[str]) -> str:
        return ", ".join(items[:5]) + (f" (+{len(items) - 5} more)" if len(items) > 5 else "")

    return [
        Check(
            "wheel size",
            wheel_bytes <= max_wheel_bytes,
            f"{_human(wheel_bytes)}, limit {_human(max_wheel_bytes)}",
        ),
        Check(
            "SPA size",
            spa_bytes <= max_spa_bytes,
            f"{len(static)} files, {_human(spa_bytes)} uncompressed, limit {_human(max_spa_bytes)}",
        ),
        Check(
            "required entries",
            not missing,
            "all present" if not missing else f"missing {listing(missing)}",
        ),
        Check(
            "SPA bundle",
            bool(js),
            f"{len(js)} JS file(s) under {STATIC_PREFIX}assets/" if js else "no JS bundle",
        ),
        Check("no node_modules", not node_modules, listing(node_modules) or "none"),
        Check("no source maps", not maps, listing(maps) or "none"),
        Check("no .open-maestro state dir", not state_dirs, listing(state_dirs) or "none"),
        Check("Latin-only fonts", not fonts, listing(fonts) or "ok"),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    """Why: the CI entry point; prints every check so a failure is readable.
    What: checks each wheel given; exit 0 if all pass, 1 otherwise, 2 for a
    path that is not a readable wheel.
    Test: main([good]) == 0; main([bad]) == 1; main([missing]) == 2.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("wheels", nargs="+", type=Path, help="wheel file(s) to check")
    parser.add_argument("--max-wheel-bytes", type=int, default=DEFAULT_MAX_WHEEL_BYTES)
    parser.add_argument("--max-spa-bytes", type=int, default=DEFAULT_MAX_SPA_BYTES)
    args = parser.parse_args(argv)
    failed = False
    unreadable = False
    for wheel in args.wheels:
        if not wheel.is_file() or not zipfile.is_zipfile(wheel):
            print(f"check_wheel: {wheel} is not a wheel file", file=sys.stderr)
            unreadable = True
            continue
        print(f"check_wheel: {wheel.name}")
        checks = check_wheel(
            wheel, max_wheel_bytes=args.max_wheel_bytes, max_spa_bytes=args.max_spa_bytes
        )
        for check in checks:
            print(f"  {check}")
        failed = failed or not all(c.ok for c in checks)
    print("check_wheel: FAILED" if failed or unreadable else "check_wheel: all checks passed")
    if unreadable:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
