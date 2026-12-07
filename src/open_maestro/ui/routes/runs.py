"""Runs and the live event feed (MAE-123, MAE-124, MAE-125, MAE-126, MAE-129).

- ``POST /api/runs``: launch a playbook prompt or free text -> 202 ``{run_id}``.
- ``POST /api/runs/preview``: what that launch will run, by rule (e2.1 S1).
- ``GET /api/runs?limit=``: ``{runs: [RunRecord...]}``, newest first.
- ``GET /api/runs/{id}``: the record plus ``result_text`` (from ``<id>.md``).
- ``GET /api/runs/{id}/events``: ``{events: [...]}`` from the ``<id>.ndjson`` sidecar.
- ``POST /api/runs/{id}/cancel``: 202, or 409 when that run is not running.
- ``GET /api/events?since=``: the SSE feed (``ui/sse.py``).

Run records are read for REPL, CLI and UI runs alike (they share
``.open-maestro/runs/``). Ids go through ``RunRecordStore.path``, which rejects
anything that is not a single file name (404 here).
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from open_maestro.config.capabilities import (
    CapabilityRegistry,
    ConfigError,
    TaskProfiler,
    project_capabilities_path,
)
from open_maestro.config.models import ModelResolver
from open_maestro.milestones.playbook import apply_input_answers
from open_maestro.milestones.store import MilestoneStore
from open_maestro.orchestrator.chain import PLANNER_ROW
from open_maestro.orchestrator.preview import PreviewPins, chain_forced_reason, preview_turn
from open_maestro.runtime.factory import list_runtimes, runtime_for_model
from open_maestro.runtime.scripted import RUNTIME_NAME as SCRIPTED_RUNTIME
from open_maestro.turns.flows import remember_prompt_inputs
from open_maestro.turns.models import TurnRequest
from open_maestro.turns.prompting import console_pm_prompt
from open_maestro.turns.records import RunRecordStore
from open_maestro.ui.auth import error_response
from open_maestro.ui.bootstrap import ConsoleContext
from open_maestro.ui.contract import (
    ECHO_MAX_CHARS,
    REFUSAL_RESPONSES,
    CancelAccepted,
    RunAccepted,
    RunBody,
    RunDetail,
    RunEventList,
    RunList,
    TurnPreview,
)
from open_maestro.ui.routes.milestones import NOT_INITIALIZED
from open_maestro.ui.routes.prompts import FoundPrompt, PromptNotFound, find_prompt
from open_maestro.ui.runs import RunInProgress, RunManager
from open_maestro.ui.sse import EventFeed, event_stream_response, parse_since

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

RUN_IN_PROGRESS = "run_in_progress"
UNKNOWN_RUN = "unknown_run"
UNKNOWN_PROMPT = "unknown_prompt"
NOT_RUNNING = "not_running"
CONSOLE_UNAVAILABLE = "console_unavailable"
INVALID_SINCE = "invalid_since"
UNKNOWN_PIN = "unknown_pin"
UNKNOWN_AGENT = "unknown_agent"
CONFIG_ERROR = "config_error"
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def console_unavailable() -> JSONResponse:
    """Why/What: 503 for run routes on an app built without a ConsoleContext.
    Test: create_app(root, token=..., port=...) -> POST /api/runs is 503."""
    return error_response(
        503, CONSOLE_UNAVAILABLE, "This console was started without turn support."
    )


def _manager(request: Request) -> RunManager | None:
    return getattr(request.app.state, "runs", None)


def in_progress_response(exc: RunInProgress) -> JSONResponse:
    """Why: runs and rulings refuse the same way (design §7.8).
    What: 409 ``{error: "run_in_progress", detail, run_id, holder}``.
    Test: second POST /api/runs while running -> holder.surface == "ui"."""
    return error_response(409, RUN_IN_PROGRESS, str(exc), run_id=exc.run_id, holder=exc.holder)


def default_chain(console_default: bool | None, *, read_only: bool) -> bool:
    """Why: MAE-201: Launch and Ask must not chain by a hard-coded default; a
    chain multiplies the models a turn calls, and read-only discovery prompts
    gain nothing from an "implement" step (qa-003 D-9, F-3).
    What: False for a read-only turn; else the console's ``--chain/--no-chain``
    (True when the flag was not given, as in the REPL).
    Test: default_chain(None, read_only=False) is True; (None, read_only=True)
    is False; (False, read_only=False) is False.
    """
    if read_only:
        return False
    return True if console_default is None else console_default


def chain_forced_off(runtime: str | None, *, demo: bool = False) -> bool:
    """Why: #53: a scripted turn replays a whole turn, so chain planning would
    consume it as the plan; a script written for chains (``supports_chain``,
    e2 B1.4a) answers the planner, each step and each critic pass with its
    own turn and may chain.
    What: True when :func:`~open_maestro.orchestrator.preview.chain_forced_reason`
    gives a reason (a scripted ``runtime`` or a demo console, unless the script
    declares ``supports_chain``); the preview shows that reason (e2.1 S1).
    Test: tests/test_scripted_chain.py::test_models_default_chain_follows_supports_chain.
    """
    return chain_forced_reason(runtime, demo=demo) is not None


def unknown_pin(runtime: str | None, model: str | None) -> JSONResponse | None:
    """Why: MAE-191 review (LOW): a pinned turn binds every step, so a typo in
    the request's runtime/model must be refused up front, not fail mid-chain.
    What: 422 ``unknown_pin`` when ``runtime`` is not a known runtime
    (``list_runtimes``) or ``model`` is neither a catalogue id, a per-runtime
    identifier, nor an alias some runtime serves (``haiku``, ``sonnet`` —
    as the REPL/CLI accept); None when both are known or unset.
    Test: unknown_pin("nope", None).status_code == 422; (None, None) is None;
    (None, "haiku") is None.
    """
    if runtime is not None and runtime not in list_runtimes():
        return error_response(422, UNKNOWN_PIN, f"Unknown runtime {runtime!r}.", runtime=runtime)
    if model is not None:
        known: set[str] = set()
        for entry in CapabilityRegistry.load_checked()[0].list_models():
            known.add(entry.id)
            known.update(entry.identifiers.values())
        if model not in known and runtime_for_model(model) is None:
            return error_response(422, UNKNOWN_PIN, f"Unknown model {model!r}.", model=model)
    return None


@dataclass(frozen=True)
class _Shape:
    """Why/What: what a launch body resolves to before anything is written: the
    playbook prompt (None for free text), the pins, read-only, the requested
    chain and the agent the turn starts with (``agent``: the prompt's
    registered ``agent_hint``, else the agent pin; None = routed).
    Test: via _request_for and the preview route."""

    found: FoundPrompt | None
    pins: dict[str, str | None]
    read_only: bool
    chain: bool
    agent: str | None


def config_error_response(error: ConfigError, remedy: str) -> JSONResponse:
    """Why: a model pin cannot be resolved against an invalid capability file
    (e3 S2, DN-e3.3); launches and follow-ups refuse it the same way.
    What: 422 ``config_error`` naming the file and ``remedy``.
    Test: tests/test_ui_admin_models.py::test_pinned_launch_is_refused_with_config_error.
    """
    return error_response(
        422,
        CONFIG_ERROR,
        f"Capability file {error.file} is invalid, so a pinned model "
        f"cannot be resolved; fix it in Admin > Models or {remedy}.",
        file=error.file,
    )


def _shape(body: RunBody, ctx: ConsoleContext, root: Path) -> _Shape | JSONResponse:
    """Why: the launch and its preview must resolve a body the same way (X-2).
    What: a 422 ``unknown_pin``, 404 ``unknown_prompt`` or 422 ``unknown_agent``
    (the turn would start on an agent the registry lacks and fail with a
    KeyError) response, else the
    :class:`_Shape`: CLI ``--runtime/--model/--agent`` fill unset pins; a pin
    of another runtime alone gets that runtime's best model (MAE-220); an
    unset ``read_only`` is the prompt's; an unset ``chain`` takes
    ``default_chain``. A model pin (the body's or the console's) while a
    capability file is invalid is 422 ``config_error`` (e3 S2, DN-e3.3): the
    pin would resolve against the packaged catalogue, not the configured one.
    Test: tests/test_ui_runs_preview.py, tests/test_ui_admin_models.py.
    """
    if body.model or ctx.default_model:
        config_error = CapabilityRegistry.load_checked(
            project_path=project_capabilities_path(root)
        )[1]
        if config_error is not None:
            remedy = "launch without a model" if body.model else "clear the console default model"
            return config_error_response(config_error, remedy)
    refused = unknown_pin(body.runtime, body.model)
    if refused is not None:
        return refused
    pins: dict[str, str | None] = {
        "agent_id": body.agent_id or ctx.default_agent,
        "model": body.model or ctx.default_model,
        "runtime": body.runtime or ctx.default_runtime,
    }
    found = None
    if body.prompt_id:
        try:
            found = find_prompt(root, body.prompt_id)
        except PromptNotFound as exc:
            return error_response(404, UNKNOWN_PROMPT, str(exc), prompt_id=body.prompt_id)
    if (
        body.runtime
        and not body.model
        and ctx.default_model is not None
        and body.runtime != ctx.default_runtime
    ):
        # MAE-220 (qa-003 D-16): the console's default model belongs to its
        # default runtime; a request pinning only another runtime gets that
        # runtime's best model for the prompt, so the record is coherent.
        # Without a console model a runtime-only pin stays one (each step
        # picks its model on that runtime).
        prompt_text = found.rendered if found is not None else body.text or ""
        pins["model"] = ModelResolver().select_for_task(
            body.runtime, TaskProfiler.from_prompt(prompt_text)
        )
    read_only = (
        bool(body.read_only)
        if body.read_only is not None or found is None
        else bool(found.template.read_only)
    )
    chain = (
        body.chain
        if body.chain is not None
        else default_chain(ctx.default_chain, read_only=read_only)
    )
    # TurnService runs a registered playbook hint over the agent pin.
    known = {a.id for a in ctx.registry.list()}
    hint = found.template.agent_hint if found is not None else None
    agent = hint if hint in known else pins["agent_id"]
    if agent is not None and agent not in known:
        # MAE-270/282: the value once, cut.
        return error_response(422, UNKNOWN_AGENT, "Unknown agent.", agent_id=agent[:ECHO_MAX_CHARS])
    return _Shape(found, pins, read_only, chain, agent)


def _request_for(
    body: RunBody, manager: RunManager, root: Path
) -> tuple[TurnRequest, str | None, str | None] | JSONResponse:
    """Why: a playbook launch needs the rendered prompt and its milestone.
    What: the ``TurnRequest`` (surface "ui"; pins, read-only and chain from
    :func:`_shape`; swarm is off on the scripted runtime, and chain too unless
    the script declares ``supports_chain``, see ``chain_forced_off``) plus
    (epic_id, milestone_id); a 404 response for an
    unknown prompt. Remembered playbook answers fill unanswered inputs, and new
    non-blank answers are saved for next time (R-2: re-read and merge).
    Test: prompt "design-001" -> text is the rendered template, from_playbook True.
    """
    shape = _shape(body, manager.ctx, root)
    if isinstance(shape, JSONResponse):
        return shape
    found, pins, read_only = shape.found, shape.pins, shape.read_only
    # A scripted turn replays a whole turn; chain/swarm planning would consume
    # it as the plan (#53). A ``supports_chain`` script answers the planner,
    # each step and each critic pass itself, and steps honour the scripted
    # pin (MAE-191), so it may chain (e2 B1.4a); swarm stays off.
    scripted = pins["runtime"] == SCRIPTED_RUNTIME
    common = {
        "chain": shape.chain and not chain_forced_off(pins["runtime"]),
        "swarm": body.swarm and not scripted,
        "dry_run": body.dry_run,
        "prefer_local": body.prefer_local,
        "edited": body.edited,
        "permission_mode": body.permission_mode,
        "surface": "ui",
        **pins,
    }
    if found is None:
        return (
            TurnRequest(text=body.text or "", read_only=read_only, **common),
            None,
            None,
        )
    inputs = found.template.inputs or []
    answers = remember_prompt_inputs(root, body.prompt_id, inputs, body.input_answers or {})
    base = body.text if body.edited and body.text else found.rendered
    req = TurnRequest(
        # Substituted here so the run record shows the prompt as sent;
        # TurnService's own substitution then finds no tokens left.
        text=apply_input_answers(base, inputs, answers),
        prompt_id=body.prompt_id,
        prompt_title=found.template.title,
        read_only=read_only,
        input_answers=answers,
        from_playbook=True,
        **common,
    )
    return req, found.epic_id, found.milestone_id


def last_planner_cost(root: Path, *, scan: int = DEFAULT_LIMIT) -> float | None:
    """Why: DN-e2.1-4: with Chain on, the sheet says "the planner costs ≈ $x
    (last chained run)" instead of paying for a plan before approval.
    What: the cost of the ``planner`` row of the newest run (of the last
    ``scan``) that has one with a known cost; None when there is none.
    Test: tests/test_ui_runs_preview.py::test_chain_preview_quotes_the_last_planner_cost.
    """
    for record in RunRecordStore(root).list_recent(limit=scan):
        for step in record.steps or []:
            if step.agent == PLANNER_ROW and step.cost is not None:
                return step.cost
    return None


def _cached_planner_cost(request: Request, root: Path) -> float | None:
    """Why: the sheet re-previews on every debounced edit; ``list_recent``
    reads every record each time.
    What: :func:`last_planner_cost`, re-scanned only when the runs directory
    changed (records are written by atomic rename, which moves its mtime);
    the cache lives on ``app.state``.
    Test: tests/test_ui_runs_preview.py::test_planner_cost_is_rescanned_only_after_a_write.
    """
    try:
        stamp = RunRecordStore(root).runs_dir.stat().st_mtime_ns
    except OSError:
        return None
    cached: tuple[int, float | None] | None = getattr(request.app.state, "planner_cost", None)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    cost = last_planner_cost(root)
    request.app.state.planner_cost = (stamp, cost)
    return cost


@router.post("/runs/preview", response_model=TurnPreview, responses=REFUSAL_RESPONSES)
def preview_run(body: RunBody, request: Request) -> dict[str, Any] | JSONResponse:
    """Why: MAE-201/MAE-199 (DN-e2.1-4): the confirm sheet shows what the launch
    will run (mode, each agent and its runtime, why chain is forced off)
    before approval, for free: the PM's own rules, no model call.
    What: ``TurnPreview`` for the body ``POST /api/runs`` takes, resolved the
    same way (:func:`_shape`); nothing is written (inputs are not
    remembered). The agent is the prompt's ``agent_hint`` when registered,
    else the body's or console's agent, else the registry's pick. A free-text
    (Ask) turn or an unpinned agent is ``expected: true`` (M-8). The chain is
    off where the launch would force it off. 422 ``unknown_pin`` or
    ``unknown_agent``, 404
    ``unknown_prompt``, 503 without turn support.
    Test: tests/test_ui_runs_preview.py, tests/test_turn_preview.py.
    """
    manager = _manager(request)
    if manager is None:
        return console_unavailable()
    ctx = manager.ctx
    root: Path = request.app.state.project_root
    shape = _shape(body, ctx, root)
    if isinstance(shape, JSONResponse):
        return shape
    found, pins = shape.found, shape.pins
    text = body.text or ""
    if found is not None:
        inputs = found.template.inputs or []
        base = body.text if body.edited and body.text else found.rendered
        text = apply_input_answers(base, inputs, body.input_answers or {})
    model = pins["model"]
    runtime = pins["runtime"] or (runtime_for_model(model) if model else None)
    settings = ctx.settings
    # As TurnService._dry_run: the console's --dry-run/--show-plan count too.
    dry_run = body.dry_run or settings.dry_run or settings.show_plan
    # The writer is ranked on the prompt the PM receives (transcript, prior output).
    pm_prompt = console_pm_prompt(
        text,
        manager.state,
        runtime=runtime,
        chain=shape.chain and not chain_forced_off(pins["runtime"]),
        transcript_turns=settings.chain_transcript_turns,
        dry_run=dry_run,
    )
    preview = preview_turn(
        pm_prompt,
        shape.agent,
        shape.read_only,
        shape.chain,
        ctx.registry,
        PreviewPins(runtime=runtime, model=model, dry_run=dry_run),
    )
    planner = _cached_planner_cost(request, root) if preview.mode == "chain" else None
    # M-8: X-2 is claimed for playbook prompts only; an Ask turn is "expected".
    # With no runtime pin and a session open, whether the run resumes it (and
    # so drops the transcript the writer is ranked on) is the router's call.
    expected = (
        preview.expected
        or found is None
        or (runtime is None and manager.state.session_id is not None)
    )
    return {**asdict(preview), "planner_estimate": planner, "expected": expected}


@router.post("/runs", status_code=202, response_model=RunAccepted, responses=REFUSAL_RESPONSES)
async def launch_run(body: RunBody, request: Request) -> dict[str, str] | JSONResponse:
    """Why: the Launch and Ask screens start a turn and follow it over SSE.
    What: 202 ``{run_id}``; 409 ``run_in_progress`` (with ``holder``) while
    this console or another process holds the run slot; 404
    ``not_initialized`` / ``unknown_prompt``; 422 for a bad body; 503 without
    turn support. Test: tests/test_ui_runs.py.
    """
    manager = _manager(request)
    if manager is None:
        return console_unavailable()
    root: Path = request.app.state.project_root
    store = MilestoneStore(root)
    if not store.exists():
        return error_response(
            404,
            NOT_INITIALIZED,
            "Initialise the project before launching runs.",
            code=NOT_INITIALIZED,
            path=str(store.file_path),
        )
    taken = manager.holder()
    if taken is not None:  # before saving inputs: a refused launch changes nothing
        return in_progress_response(RunInProgress(*taken))
    built = _request_for(body, manager, root)
    if isinstance(built, JSONResponse):
        return built
    req, epic_id, milestone_id = built
    try:
        run_id = manager.start(req, epic_id=epic_id, milestone_id=milestone_id)
    except RunInProgress as exc:
        return in_progress_response(exc)
    return {"run_id": run_id}


@router.get("/runs", response_model=RunList)
def list_runs(
    request: Request, limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
) -> dict[str, Any]:
    """Why: the Runs screen and the Dashboard cost roll-up (MAE-129, MAE-121).
    What: ``{runs: [RunRecord...]}`` newest first, REPL/CLI/UI runs alike.
    Test: two runs -> the later one first."""
    store = RunRecordStore(request.app.state.project_root)
    return {"runs": [r.model_dump(mode="json") for r in store.list_recent(limit=limit)]}


def _store_and_id(request: Request, run_id: str) -> tuple[RunRecordStore, Path] | JSONResponse:
    store = RunRecordStore(request.app.state.project_root)
    try:
        path = store.path(run_id)
    except ValueError:
        return error_response(404, UNKNOWN_RUN, f"No run {run_id!r}.")
    if not path.exists():
        return error_response(404, UNKNOWN_RUN, f"No run {run_id!r}.")
    return store, path


@router.get("/runs/{run_id}", response_model=RunDetail)
def get_run(run_id: str, request: Request) -> dict[str, Any] | JSONResponse:
    """Why: Run detail shows the record and the full result (MAE-129).
    What: the RunRecord plus ``result_text`` (``<id>.md``, null when absent);
    404 ``unknown_run`` for a missing or invalid id.
    Test: GET /api/runs/..%2Fx -> 404."""
    found = _store_and_id(request, run_id)
    if isinstance(found, JSONResponse):
        return found
    store, _ = found
    record = store.get(run_id)
    if record is None:
        return error_response(404, UNKNOWN_RUN, f"Run {run_id!r} is unreadable.")
    try:
        result_text: str | None = store.path(run_id, ".md").read_text(encoding="utf-8")
    except OSError:
        result_text = None
    return {**record.model_dump(mode="json"), "result_text": result_text}


@router.get(
    "/runs/{run_id}/events",
    response_model=RunEventList,
    # A frame without ``event``/``run_id`` is served as written, not with nulls.
    response_model_exclude_unset=True,
)
def run_events(run_id: str, request: Request) -> dict[str, Any] | JSONResponse:
    """Why: a finished run's log, without needing the SSE buffer (MAE-129).
    What: ``{events: [...]}``: each ``<id>.ndjson`` line (already redacted)
    with a 1-based ``seq``; unparsable lines are skipped. 404 ``unknown_run``.
    Test: a scripted run's events include run.started and tool.call in order."""
    found = _store_and_id(request, run_id)
    if isinstance(found, JSONResponse):
        return found
    store, _ = found
    events: list[dict[str, Any]] = []
    try:
        lines = store.path(run_id, ".ndjson").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            events.append({"seq": len(events) + 1, **item})
    return {"events": events}


@router.post("/runs/{run_id}/cancel", status_code=202, response_model=CancelAccepted)
async def cancel_run(run_id: str, request: Request) -> dict[str, str] | JSONResponse:
    """Why: Cancel on Run detail (Esc Esc in the REPL, MAE-126).
    What: 202 ``{run_id, status: "cancelling"}``; 409 ``not_running`` when this
    console is not running that id. Test: cancel twice -> the second is 409."""
    manager = _manager(request)
    if manager is None:
        return console_unavailable()
    if not manager.cancel(run_id):
        return error_response(409, NOT_RUNNING, f"Run {run_id!r} is not running.")
    return {"run_id": run_id, "status": "cancelling"}


@router.get(
    "/events",
    response_model=None,
    responses={
        200: {"content": {"text/event-stream": {}}, "description": "SSE frames."},
        **REFUSAL_RESPONSES,
    },
)
async def events(
    request: Request,
    since: str | None = None,
    ticket: str | None = Query(  # noqa: ARG001 - spent by ui.auth's guard
        None, description="Single-use ticket from POST /api/events/ticket (MAE-179)."
    ),
) -> Any:
    """Why: the live log, the Inbox badge and query invalidation (MAE-125).
    What: SSE frames from the EventFeed; ``Last-Event-ID`` wins over ``since``.
    A ``since`` that is not a non-negative integer is 422 ``invalid_since``.
    The guard admits the request with ``X-Maestro-Session`` or a valid
    ``ticket`` (MAE-179); the route itself never reads the ticket.
    Test: tests/test_ui_sse.py, tests/test_ui_hardening.py."""
    if since is not None and parse_since(since, None) is None:
        return error_response(422, INVALID_SINCE, "'since' must be a non-negative integer.")
    feed: EventFeed | None = getattr(request.app.state, "feed", None)
    if feed is None:
        return console_unavailable()
    return event_stream_response(feed, parse_since(since, request.headers.get("last-event-id")))
