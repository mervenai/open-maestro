"""Minimal CLI for Open Maestro."""

from __future__ import annotations

import argparse
import asyncio
import functools
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING

import open_maestro
from open_maestro.agents.loader import AgentLoader
from open_maestro.classifier import (
    ClassificationError,
    ClassifierSettingsError,
    classify_paths,
    format_classifier_settings,
    load_classifier_settings,
    save_classifier_settings,
    update_classifier_settings,
)
from open_maestro.config.capabilities import (
    CodingStrength,
    CostLevel,
    LatencyHint,
    ReasoningLevel,
    TaskProfiler,
)
from open_maestro.context.budget import ContextBudget
from open_maestro.dashboard_server import serve_remote_dashboard
from open_maestro.demo_readiness import (
    check_demo_readiness,
    waive_demo_readiness,
)
from open_maestro.events.bus import EventBus
from open_maestro.events.stream import StreamingHandler
from open_maestro.interactive import run_interactive
from open_maestro.mcp.config import load_mcp_config
from open_maestro.memory import create_memory_client
from open_maestro.milestones import (
    DashboardPublisher,
    MervenSyncError,
    MilestoneStore,
    SupabaseDashboardPublisher,
    export_dashboard_html,
    export_dashboard_json,
    export_dashboard_markdown,
    serve_dashboard,
    sync_from_merven,
)
from open_maestro.milestones.discovery import discover_milestones, format_discovery_report
from open_maestro.monitor.live import Monitor
from open_maestro.orchestrator.critic import snapshot_head
from open_maestro.orchestrator.gate_hook import fail_closed_hook
from open_maestro.orchestrator.pm import ProjectManager
from open_maestro.orchestrator.router import LLMTaskRouter
from open_maestro.project_config import (
    ProjectConfigError,
    format_project_config,
    load_project_config,
    save_project_config,
)
from open_maestro.runtime.base import AgentConfig
from open_maestro.runtime.factory import (
    create_runtime,
    list_runtimes,
    runtime_for_model,
    select_runtime_for_task,
)
from open_maestro.search.vector_client import VectorSearchClient
from open_maestro.session.store import SessionStore
from open_maestro.sources.config import SourceRegistry, default_source_name, sync_registry
from open_maestro.sources.sync import GitSource
from open_maestro.turns.context import bound_run_id, new_run_id
from open_maestro.turns.critic_gates import (
    CRITIC_BLOCKING_ENV,
    CRITIC_GATE_ENV,
    critic_blocking_from_env,
)
from open_maestro.turns.lock import RunLock, RunLockHeld
from open_maestro.turns.models import TurnOutcome
from open_maestro.turns.records import RunRecord, RunRecorder, RunRecordStore, RunStatus
from open_maestro.ui.launch import (  # no FastAPI import (MAE-131)
    LOOPBACK_HOSTS,
    PUBLIC_ORIGIN_ENV,
    parse_public_origin,
)
from open_maestro.verification import (
    DEFAULT_LEDGER_PATH,
    LedgerError,
    load_ledger,
    validate_ledger,
)

if TYPE_CHECKING:
    from open_maestro.review.blueprint import DeepReviewResult

logger = logging.getLogger(__name__)


def _register_project(root: Path) -> None:
    """Why: the console's project picker should list projects used from the CLI (DN-15).
    What: best-effort registry upsert, only if ``root`` has a milestone plan; never raises.
    Test: tests/test_project_registry.py (one-shot) and tests/test_project_init.py (discover).
    """
    try:
        from open_maestro.ui.registry import register_cwd_if_initialized

        register_cwd_if_initialized(root)
    except Exception:
        logger.debug("project registration skipped", exc_info=True)


def _resolve_agent_tiers(explicit: Path | None) -> tuple[Path | None, Path | None, Path]:
    """Return (project_dir, user_dir, bundled_dir) for tiered agent loading."""
    project_dir = explicit or (Path.cwd() / ".open-maestro" / "agents")
    user_dir = Path.home() / ".open-maestro" / "agents"
    # Installed wheel layout: open_maestro/_bundled_agents/
    bundled_dir = (Path(__file__).resolve().parent / "_bundled_agents").resolve()
    if not bundled_dir.exists():
        # Development layout: project-root/agents/
        bundled_dir = (Path(__file__).resolve().parent.parent.parent / "agents").resolve()

    if explicit is None and not project_dir.exists():
        project_dir = None
    if not user_dir.exists():
        user_dir = None

    return project_dir, user_dir, bundled_dir


def _public_origin_arg(value: str) -> str:
    """Why: an origin the guard cannot match exactly would lock every visitor out
    (h1 DN-h1.2). What: the canonical origin, or an argparse error (exit 2)
    "invalid public origin ...". Test: tests/test_ui_public_origin.py."""
    try:
        return parse_public_origin(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _positive_int_arg(value: str) -> int:
    """What: ``value`` as an int >= 1, else an argparse error (exit 2).
    Test: tests/test_ui_idle_exit.py (0, -1 and "x" exit 2)."""
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError(f"expected a positive whole number, got {value!r}")
    return int(value)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="maestro",
        description="Vendor-agnostic multi-agent orchestration.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {open_maestro.__version__}",
    )
    parser.add_argument(
        "--runtime",
        choices=list(list_runtimes().keys()),
        help="Runtime backend (default: auto-detect)",
    )
    parser.add_argument(
        "--agents-dir",
        type=Path,
        default=None,
        help=(
            "Project agent directory "
            "(default: ./.open-maestro/agents, then ~/.open-maestro/agents, then bundled agents)"
        ),
    )
    parser.add_argument(
        "--skills-dir",
        type=Path,
        default=None,
        help=(
            "Project skills directory "
            "(default: ./.open-maestro/skills, then ~/.open-maestro/skills, then bundled skills)"
        ),
    )
    parser.add_argument(
        "--agent",
        help="Specific agent to use (default: auto-select)",
    )
    parser.add_argument(
        "--search",
        action="store_true",
        help="Run semantic code search before delegating",
    )
    parser.add_argument(
        "--memory",
        action="store_true",
        help="Recall project memory before delegating",
    )
    parser.add_argument(
        "--no-memory",
        dest="no_memory",
        action="store_true",
        help="Disable project memory (interactive mode uses memory by default)",
    )
    parser.add_argument(
        "--model",
        help="Override model alias for this task",
    )
    parser.add_argument(
        "--base-url",
        dest="base_url",
        help="OpenAI-compatible API base URL (e.g. http://localhost:11434/v1)",
    )
    parser.add_argument(
        "--api-key",
        dest="api_key",
        help="API key for the selected runtime (OpenAI, DashScope, etc.)",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Prefer low-latency, low-cost models",
    )
    parser.add_argument(
        "--reasoning",
        action="store_true",
        help="Request deep reasoning / architectural analysis",
    )
    parser.add_argument(
        "--vision",
        action="store_true",
        help="Task requires vision/multimodal capability",
    )
    parser.add_argument(
        "--coding-strength",
        choices=["low", "medium", "high"],
        help="Required coding strength (default: inferred from prompt)",
    )
    parser.add_argument(
        "--context-tokens",
        type=int,
        help="Estimated context size in tokens",
    )
    parser.add_argument(
        "--max-context-tokens",
        type=int,
        default=None,
        help="Maximum context window in tokens (default: 200000)",
    )
    parser.add_argument(
        "--warning-threshold",
        type=float,
        default=None,
        help="Context usage ratio that triggers a warning (default: 0.70)",
    )
    parser.add_argument(
        "--critical-threshold",
        type=float,
        default=None,
        help="Context usage ratio that triggers a critical/resume log (default: 0.90)",
    )
    parser.add_argument(
        "--cost-preference",
        choices=["low", "medium", "high"],
        help="Cost preference (default: inferred from prompt)",
    )
    parser.add_argument(
        "--latency-preference",
        choices=["low", "medium", "high"],
        help="Latency preference (default: inferred from prompt)",
    )
    parser.add_argument(
        "--prefer-local",
        action="store_true",
        help="Prefer local/self-hosted models (Ollama, vLLM, etc.)",
    )
    parser.add_argument(
        "--no-critic-gate",
        action="store_true",
        help="Disable the automatic code-critic review pass after implementation turns",
    )
    parser.add_argument(
        "--critic-blocking",
        action="store_true",
        help=(
            "Stop a chain at a code-critic BLOCK between steps: the console asks to approve "
            "or reject; the REPL and one-shot CLI stop the chain without prompting "
            "(exported as MAESTRO_CRITIC_BLOCKING=1; not with --no-critic-gate)"
        ),
    )
    parser.add_argument(
        "--ask-escalate",
        action="store_true",
        help=(
            "In interactive mode, ask for permission before falling back to a frontier "
            "(cloud) model when no capable local model is available"
        ),
    )
    parser.add_argument(
        "--latency-tolerance",
        type=float,
        default=1.2,
        help="Max latency ratio vs. the fastest model when picking the cheapest (default: 1.2)",
    )
    parser.add_argument(
        "--max-cost-level",
        choices=["low", "medium", "high"],
        default=None,
        help="Exclude models more expensive than this cost level",
    )
    parser.add_argument(
        "--list-runtimes",
        action="store_true",
        help="List available runtimes and exit",
    )
    parser.add_argument(
        "--discover-milestones",
        action="store_true",
        help="Scan project artifacts and suggest milestone statuses",
    )
    parser.add_argument(
        "--verify-ledger",
        nargs="?",
        const=str(DEFAULT_LEDGER_PATH),
        default=None,
        metavar="PATH",
        help=(
            "Validate the intake/design verification ledger "
            f"(default: {DEFAULT_LEDGER_PATH}) and exit"
        ),
    )
    parser.add_argument(
        "--project-config",
        action="store_true",
        help="Print the resolved .open-maestro/project.yaml governance config and exit",
    )
    parser.add_argument(
        "--set-prototype-authority",
        choices=["binding", "vision"],
        default=None,
        metavar="AUTHORITY",
        help="Set prototype_authority (binding or vision) in .open-maestro/project.yaml and exit",
    )
    parser.add_argument(
        "--classifier-config",
        action="store_true",
        help=(
            "Print the resolved .open-maestro/classifier.yaml confidence-routing settings and exit"
        ),
    )
    parser.add_argument(
        "--route-high",
        type=float,
        default=None,
        metavar="F",
        help="With --classifier-config: set the pre-accept threshold in [0,1] (default 0.9)",
    )
    parser.add_argument(
        "--route-low",
        type=float,
        default=None,
        metavar="F",
        help="With --classifier-config: set the agent-adjudication floor in [0,1] (default 0.6)",
    )
    parser.add_argument(
        "--demo-readiness",
        default=None,
        metavar="EPIC_ID",
        help="Check smoke + UI-conformance readiness for a client demo and exit",
    )
    parser.add_argument(
        "--waive",
        default=None,
        metavar="REASON",
        help="With --demo-readiness: record an operator Pre-QA waiver and exit",
    )
    parser.add_argument(
        "--export-dashboard",
        choices=["json", "markdown", "html"],
        help="Export a client-facing milestone dashboard and exit",
    )
    parser.add_argument(
        "--serve-dashboard",
        action="store_true",
        help="Start a lightweight HTTP server for the milestone dashboard",
    )
    parser.add_argument(
        "--dashboard-port",
        type=int,
        default=8080,
        help="Port for --serve-dashboard (default: 8080)",
    )
    parser.add_argument(
        "--dashboard-host",
        default="127.0.0.1",
        help="Host for --serve-dashboard (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--serve-remote-dashboard",
        action="store_true",
        help="Start a standalone HTTP receiver for published dashboards (no Merven required)",
    )
    parser.add_argument(
        "--dashboard-data-dir",
        default=None,
        help=(
            "Directory for --serve-remote-dashboard snapshots (default: ./.open-maestro/dashboards)"
        ),
    )
    parser.add_argument(
        "--publish-dashboard",
        metavar="URL",
        help=(
            "Publish the dashboard JSON to a remote endpoint. "
            "For the standalone receiver use the receiver base URL, e.g. "
            "https://dashboards.example.com/maestro/dashboard. "
            "Use 'supabase' to publish to the Supabase/Lovable backend "
            "(requires MAESTRO_SUPABASE_URL and MAESTRO_SUPABASE_ANON_KEY; "
            "see docs/dashboard-infra-setup.md)"
        ),
    )
    parser.add_argument(
        "--sync-milestones",
        action="store_true",
        help=(
            "Fetch the canonical milestone plan from Merven and overwrite "
            ".open-maestro/milestones.yaml"
        ),
    )
    parser.add_argument(
        "--dashboard-api-key",
        help="API key for --publish-dashboard (or set MAESTRO_DASHBOARD_API_KEY)",
    )
    parser.add_argument(
        "--dashboard-project-token",
        help="Project token for --publish-dashboard (or set MAESTRO_DASHBOARD_PROJECT_TOKEN)",
    )
    parser.add_argument(
        "--mcp-serve",
        action="store_true",
        help=(
            "Serve the maestro MCP server over stdio (blocks). Agents edit "
            "milestone state through tools; see --mcp-init to wire it into a "
            "project's .mcp.json"
        ),
    )
    parser.add_argument(
        "--mcp-init",
        action="store_true",
        help="Add the maestro stdio server to the project's .mcp.json and exit",
    )
    parser.add_argument(
        "--ui",
        action="store_true",
        help=(
            "Start the local Operator Console (needs the [ui] extra) and open it "
            "in the browser; loopback only"
        ),
    )
    parser.add_argument(
        "--ui-port",
        type=int,
        default=None,
        metavar="PORT",
        help="Port for --ui (default 0: any free port)",
    )
    parser.add_argument(
        "--ui-host",
        choices=LOOPBACK_HOSTS,
        default=None,
        help="Loopback host for --ui (default 127.0.0.1); no remote binding",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="With --ui: print the console URL but do not open a browser",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help=(
            "With --ui: serve a temporary copy of the Acme Claims Portal demo project "
            "on the scripted runtime (no network, no tokens; removed on exit)"
        ),
    )
    parser.add_argument(
        "--ui-public-origin",
        type=_public_origin_arg,
        default=None,
        metavar="ORIGIN",
        help=(
            "With --ui --demo only: also accept this one https origin (the hosted "
            f"front door) and mark the session cookie Secure; env {PUBLIC_ORIGIN_ENV}"
        ),
    )
    parser.add_argument(
        "--ui-idle-exit",
        type=_positive_int_arg,
        default=None,
        metavar="MINUTES",
        help="With --ui: exit 0 after MINUTES without console activity (default: never)",
    )
    parser.add_argument(
        "--add-agent-source",
        metavar="URL",
        help="Add a Git source for agents and exit",
    )
    parser.add_argument(
        "--add-skill-source",
        metavar="URL",
        help="Add a Git source for skills and exit",
    )
    parser.add_argument(
        "--review",
        metavar="DOC",
        help=(
            "Run the adversarial review personas (blind-reader, fidelity, "
            "quote-context) against a design artifact and record the gate "
            "(profile 'deep-review', the same one /complete checks). "
            "quote-context needs a companion docs/blueprint*.md other than DOC; "
            "without one it is recorded as skipped, not failed. "
            "Exit 0 only if every persona that runs passes."
        ),
    )
    parser.add_argument(
        "--review-ui",
        metavar="MAP_DOC",
        help=(
            "Run the ui-conformance persona against a built-UI element map "
            "(docs/ui-conformance-<epic>.md) and its rendered screenshots "
            "(profile 'ui-conformance'; does not change doc gates)."
        ),
    )
    parser.add_argument(
        "--screenshots",
        nargs="*",
        default=None,
        metavar="PNG",
        help="Rendered screen screenshots for --review-ui",
    )
    parser.add_argument(
        "--dom-snapshot",
        default=None,
        metavar="PATH",
        help="DOM / accessibility snapshot for --review-ui",
    )
    parser.add_argument(
        "--prototype-frames",
        default=None,
        metavar="PATH",
        help="Prototype reference frame file/dir for --review-ui (else project.yaml)",
    )
    parser.add_argument(
        "--remove-agent-source",
        metavar="NAME",
        help="Remove an agent source by name and exit",
    )
    parser.add_argument(
        "--remove-skill-source",
        metavar="NAME",
        help="Remove a skill source by name and exit",
    )
    parser.add_argument(
        "--list-sources",
        action="store_true",
        help="List configured agent/skill sources and exit",
    )
    parser.add_argument(
        "--sync-sources",
        action="store_true",
        help="Force sync all Git sources before running",
    )
    parser.add_argument(
        "--skip-sync",
        action="store_true",
        help="Skip Git source syncing",
    )
    parser.add_argument(
        "--no-llm-route",
        action="store_true",
        help="Use keyword matching instead of LLM-based agent selection",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Plan the task but do not call the LLM",
    )
    parser.add_argument(
        "--show-plan",
        action="store_true",
        help="Print the selected agent, task profile, and resolved model without invoking an LLM",
    )
    parser.add_argument(
        "--chain",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Decompose the task into a multi-agent chain (research → engineer → QA, etc.). "
        "Interactive mode defaults to on; --no-chain disables it at startup.",
    )
    parser.add_argument(
        "--swarm",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Allow parallel swarm fan-out inside chain mode when the task has 3+ "
            "independent targets (default: on; --no-swarm disables)"
        ),
    )
    parser.add_argument(
        "--stream",
        action="store_true",
        help="Stream live events to stderr during execution",
    )
    parser.add_argument(
        "--stream-format",
        choices=["json", "text"],
        default="text",
        help="Event stream format (default: text)",
    )
    parser.add_argument(
        "--monitor",
        action="store_true",
        help="Show a live Rich activity monitor during execution",
    )
    parser.add_argument(
        "--permission-mode",
        choices=["allow", "auto", "yolo", "read-only"],
        help=(
            "Permission mode for mutating/destructive tools. Claude runtimes receive "
            "allow->acceptEdits, auto->auto, yolo->bypassPermissions, read-only->plan"
        ),
    )
    parser.add_argument(
        "--deny-dangerous",
        action="store_true",
        help="Deny destructive shell commands (e.g., rm -rf /, mkfs, dd to /dev)",
    )
    parser.add_argument(
        "--allowed-tools",
        type=lambda s: [v.strip() for v in s.split(",") if v.strip()],
        default=None,
        help="Comma-separated list of tools the agent is allowed to use",
    )
    parser.add_argument(
        "--block-tools",
        type=lambda s: [v.strip() for v in s.split(",") if v.strip()],
        default=None,
        help="Comma-separated list of tools to block",
    )
    parser.add_argument(
        "--max-turns",
        type=int,
        default=None,
        help="Maximum number of agent turns",
    )
    parser.add_argument(
        "--mcp-config",
        type=Path,
        default=None,
        help="Path to an MCP server configuration JSON file",
    )
    parser.add_argument(
        "--resume",
        nargs="?",
        const=None,
        default=False,
        metavar="SESSION_ID",
        help="Resume a previous session (omit ID to list recent sessions)",
    )
    parser.add_argument(
        "--fork",
        metavar="SESSION_ID",
        help="Fork a previous session",
    )
    parser.add_argument(
        "--session-dir",
        type=Path,
        default=None,
        help=(
            "Directory for session storage "
            "(default: .open-maestro/sessions, then ~/.open-maestro/sessions)"
        ),
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Start an interactive session and keep the project context loaded",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress INFO-level log output (warnings and errors still shown)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show DEBUG-level log output",
    )
    parser.add_argument(
        "prompt",
        nargs="*",
        help="Task prompt to delegate (use '--' before prompt text that starts with '-')",
    )
    return parser


def _review_pin(args: argparse.Namespace) -> tuple[str, str | None] | None:
    """Why: MAE-248: ``--review`` ignored ``--runtime``/``--model`` and the
    router seated personas wherever it liked.
    What: the review's ``(runtime, model | None)`` pin with the one-shot
    path's rule (a pinned model implies its runtime via ``runtime_for_model``);
    None when neither flag is set. Raises ValueError when a pinned model has
    no runtime, so the review fails closed instead of routing elsewhere.
    Test: tests/test_review_cli.py pin cases.
    """
    runtime = getattr(args, "runtime", None)
    model = getattr(args, "model", None)
    if runtime is None and model is None:
        return None
    if runtime is None:
        runtime = runtime_for_model(model)
        if runtime is None:
            raise ValueError(f"no runtime serves model {model!r}")
    return runtime, model


def _write_review_record(store: RunRecordStore, record: RunRecord, *, final: bool) -> None:
    """Why/What: open or finalize the review's run record; recording never
    breaks the review (a write failure is logged).
    Test: tests/test_review_cli.py::test_review_writes_a_run_record."""
    try:
        if final:
            store.finalize(record)
        else:
            store.open(record)
    except (OSError, ValueError) as exc:
        logger.warning("could not write review run record %s: %s", record.id, exc)


def _print_review_verdict(
    review: DeepReviewResult,
    doc: Path,
    project: Path,
    profile: str | None = None,
) -> int:
    """Why/What: print the register, errors and gate verdict of a finished
    review; 0 when the gate passes, 1 when it fails.
    Test: tests/test_review.py::test_review_command_reports_gate_pass."""
    from open_maestro.review import blueprint as review_blueprint
    from open_maestro.review.gate import PROFILES, GateLedger

    print(review.register_text())
    profile = profile or review_blueprint.GATE_PROFILE
    problems = GateLedger().for_project(project).check(doc, profile=profile)
    if review.errors:
        print("\nErrors:")
        for persona, err in review.errors.items():
            print(f"  - {persona}: {err}")
    if problems:
        print(f"\nGate: FAIL (profile {profile})")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(f"\nGate: PASS (profile {profile}: {', '.join(PROFILES[profile])})")
    for persona, reason in review.skipped.items():
        print(f"  - {persona}: skipped ({reason})")
    return 0


async def _run_review_command(args: argparse.Namespace) -> int:
    """`maestro --review <doc>` / `maestro --review-ui <map>`: run the gating
    personas and print the verdict.

    MAE-248: the personas are seated on the ``--runtime``/``--model`` pin when
    one is given; after the verdict one line reports each persona's seat and
    cost, and the review is recorded under ``.open-maestro/runs/`` (surface
    ``cli-review``) so the console's Runs list shows its spend.
    """
    from open_maestro.review import blueprint as review_blueprint
    from open_maestro.review import run_record as review_record
    from open_maestro.review.staging import StagingError
    from open_maestro.review.ui_screen import UI_PROFILE

    is_ui = bool(getattr(args, "review_ui", None))
    target = getattr(args, "review_ui", None) or args.review
    doc = Path(target).expanduser().resolve()
    if not doc.is_file():
        print(f"Review target not found: {doc}", file=sys.stderr)
        return 2
    try:
        pin = _review_pin(args)
    except ValueError as exc:
        print(f"Review not run: {exc}", file=sys.stderr)
        return 2
    project = Path.cwd()
    store = RunRecordStore(project)
    record = review_record.open_record(new_run_id(), target, pin, project)
    _write_review_record(store, record, final=False)
    try:
        if is_ui:
            from open_maestro.review.ui_screen import review_ui_conformance

            review = await review_ui_conformance(
                doc,
                project_path=project,
                screenshots=getattr(args, "screenshots", None) or (),
                dom_snapshot=getattr(args, "dom_snapshot", None),
                prototype_frames=getattr(args, "prototype_frames", None),
                pin=pin,
            )
            profile = UI_PROFILE
        else:
            review = await review_blueprint.deep_review(doc, project_path=project, pin=pin)
            profile = review_blueprint.GATE_PROFILE
    except StagingError as exc:  # MAE-158: the personas' staged copy
        record.status, record.error = RunStatus.FAILED, str(exc)
        _write_review_record(store, record, final=True)
        print(f"Review not run: {exc}", file=sys.stderr)
        return 2
    except BaseException as exc:
        cancelled = isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt))
        record.status = RunStatus.CANCELLED if cancelled else RunStatus.FAILED
        record.error = None if cancelled else str(exc)[:500]
        _write_review_record(store, record, final=True)
        raise
    rc = _print_review_verdict(review, doc, project, profile=profile)
    line = review_record.usage_line(review)
    if line:
        print(line)
    review_record.complete_record(record, review, gate_passed=rc == 0)
    _write_review_record(store, record, final=True)
    return rc


async def main_async() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    if args.waive is not None and not args.demo_readiness:
        parser.error("--waive requires --demo-readiness <epic_id>")
    if (args.route_high is not None or args.route_low is not None) and not args.classifier_config:
        parser.error("--route-high and --route-low require --classifier-config")
    if not args.ui and (args.no_browser or args.ui_port is not None or args.ui_host is not None):
        parser.error("--no-browser, --ui-port and --ui-host require --ui")
    if args.demo and not args.ui:
        parser.error("--demo requires --ui")
    if not args.ui and (args.ui_public_origin is not None or args.ui_idle_exit is not None):
        parser.error("--ui-public-origin and --ui-idle-exit require --ui")
    if args.ui_public_origin is not None and not args.demo:
        # h1 DN-h1.1: only the demo may be exposed; there is no override.
        parser.error("--ui-public-origin requires --demo: only the demo may be exposed")
    if args.ui:
        clashing = [
            flag
            for flag, on in (
                ("--mcp-serve", args.mcp_serve),
                ("--serve-dashboard", args.serve_dashboard),
                ("--serve-remote-dashboard", args.serve_remote_dashboard),
                ("--interactive", args.interactive),
            )
            if on
        ]
        if clashing:
            parser.error(f"--ui cannot be combined with {', '.join(clashing)}")

    if args.critic_blocking and args.no_critic_gate:
        parser.error("--critic-blocking cannot be combined with --no-critic-gate")
    # DN-e2-3: a console spawned from the switcher has a fixed argv and learns
    # --critic-blocking from the environment its parent exported. Only a
    # console: a one-shot ``maestro`` an agent runs inherits the variable too.
    if args.ui:
        args.critic_blocking = args.critic_blocking or critic_blocking_from_env()

    if args.verbose:
        log_level = logging.DEBUG
    elif args.quiet:
        log_level = logging.WARNING
    else:
        # Interactive mode is cleaner without INFO chatter.
        log_level = logging.INFO if not args.interactive else logging.WARNING
    logging.basicConfig(level=log_level, format="%(levelname)s: %(message)s")
    # httpx logs every request at INFO; that's too noisy for normal CLI use.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    # Make OpenAI-compatible endpoint credentials visible to availability checks
    # and runtime creation as early as possible.
    if args.base_url:
        os.environ["OPENAI_BASE_URL"] = args.base_url
    if args.api_key:
        os.environ["OPENAI_API_KEY"] = args.api_key
    if getattr(args, "no_critic_gate", False):
        os.environ[CRITIC_GATE_ENV] = "off"
    if args.critic_blocking:
        os.environ[CRITIC_BLOCKING_ENV] = "1"

    if args.list_runtimes:
        for name, available in list_runtimes().items():
            print(f"{name}: {'available' if available else 'not available'}")
        return 0

    if args.discover_milestones:
        print(format_discovery_report(discover_milestones(Path.cwd())))
        _register_project(Path.cwd())  # the plan exists now (MAE-119, DN-15)
        return 0

    if args.verify_ledger is not None:
        try:
            ledger = load_ledger(Path(args.verify_ledger))
        except LedgerError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        report = validate_ledger(Path.cwd(), ledger)
        print(report.format())
        return 0 if report.ok else 1

    if args.project_config or args.set_prototype_authority is not None:
        try:
            config = load_project_config(Path.cwd())
        except ProjectConfigError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if args.set_prototype_authority is not None:
            updated = config.model_copy(
                update={"prototype_authority": args.set_prototype_authority}
            )
            path = save_project_config(Path.cwd(), updated)
            print(f"Saved {path} (prototype_authority: {updated.prototype_authority})")
        else:
            print(format_project_config(Path.cwd(), config))
        return 0

    if args.classifier_config or args.route_high is not None or args.route_low is not None:
        try:
            settings = load_classifier_settings(Path.cwd())
            if args.route_high is not None or args.route_low is not None:
                updated = update_classifier_settings(
                    settings, route_high=args.route_high, route_low=args.route_low
                )
                path = save_classifier_settings(Path.cwd(), updated)
                print(
                    f"Saved {path} "
                    f"(route_high: {updated.route_high}, route_low: {updated.route_low})"
                )
            else:
                print(format_classifier_settings(Path.cwd(), settings))
        except ClassifierSettingsError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.demo_readiness is not None:
        try:
            if args.waive is not None:
                waive_demo_readiness(Path.cwd(), args.demo_readiness, args.waive)
            report = check_demo_readiness(Path.cwd(), args.demo_readiness)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        print(report.format(args.demo_readiness))
        if report.open_risks:
            print("Open verification risks: " + ", ".join(report.open_risks))
        return 0 if report.proceeds else 1

    if args.export_dashboard:
        store = MilestoneStore(Path.cwd())
        plan = store.load()
        if args.export_dashboard == "json":
            output = export_dashboard_json(plan)
        elif args.export_dashboard == "markdown":
            output = export_dashboard_markdown(plan)
        elif args.export_dashboard == "html":
            output = export_dashboard_html(plan)
        else:
            output = ""
        print(output)
        print(
            f"Exported {args.export_dashboard} dashboard ({len(output)} bytes) to stdout.",
            file=sys.stderr,
        )
        return 0

    if args.serve_dashboard:
        serve_dashboard(
            Path.cwd(),
            host=args.dashboard_host,
            port=args.dashboard_port,
            blocking=True,
        )
        return 0

    if args.serve_remote_dashboard:
        serve_remote_dashboard(
            data_dir=args.dashboard_data_dir,
            host=args.dashboard_host,
            port=args.dashboard_port,
            api_key=args.dashboard_api_key or os.environ.get("MAESTRO_DASHBOARD_API_KEY"),
            blocking=True,
        )
        return 0

    if args.sync_milestones:
        try:
            plan = sync_from_merven(Path.cwd())
            total_milestones = sum(len(e.milestones) for e in plan.epics)
            print(
                f"Synced milestone plan from Merven: {len(plan.epics)} epic(s), "
                f"{total_milestones} milestone(s)"
            )
            for epic in plan.epics:
                print(f"Epic: {epic.name}")
                for m in epic.milestones:
                    print(f"  [{m.status.value}] {epic.id}/{m.id}: {m.name}")
        except MervenSyncError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.mcp_serve:
        # Inside main_async's event loop: use the async entry point (the
        # blocking mcp.run() cannot nest inside a running loop).
        from open_maestro.mcp import MCPNotInstalledError

        try:
            from open_maestro.mcp.server import mcp as _mcp_server
        except MCPNotInstalledError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        await _mcp_server.run_stdio_async()
        return 0

    if args.mcp_init:
        from open_maestro.mcp.init_config import write_mcp_config

        try:
            report = write_mcp_config(Path.cwd())
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        state = "created" if report["created"] else "updated"
        print(f"{state} {report['path']}")
        print(f"servers: {', '.join(report['servers'])}")
        print(
            "Note: agents must trust this project folder for project-level MCP "
            "servers to load (in Kimi: run `kimi` here and choose 'Trust this "
            "folder')."
        )
        return 0

    if args.publish_dashboard:
        store = MilestoneStore(Path.cwd())
        plan = store.load()
        if args.publish_dashboard == "supabase":
            publisher = SupabaseDashboardPublisher()
            try:
                response = publisher.publish(
                    plan,
                    project_token=args.dashboard_project_token,
                    extra_metadata={"source": "maestro-cli"},
                )
                print("Dashboard published.")
                print(f"Public URL: {response['public_url']}")
            except Exception as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            return 0
        publisher = DashboardPublisher(
            api_key=args.dashboard_api_key,
            project_token=args.dashboard_project_token,
        )
        try:
            response = publisher.publish(
                plan,
                url=args.publish_dashboard,
                extra_metadata={"source": "maestro-cli"},
            )
            print("Dashboard published.")
            print(response)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.ui:
        # Console server on this event loop (DN-7); FastAPI is imported lazily.
        from open_maestro.ui.launch import UINotInstalledError, serve_ui

        try:
            return await serve_ui(args)
        except UINotInstalledError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        except OSError as exc:  # e.g. the requested --ui-port is in use
            print(f"Error: could not start the console: {exc}", file=sys.stderr)
            return 1

    if args.interactive:
        return await run_interactive(args)

    if args.review or args.review_ui:
        return await _run_review_command(args)

    source_registry = SourceRegistry.load()
    source_action = (
        args.add_agent_source
        or args.add_skill_source
        or args.remove_agent_source
        or args.remove_skill_source
        or args.list_sources
    )

    if add_url := args.add_agent_source or args.add_skill_source:
        kind = "agents" if args.add_agent_source else "skills"
        try:
            source = GitSource(name=default_source_name(add_url, kind), url=add_url, kind=kind)
            source_registry.add(source)
            source_registry.save()
        except ValueError as exc:  # a name that is not one segment; an unreadable file
            print(f"Cannot add {kind[:-1]} source: {exc}", file=sys.stderr)
            return 1
        print(f"Added {kind[:-1]} source: {add_url}")
        return 0

    if args.remove_agent_source:
        removed = source_registry.remove(args.remove_agent_source, "agents")
        if removed is None:
            print(f"Agent source '{args.remove_agent_source}' not found", file=sys.stderr)
            return 1
        source_registry.save()
        print(f"Removed agent source: {args.remove_agent_source}")
        return 0

    if args.remove_skill_source:
        removed = source_registry.remove(args.remove_skill_source, "skills")
        if removed is None:
            print(f"Skill source '{args.remove_skill_source}' not found", file=sys.stderr)
            return 1
        source_registry.save()
        print(f"Removed skill source: {args.remove_skill_source}")
        return 0

    if args.list_sources:
        print("Agent sources:")
        for source in source_registry.list("agents"):
            print(f"  {source.name}: {source.url} ({source.kind})")
        print("Skill sources:")
        for source in source_registry.list("skills"):
            print(f"  {source.name}: {source.url} ({source.kind})")
        return 0

    if source_action and not args.prompt:
        return 0

    prompt = " ".join(args.prompt).strip()
    if not prompt:
        parser.error("A prompt is required unless --list-runtimes is used")

    # Sync configured Git sources unless skipped.
    if not args.skip_sync:
        sync_registry(
            source_registry,
            force=args.sync_sources,
            warn=lambda msg: print(f"Warning: {msg}", file=sys.stderr),
        )

    session_base_dirs = [args.session_dir] if args.session_dir else None
    session_store = SessionStore(base_dirs=session_base_dirs)

    resume = args.resume is not False
    session_id: str | None = args.resume if isinstance(args.resume, str) else None
    fork = bool(args.fork)
    fork_session_id: str | None = args.fork

    if resume and fork:
        parser.error("Use either --resume or --fork, not both")

    if args.resume is None:
        # --resume was supplied with no ID: list recent sessions.
        for rec in session_store.list_recent():
            if hasattr(rec.updated_at, "strftime"):
                ts = rec.updated_at.strftime("%Y-%m-%d %H:%M")
            else:
                ts = str(rec.updated_at)
            print(f"{rec.session_id:24s} {ts}  {rec.prompt_summary[:60]}")
        return 0

    if fork and fork_session_id and not session_store.get(fork_session_id):
        print(f"Session '{fork_session_id}' not found.", file=sys.stderr)
        return 1
    if resume and session_id and not session_store.get(session_id):
        print(f"Session '{session_id}' not found.", file=sys.stderr)
        return 1

    prompt = " ".join(args.prompt).strip()
    if not prompt:
        parser.error("A prompt is required unless --list-runtimes is used")

    project_dir, user_dir, bundled_dir = _resolve_agent_tiers(args.agents_dir)
    registry = AgentLoader.load_tiered_dirs(
        project_dir,
        user_dir,
        bundled_dir,
        project_skills_dir=args.skills_dir,
        agent_sources=source_registry.list("agents"),
        skill_sources=source_registry.list("skills"),
    )
    if not registry.list():
        print("No agent definitions found.", file=sys.stderr)
        return 1

    profile = TaskProfiler.from_prompt(
        prompt,
        reasoning_depth=ReasoningLevel.DEEP if args.reasoning else None,
        coding_strength=CodingStrength(args.coding_strength) if args.coding_strength else None,
        context_tokens_estimate=args.context_tokens,
        latency_preference=LatencyHint.LOW
        if args.fast
        else (LatencyHint(args.latency_preference) if args.latency_preference else None),
        cost_preference=CostLevel.LOW
        if args.fast
        else (CostLevel(args.cost_preference) if args.cost_preference else None),
        needs_vision=args.vision or None,
    )

    # When no runtime is explicitly requested, pick the cheapest available
    # runtime + model that satisfies the task profile. A pinned --model
    # implies its runtime (same rule as interactive /model): seating the pin
    # on a router-picked runtime resolved the alias against the wrong backend.
    # MAE-191: an explicit --runtime/--model binds every chain step too.
    pinned = args.runtime is not None or args.model is not None
    if args.runtime is None and args.model is not None:
        args.runtime = runtime_for_model(args.model)
    if args.runtime is None:
        # Default to a medium cost floor so cheap/local models are not selected
        # for general work. --fast, --prefer-local, or --cost-preference low
        # lowers the floor; --cost-preference high raises it to frontier-only.
        if args.fast or args.prefer_local or args.cost_preference == "low":
            min_cost_level = CostLevel.LOW
        elif args.cost_preference == "high":
            min_cost_level = CostLevel.HIGH
        else:
            min_cost_level = CostLevel.MEDIUM

        try:
            selected_runtime, selected_model = select_runtime_for_task(
                profile,
                latency_tolerance=args.latency_tolerance,
                max_cost_level=CostLevel(args.max_cost_level) if args.max_cost_level else None,
                min_cost_level=min_cost_level,
                prefer_local=args.prefer_local,
            )
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            if args.prefer_local:
                print(
                    "No local models are available. Start Ollama or set OPENAI_BASE_URL to a local "
                    "OpenAI-compatible endpoint (e.g., http://localhost:11434/v1).",
                    file=sys.stderr,
                )
            else:
                print(
                    "Check that a backend is installed and configured (kimi, claude, openai SDK, "
                    "or a local endpoint via OPENAI_BASE_URL).",
                    file=sys.stderr,
                )
            return 1
        args.runtime = selected_runtime
        if args.model is None:
            args.model = selected_model

    runtime_config = AgentConfig(
        extra={
            "api_key": args.api_key,
            "base_url": args.base_url,
        }
    )
    runtime = create_runtime(args.runtime, config=runtime_config)
    if not runtime.is_available() and not (args.dry_run or args.show_plan):
        print(f"Runtime '{runtime.runtime_name}' is not available", file=sys.stderr)
        if runtime.runtime_name == "scripted":
            print(
                "Set OPEN_MAESTRO_SCRIPT=<path to a YAML event script> "
                "(see src/open_maestro/runtime/scripted.py).",
                file=sys.stderr,
            )
        return 1

    memory = None
    if args.memory:
        memory = create_memory_client(project_root=str(Path.cwd()))
        if memory is not None:
            try:
                if not await memory.ensure_initialized():
                    logger.warning("Project memory could not be initialized for %s", Path.cwd())
            except Exception as exc:
                logger.warning("memory backend unavailable: %s", exc)
                memory = None

    search = VectorSearchClient() if args.search else None
    router = (
        None
        if args.no_llm_route or args.dry_run or args.show_plan
        else LLMTaskRouter(runtime=runtime, model=args.model or "fast")
    )

    context_budget = ContextBudget(
        max_context_tokens=args.max_context_tokens,
        warning_threshold=args.warning_threshold,
        critical_threshold=args.critical_threshold,
    )

    event_bus = EventBus()
    if args.stream:
        event_bus.on("*", StreamingHandler(format=args.stream_format))

    pm = ProjectManager(
        runtime=runtime,
        registry=registry,
        memory=memory,
        search=search,
        router=router,
        session_store=session_store,
        context_budget=context_budget,
        event_bus=event_bus,
        # DN-e2-3: the one-shot path never prompts; with --critic-blocking a
        # BLOCK between steps stops the chain (the result fails, exit 1).
        critic_gate_hook=(
            fail_closed_hook(_stop_notice(event_bus)) if args.critic_blocking else None
        ),
    )

    mcp_config = load_mcp_config(args.mcp_config)
    mcp_servers = mcp_config

    dry_run = args.dry_run or args.show_plan
    handle = functools.partial(
        pm.handle,
        prompt,
        agent_id=args.agent,
        task_profile=profile,
        model=args.model,
        allowed_tools=args.allowed_tools,
        blocked_tools=args.block_tools,
        permission_mode=args.permission_mode,
        deny_dangerous=args.deny_dangerous,
        max_turns=args.max_turns,
        mcp_servers=mcp_servers,
        session_id=session_id or fork_session_id,
        resume=resume,
        fork=fork,
        dry_run=dry_run,
        chain=args.chain,
        swarm=args.swarm,
        runtime_config=runtime_config,
        pin_runtime=pinned,
    )
    _register_project(Path.cwd())  # DN-15
    # MAE-162 (option A): not routed through TurnService, so output and exit
    # codes stay as they were, but recorded like a turn: runs/<rid>.yaml with
    # surface cli and this run's events (tagged via the run_id contextvar) in
    # runs/<rid>.ndjson. Built before the lock so nothing can fail while it is held
    # outside the ``with``; the lock is released on any exit, cancellation included.
    rid = new_run_id()
    record = RunRecord(
        id=rid,
        surface="cli",
        dry_run=dry_run,
        prompt=prompt,
        agent=args.agent,
        runtime=args.runtime,
        model=args.model,
        session_id=session_id or fork_session_id,
        # DN-e2-6 / OQ-e2-5: HEAD at open, the artifact diff base; off the loop.
        git_head=await asyncio.to_thread(snapshot_head, Path.cwd()),
    )
    recorder = RunRecorder(RunRecordStore(Path.cwd()), event_bus, record)
    # MAE-116: the one-shot path shares the project's run lock with the REPL/UI.
    try:
        lock = RunLock(Path.cwd()).acquire("cli", rid)
    except RunLockHeld as held:
        print(held.message, file=sys.stderr)
        return 2
    with bound_run_id(rid), lock, recorder:
        if args.monitor:
            async with Monitor(event_bus):
                result = await handle()
        else:
            result = await handle()
        recorder.outcome = TurnOutcome(
            run_id=rid, result=result, runtime=args.runtime, model=args.model, executed=True
        )
    print(result.text)
    if not dry_run and result.session_id:
        print(f"\nSession: {result.session_id}")
    return 1 if result.is_error else 0


def _stop_notice(bus: EventBus) -> Callable[[str], Awaitable[None]]:
    """Why: DN-e2-3: the one-shot CLI says why its chain stopped at a critic
    BLOCK, on the terminal and in the run record.
    What: an async notify that prints the message to stderr and emits it as a
    warning ``notice`` (kept in the record's ``notices``).
    Test: tests/test_cli.py::test_one_shot_critic_blocking_stops_after_step_1_without_prompting.
    """

    async def notify(message: str) -> None:
        print(message, file=sys.stderr)
        await bus.emit("notice", {"level": "warning", "message": message})

    return notify


def _classify_entry(argv: list[str]) -> int:
    """``maestro classify <path...>`` — synchronous advisory pre-pass (MAE-321).

    Intercepted before ``main_async`` so the provider can own its own event
    loop; candidates and the run log land under ``docs/intake/``.
    """
    try:
        return classify_paths(Path.cwd(), [Path(a) for a in argv])
    except ClassificationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "classify":
        return _classify_entry(argv[1:])
    return asyncio.run(main_async())


if __name__ == "__main__":
    raise SystemExit(main())
