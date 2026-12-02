"""OperatorIO protocol tests (MAE-111).

Every operator interaction in a turn goes through an ``OperatorIO`` primitive
with a stable key; ``None`` or ``OperatorCancelled`` is Esc. Turns run through
``TurnService`` with the fake runtime and fixtures of ``test_turn_service``;
``TerminalIO`` is checked against a fake ``questionary`` module.
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
import yaml
from test_repo_clarify import CODE_NEEDING_PROMPT
from test_turn_service import (
    CLIENT_KEY,
    MARKER_YAML,
    StubIO,
    StubRenderer,
    _no_local_selector,
    _playbook_request,
    _playbook_state,
    _service,
    make_project,
)

from open_maestro.awaiting_input import AwaitedQuestion, AwaitingInputBatch, marker_path
from open_maestro.turns import repo_clarify
from open_maestro.turns import service as service_mod
from open_maestro.turns.io import (
    AWAITING_RULINGS,
    ESCALATION_CONFIRM,
    REPO_CLARIFY,
    REPO_CLARIFY_CLONE_PATH,
    REPO_CLARIFY_ORG,
    REPO_CLARIFY_ORG_DIR,
    REPO_CLARIFY_ORG_REPOS,
    REPO_CLARIFY_PATH,
    REPO_CLARIFY_URL,
    Choice,
    HeadlessIO,
    OperatorCancelled,
    esc_as_none,
    playbook_input_key,
)
from open_maestro.turns.models import ConversationState, TUICancelled, TurnRequest
from open_maestro.turns.records import RunRecordStore
from open_maestro.turns.repo_clarify import clarify_repo_path
from open_maestro.turns.terminal_io import TerminalIO

REMOTE = "https://github.com/org/repo"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Why/What: test_turn_service's golden-style project; cwd set to it."""
    return make_project(tmp_path, monkeypatch)


def _sessions(root: Path) -> list[Path]:
    return list((root / ".open-maestro" / "sessions").glob("*.yaml"))


# --- TurnService through a recording OperatorIO -------------------------------------


async def test_full_turn_asks_every_interaction_by_key_in_order(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: the web console answers interactions by key; the turn must ask
    each one through a primitive, in the REPL's order.
    What: playbook input -> repo clarification -> escalation -> awaiting
    rulings; rulings answered -> marker cleared and queued as the next turn.
    Test: this test.
    """
    monkeypatch.setattr(service_mod, "select_runtime_for_task", _no_local_selector([]))
    marker = marker_path(project)
    other = project / "other-repo"
    other.mkdir()
    io = StubIO(answers={REPO_CLARIFY: str(other), AWAITING_RULINGS: {"Q1": "yes"}})
    state = _playbook_state()
    req = _playbook_request(
        text=f"Summarize the client brief for {{client}}. Compare with {REMOTE} .",
        runtime=None,
        model=None,
        prefer_local=True,
        surface="repl",  # only the terminal surfaces ask repo.clarify (MAE-212)
    )
    calls: list[dict[str, Any]] = []

    outcome = await _service(
        project, calls, io=io, on_call=lambda: marker.write_text(MARKER_YAML, encoding="utf-8")
    ).run(req, state)

    assert io.keys == [CLIENT_KEY, REPO_CLARIFY, ESCALATION_CONFIRM, AWAITING_RULINGS]
    assert io.calls[0] == ("text", CLIENT_KEY, "Which client is this for?")
    assert io.calls[1][:2] == ("select", REPO_CLARIFY)
    assert outcome.result is not None and not outcome.cancelled
    assert "Stub Co" in calls[0]["prompt"]
    assert (
        f"[Clarified repo location: analyze the codebase at {other.resolve()}]"
        in (calls[0]["prompt"])
    )
    cwd = str(project.resolve())
    assert [(c.title, c.value) for c in io.details[1]["choices"]] == [
        (f"Current directory: {cwd}", cwd),
        (f"Clone remote repo: {REMOTE}", f"__clone__:{REMOTE}"),
        ("Clone remote repo...", "__clone_prompt__"),
        ("Select repos from a GitHub org...", "__org__"),
        ("Other local path...", "__other__"),
    ]
    assert io.details[2] == {"default": True}
    assert [m for _, m in io.notices if m.startswith(("\n[maestro]", "[Inputs", "Escal"))] == [
        "\n[maestro] INPUT NEEDED: 1 question(s) for 'golden-001'. "
        "This session is waiting for your answer.",
        "[Inputs captured] client=Stub Co",
        "Escalating to fake/frontier-model.",
    ]
    assert not marker.exists()
    assert state.pending_user_message is not None and "yes" in state.pending_user_message


@pytest.mark.parametrize("answer", [None, OperatorCancelled])
async def test_esc_at_escalation_cancels_without_running(
    project: Path, monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    """Why: story MAE-111 acceptance: None from the escalation confirm cancels
    the turn cleanly, with no traceback.
    What: cancelled outcome, nothing executed, no session saved, one stderr notice.
    Test: this test (None and a raised OperatorCancelled).
    """
    monkeypatch.setattr(service_mod, "select_runtime_for_task", _no_local_selector([]))
    io = StubIO(answers={ESCALATION_CONFIRM: answer})
    calls: list[dict[str, Any]] = []
    state = ConversationState()
    outcome = await _service(project, calls, io=io).run(
        TurnRequest(text="List three next steps.", prefer_local=True, chain=False), state
    )
    assert outcome.cancelled and not outcome.executed and outcome.error is None
    assert calls == [] and _sessions(project) == [] and state.history == []
    assert io.notices == [("error", "Escalation cancelled.")]


@pytest.mark.parametrize("answer", [None, OperatorCancelled])
async def test_esc_at_playbook_input_cancels_the_turn(project: Path, answer: Any) -> None:
    """Why/What: Esc on a playbook question cancels: no runtime call, no
    session, no stored answer, one "Cancelled." notice. Test: this test."""
    io = StubIO(answers={CLIENT_KEY: answer})
    calls: list[dict[str, Any]] = []
    outcome = await _service(project, calls, io=io).run(_playbook_request(), _playbook_state())
    assert outcome.cancelled and not outcome.executed and outcome.result is None
    assert calls == [] and _sessions(project) == []
    assert not (project / ".open-maestro" / "prompt_inputs.yaml").exists()
    assert io.notices[-1] == ("info", "Cancelled.")


async def test_esc_at_repo_clarification_continues_unclarified(project: Path) -> None:
    """Why: in the REPL, Esc at "Which repository?" always kept the prompt as
    typed and ran the turn; the protocol must not turn that into a cancel.
    What: select -> None; the turn runs with the original prompt. Test: this test.
    """
    io = StubIO()  # REPO_CLARIFY unanswered -> None
    calls: list[dict[str, Any]] = []
    text = f"Analyze the codebase at {REMOTE} ."
    outcome = await _service(project, calls, io=io).run(
        TurnRequest(text=text, runtime="fake", chain=False, surface="repl"), ConversationState()
    )
    assert io.keys == [REPO_CLARIFY] and outcome.result is not None and not outcome.cancelled
    assert text in calls[0]["prompt"] and "[Clarified repo location" not in calls[0]["prompt"]


LOCAL_ANALYSIS = "Analyze the codebase and summarize its architecture."


def _record_notices(root: Path, run_id: str) -> list[str]:
    """Why/What: the ``notices`` the run record kept for ``run_id``. Test: helper."""
    data = yaml.safe_load((RunRecordStore(root).path(run_id)).read_text(encoding="utf-8"))
    return list(data.get("notices") or [])


@pytest.mark.parametrize("surface", ["ui", "headless"])
async def test_single_candidate_console_turn_skips_the_question_with_a_notice(
    project: Path, surface: str
) -> None:
    """Why: MAE-212 (F-1): the console serves one project, yet every Launch of
    a plain analysis prompt opened with "Which repository should I analyze?".
    What: no URL and no second path -> no interaction, the prompt runs as
    typed on the project root, and the run record carries the auto-answer
    notice. Test: this test.
    """
    io = StubIO(answers={REPO_CLARIFY: "__other__"})  # would be used if asked
    calls: list[dict[str, Any]] = []
    outcome = await _service(project, calls, io=io).run(
        TurnRequest(text=LOCAL_ANALYSIS, runtime="fake", chain=False, surface=surface),
        ConversationState(),
    )
    assert io.keys == [] and outcome.result is not None and not outcome.cancelled
    assert LOCAL_ANALYSIS in calls[0]["prompt"]
    assert "[Clarified repo location" not in calls[0]["prompt"]
    assert repo_clarify.AUTO_ANSWER_NOTICE in _record_notices(project, outcome.run_id)


async def test_remote_url_on_the_console_still_asks(project: Path) -> None:
    """Why/What: a prompt naming a remote repo offers "Clone remote repo", so a
    ui turn must still raise repo.clarify (answered on the Inbox card), and no
    auto-answer notice is recorded (MAE-212 review). Test: this test."""
    io = StubIO()  # Esc: proceed unclarified
    calls: list[dict[str, Any]] = []
    outcome = await _service(project, calls, io=io).run(
        TurnRequest(
            text=f"Analyze the codebase at {REMOTE} .", runtime="fake", chain=False, surface="ui"
        ),
        ConversationState(),
    )
    assert io.keys == [REPO_CLARIFY] and outcome.result is not None
    assert repo_clarify.AUTO_ANSWER_NOTICE not in _record_notices(project, outcome.run_id)


async def test_repl_still_asks_for_a_single_candidate_prompt(project: Path) -> None:
    """Why/What: the terminal keeps its question (and records no auto-answer)
    for the same prompt the console answers itself (MAE-212). Test: this test."""
    io = StubIO()
    calls: list[dict[str, Any]] = []
    outcome = await _service(project, calls, io=io).run(
        TurnRequest(text=LOCAL_ANALYSIS, runtime="fake", chain=False, surface="repl"),
        ConversationState(),
    )
    assert io.keys == [REPO_CLARIFY]
    assert repo_clarify.AUTO_ANSWER_NOTICE not in _record_notices(project, outcome.run_id)


async def test_auto_answer_returns_the_current_directory_shape(project: Path) -> None:
    """Why/What: the auto-answer is the "Current directory" answer without the
    question: (prompt, None), the callback awaited with the notice, no IO call;
    with a remote URL it still asks (MAE-212). Test: this test."""
    seen: list[str] = []

    async def record(message: str) -> None:
        seen.append(message)

    io = StubIO()
    result = await clarify_repo_path(io, LOCAL_ANALYSIS, [], None, project, on_auto_answer=record)
    assert result == (LOCAL_ANALYSIS, None) and io.keys == []
    assert seen == [repo_clarify.AUTO_ANSWER_NOTICE]
    remote = f"Analyze the codebase at {REMOTE} ."
    assert await clarify_repo_path(io, remote, [], None, project, on_auto_answer=record) == (
        remote,
        None,
    )
    assert io.keys == [REPO_CLARIFY] and len(seen) == 1


def _docs_only(project: Path) -> Path:
    """Why/What: strips the project's source files so a code-needing playbook
    prompt takes the docs-only branch (MAE-240). Test: helper."""
    for path in list(project.rglob("*")):
        if path.is_file() and repo_clarify._cwd_has_source_files(path.parent, max_depth=0):
            path.unlink()
    assert not repo_clarify._cwd_has_source_files(project)
    return project


@pytest.mark.parametrize("surface", ["ui", "headless"])
async def test_docs_only_playbook_prompt_on_the_console_is_auto_answered(
    project: Path, surface: str
) -> None:
    """Why: MAE-240 (D-30): intake-001 in a docs-only project still opened
    "Which repository should I analyze?" on the console, because the
    auto-answer excluded every playbook prompt.
    What: a code-needing playbook prompt with no source in the project, no URL
    and no second path runs on the project root without a question, and the
    run record carries the auto-answer notice. Test: this test.
    """
    _docs_only(project)
    io = StubIO(answers={REPO_CLARIFY: "__other__"})  # would be used if asked
    calls: list[dict[str, Any]] = []
    outcome = await _service(project, calls, io=io).run(
        TurnRequest(
            text=CODE_NEEDING_PROMPT,
            runtime="fake",
            chain=False,
            surface=surface,
            from_playbook=True,
        ),
        ConversationState(),
    )
    assert io.keys == [] and outcome.result is not None and not outcome.cancelled
    assert "[Clarified repo location" not in calls[0]["prompt"]
    assert repo_clarify.AUTO_ANSWER_NOTICE in _record_notices(project, outcome.run_id)


async def test_docs_only_playbook_prompt_in_the_repl_still_asks(project: Path) -> None:
    """Why/What: the terminal keeps its question for the docs-only playbook
    case (MAE-240 changes ui/headless only). Test: this test."""
    _docs_only(project)
    io = StubIO()
    outcome = await _service(project, [], io=io).run(
        TurnRequest(
            text=CODE_NEEDING_PROMPT,
            runtime="fake",
            chain=False,
            surface="repl",
            from_playbook=True,
        ),
        ConversationState(),
    )
    assert io.keys == [REPO_CLARIFY]
    assert repo_clarify.AUTO_ANSWER_NOTICE not in _record_notices(project, outcome.run_id)


async def test_two_explicit_paths_on_the_console_still_ask(project: Path) -> None:
    """Why/What: with two candidate repositories the project root is not the
    only sensible answer, so a ui turn still raises repo.clarify, playbook or
    not (MAE-240). Test: this test."""
    for name in ("svc-a", "svc-b"):
        (project / name).mkdir()
    seen: list[str] = []

    async def record(message: str) -> None:
        seen.append(message)

    io = StubIO()
    paths = " Compare ./svc-a and ./svc-b ."
    await clarify_repo_path(
        io, "Analyze the codebase." + paths, [], None, project, on_auto_answer=record
    )
    _docs_only(project)
    await clarify_repo_path(
        io,
        CODE_NEEDING_PROMPT + paths,
        [],
        None,
        project,
        from_playbook=True,
        on_auto_answer=record,
    )
    assert io.keys == [REPO_CLARIFY, REPO_CLARIFY] and seen == []


async def test_inner_cancellation_notifies_once_but_esc_esc_does_not(project: Path) -> None:
    """Why (#23 review): a stray CancelledError inside pm.handle used to end
    the turn silently; Esc Esc already prints "Cancelled by user.".
    What: inner cancel -> exactly one ("info", "Cancelled."); TUICancelled
    from the renderer -> cancelled with no extra notice.
    Test: this test.
    """

    def cancel() -> None:
        raise asyncio.CancelledError

    io = StubIO()
    outcome = await _service(project, [], io=io, on_call=cancel).run(
        TurnRequest(text="hello", runtime="fake", chain=False), ConversationState()
    )
    assert outcome.cancelled and io.notices == [("info", "Cancelled.")]

    class EscEscRenderer(StubRenderer):
        async def execute(self, turn, *, turn_number):
            raise TUICancelled

    io = StubIO()
    outcome = await _service(project, [], io=io, renderer=EscEscRenderer()).run(
        TurnRequest(text="hello", runtime="fake", chain=False), ConversationState()
    )
    assert outcome.cancelled and outcome.executed and io.notices == []


# --- HeadlessIO ---------------------------------------------------------------------


async def test_headless_io_with_answers_drives_a_full_turn(project: Path) -> None:
    """Why: headless callers (tests, scripts, the API) must run a playbook turn
    with inputs and no terminal.
    What: HeadlessIO(answers={key: value}) answers the input; the turn completes.
    Test: this test.
    """
    io = HeadlessIO(answers={playbook_input_key("golden-001", "client"): "Acme Corp"})
    calls: list[dict[str, Any]] = []
    state = _playbook_state()
    outcome = await _service(project, calls, io=io).run(_playbook_request(), state)
    assert outcome.result is not None and not outcome.cancelled and outcome.session_id
    assert io.asked == [CLIENT_KEY] and "Acme Corp" in calls[0]["prompt"]
    assert len(state.history) == 2
    assert _sessions(project)  # positive control for the "no session saved" checks


async def test_headless_io_defaults() -> None:
    """Why/What: unseeded headless never approves or invents answers:
    confirm False, select/checkbox/text/rulings None; seeded keys win.
    Test: this test."""
    io = HeadlessIO(answers={"k": "v"})
    batch = AwaitingInputBatch(questions=[AwaitedQuestion(id="Q1", question="?")])
    assert await io.confirm(ESCALATION_CONFIRM, "m", default=True) is False
    assert await io.select("x", "m", [Choice("a", "a")]) is None
    assert await io.checkbox("x", "m", []) is None
    assert await io.text("k", "m") == "v"
    assert await io.rulings(batch) is None
    await io.notify("error", "logged")
    assert io.asked == [ESCALATION_CONFIRM, "x", "x", "k", AWAITING_RULINGS]


async def test_unseeded_headless_playbook_turn_is_cancelled(project: Path) -> None:
    """Why/What: with nobody to answer a playbook input, the turn cancels
    instead of sending "{client}" to the agent. Test: this test."""
    calls: list[dict[str, Any]] = []
    outcome = await _service(project, calls).run(_playbook_request(), _playbook_state())
    assert outcome.cancelled and calls == []


async def test_esc_as_none() -> None:
    """Why/What: OperatorCancelled and None are the same answer. Test: this test."""

    async def raises() -> str:
        raise OperatorCancelled

    async def value() -> str:
        return "v"

    assert await esc_as_none(raises()) is None
    assert await esc_as_none(value()) == "v"
    assert issubclass(TUICancelled, OperatorCancelled)


# --- project_root, not the process cwd ------------------------------------------------


async def test_turn_uses_project_root_not_cwd(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why (#23 review): the web server's cwd need not be the project.
    What: cwd elsewhere; the playbook template (agent hint, inputs) and the
    awaiting marker still resolve under TurnService.project_root.
    Test: this test.
    """
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    marker = marker_path(project)
    io = StubIO(answers={AWAITING_RULINGS: {"Q1": "yes"}})
    calls: list[dict[str, Any]] = []
    await _service(
        project, calls, io=io, on_call=lambda: marker.write_text(MARKER_YAML, encoding="utf-8")
    ).run(_playbook_request(), _playbook_state())
    assert io.keys == [CLIENT_KEY, AWAITING_RULINGS]
    assert "You analyze project briefs." in (calls[0]["config"].system_prompt or "")
    assert not marker.exists()
    assert (project / ".open-maestro" / "prompt_inputs.yaml").exists()
    # (ProjectManager itself still reads Path.cwd(); design §7.3: one project per process.)
    assert not (elsewhere / ".open-maestro" / "prompt_inputs.yaml").exists()


async def test_repo_clarification_resolves_paths_under_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why/What: relative paths in the prompt and typed paths resolve against
    the project root. Test: "./sub" auto-clarifies; "Other local path" -> "other"."""
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    (root / "other").mkdir()
    monkeypatch.chdir(tmp_path)
    updated, path = await clarify_repo_path(
        StubIO(), "analyze the codebase in ./sub", [], None, root
    )
    assert path == (root / "sub").resolve() and "[Clarified repo location" in updated

    io = StubIO(answers={REPO_CLARIFY: "__other__", REPO_CLARIFY_PATH: "other"})
    _, path = await clarify_repo_path(io, f"analyze {REMOTE} please", [], None, root)
    assert io.keys == [REPO_CLARIFY, REPO_CLARIFY_PATH] and path == (root / "other").resolve()


# --- clone flows (repo.clarify.*) ----------------------------------------------------


@pytest.fixture
def clone_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Why/What: a project root, gh "installed", a fake org listing, and
    _clone_repo recording (url, dest) and creating dest. Test: clone tests."""
    root = tmp_path / "root"
    root.mkdir()
    cloned: list[tuple[str, Path]] = []

    def fake_clone(url: str, path: Path) -> None:
        cloned.append((url, path))
        path.mkdir(parents=True)

    monkeypatch.setattr(repo_clarify, "_clone_repo", fake_clone)
    monkeypatch.setattr(repo_clarify.shutil, "which", lambda _name: "/usr/bin/gh")
    monkeypatch.setattr(
        repo_clarify,
        "_list_org_repos",
        lambda org: [
            {"name": "api", "description": "API", "url": "https://github.com/acme/api"},
            {"name": "web", "description": None, "url": "https://github.com/acme/web"},
        ],
    )
    return root, cloned


async def test_clone_prompt_flow_asks_url_then_destination(clone_env) -> None:
    """Why/What: "Clone remote repo..." -> URL text -> destination text
    (default cwd/<repo>) -> clone -> clarified prompt. Test: this test."""
    root, cloned = clone_env
    url = "https://github.com/acme/tool"
    io = StubIO(answers={REPO_CLARIFY: "__clone_prompt__", REPO_CLARIFY_URL: f" {url} "})
    io.answers[REPO_CLARIFY_CLONE_PATH] = ""  # Enter keeps the default
    updated, path = await clarify_repo_path(io, "analyze the codebase", [], None, root)
    dest = (root / "tool").resolve()
    assert io.keys == [REPO_CLARIFY, REPO_CLARIFY_URL, REPO_CLARIFY_CLONE_PATH]
    assert io.details[2] == {"default": str(root.resolve() / "tool")}
    assert cloned == [(url, dest)] and path == dest
    assert updated.endswith(f"[Clarified repo location: analyze the codebase at {dest}]")
    assert io.notices == [("info", f"Cloning {url} into {dest}...")]


async def test_org_url_switches_to_org_flow_and_clones_checked_repos(clone_env) -> None:
    """Why/What: a typed org URL -> org flow without asking the org; checked
    names map back to repos; unknown names are ignored. Test: this test."""
    root, cloned = clone_env
    io = StubIO(
        answers={
            REPO_CLARIFY: "__clone_prompt__",
            REPO_CLARIFY_URL: "https://github.com/acme",
            REPO_CLARIFY_ORG_REPOS: ["web", "ghost"],
            REPO_CLARIFY_ORG_DIR: "",
        }
    )
    updated, path = await clarify_repo_path(io, "analyze the codebase", [], None, root)
    target = (root / "acme").resolve()
    assert path == target and cloned == [("https://github.com/acme/web", target / "web")]
    assert io.keys == [REPO_CLARIFY, REPO_CLARIFY_URL, REPO_CLARIFY_ORG_REPOS, REPO_CLARIFY_ORG_DIR]
    assert [(c.title, c.value) for c in io.details[2]["choices"]] == [
        ("api — API", "api"),
        ("web — ", "web"),
    ]
    assert io.details[3] == {"default": str(root.resolve() / "acme")}
    assert "contains these cloned repositories: web." in updated
    assert [m for _, m in io.notices] == [
        "That URL is a GitHub organization, not a repository — switching to org repo selection.",
        "Listing repositories for acme...",
        "  cloning web...",
    ]


@pytest.mark.parametrize(
    ("answers", "asked"),
    [
        ({REPO_CLARIFY: "__clone_prompt__"}, [REPO_CLARIFY, REPO_CLARIFY_URL]),
        (
            {REPO_CLARIFY: "__clone_prompt__", REPO_CLARIFY_URL: "https://github.com/a/b"},
            [REPO_CLARIFY, REPO_CLARIFY_URL, REPO_CLARIFY_CLONE_PATH],
        ),
        ({REPO_CLARIFY: "__org__"}, [REPO_CLARIFY, REPO_CLARIFY_ORG]),
        (
            {REPO_CLARIFY: "__org__", REPO_CLARIFY_ORG: "acme"},
            [REPO_CLARIFY, REPO_CLARIFY_ORG, REPO_CLARIFY_ORG_REPOS],
        ),
        (
            {REPO_CLARIFY: "__org__", REPO_CLARIFY_ORG: "acme", REPO_CLARIFY_ORG_REPOS: ["api"]},
            [REPO_CLARIFY, REPO_CLARIFY_ORG, REPO_CLARIFY_ORG_REPOS, REPO_CLARIFY_ORG_DIR],
        ),
        ({REPO_CLARIFY: "__other__"}, [REPO_CLARIFY, REPO_CLARIFY_PATH]),
    ],
)
async def test_esc_at_any_clone_step_leaves_prompt_unclarified(
    clone_env, answers: dict[str, Any], asked: list[str]
) -> None:
    """Why/What: Esc (None) at each step of every branch returns (prompt, None)
    and clones nothing, as the REPL always did. Test: this test."""
    root, cloned = clone_env
    io = StubIO(answers=answers)
    assert await clarify_repo_path(io, "analyze the codebase", [], None, root) == (
        "analyze the codebase",
        None,
    )
    assert io.keys == asked and cloned == []


# --- TerminalIO -----------------------------------------------------------------------


class _FakeQuestionary:
    """Why/What: records each questionary constructor call (kind, message,
    kwargs) and answers with ``result`` (an exception class is raised).
    Test: used by the TerminalIO tests below."""

    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.Choice = lambda title=None, value=None: ("choice", title, value)

    def _question(self, kind: str):
        def make(message: str, **kwargs: Any) -> Any:
            self.calls.append((kind, message, kwargs))
            run = AsyncMock(
                side_effect=self.result
                if isinstance(self.result, type) and issubclass(self.result, BaseException)
                else None,
                return_value=self.result,
            )
            return types.SimpleNamespace(
                application=types.SimpleNamespace(run_async=run, key_bindings=None)
            )

        return make

    def __getattr__(self, kind: str) -> Any:
        return self._question(kind)


def _tio(read_line=None, ask_rulings=None) -> TerminalIO:
    async def no_line(prompt: str) -> str:
        raise AssertionError("unexpected line read")

    async def no_rulings(batch):
        raise AssertionError("unexpected rulings")

    return TerminalIO(
        read_line=read_line or no_line, read_simple=input, ask_rulings=ask_rulings or no_rulings
    )


@pytest.fixture
def fake_q(monkeypatch: pytest.MonkeyPatch):
    def install(result: Any) -> _FakeQuestionary:
        fake = _FakeQuestionary(result)
        monkeypatch.setitem(sys.modules, "questionary", fake)
        return fake

    return install


async def test_terminal_confirm_passes_through(fake_q) -> None:
    """Why/What: confirm -> questionary.confirm(message, default); Esc -> None.
    Test: this test."""
    fake = fake_q(True)
    assert await _tio().confirm(ESCALATION_CONFIRM, "Escalate?", default=True) is True
    assert fake.calls == [("confirm", "Escalate?", {"default": True})]
    fake_q(TUICancelled)
    assert await _tio().confirm(ESCALATION_CONFIRM, "Escalate?") is None


async def test_terminal_select_and_checkbox_pass_through(fake_q) -> None:
    """Why/What: Choice(title, value) -> questionary.Choice; the value comes back.
    Test: this test."""
    fake = fake_q("b")
    choices = [Choice("A", "a"), Choice("B", "b")]
    assert await _tio().select(REPO_CLARIFY, "Which?", choices) == "b"
    assert fake.calls == [
        ("select", "Which?", {"choices": [("choice", "A", "a"), ("choice", "B", "b")]})
    ]
    fake = fake_q(["a"])
    assert await _tio().checkbox("k", "Pick", choices) == ["a"]
    assert fake.calls[0][0] == "checkbox"
    fake_q(TUICancelled)
    assert await _tio().select(REPO_CLARIFY, "Which?", choices) is None


async def test_terminal_text_uses_questionary_except_for_playbook_inputs(
    fake_q, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why: playbook answers were always cooked-mode line reads ("? q [d]: "),
    which piped stdin (the golden test) depends on.
    What: other keys -> questionary.text(message, default, multiline);
    playbook keys -> read_line with the bracketed default; EOF -> "".
    Test: this test.
    """
    fake = fake_q("typed")
    assert await _tio().text(REPO_CLARIFY_PATH, "Path:", default="/x") == "typed"
    assert fake.calls == [("text", "Path:", {"default": "/x", "multiline": False})]

    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    shown: list[str] = []

    async def read_line(prompt: str) -> str:
        shown.append(prompt)
        return " answer "

    assert await _tio(read_line).text(CLIENT_KEY, "Which client?", "Acme") == " answer "
    assert shown == ["? Which client? [Acme]: "]

    async def eof(prompt: str) -> str:
        raise EOFError

    assert await _tio(eof).text(CLIENT_KEY, "Which client?") == ""
    assert len(fake.calls) == 1  # the playbook path never touched questionary


async def test_terminal_rulings_and_notify(capsys: pytest.CaptureFixture[str]) -> None:
    """Why/What: rulings delegate to the REPL's Q&A dialogue; info notices go
    to stdout, warnings/errors to stderr. Test: this test."""
    batch = AwaitingInputBatch(questions=[AwaitedQuestion(id="Q1", question="?")])
    seen: list[AwaitingInputBatch] = []

    async def ask(b: AwaitingInputBatch) -> dict[str, str]:
        seen.append(b)
        return {"Q1": "yes"}

    io = _tio(ask_rulings=ask)
    assert await io.rulings(batch) == {"Q1": "yes"} and seen == [batch]
    await io.notify("info", "to stdout")
    await io.notify("error", "to stderr")
    out = capsys.readouterr()
    assert out.out == "to stdout\n" and out.err == "to stderr\n"
