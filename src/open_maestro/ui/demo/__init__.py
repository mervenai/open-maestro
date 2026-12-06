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
- makes the copy a git repo with one baseline commit (DN-e2-11, e2 B4.1,
  :func:`_git_baseline`): the design-blueprint runs' seeded outputs
  (``GENERATED_ARTIFACTS``) stay uncommitted, ``.open-maestro/`` ignores
  itself, and every completed seeded run records the baseline as its
  ``git_head``, so guided-demo step 9's artifact diff (and "Diff since this
  run") is real. Without ``git`` the demo runs without a baseline and the
  Artifacts view shows its non-git notice;
- points ``HOME`` (and ``USERPROFILE``) at ``<tmp>/home``, so the project
  registry (which lists the demo as "Acme Claims Portal (demo)"), the console
  record, sessions and latency/quota files land in the sandbox, never in the
  real ``~/.open-maestro``;
- sets ``OPEN_MAESTRO_SCRIPT`` to the packaged script,
  ``MAESTRO_CRITIC_GATE=off`` and ``MAESTRO_DEEP_REVIEW=off`` (with a git repo
  the auto deep review would see the new blueprint), and changes into the project (the scripted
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
import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from open_maestro.milestones.safe_git import base_env
from open_maestro.project_state import ensure_state_gitignore
from open_maestro.runtime.scripted import RUNTIME_NAME, SCRIPT_ENV
from open_maestro.timeutil import NaiveAs, parse_stored

logger = logging.getLogger(__name__)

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
DEEP_REVIEW_ENV = "MAESTRO_DEEP_REVIEW"
#: The baseline commit's identity and message (never the user's git config).
GIT_NAME = "Maestro demo"
GIT_EMAIL = "demo@open-maestro.local"
BASELINE_MESSAGE = "chore: demo baseline"
#: Written by the seeded design-blueprint runs (design-003, design-004): left
#: out of the baseline, so the milestone's diff has changes before step 4.
GENERATED_ARTIFACTS = ("docs/template-spec.md", "docs/jira-stories.csv")
GIT_TIMEOUT_S = 30.0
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


def _shift(value: Any, delta: timedelta, naive_as: NaiveAs) -> Any:
    """Why: MAE-253: a naive value moved as if it were UTC was shown hours off
    in any other zone.
    What: ``value`` moved by ``delta`` in its own format (date-only, naive ISO,
    ISO with ``Z`` or an offset, or a YAML date/datetime). A naive value is read
    per ``naive_as`` (DN-e2.1-3: local, except run records) and written back in
    that frame, so it names the moved instant; a date moves by whole days
    (``delta.days``, as before), so a DST change never shifts it; ``Z`` and
    offset values keep their form. Anything unparsable is returned unchanged.
    Test: tests/test_demo_mode.py::test_shift_moves_naive_values_as_local_time."""
    days = timedelta(days=delta.days)
    if isinstance(value, date) and not isinstance(value, datetime):
        return value + days
    if isinstance(value, str) and len(value) == 10:  # date only
        try:
            return (date.fromisoformat(value) + days).isoformat()
        except ValueError:
            return value
    parsed = parse_stored(value, naive_as)
    if parsed is None:
        return value
    moved = parsed + delta
    frame = moved.astimezone() if naive_as == "local" else moved
    if isinstance(value, datetime):
        return moved if value.tzinfo else frame.replace(tzinfo=None)
    if value.endswith("Z"):
        return moved.isoformat().replace("+00:00", "Z")
    zone = datetime.fromisoformat(value).tzinfo
    return (frame.replace(tzinfo=None) if zone is None else moved.astimezone(zone)).isoformat()


def _shift_tree(node: Any, delta: timedelta, naive_as: NaiveAs) -> Any:
    if isinstance(node, dict):
        return {
            k: _shift(v, delta, naive_as) if k in TIME_KEYS else _shift_tree(v, delta, naive_as)
            for k, v in node.items()
        }
    if isinstance(node, list):
        return [_shift_tree(item, delta, naive_as) for item in node]
    return node


_NO_TIMESTAMPS = frozenset({"playbook.yaml", "capabilities.yaml"})


def _rebase_history(state: Path, now: datetime, git_head: str | None = None) -> None:
    """Why: a fixed fixture date goes stale, and a "future" past run would list
    above the demo's own runs (records sort by ``started``).
    What: shifts every timestamp in the state YAML files and the review
    ledgers (``gates/*.json`` ``at``) by one offset so the newest run record
    ends ``NEWEST_RUN_AGE`` before ``now``; with ``git_head``, every completed
    run record gets it (the artifact diff's base, DN-e2-6).
    Test: tests/test_demo_mode.py::test_copy_fixture_rebases_history_to_now,
    ::test_seeded_completed_runs_carry_the_baseline_head.
    """
    # The playbook and the capability override (e3 Admin) hold no timestamps;
    # keep them byte-identical (comments too).
    files = sorted(p for p in state.rglob("*.yaml") if p.name not in _NO_TIMESTAMPS)
    docs = {path: yaml.safe_load(path.read_text(encoding="utf-8")) for path in files}
    ends = [
        parse_stored(doc.get("ended") or doc.get("started"), naive_as="utc")
        for path, doc in docs.items()
        if path.parent.name == "runs" and isinstance(doc, dict)
    ]
    newest = max((end for end in ends if end is not None), default=None)
    if newest is None:
        return
    delta = (now - NEWEST_RUN_AGE) - newest
    for path, doc in docs.items():
        is_run = path.parent.name == "runs"
        if git_head and is_run and doc.get("status") == "completed":
            doc["git_head"] = git_head
        # DN-e2.1-3: a naive time is UTC in a run record, local everywhere else.
        moved = _shift_tree(doc, delta, "utc" if is_run else "local")
        path.write_text(
            yaml.safe_dump(moved, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    # Review-ledger times move too, so a past run and the reviews after it keep
    # their order (the gates view's ``current``, e2 B1.3). Same layout as
    # ``GateLedger._append`` writes.
    for path in sorted((state / "gates").glob("*.json")):
        records = json.loads(path.read_text(encoding="utf-8"))
        moved = _shift_tree(records, delta, "local")
        path.write_text(json.dumps(moved, indent=1), encoding="utf-8")


def _git_baseline(root: Path) -> str | None:
    """Why: DN-e2-11 (3): step 9 needs a commit to diff against; a demo-only
    baseline is the smallest change that makes the real diff path work.
    What: ``git init`` + one commit of everything but ``GENERATED_ARTIFACTS``
    (``.open-maestro/`` ignores itself) by the demo identity, isolated from
    the user's git: no inherited ``GIT_*``, no global or system config, an
    empty template dir, no hooks, no signing. Returns the commit sha, or None
    (logged; no ``.git`` left) when git is missing or fails.
    Test: tests/test_demo_mode.py::test_copy_fixture_commits_a_git_baseline,
    ::test_git_baseline_ignores_the_users_git_config, ::test_no_git_demo_still_works.
    """
    git = shutil.which("git")
    if git is None:
        logger.warning("Demo: git not found; the artifact diff (step 9) shows its notice")
        return None
    env = {
        **base_env(),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": GIT_NAME,
        "GIT_AUTHOR_EMAIL": GIT_EMAIL,
        "GIT_COMMITTER_NAME": GIT_NAME,
        "GIT_COMMITTER_EMAIL": GIT_EMAIL,
    }
    # os.devnull is NUL on Windows, which git also accepts as "no file".
    flags = ["-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgsign=false"]
    flags += ["-c", f"core.excludesFile={os.devnull}", "-c", f"core.attributesFile={os.devnull}"]
    flags += ["-c", "init.defaultBranch=main", "-C", str(root)]

    def run(*args: str) -> str:
        done = subprocess.run(
            [git, *flags, *args],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=GIT_TIMEOUT_S,
        )
        return done.stdout.strip()

    try:
        with tempfile.TemporaryDirectory(prefix="maestro-demo-git-") as template:
            # An empty XDG_CONFIG_HOME: git reads <it>/git/{ignore,attributes}
            # regardless of GIT_CONFIG_GLOBAL.
            env["XDG_CONFIG_HOME"] = template
            run("init", "-q", f"--template={template}")
            run("add", "-A")
            run("rm", "-q", "--cached", "--ignore-unmatch", "--", *GENERATED_ARTIFACTS)
            run("commit", "-q", "--no-verify", "-m", BASELINE_MESSAGE)
            return run("rev-parse", "HEAD")
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Demo: no git baseline (%s); the artifact diff shows its notice", exc)
        shutil.rmtree(root / ".git", ignore_errors=True)
        return None


def copy_fixture(dest_parent: Path, *, now: datetime | None = None) -> Path:
    """Why: the packaged fixture must never be written to (it may be read-only
    in an installed wheel), and its state directory is stored under another name.
    What: copies the fixture to ``dest_parent/acme-claims-portal``, renames
    ``dot-open-maestro`` to ``.open-maestro``, writes its self-ignoring
    ``.gitignore``, commits the git baseline (:func:`_git_baseline`) and
    rebases its history to ``now`` (default: the current time), stamping the
    baseline on the completed runs; returns the project root.
    Test: the copy has ``.open-maestro/milestones.yaml``; the package tree is unchanged.
    """
    root = dest_parent / PROJECT_DIR_NAME
    shutil.copytree(FIXTURE_DIR, root)
    state = root / STATE_DIR
    (root / FIXTURE_STATE_DIR).rename(state)
    ensure_state_gitignore(state)
    _rebase_history(state, now or datetime.now(UTC), _git_baseline(root))
    return root


def _force_demo_flags(args: argparse.Namespace) -> None:
    """Why: a demo must not sync sources, open memory, route with an LLM,
    pick a paid runtime (build plan C2) or load the operator's ``--mcp-config``
    (the first MCP candidate, ``mcp/config.py``; e3 Admin › MCP).
    What: sets the parsed flags the console bootstrap reads.
    Test: after the call, args.runtime == "scripted", args.skip_sync is True
    and args.mcp_config is None."""
    args.runtime = RUNTIME_NAME
    args.mcp_config = None
    args.skip_sync = True
    args.no_memory = True
    args.no_llm_route = True
    args.search = False


@contextmanager
def _patched_env(values: dict[str, str | None]) -> Iterator[None]:
    """What: sets each variable (``None`` unsets it) and restores them all on exit."""
    saved = {key: os.environ.get(key) for key in values}
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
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
        env: dict[str, str | None] = {
            "HOME": str(home),
            "USERPROFILE": str(home),
            SCRIPT_ENV: str(SCRIPT_PATH),
            CRITIC_GATE_ENV: "off",
            DEEP_REVIEW_ENV: "off",
            # The operator's own MCP config must not reach the demo's Admin › MCP
            # tab: this variable is read before the project file (mcp/config.py).
            "OPEN_MAESTRO_MCP_CONFIG": str(project.root / STATE_DIR / "mcp.json"),
            # Nor its model overrides (read before the project file,
            # config/capabilities.py): only the demo's own capabilities.yaml.
            "OPEN_MAESTRO_CAPABILITIES": None,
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
