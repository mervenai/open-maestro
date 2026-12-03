"""Demo mode: ``maestro --ui --demo`` (MAE-130, design §9, build plan DN-10/DN-11).

The console serves a throw-away copy of the packaged "Acme Claims Portal"
fixture and replays ``script.yaml`` through the scripted runtime: no model is
called, no tokens are spent, and nothing outside the temporary directory is
written.

:func:`prepare_demo_project` is a context manager. On entry it:

- copies ``fixture-project/`` to ``<tmp>/acme-claims-portal`` and renames the
  state directory ``dot-open-maestro`` to ``.open-maestro`` (DN-10: the root
  ``.gitignore`` ignores ``.open-maestro/`` at any depth, so a literal one would
  be neither committed nor packaged), then writes the self-ignoring
  ``.open-maestro/.gitignore``;
- rebases the fixture's history: every timestamp in the state files moves by
  one offset so that the newest past run ended 10 minutes ago (the preview's
  "Today 09:41"), keeping the spacing between runs; demo runs then list first;
- points ``HOME`` (and ``USERPROFILE``) at ``<tmp>/home``, so the project
  registry (which lists the demo as "Acme Claims Portal (demo)"), the console
  record, sessions and latency/quota files land in the sandbox, never in the
  real ``~/.open-maestro``;
- sets ``OPEN_MAESTRO_SCRIPT`` to the packaged script and
  ``MAESTRO_CRITIC_GATE=off``, and changes into the project (the scripted
  runtime writes relative to the current directory);
- forces the parsed CLI flags: ``runtime=scripted``, ``skip_sync``,
  ``no_memory``, ``no_llm_route`` and no ``search``. ``RunManager`` also pins
  every demo turn to the scripted runtime with chain and swarm off, whatever the
  request body says (``ui/runs.py``).

The fixture also ships ``gates/<sha>.json`` deep-review ledgers for the final
bytes of the design blueprint's gated docs (the ``rulings`` turn's blueprint,
the contract and the spec), so guided-demo step 10 marks the milestone complete
without Force, and a project ``playbook.yaml`` (the bundled one plus design-001
``inputs``) so the Launch form shows the remembered answers. The past design-003
run carries one artifact-critic WARN gate with an ``acknowledged`` decision
(e2 B1.3), so Run detail shows a recorded decision before any demo turn runs.
``reviews/<doc-stem>-<sha>/{blind-reader,fidelity}.md`` hold persona reports
for the blueprint's and the contract's ledgers (``RESULT`` lines match their
counts; quote-context stays skipped), so guided-demo step 8 opens real report
text on the Gates & Review screen (DN-e2-11, e2 B2).

On exit it restores the working directory and the environment and deletes the
temporary directory.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from open_maestro.project_state import ensure_state_gitignore
from open_maestro.runtime.scripted import RUNTIME_NAME, SCRIPT_ENV

DEMO_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = DEMO_DIR / "fixture-project"
SCRIPT_PATH = DEMO_DIR / "script.yaml"
#: The fixture's state directory as stored in the package (DN-10).
FIXTURE_STATE_DIR = "dot-open-maestro"
STATE_DIR = ".open-maestro"
PROJECT_DIR_NAME = "acme-claims-portal"
#: Also the fixture plan's ``project_name``, so the Projects picker shows it.
DEMO_PROJECT_NAME = "Acme Claims Portal (demo)"
CRITIC_GATE_ENV = "MAESTRO_CRITIC_GATE"
#: State-file keys holding timestamps (run records, prompt history, the plan).
TIME_KEYS = frozenset(
    {
        "started",
        "ended",
        "last_run_at",
        "started_at",
        "completed_at",
        "created_at",
        "resolved_at",
        "last_updated",
        # A critic gate decision's time (e2 B1.3: the design-003 run's acknowledged WARN).
        "at",
    }
)
#: How long before the demo starts the newest fixture run ended.
NEWEST_RUN_AGE = timedelta(minutes=10)


@dataclass(frozen=True)
class DemoProject:
    """Why: the launcher serves ``root``; tests check the sandbox.
    What: ``base`` is the temporary directory (removed on exit), ``root`` the
    project copy inside it and ``home`` the sandbox HOME.
    Test: inside prepare_demo_project, root and home are under base.
    """

    base: Path
    root: Path
    home: Path


def _parse_time(value: Any) -> datetime | None:
    """Why/What: a state-file timestamp as an aware UTC datetime (naive and
    date-only values read as UTC), or None for anything else.
    Test: "2026-11-30T09:41:00Z" and "2026-11-30" parse; "soon" -> None."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _shift(value: Any, delta: timedelta) -> Any:
    """Why/What: ``value`` moved by ``delta`` in its own format (date-only,
    naive ISO, or ISO with ``Z``); anything unparsable is returned unchanged.
    Test: _shift("2026-11-30", 1 day) == "2026-12-01"."""
    parsed = _parse_time(value)
    if parsed is None:
        return value
    moved = parsed + delta
    if isinstance(value, datetime):
        return moved if value.tzinfo else moved.replace(tzinfo=None)
    if isinstance(value, date):
        return moved.date()
    if len(value) == 10:  # date only
        return str(moved.date().isoformat())
    if value.endswith("Z"):
        return moved.isoformat().replace("+00:00", "Z")
    if datetime.fromisoformat(value).tzinfo is None:
        return moved.replace(tzinfo=None).isoformat()
    return moved.isoformat()


def _shift_tree(node: Any, delta: timedelta) -> Any:
    if isinstance(node, dict):
        return {
            k: _shift(v, delta) if k in TIME_KEYS else _shift_tree(v, delta)
            for k, v in node.items()
        }
    if isinstance(node, list):
        return [_shift_tree(item, delta) for item in node]
    return node


def _rebase_history(state: Path, now: datetime) -> None:
    """Why: a fixed fixture date goes stale, and a "future" past run would list
    above the demo's own runs (records sort by ``started``).
    What: shifts every timestamp in the state YAML files and the review
    ledgers (``gates/*.json`` ``at``) by one offset so the newest run record
    ends ``NEWEST_RUN_AGE`` before ``now``.
    Test: tests/test_demo_mode.py::test_copy_fixture_rebases_history_to_now.
    """
    # The playbook holds no timestamps; keep it byte-identical (comments too).
    files = sorted(p for p in state.rglob("*.yaml") if p.name != "playbook.yaml")
    docs = {path: yaml.safe_load(path.read_text(encoding="utf-8")) for path in files}
    ends = [
        _parse_time(doc.get("ended") or doc.get("started"))
        for path, doc in docs.items()
        if path.parent.name == "runs" and isinstance(doc, dict)
    ]
    newest = max((end for end in ends if end is not None), default=None)
    if newest is None:
        return
    delta = (now - NEWEST_RUN_AGE) - newest
    for path, doc in docs.items():
        path.write_text(
            yaml.safe_dump(_shift_tree(doc, delta), sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    # Review-ledger times move too, so a past run and the reviews after it keep
    # their order (the gates view's ``current``, e2 B1.3). Same layout as
    # ``GateLedger._append`` writes.
    for path in sorted((state / "gates").glob("*.json")):
        records = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(_shift_tree(records, delta), indent=1), encoding="utf-8")


def copy_fixture(dest_parent: Path, *, now: datetime | None = None) -> Path:
    """Why: the packaged fixture must never be written to (it may be read-only
    in an installed wheel), and its state directory is stored under another name.
    What: copies the fixture to ``dest_parent/acme-claims-portal``, renames
    ``dot-open-maestro`` to ``.open-maestro``, writes its self-ignoring
    ``.gitignore`` and rebases its history to ``now`` (default: the current
    time); returns the project root.
    Test: the copy has ``.open-maestro/milestones.yaml``; the package tree is unchanged.
    """
    root = dest_parent / PROJECT_DIR_NAME
    shutil.copytree(FIXTURE_DIR, root)
    state = root / STATE_DIR
    (root / FIXTURE_STATE_DIR).rename(state)
    ensure_state_gitignore(state)
    _rebase_history(state, now or datetime.now(UTC))
    return root


def _force_demo_flags(args: argparse.Namespace) -> None:
    """Why: a demo must not sync sources, open memory, route with an LLM or
    pick a paid runtime (build plan C2).
    What: sets the parsed flags the console bootstrap reads.
    Test: after the call, args.runtime == "scripted" and args.skip_sync is True."""
    args.runtime = RUNTIME_NAME
    args.skip_sync = True
    args.no_memory = True
    args.no_llm_route = True
    args.search = False


@contextmanager
def _patched_env(values: dict[str, str]) -> Iterator[None]:
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


@contextmanager
def prepare_demo_project(args: argparse.Namespace) -> Iterator[DemoProject]:
    """Why: ``--ui --demo`` serves a disposable, offline copy of the fixture.
    What: see the module docstring; yields the :class:`DemoProject`.
    Test: tests/test_demo_mode.py::test_prepare_demo_project_sandboxes_and_cleans_up.
    """
    base = Path(tempfile.mkdtemp(prefix="maestro-demo-")).resolve()
    cwd = Path.cwd()
    try:
        home = base / "home"
        home.mkdir()
        project = DemoProject(base=base, root=copy_fixture(base), home=home)
        env = {
            "HOME": str(home),
            "USERPROFILE": str(home),
            SCRIPT_ENV: str(SCRIPT_PATH),
            CRITIC_GATE_ENV: "off",
        }
        with _patched_env(env):
            _force_demo_flags(args)
            os.chdir(project.root)
            try:
                yield project
            finally:
                os.chdir(cwd)
    finally:
        shutil.rmtree(base, ignore_errors=True)
