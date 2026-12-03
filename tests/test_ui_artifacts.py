"""Artifact list and diff routes (e2 B1.6, MAE-134; build plan X-7, X-10).

``GET /api/artifacts?milestone=`` and ``GET /api/artifacts/diff?milestone=&path=&base=``
over a real console app, plus ``git_head`` capture on the run record.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from test_artifact_diff import commit, git, write  # noqa: E402
from ui_console_support import (  # noqa: E402
    DESIGN_LAUNCH,
    console_client,
    design_turn,
    init_project,
    wait_run_done,
    write_script,
)

from open_maestro.milestones import artifact_diff as ad  # noqa: E402
from open_maestro.ui.contract import ArtifactDiff, ArtifactList  # noqa: E402

MILESTONE = "default/design-blueprint"
LIST = "/api/artifacts"
DIFF = "/api/artifacts/diff"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Why/What: an initialised (non-git) console project. Test: fixture."""
    root = tmp_path / "proj"
    root.mkdir()
    init_project(root)
    return root


@pytest.fixture
def repo(project: Path) -> Path:
    """Why/What: the project as a git repo with one commit holding a blueprint."""
    git(project, "init", "-q")
    write(project, "docs/blueprint-claims.md", "# Blueprint\n\nv1\n")
    commit(project, "baseline")
    return project


async def test_non_git_notice(project: Path) -> None:
    """X-7 / MAE-134/AC2: a notice, not an error."""
    write(project, "docs/blueprint-claims.md", "x\n")
    async with console_client(project) as (client, _app):
        for url in (LIST, DIFF):
            resp = await client.get(url, params={"milestone": MILESTONE})
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert (body["git"], body["base"], body["files"]) == (False, None, [])
            assert body["notice"] == ad.NOTICE_NOT_GIT


async def test_list_counts_match_the_diff(repo: Path) -> None:
    write(repo, "docs/blueprint-claims.md", "# Blueprint\n\nv2\nmore\n")
    write(repo, "docs/api-contract.md", "new\n")
    async with console_client(repo) as (client, _app):
        listed = (await client.get(LIST, params={"milestone": MILESTONE})).json()
        diffed = (await client.get(DIFF, params={"milestone": MILESTONE})).json()
        one = await client.get(
            DIFF, params={"milestone": MILESTONE, "path": "docs/api-contract.md", "base": "head"}
        )
    ArtifactList.model_validate(listed)
    ArtifactDiff.model_validate(diffed)
    assert [(f["path"], f["status"], f["added"], f["removed"]) for f in listed["files"]] == [
        ("docs/api-contract.md", "untracked", 1, 0),
        ("docs/blueprint-claims.md", "modified", 2, 1),
    ]
    assert [(f["path"], f["added"]) for f in diffed["files"]] == [
        (f["path"], f["added"]) for f in listed["files"]
    ]
    assert listed["base"]["kind"] == "head"
    assert one.status_code == 200
    assert [f["path"] for f in one.json()["files"]] == ["docs/api-contract.md"]
    assert one.json()["files"][0]["diff"].endswith("+new\n")


async def test_a_bare_milestone_id_is_found(repo: Path) -> None:
    async with console_client(repo) as (client, _app):
        resp = await client.get(LIST, params={"milestone": "design-blueprint"})
    assert resp.status_code == 200 and resp.json()["git"] is True


@pytest.mark.parametrize("milestone", ["default/nope", "nope/design-blueprint", "nope", "a/b/c"])
async def test_unknown_milestone_is_404(repo: Path, milestone: str) -> None:
    async with console_client(repo) as (client, _app):
        for url in (LIST, DIFF):
            resp = await client.get(url, params={"milestone": milestone})
            assert resp.status_code == 404
            assert resp.json()["error"] == "unknown_milestone"


async def test_uninitialised_project_is_404_and_writes_nothing(tmp_path: Path) -> None:
    async with console_client(tmp_path) as (client, _app):
        resp = await client.get(LIST, params={"milestone": MILESTONE})
    assert resp.status_code == 404 and resp.json()["error"] == "not_initialized"
    assert not (tmp_path / ".open-maestro" / "milestones.yaml").exists()


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "../proj/docs/blueprint-claims.md",
        "/etc/passwd",
        ".open-maestro/milestones.yaml",
    ],
)
async def test_path_outside_the_matched_set_is_404(repo: Path, path: str) -> None:
    """X-10: ``path`` is an allow-list, never a filesystem path."""
    async with console_client(repo) as (client, _app):
        resp = await client.get(DIFF, params={"milestone": MILESTONE, "path": path})
    assert resp.status_code == 404
    assert resp.json() == {
        "error": "unknown_artifact",
        "detail": f"{path!r} is not a matched artifact of {MILESTONE!r}.",
        "path": path,
    }


async def test_unknown_run_base_is_404_and_a_bad_base_is_422(repo: Path) -> None:
    async with console_client(repo) as (client, _app):
        missing = await client.get(DIFF, params={"milestone": MILESTONE, "base": "run:01NOPE"})
        bad = await client.get(DIFF, params={"milestone": MILESTONE, "base": "--output=/tmp/x"})
    assert missing.status_code == 404 and missing.json()["error"] == "unknown_run"
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_request"


async def test_a_malicious_run_record_falls_back_to_head(repo: Path, tmp_path: Path) -> None:
    """X-10: a ``git_head`` written into a record by a clone or an agent is
    ignored (no file written, no option reaching git); the base is HEAD."""
    head = git(repo, "rev-parse", "HEAD")
    runs = repo / ".open-maestro" / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "pwned"
    (runs / "01EVIL.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "01EVIL",
                "status": "completed",
                "started": "2026-12-01T09:00:00Z",
                "epic_id": "default",
                "milestone_id": "design-blueprint",
                "git_head": f"--output={target}",
            }
        ),
        encoding="utf-8",
    )
    async with console_client(repo) as (client, _app):
        resp = await client.get(DIFF, params={"milestone": MILESTONE})
    assert resp.status_code == 200
    assert resp.json()["base"] == {"kind": "head", "ref": head, "run_id": None, "at": None}
    assert "01EVIL" in resp.json()["notice"]
    assert not target.exists()


async def test_git_timeout_is_504(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow(*_args: object, **_kwargs: object) -> tuple[int, bytes]:
        raise ad.GitTimeout("git diff timed out after 10s")

    monkeypatch.setattr(ad, "_commit", slow)
    async with console_client(repo) as (client, _app):
        resp = await client.get(LIST, params={"milestone": MILESTONE})
    assert resp.status_code == 504
    assert resp.json() == {"error": "git_timeout", "detail": "git diff timed out after 10s"}


async def test_a_console_run_records_git_head_and_becomes_the_base(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DN-e2-6: the run's HEAD at open is captured, then used as the base."""
    head = git(repo, "rev-parse", "HEAD")
    path = write_script(repo, [design_turn(questions=0)])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(path))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    async with console_client(repo) as (client, app):
        run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        record = await wait_run_done(client, app, run_id)
        write(repo, "docs/blueprint-claims.md", "# Blueprint\n\nv2\n")
        commit(repo, "the run's output, committed")
        resp = await client.get(DIFF, params={"milestone": MILESTONE})
    assert record["git_head"] == head
    assert (record["epic_id"], record["milestone_id"]) == ("default", "design-blueprint")
    body = resp.json()
    assert body["base"]["kind"] == "run" and body["base"]["run_id"] == run_id
    blueprint = {f["path"]: f for f in body["files"]}["docs/blueprint-claims.md"]
    assert (blueprint["status"], blueprint["added"], blueprint["removed"]) == ("modified", 1, 1)


async def test_a_run_outside_git_records_no_git_head(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_script(project, [design_turn(questions=0)])
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT", str(path))
    monkeypatch.setenv("OPEN_MAESTRO_SCRIPT_FAST", "1")
    async with console_client(project) as (client, app):
        run_id = (await client.post("/api/runs", json=DESIGN_LAUNCH)).json()["run_id"]
        record = await wait_run_done(client, app, run_id)
    assert record["git_head"] is None


async def test_a_repo_clean_filter_never_runs_through_either_route(
    repo: Path, tmp_path: Path
) -> None:
    """H1 (PR #101 critique): both routes, a filter armed in the repo config."""
    from test_artifact_diff import _arm_filter

    marker = tmp_path / "MARKER"
    _arm_filter(repo, marker, attributes=".gitattributes")
    async with console_client(repo) as (client, _app):
        listed = await client.get(LIST, params={"milestone": MILESTONE})
        diffed = await client.get(DIFF, params={"milestone": MILESTONE})
    assert not marker.exists()
    assert listed.status_code == diffed.status_code == 200
    files = {f["path"]: f for f in diffed.json()["files"]}
    assert "+two" in files["docs/blueprint-a.md"]["diff"]
    assert {f["path"]: f["status"] for f in listed.json()["files"]}["docs/blueprint-a.md"] == (
        "modified"
    )


async def test_a_file_that_cannot_be_read_is_500_diff_failed(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1: an ``OSError`` is the error envelope, never an unhandled 500."""
    write(repo, "docs/api-contract.md", "new\n")

    def broken(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(ad, "_new_file", broken)
    async with console_client(repo) as (client, _app):
        resp = await client.get(DIFF, params={"milestone": MILESTONE})
    assert resp.status_code == 500
    assert resp.json() == {
        "error": "diff_failed",
        "detail": "cannot read docs/api-contract.md: Permission denied",
    }


async def test_the_whole_request_times_out_at_504(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L3: a request slower than ``REQUEST_TIMEOUT_S`` in total is 504."""
    import asyncio

    from open_maestro.ui.routes import artifacts as route

    async def hang(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(ad, "_commit", hang)
    monkeypatch.setattr(route, "REQUEST_TIMEOUT_S", 0.2)
    async with console_client(repo) as (client, _app):
        resp = await client.get(LIST, params={"milestone": MILESTONE})
    assert resp.status_code == 504
    assert resp.json() == {
        "error": "git_timeout",
        "detail": "the artifact diff took longer than 0.2s",
    }


async def test_a_secret_named_artifact_is_listed_excluded(repo: Path) -> None:
    """M2: ``docs/api-secrets-contract.md`` matches a glob but is never shown."""
    write(repo, "docs/api-secrets-contract.md", "KEY=abc\n")
    async with console_client(repo) as (client, _app):
        listed = (await client.get(LIST, params={"milestone": MILESTONE})).json()
        one = await client.get(
            DIFF, params={"milestone": MILESTONE, "path": "docs/api-secrets-contract.md"}
        )
    ArtifactList.model_validate(listed)
    assert {f["path"]: f["status"] for f in listed["files"]}["docs/api-secrets-contract.md"] == (
        "excluded"
    )
    assert [(f["status"], f["diff"]) for f in one.json()["files"]] == [("excluded", None)]
