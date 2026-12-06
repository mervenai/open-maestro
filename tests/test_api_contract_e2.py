"""The committed console API contract (DN-e2-10, e2 slice B1.0).

- every shared example in ``tests/fixtures/api/`` validates against its model
  without losing or inventing a key (Vitest loads the same files:
  ``ui/src/api/contract.test.ts``);
- every ``/api`` route declares a pydantic ``response_model``;
- ``docs/api/openapi.json`` is what ``scripts/dump_openapi.py`` writes now, with
  ``info.version`` pinned to ``"0"``;
- live responses of a scripted console match the models (this covers the
  milestone routes, which answer ``JSONResponse`` and so skip FastAPI's own
  response validation);
- ``turns/`` and ``milestones/`` import nothing from ``open_maestro.ui``, and
  ``ui/contract.py`` imports no FastAPI.
"""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from pydantic import BaseModel  # noqa: E402
from ui_console_support import (  # noqa: E402
    ASK_TURN,
    DESIGN_LAUNCH,
    RULINGS_TURN,
    console_client,
    design_turn,
    init_project,
    wait_run_done,
    write_script,
)

from open_maestro.ui import contract  # noqa: E402
from open_maestro.ui.app import create_app  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
EXAMPLES = REPO / "tests" / "fixtures" / "api"
OPENAPI = REPO / "docs" / "api" / "openapi.json"
PACKAGE = REPO / "src" / "open_maestro"
#: Routes that answer no JSON body: 204s and the SSE stream.
NO_JSON_BODY = {
    ("POST", "/api/interactions/{interaction_id}"),
    ("GET", "/api/events"),
    ("DELETE", "/api/todos/{todo_id}"),  # 204 (e2 B3.1)
}


def _dump_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "dump_openapi", REPO / "scripts" / "dump_openapi.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assert_matches(model: type[BaseModel], body: Any) -> None:
    """Why: a model that silently drops or adds a key would let drift through.
    What: ``body`` validates against ``model``, dumps back to itself, and has
    every key the response schema lists as required.
    Test: used by every test below."""
    parsed = model.model_validate(body)
    assert parsed.model_dump(mode="json", exclude_unset=True) == body
    required = model.model_json_schema(mode="serialization").get("required", [])
    assert not set(required) - set(body), (model.__name__, set(required) - set(body))


def test_every_example_has_a_model_and_validates() -> None:
    """Why: the shared examples are the contract's worked examples (both sides load them).
    What: the example files and ``contract.response_examples()`` name the same set,
    and each file round-trips through its model."""
    mapping = contract.response_examples()
    files = {path.stem: path for path in EXAMPLES.glob("*.json")}
    assert set(files) == set(mapping)
    for name, path in sorted(files.items()):
        assert_matches(mapping[name], json.loads(path.read_text(encoding="utf-8")))


def test_examples_reject_an_unknown_key() -> None:
    """Why: contract models forbid unknown keys, so a renamed field cannot slip through.
    What: adding a key to a strict example fails validation."""
    body = json.loads((EXAMPLES / "project.json").read_text(encoding="utf-8"))
    body["root"] = body["path"]
    with pytest.raises(ValueError):
        contract.ProjectInfo.model_validate(body)


def test_every_api_route_declares_a_response_model() -> None:
    """Why: a route without one is missing from the generated types.
    What: every ``/api`` operation of the live app's OpenAPI document (read from
    the document because FastAPI >= 0.165 includes routers lazily, so
    ``app.routes`` holds no included ``APIRoute``) has a 2xx JSON response
    whose schema references a component model."""
    app = create_app(REPO, token="t", port=0, static_dir=REPO / "_none")
    paths = app.openapi()["paths"]
    seen: set[tuple[str, str]] = set()
    missing: list[str] = []
    for path, item in paths.items():
        if not path.startswith("/api"):
            continue
        for method, operation in item.items():
            seen.add((method.upper(), path))
            if (method.upper(), path) in NO_JSON_BODY:
                continue
            ok = [
                r
                for code, r in operation["responses"].items()
                if code.startswith("2")
                and "$ref" in r.get("content", {}).get("application/json", {}).get("schema", {})
            ]
            if not ok:
                missing.append(f"{method.upper()} {path}")
    assert missing == []
    assert len(seen) >= 25 and NO_JSON_BODY <= seen


def test_openapi_json_is_current_and_version_pinned() -> None:
    """Why: CI regenerates it; this fails locally first, with the fix in the message."""
    dump = _dump_script()
    expected = dump.render(dump.build_schema())
    committed = OPENAPI.read_text(encoding="utf-8")
    assert committed == expected, "run: uv run --all-extras python scripts/dump_openapi.py"
    assert json.loads(committed)["info"]["version"] == "0"


def test_event_payload_models_are_in_the_document() -> None:
    """Why: from B1.2 event payloads are contract models (DN-e2-10), but no route
    returns them; ``ui/app.py`` adds them so ``schema.d.ts`` types them.
    What: every ``event_payloads()`` model is a component, with its references."""
    schemas = json.loads(OPENAPI.read_text(encoding="utf-8"))["components"]["schemas"]
    expected = {"chain.critic_gate", "critic.decision", "todo.updated", "run.usage"}
    expected |= {"runtime.usage"}
    assert expected <= set(contract.event_payloads())
    for model in contract.event_payloads().values():
        assert model.__name__ in schemas
    gate = schemas["CriticGateEvent"]
    assert gate["additionalProperties"] is False
    assert gate["required"] == ["verdict"]
    assert gate["properties"]["findings"]["items"] == {"$ref": "#/components/schemas/CriticFinding"}
    assert gate["properties"]["verdict"]["enum"] == ["PASS", "WARN", "BLOCK"]
    # e2 B1.3 (spec §5.2): ``{run_id, n, decision, note, decided_by}``, all required.
    decision = schemas["CriticDecisionEvent"]
    assert decision["additionalProperties"] is False
    assert decision["required"] == ["run_id", "n", "decision", "note", "decided_by"]
    assert decision["properties"]["decision"]["enum"] == [
        "approved",
        "rejected",
        "acknowledged",
        "overridden",
    ]


def test_emitted_gate_payload_matches_the_event_model() -> None:
    """Why: the event the orchestrator emits and the contract model must not drift.
    What: ``critic.gate_event`` output validates (strict) and round-trips."""
    from open_maestro.orchestrator.critic import gate_event

    for kwargs in (
        {"scope": "chain", "step": 1, "total": 2},
        {"scope": "turn", "critic": "artifact-critic", "review_path": "docs/r.md"},
        {"scope": "swarm"},
    ):
        payload = gate_event(
            verdict="APPROVE",
            step_agent=None,
            files=["src/a.py"],
            review_text="## Findings\n- x in src/a.py:1\n- y",
            **kwargs,
        )
        assert_matches(contract.CriticGateEvent, payload)


async def test_emitted_usage_payloads_match_the_event_models() -> None:
    """Why: e2.1 S2: ``runtime.usage`` (parser + bus bridge) and ``run.usage``
    (meter) must not drift from their contract models.
    What: the bridged parser event and every meter frame validate (strict)."""
    from open_maestro.events.bus import EventBus
    from open_maestro.runtime.stream_parse import parse_claude_stream_line
    from open_maestro.runtime.stream_printer import bus_event_forwarder
    from open_maestro.turns.context import bound_run_id
    from open_maestro.turns.usage_meter import RUN_USAGE, UsageMeter

    rid = "01M8TS40D2KSXH47FS9NMDDBVX"
    seen: list[tuple[str, dict[str, Any]]] = []

    def collect(event: str, payload: dict[str, Any]) -> None:
        seen.append((event, payload))

    bus = EventBus()
    usage = {"input_tokens": 3, "output_tokens": 1}
    line = json.dumps({"type": "assistant", "message": {"id": "m", "usage": usage}})
    bus.on("*", collect)
    try:
        with bound_run_id(rid), UsageMeter(bus, rid):
            forward = bus_event_forwarder(bus)
            for event in parse_claude_stream_line(line):
                await forward(event)
            await bus.emit("runtime.completed", {"input_tokens": 3, "cost": None})
    finally:
        bus.off("*", collect)
    runtime = [p for e, p in seen if e == "runtime.usage"]
    frames = [p for e, p in seen if e == RUN_USAGE]
    assert runtime[0]["source"] == "cli-stream" and len(frames) == 2
    for payload in runtime:
        assert_matches(contract.RuntimeUsageEvent, payload)
    for payload in frames:
        assert_matches(contract.RunUsageEvent, payload)


def test_dump_is_deterministic() -> None:
    """Why: the drift check is a byte diff; two dumps must be identical."""
    dump = _dump_script()
    assert dump.render(dump.build_schema()) == dump.render(dump.build_schema())


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_domain_packages_never_import_ui() -> None:
    """Why: the ``[ui]`` extra is optional; ``turns/`` and ``milestones/`` must load without it."""
    offenders = [
        str(path.relative_to(REPO))
        for package in ("turns", "milestones")
        for path in (PACKAGE / package).rglob("*.py")
        if any(name.startswith("open_maestro.ui") for name in _imports(path))
    ]
    assert offenders == []


def test_contract_module_imports_no_fastapi() -> None:
    """Why: the models are importable (and testable) without the web stack."""
    names = _imports(PACKAGE / "ui" / "contract.py")
    assert not any(name.split(".")[0] in {"fastapi", "starlette"} for name in names)


async def test_live_responses_match_the_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: the examples are snapshots; this checks the real routes against the
    same models, including the milestone routes that bypass response validation.
    What: a scripted console: plan, prompts, a status change, a blocker added
    and resolved, a run with its events, the awaiting batch, the rulings
    follow-up, the run list, models and a session reset."""
    init_project(tmp_path)
    script = write_script(tmp_path, [design_turn(critic_gate=True), RULINGS_TURN, ASK_TURN])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(script))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    async with console_client(tmp_path) as (client, app):

        async def check(model: type[BaseModel], method: str, url: str, **kw: Any) -> Any:
            resp = await client.request(method, url, **kw)
            assert resp.status_code < 300, (url, resp.text)
            assert_matches(model, resp.json())
            return resp.json()

        await check(contract.Health, "GET", "/api/health")
        await check(contract.ProjectInfo, "GET", "/api/project")
        await check(contract.ProjectInitResult, "POST", "/api/project/init")
        plan = await check(contract.MilestonePlanView, "GET", "/api/milestones")
        await check(contract.PromptList, "GET", "/api/prompts?milestone=design-blueprint")
        base = f"/api/milestones/{plan['epics'][0]['id']}/{plan['epics'][0]['milestones'][0]['id']}"
        await check(contract.StatusChangeResult, "PATCH", base, json={"status": "in_progress"})
        criterion = plan["epics"][0]["milestones"][0]["exit_criteria"][0]
        await check(  # e2.1 S5
            contract.CriterionChangeResult,
            "PATCH",
            f"{base}/criteria",
            json={"criterion": criterion, "met": True},
        )
        added = await check(
            contract.BlockerAdded, "POST", f"{base}/blockers", json={"description": "waiting"}
        )
        await check(contract.MilestonePlanView, "GET", "/api/milestones")
        await check(contract.BlockerResolved, "DELETE", f"{base}/blockers/{added['blocker']['id']}")
        run = await check(contract.RunAccepted, "POST", "/api/runs", json=DESIGN_LAUNCH)
        await wait_run_done(client, app, run["run_id"])
        detail = await check(contract.RunDetail, "GET", f"/api/runs/{run['run_id']}")
        # B1.2: the scripted gate is a record row; its event matches the event model.
        assert [(g["n"], g["verdict"]) for g in detail["critic_gates"]] == [(1, "WARN")]
        assert detail["critic_gates"][0]["findings"][1] == {"loc": None, "text": "no error model"}
        events = await check(contract.RunEventList, "GET", f"/api/runs/{run['run_id']}/events")
        (gate,) = [e for e in events["events"] if e.get("event") == "chain.critic_gate"]
        frame_keys = {"seq", "event", "run_id", "ts"}
        assert_matches(
            contract.CriticGateEvent, {k: v for k, v in gate.items() if k not in frame_keys}
        )
        (done,) = [e for e in events["events"] if e.get("event") == "run.completed"]
        assert done["critic_gate_count"] == 1 and done["critic_verdict"] == "WARN"
        awaiting = await check(contract.AwaitingInput, "GET", "/api/awaiting-input")
        follow = await check(
            contract.RunAccepted,
            "POST",
            "/api/awaiting-input",
            json={"batch_id": awaiting["batch"]["id"], "answers": {"1": "yes"}},
        )
        await wait_run_done(client, app, follow["run_id"])
        runs = await check(contract.RunList, "GET", "/api/runs")
        assert len(runs["runs"]) == 2
        await check(contract.InteractionList, "GET", "/api/interactions")
        await check(contract.ModelCatalog, "GET", "/api/models")
        await check(contract.AgentList, "GET", "/api/agents")
        await check(contract.SessionReset, "POST", "/api/session/reset")
        await check(contract.ProjectList, "GET", "/api/projects")
        bad = await client.post("/api/runs", json={})
        assert bad.status_code == 422
        assert_matches(contract.InvalidRequest, bad.json())


#: Raw YAML inputs whose ``default``/``question`` are not strings: a date (the
#: YAML loader yields ``datetime.date``), a list, a mapping and a number.
_ODD_INPUTS_PLAYBOOK = """\
playbook_id: odd-inputs
version: "1.0.0"
milestone_prompts:
  design-blueprint:
    - id: design-001
      title: Odd inputs
      order: 1
      inputs:
        - name: when
          question: "Start date?"
          default: 2026-01-01
        - name: repos
          question: "Repos?"
          default: [a, b]
        - name: opts
          question: "Options?"
          default: {a: 1}
        - name: count
          question: 42
          default: 3
      prompt: "Go {when} {repos} {opts} {count}."
"""


async def test_prompts_with_non_string_input_defaults_are_200(tmp_path: Path) -> None:
    """Why: playbook inputs are raw YAML; a date, list or mapping ``default`` or a
    numeric ``question`` must not 500 the whole prompt list (review of PR #77).
    What: 200 with the values e1 served (FastAPI's encoding: a date as its ISO
    string, list/dict/number as themselves), and the body matches ``PromptList``."""
    init_project(tmp_path)
    (tmp_path / ".open-maestro" / "playbook.yaml").write_text(
        _ODD_INPUTS_PLAYBOOK, encoding="utf-8"
    )
    async with console_client(tmp_path) as (client, _app):
        resp = await client.get("/api/prompts?milestone=design-blueprint")
    assert resp.status_code == 200, resp.text
    assert resp.json()["prompts"][0]["inputs"] == [
        {"key": "when", "label": "Start date?", "default": "2026-01-01", "remembered": None},
        {"key": "repos", "label": "Repos?", "default": ["a", "b"], "remembered": None},
        {"key": "opts", "label": "Options?", "default": {"a": 1}, "remembered": None},
        {"key": "count", "label": 42, "default": 3, "remembered": None},
    ]
    assert_matches(contract.PromptList, resp.json())


async def test_run_events_tolerate_a_frame_without_event_or_run_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: a valid-JSON ndjson line lacking ``event`` or ``run_id`` must not 500
    the run log (review of PR #77).
    What: such lines are served as they are in the file (no key added), after
    the run's own frames, with their ``seq``."""
    from open_maestro.turns.records import RunRecordStore

    init_project(tmp_path)
    script = write_script(tmp_path, [design_turn()])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(script))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    async with console_client(tmp_path) as (client, app):
        run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        await wait_run_done(client, app, run_id)
        log = RunRecordStore(tmp_path).path(run_id, ".ndjson")
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"run_id": run_id, "ts": "2026-12-02T00:00:00"}) + "\n")
            fh.write('{"event": "x.custom", "ts": "2026-12-02T00:00:01"}\n')
        resp = await client.get(f"/api/runs/{run_id}/events")
    assert resp.status_code == 200, resp.text
    events = resp.json()["events"]
    seq = len(events)
    assert events[-2:] == [
        {"seq": seq - 1, "run_id": run_id, "ts": "2026-12-02T00:00:00"},
        {"seq": seq, "event": "x.custom", "ts": "2026-12-02T00:00:01"},
    ]
    assert_matches(contract.RunEventList, resp.json())


#: Routes whose handler also answers 422 with its own ``{error: <code>, ...}``.
REFUSAL_422 = {
    ("get", "/api/todos"),  # invalid_status (e2 B3.1)
    ("post", "/api/todos"),  # invalid_todo
    ("patch", "/api/todos/{todo_id}"),  # invalid_status, invalid_todo
    ("post", "/api/memory/notes"),  # empty_note, secret_detected (e2 B3.2)
    ("patch", "/api/milestones/{epic_id}/{milestone_id}"),  # invalid_status, reason_required
    ("patch", "/api/milestones/{epic_id}/{milestone_id}/criteria"),  # unknown_criterion (S5)
    ("post", "/api/milestones/{epic_id}/{milestone_id}/blockers"),  # invalid_blocker
    ("post", "/api/runs"),  # unknown_pin
    ("post", "/api/runs/preview"),  # unknown_pin (e2.1 S1)
    ("get", "/api/events"),  # invalid_since
    ("post", "/api/awaiting-input"),  # unknown_question
    ("post", "/api/interactions/{interaction_id}"),  # invalid_value
    ("post", "/api/runs/{run_id}/critic-gates/{n}/decision"),  # invalid_decision (e2 B1.3)
    ("get", "/api/gates"),  # doc_out_of_scope (e2 B1.3)
    ("get", "/api/gates/report"),  # unknown_persona, doc_out_of_scope (e2 B2)
    ("get", "/api/reviews"),  # doc_out_of_scope (e2 B1.5)
}
# e3 slices each own one set (S0 plan §3.2 ownership), unioned once here, so
# parallel slices never edit the same line.
#: Owner S1 (MAE-290): unknown_pin, use_model_id, model_not_on_runtime,
#: config_error, not_a_file, too_large (GET's not_a_file is under 4XX: no input).
REFUSAL_422_S1 = frozenset({("patch", "/api/console/settings")})
#: Owner S2 (MAE-291/292): invalid_capability, field_not_editable, config_error;
#: config_error on a model-pinned follow-up.
REFUSAL_422_S2 = frozenset(
    {("patch", "/api/admin/capabilities/{model_id}"), ("post", "/api/runs/{run_id}/follow-up")}
)
REFUSAL_422_S3: frozenset[tuple[str, str]] = frozenset()  # owner S3 (MAE-293/294)
#: Owner S4 (MAE-295/296): invalid_group_by, invalid_usage_since.
REFUSAL_422_S4 = frozenset({("get", "/api/usage")})
REFUSAL_422 |= REFUSAL_422_S1 | REFUSAL_422_S2 | REFUSAL_422_S3 | REFUSAL_422_S4


def _schema_refs(schema: dict[str, Any]) -> set[str]:
    options = schema.get("anyOf", [schema])
    return {opt["$ref"].rsplit("/", 1)[-1] for opt in options if "$ref" in opt}


def _operations() -> list[tuple[str, str, dict[str, Any]]]:
    paths = json.loads(OPENAPI.read_text(encoding="utf-8"))["paths"]
    return [
        (method, path, op)
        for path, item in paths.items()
        if path.startswith("/api")
        for method, op in item.items()
    ]


def _json_schema(response: dict[str, Any]) -> dict[str, Any]:
    return response["content"]["application/json"]["schema"]  # type: ignore[no-any-return]


def test_422_documents_the_envelopes_each_route_can_send() -> None:
    """Why: eight routes refuse a well-formed value with their own code (an
    ``ApiError``), not the validation envelope; the contract must say so.
    What: those routes' 422 is ``InvalidRequest | ApiError``; other routes with
    input document ``InvalidRequest`` only; routes that take no input no 422."""
    for method, path, op in _operations():
        response = op["responses"].get("422")
        if (method, path) in REFUSAL_422:
            assert response is not None, (method, path)
            assert _schema_refs(_json_schema(response)) == {"InvalidRequest", "ApiError"}
        elif op.get("parameters") or op.get("requestBody"):
            assert response is not None, (method, path)
            assert _schema_refs(_json_schema(response)) == {"InvalidRequest"}, (method, path)
        else:
            assert response is None, (method, path)


def test_every_route_documents_the_error_envelope() -> None:
    """Why: 401/404/409/413/503 all answer ``ApiError``; the SPA derives its error
    body type from the schema. What: every ``/api`` operation has 4XX and 5XX
    responses with the ``ApiError`` schema."""
    for method, path, op in _operations():
        for key in ("4XX", "5XX"):
            assert _schema_refs(_json_schema(op["responses"][key])) == {"ApiError"}, (
                method,
                path,
                key,
            )


def test_the_session_header_is_a_global_security_scheme() -> None:
    """Why: critique L-5 (e3 S7): generated clients must know every ``/api`` call
    needs ``X-Maestro-Session`` (MAE-179). What: an ``apiKey`` header scheme
    applied globally; only health, auth and the ticketed SSE stream opt out, and
    the stream documents its ``ticket`` query."""
    from open_maestro.ui.auth import SESSION_HEADER

    document = json.loads(OPENAPI.read_text(encoding="utf-8"))
    scheme = document["components"]["securitySchemes"]["MaestroSession"]
    assert (scheme["type"], scheme["in"], scheme["name"]) == ("apiKey", "header", SESSION_HEADER)
    assert document["security"] == [{"MaestroSession": []}]
    exempt = {("get", "/api/health"), ("post", "/api/auth"), ("get", "/api/events")}
    for method, path, op in _operations():
        assert ("security" in op) == ((method, path) in exempt), (method, path)
    assert all(document["paths"][p][m]["security"] == [] for m, p in exempt)
    events = document["paths"]["/api/events"]["get"]["parameters"]
    assert {"in": "query", "name": "ticket"}.items() <= next(
        q for q in events if q["name"] == "ticket"
    ).items()


async def test_refusal_422_bodies_match_api_error(tmp_path: Path) -> None:
    """What: a handler 422 (``invalid_since``) validates against ``ApiError``."""
    async with console_client(tmp_path) as (client, _app):
        resp = await client.get("/api/events?since=-1")
    assert resp.status_code == 422 and resp.json()["error"] == "invalid_since"
    assert_matches(contract.ApiError, resp.json())


async def test_live_todo_and_memory_responses_match_the_contract(tmp_path: Path) -> None:
    """Why: the todo routes answer ``JSONResponse`` (for the ``ETag``) and so skip
    FastAPI's response validation; check them, and the absent-memory answers,
    against the models (e2 B3)."""
    init_project(tmp_path)
    async with console_client(tmp_path) as (client, _app):
        created = await client.post("/api/todos", json={"title": "a", "tags": ["x"]})
        assert created.status_code == 201
        assert_matches(contract.TodoResult, created.json())
        todo = created.json()["todo"]
        patched = await client.patch(
            f"/api/todos/{todo['id']}",
            json={"status": "done"},
            headers={"If-Match": f'"{todo["updated_at"]}"'},
        )
        assert_matches(contract.TodoResult, patched.json())
        listed = await client.get("/api/todos?all=true")
        assert_matches(contract.TodoList, listed.json())
        status = await client.get("/api/memory/status")
        assert_matches(contract.MemoryStatus, status.json())
        assert status.json()["available"] is False  # --no-memory console
        refused = await client.get("/api/memory/search?q=x")
        assert refused.status_code == 503
        assert_matches(contract.ApiError, refused.json())
