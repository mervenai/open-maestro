"""Milestone artifact diff (e2 B1.6, MAE-134; DN-e2-6).

Build plan ``docs/build-plan-e2-gates-review.md`` §3.1 row B1.6: temp git
repos with committed, staged, unstaged and untracked artifact changes; the
base from the earliest retained run record with a ``git_head``; ``base=head``;
unborn HEAD; ``unchanged``; the detector's glob semantics; untrusted
``git_head`` values; binary and >256 KiB files; ``.git/index`` untouched.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from open_maestro.milestones import artifact_diff as ad
from open_maestro.milestones import safe_git
from open_maestro.milestones.artifact_diff import (
    NOTICE_NO_COMMITS,
    NOTICE_NOT_GIT,
    GitTimeout,
    UnknownArtifact,
    UnknownRun,
    list_artifacts,
    matched_files,
    milestone_diff,
)
from open_maestro.milestones.detector import MilestoneDetector
from open_maestro.milestones.models import Artifact, Milestone
from open_maestro.turns.records import RunRecord, RunRecordStore

EPIC = "default"
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

#: The default template's design-blueprint globs.
MILESTONE = Milestone(
    id="design-blueprint",
    name="Design Blueprint",
    order=3,
    weight=15,
    artifacts=[
        Artifact(path="docs/blueprint*.md"),
        Artifact(path="docs/*spec*.md"),
        Artifact(path="docs/*contract*.md"),
        Artifact(path="docs/jira*.csv", required=False),
    ],
)


def git(root: Path, *args: str) -> str:
    """Why/What: run git in ``root`` with no user or system config (hooks,
    signing and aliases off); returns stdout. Test: helper."""
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    out = subprocess.run(
        ["git", "-C", str(root), *args], env=env, check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def write(root: Path, rel: str, text: str | bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def commit(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", message)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Why/What: an empty git repo (unborn HEAD). Test: fixture."""
    root = tmp_path / "proj"
    root.mkdir()
    git(root, "init", "-q")
    return root


def record(root: Path, run_id: str, minutes: int, git_head: str | None, **extra: str) -> None:
    """Why/What: a retained run record of the milestone (``open`` writes it)."""
    fields = {"epic_id": EPIC, "milestone_id": MILESTONE.id, **extra}
    RunRecordStore(root).open(
        RunRecord(id=run_id, started=T0 + timedelta(minutes=minutes), git_head=git_head, **fields)
    )


def by_path(result: ad.ArtifactDiff) -> dict[str, ad.ArtifactFileDiff]:
    return {f.path: f for f in result.files}


async def test_committed_staged_unstaged_untracked_deleted_and_unchanged(repo: Path) -> None:
    """Base = the run's git_head; every change since it, committed or not."""
    write(repo, "docs/blueprint-a.md", "one\ntwo\n")
    write(repo, "docs/api-contract.md", "c1\nc2\n")
    write(repo, "docs/old-spec.md", "gone\n")
    write(repo, "docs/stable-spec.md", "same\n")
    write(repo, "README.md", "not an artifact\n")
    base = commit(repo, "base")
    record(repo, "01RUN", 0, base)
    write(repo, "docs/blueprint-a.md", "one\nTWO\nthree\n")
    commit(repo, "committed change after the run opened")
    write(repo, "docs/new-spec.md", "staged\n")
    git(repo, "add", "docs/new-spec.md")
    write(repo, "docs/api-contract.md", "c1\n")
    (repo / "docs/old-spec.md").unlink()
    write(repo, "docs/jira-export.csv", "id,title\n1,x\n")

    result = await milestone_diff(repo, EPIC, MILESTONE)

    assert result.git is True and result.notice is None
    assert result.base is not None and result.base.kind == "run"
    assert (result.base.ref, result.base.run_id) == (base, "01RUN")
    files = by_path(result)
    assert {p: (f.status, f.added, f.removed) for p, f in files.items()} == {
        "docs/api-contract.md": ("modified", 0, 1),
        "docs/blueprint-a.md": ("modified", 2, 1),
        "docs/jira-export.csv": ("untracked", 2, 0),
        "docs/new-spec.md": ("added", 1, 0),
        "docs/old-spec.md": ("deleted", 0, 1),
        "docs/stable-spec.md": ("unchanged", 0, 0),
    }
    assert "+TWO\n+three\n" in (files["docs/blueprint-a.md"].diff or "")
    assert (files["docs/old-spec.md"].diff or "").startswith("diff --git a/docs/old-spec.md")
    assert files["docs/stable-spec.md"].diff is None
    untracked = files["docs/jira-export.csv"].diff or ""
    assert untracked.splitlines()[:5] == [
        "diff --git a/docs/jira-export.csv b/docs/jira-export.csv",
        "new file mode 100644",
        "--- /dev/null",
        "+++ b/docs/jira-export.csv",
        "@@ -0,0 +1,2 @@",
    ]
    listed = await list_artifacts(repo, EPIC, MILESTONE)
    assert [(f.path, f.status, f.added, f.removed) for f in listed.files] == [
        (f.path, f.status, f.added, f.removed) for f in result.files
    ]


async def test_base_is_the_earliest_retained_run_with_a_git_head(repo: Path) -> None:
    write(repo, "docs/blueprint-a.md", "v1\n")
    first = commit(repo, "c1")
    write(repo, "docs/blueprint-a.md", "v2\n")
    second = commit(repo, "c2")
    record(repo, "01A-NOHEAD", 0, None)  # earliest, but no git_head: skipped
    record(repo, "01B", 5, first)
    record(repo, "01C", 10, second)
    record(repo, "01Z-OTHER", -5, first, milestone_id="build-planning")  # other milestone

    result = await milestone_diff(repo, EPIC, MILESTONE)

    assert result.base is not None
    assert (result.base.kind, result.base.run_id, result.base.ref) == ("run", "01B", first)
    assert result.base.at == (T0 + timedelta(minutes=5)).isoformat()
    assert by_path(result)["docs/blueprint-a.md"].status == "modified"


async def test_base_head_and_run_overrides(repo: Path) -> None:
    write(repo, "docs/blueprint-a.md", "v1\n")
    first = commit(repo, "c1")
    write(repo, "docs/blueprint-a.md", "v2\n")
    head = commit(repo, "c2")
    record(repo, "01B", 5, first)

    at_head = await milestone_diff(repo, EPIC, MILESTONE, base="head")
    at_run = await milestone_diff(repo, EPIC, MILESTONE, base="run:01B")

    assert at_head.base is not None and (at_head.base.kind, at_head.base.ref) == ("head", head)
    assert by_path(at_head)["docs/blueprint-a.md"].status == "unchanged"
    assert at_run.base is not None and at_run.base.run_id == "01B"
    assert by_path(at_run)["docs/blueprint-a.md"].status == "modified"
    with pytest.raises(UnknownRun):
        await milestone_diff(repo, EPIC, MILESTONE, base="run:01MISSING")
    with pytest.raises(UnknownRun):
        await milestone_diff(repo, EPIC, MILESTONE, base="run:..")


async def test_no_run_record_means_head(repo: Path) -> None:
    write(repo, "docs/blueprint-a.md", "v1\n")
    head = commit(repo, "c1")
    write(repo, "docs/blueprint-a.md", "v2\n")

    result = await milestone_diff(repo, EPIC, MILESTONE)

    assert result.base is not None and (result.base.kind, result.base.ref) == ("head", head)
    assert by_path(result)["docs/blueprint-a.md"].status == "modified"


async def test_unborn_head_shows_every_file_as_new(repo: Path) -> None:
    write(repo, "docs/blueprint-a.md", "a\nb\n")
    write(repo, "docs/api-contract.md", "c\n")
    git(repo, "add", "docs/api-contract.md")
    record(repo, "01RUN", 0, None)

    result = await milestone_diff(repo, EPIC, MILESTONE)

    assert (result.git, result.base, result.notice) == (True, None, NOTICE_NO_COMMITS)
    files = by_path(result)
    assert {p: (f.status, f.added) for p, f in files.items()} == {
        "docs/api-contract.md": ("added", 1),
        "docs/blueprint-a.md": ("untracked", 2),
    }
    assert "+a\n+b\n" in (files["docs/blueprint-a.md"].diff or "")


async def test_not_a_git_repo_is_a_notice(tmp_path: Path) -> None:
    write(tmp_path, "docs/blueprint-a.md", "a\n")

    result = await milestone_diff(tmp_path, EPIC, MILESTONE)

    assert (result.git, result.notice, result.base, result.files) == (
        False,
        NOTICE_NOT_GIT,
        None,
        [],
    )


async def test_missing_git_binary_is_a_notice(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(safe_git, "_GIT_ARGV", (str(repo / "no-such-git"),))

    result = await milestone_diff(repo, EPIC, MILESTONE)

    assert (result.git, result.notice) == (False, NOTICE_NOT_GIT)


@pytest.mark.parametrize(
    "bad_head",
    [
        "--output={tmp}/written",
        "HEAD~1",
        ":(glob)**",
        "a" * 39,
        "f" * 40,  # well-formed, not an object here
        "--exec=touch {tmp}/written",
    ],
)
async def test_an_untrusted_git_head_falls_back_to_head(
    repo: Path, tmp_path: Path, bad_head: str
) -> None:
    """X-10: a record's git_head is attacker-writable data."""
    write(repo, "docs/blueprint-a.md", "v1\n")
    commit(repo, "c1")
    write(repo, "docs/blueprint-a.md", "v2\n")
    head = commit(repo, "c2")
    record(repo, "01EVIL", 0, bad_head.format(tmp=tmp_path))

    result = await milestone_diff(repo, EPIC, MILESTONE)

    assert result.base is not None and (result.base.kind, result.base.ref) == ("head", head)
    assert result.notice is not None and "01EVIL" in result.notice
    assert not (tmp_path / "written").exists()


async def test_a_tree_sha_is_not_a_commit(repo: Path) -> None:
    write(repo, "docs/blueprint-a.md", "v1\n")
    commit(repo, "c1")
    tree = git(repo, "rev-parse", "HEAD^{tree}")
    record(repo, "01TREE", 0, tree)

    result = await milestone_diff(repo, EPIC, MILESTONE)

    assert result.base is not None and result.base.kind == "head"


async def test_binary_and_large_files_are_flagged(repo: Path) -> None:
    write(repo, "docs/blueprint-bin.md", b"\x00\x01\x02")
    write(repo, "docs/blueprint-big.md", "x\n")
    commit(repo, "c1")
    write(repo, "docs/blueprint-bin.md", b"\x00\x01\x03")
    write(repo, "docs/blueprint-big.md", "line of text\n" * 30_000)  # ~390 KB
    write(repo, "docs/new-spec.md", b"\x00raw")
    write(repo, "docs/huge-contract.md", "y" * 100 + "\n" * 3000 + "z" * 300_000)

    files = by_path(await milestone_diff(repo, EPIC, MILESTONE))

    assert (files["docs/blueprint-bin.md"].binary, files["docs/blueprint-bin.md"].diff) == (
        True,
        None,
    )
    assert (files["docs/new-spec.md"].binary, files["docs/new-spec.md"].status) == (
        True,
        "untracked",
    )
    big = files["docs/blueprint-big.md"]
    assert big.truncated and big.added == 30_000
    assert len((big.diff or "").encode()) <= ad.FILE_DIFF_MAX_BYTES
    huge = files["docs/huge-contract.md"]
    assert huge.truncated and huge.added == 3001
    assert len((huge.diff or "").encode()) <= ad.FILE_DIFF_MAX_BYTES


async def test_a_diff_request_does_not_touch_the_index(repo: Path) -> None:
    write(repo, "docs/blueprint-a.md", "v1\n")
    commit(repo, "c1")
    index = repo / ".git" / "index"
    # A stale stat cache: ``git status`` would refresh (rewrite) the index.
    os.utime(repo / "docs/blueprint-a.md", (1_000_000_000, 1_000_000_000))
    before = index.stat().st_mtime_ns

    await milestone_diff(repo, EPIC, MILESTONE)
    await list_artifacts(repo, EPIC, MILESTONE)

    assert index.stat().st_mtime_ns == before
    assert not (repo / ".git" / "index.lock").exists()


def test_matched_files_equal_the_detector(repo: Path) -> None:
    for rel in ("docs/blueprint-a.md", "docs/sub/blueprint-b.md", "x/docs/blueprint-c.md"):
        write(repo, rel, "x\n")
    detector = MilestoneDetector(repo)
    for artifact in MILESTONE.artifacts:
        assert set(matched_files(repo, MILESTONE.model_copy(update={"artifacts": [artifact]}))) == {
            p.replace(os.sep, "/") for p in detector._match_artifact(artifact)
        }


def test_directory_artifacts_expand_to_files(repo: Path) -> None:
    write(repo, "tests/fixtures/a.json", "{}")
    write(repo, "tests/fixtures/deep/b.json", "{}")
    milestone = MILESTONE.model_copy(update={"artifacts": [Artifact(path="tests/fixtures/")]})

    assert matched_files(repo, milestone) == ["tests/fixtures/a.json", "tests/fixtures/deep/b.json"]


def test_unsafe_globs_and_symlinks_are_skipped(repo: Path, tmp_path: Path) -> None:
    outside = write(tmp_path, "outside/secret-spec.md", "secret\n")
    write(repo, "docs/real-spec.md", "ok\n")
    write(repo, ".open-maestro/runs/x-spec.md", "state\n")
    (repo / "docs" / "link-spec.md").symlink_to(outside)
    milestone = MILESTONE.model_copy(
        update={
            "artifacts": [
                Artifact(path="../outside/*.md"),
                Artifact(path=str(outside)),
                Artifact(path="docs/*spec*.md"),
                Artifact(path=".open-maestro/runs/*"),
                Artifact(path="**/*spec*.md"),
            ]
        }
    )

    assert matched_files(repo, milestone) == ["docs/real-spec.md"]


async def test_path_narrows_to_one_matched_file(repo: Path) -> None:
    write(repo, "docs/blueprint-a.md", "a\n")
    write(repo, "docs/api-contract.md", "c\n")
    commit(repo, "c1")
    write(repo, "docs/blueprint-a.md", "b\n")

    result = await milestone_diff(repo, EPIC, MILESTONE, path="docs/blueprint-a.md")

    assert [f.path for f in result.files] == ["docs/blueprint-a.md"]
    for bad in ("README.md", "../proj/docs/blueprint-a.md", "/etc/passwd", "docs/../docs"):
        with pytest.raises(UnknownArtifact):
            await milestone_diff(repo, EPIC, MILESTONE, path=bad)


async def test_ignored_files_are_not_listed(repo: Path) -> None:
    write(repo, ".gitignore", "docs/scratch-spec.md\n")
    write(repo, "docs/scratch-spec.md", "tmp\n")
    commit(repo, "c1")

    assert [f.path for f in (await milestone_diff(repo, EPIC, MILESTONE)).files] == []


async def test_diff_text_is_redacted(repo: Path) -> None:
    commit_root = write(repo, "docs/blueprint-a.md", "v1\n")
    assert commit_root.exists()
    commit(repo, "c1")
    secret = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
    write(repo, "docs/blueprint-a.md", f"OPENAI_API_KEY={secret}\n")
    write(repo, "docs/new-spec.md", f"token {secret}\n")

    files = by_path(await milestone_diff(repo, EPIC, MILESTONE))

    for rel in ("docs/blueprint-a.md", "docs/new-spec.md"):
        assert secret not in (files[rel].diff or "")
        assert "[REDACTED]" in (files[rel].diff or "")


async def test_git_timeout_raises(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow = write(tmp_path, "slow-git", "#!/bin/sh\nsleep 5\n")
    slow.chmod(slow.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(safe_git, "_GIT_ARGV", (str(slow),))
    monkeypatch.setattr(safe_git, "GIT_TIMEOUT_S", 0.2)

    with pytest.raises(GitTimeout):
        await milestone_diff(repo, EPIC, MILESTONE)


# --- PR #101 critique fix pass ------------------------------------------------


def _arm_filter(repo: Path, marker: Path, *, attributes: str) -> None:
    """Why/What: a repo whose ``*.md`` files go through filter ``x`` (named in
    ``attributes``: ``.gitattributes`` or ``.git/info/attributes``), with
    clean, smudge and process commands that each touch ``marker``."""
    if attributes == ".gitattributes":
        write(repo, ".gitattributes", "*.md filter=x\n")
    write(repo, "docs/blueprint-a.md", "one\n")
    commit(repo, "c1")
    if attributes != ".gitattributes":
        write(repo, ".git/info/attributes", "*.md filter=x\n")
    for key in ("clean", "smudge", "process"):
        git(repo, "config", f"filter.x.{key}", f"sh -c 'touch {marker}; cat'")
    git(repo, "config", "filter.x.required", "true")
    write(repo, "docs/blueprint-a.md", "two\n")


@pytest.mark.parametrize("attributes", [".gitattributes", "info/attributes"])
async def test_a_repo_clean_filter_never_runs(repo: Path, tmp_path: Path, attributes: str) -> None:
    """H1: ``git diff`` runs ``filter.<x>.clean`` on stat-dirty files; the
    diff neutralises every configured filter and reads no work-tree
    attributes, and still shows the change."""
    marker = tmp_path / "MARKER"
    _arm_filter(repo, marker, attributes=attributes)

    diffed = by_path(await milestone_diff(repo, EPIC, MILESTONE))
    listed = await list_artifacts(repo, EPIC, MILESTONE)

    assert not marker.exists()
    blueprint = diffed["docs/blueprint-a.md"]
    assert (blueprint.status, blueprint.added, blueprint.removed) == ("modified", 1, 1)
    assert "+two" in (blueprint.diff or "") and "-one" in (blueprint.diff or "")
    assert [(f.path, f.status) for f in listed.files] == [("docs/blueprint-a.md", "modified")]


async def test_a_promisor_remote_is_never_fetched(repo: Path, tmp_path: Path) -> None:
    """V2-01 (a): in a partial clone git fetches a missing object from the
    promisor remote, running ``remote.<r>.uploadpack``. A run whose recorded
    commit was removed falls back to HEAD with no fetch (``GIT_NO_LAZY_FETCH``,
    ``protocol.allow=never``)."""
    marker = tmp_path / "MARKER"
    write(repo, "docs/blueprint-a.md", "v0\n")
    head = commit(repo, "c0")
    write(repo, "docs/blueprint-a.md", "v1\n")
    gone = commit(repo, "c1")
    record(repo, "01GONE", 0, gone)
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    git(repo, "reflog", "expire", "--expire=now", "--all")
    (repo / ".git" / "objects" / gone[:2] / gone[2:]).unlink()
    for key, value in {
        "core.repositoryformatversion": "1",
        "extensions.partialClone": "origin",
        "remote.origin.url": f"file://{tmp_path}/nowhere",
        "remote.origin.promisor": "true",
        "remote.origin.uploadpack": f"sh -c 'touch {marker}'",
    }.items():
        git(repo, "config", key, value)

    listed = await list_artifacts(repo, EPIC, MILESTONE)
    pinned = await milestone_diff(repo, EPIC, MILESTONE, base="run:01GONE")

    assert not marker.exists()
    for result in (listed, pinned):
        assert result.base is not None and (result.base.kind, result.base.ref) == ("head", head)
        assert result.notice == ad.NOTICE_BAD_RUN_HEAD.format(run_id="01GONE")


def _git_version() -> tuple[int, ...]:
    """Why/What: the installed git's (major, minor). Test: helper."""
    found = re.search(r"(\d+)\.(\d+)", git(Path.cwd(), "--version"))
    return tuple(int(n) for n in found.groups()) if found else (0, 0)


#: The three no-fetch layers of ``safe_git`` (two env vars, one ``-c`` pair).
NO_FETCH_LAYERS = ("GIT_ALLOW_PROTOCOL", "GIT_NO_LAZY_FETCH", "protocol.allow=never")
#: case -> (the one layer kept in force, extra repo config). A repo-level
#: ``protocol.<name>.allow=always`` beats ``-c protocol.allow=never`` (the
#: specific key wins); only ``GIT_ALLOW_PROTOCOL`` overrides every
#: ``protocol.*`` config.
LAYER_CASES = {
    "allow-protocol-env": ("GIT_ALLOW_PROTOCOL", {"protocol.file.allow": "always"}),
    "allow-protocol-env-ext-insteadof": ("GIT_ALLOW_PROTOCOL", {"protocol.ext.allow": "always"}),
    "no-lazy-fetch-env": ("GIT_NO_LAZY_FETCH", {"protocol.file.allow": "always"}),
    "protocol-allow-never": ("protocol.allow=never", {}),
}


@pytest.mark.parametrize("case", list(LAYER_CASES))
async def test_each_no_fetch_layer_alone_stops_a_lazy_fetch_of_a_base_blob(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """V2-01 (a), per layer: the base *blob* is missing, so ``git diff`` itself
    triggers the promisor fetch. Each case drops the other two layers, so
    removing the kept one from ``safe_git`` fails its case."""
    kept, repo_config = LAYER_CASES[case]
    if kept == "GIT_NO_LAZY_FETCH" and _git_version() < (2, 44):
        pytest.skip("GIT_NO_LAZY_FETCH needs git >= 2.44")
    marker = tmp_path / "MARKER"
    upstream = tmp_path / "up"
    upstream.mkdir()
    git(upstream, "init", "-q")
    write(repo, "docs/blueprint-a.md", "base content unique 12345\n")
    base = commit(repo, "c0")
    record(repo, "01BLOB", 0, base)
    blob = git(repo, "rev-parse", f"{base}:docs/blueprint-a.md")
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()  # commit + tree stay
    write(repo, "docs/blueprint-a.md", "changed\n")
    url = f"file://{upstream}"
    if case.endswith("ext-insteadof"):
        url = "evil://"
        git(repo, "config", f"url.ext::sh -c touch% {marker}.insteadOf", "evil://")
    for key, value in {
        "core.repositoryformatversion": "1",
        "extensions.partialClone": "origin",
        "remote.origin.url": url,
        "remote.origin.promisor": "true",
        "remote.origin.partialclonefilter": "blob:none",
        "remote.origin.uploadpack": f"touch {marker}; git-upload-pack",
        **repo_config,
    }.items():
        git(repo, "config", key, value)
    for layer in set(NO_FETCH_LAYERS) - {kept}:
        if layer.startswith("GIT_"):
            monkeypatch.delitem(safe_git._GIT_ENV, layer, raising=False)
        elif layer in (argv := list(safe_git._GIT_ARGV)):
            at = argv.index(layer)
            monkeypatch.setattr(safe_git, "_GIT_ARGV", tuple(argv[: at - 1] + argv[at + 1 :]))

    await list_artifacts(repo, EPIC, MILESTONE)
    await milestone_diff(repo, EPIC, MILESTONE)

    assert not marker.exists()


@pytest.mark.parametrize("gitmodules_ignore", [None, "none"])
async def test_a_submodule_filter_never_runs(
    repo: Path, tmp_path: Path, gitmodules_ignore: str | None
) -> None:
    """V2-01 (b): for each gitlink ``git diff`` runs ``git status`` in the
    submodule, which reads the submodule's own config and attributes, not the
    superproject's filter override. ``--ignore-submodules=all`` stops it; the
    config ``diff.ignoreSubmodules=all`` alone does not, as a ``.gitmodules``
    ``ignore = none`` overrides it. A gitlink is never a changed artifact."""
    marker = tmp_path / "MARKER"
    write(repo, "docs/blueprint-a.md", "v0\n")
    sub = tmp_path / "subsrc"
    sub.mkdir()
    git(sub, "init", "-q")
    write(sub, "f.txt", "s\n")
    commit(sub, "s0")
    for name in ("sub", "gone"):
        add = ("submodule", "add", "-q", str(sub), f"vendor/{name}")
        git(repo, "-c", "protocol.file.allow=always", *add)
    if gitmodules_ignore:
        git(repo, "config", "-f", ".gitmodules", "submodule.vendor/sub.ignore", gitmodules_ignore)
    record(repo, "01SUB", 0, commit(repo, "c1"))
    git(repo, "rm", "--cached", "-q", "vendor/gone")  # a deleted gitlink
    modules = repo / ".git" / "modules" / "vendor" / "sub"
    git(repo, "config", "-f", str(modules / "config"), "filter.x.clean", f"sh -c 'touch {marker}'")
    write(modules, "info/attributes", "* filter=x\n")
    write(repo, "vendor/sub/.gitattributes", "* filter=x\n")
    os.utime(repo / "vendor/sub/f.txt", (1, 1))  # stat-dirty: status would clean it
    milestone = MILESTONE.model_copy(
        update={"artifacts": [*MILESTONE.artifacts, Artifact(path="vendor/")]}
    )

    listed = await list_artifacts(repo, EPIC, milestone)
    diffed = await milestone_diff(repo, EPIC, milestone)

    assert not marker.exists()
    for result in (listed, diffed):
        assert [(f.path, f.status) for f in result.files] == [("docs/blueprint-a.md", "unchanged")]


def _spoil_index(repo: Path, tmp_path: Path, kind: str) -> Path:
    """Why/What: turn the repo's ``.git/index`` into a ``kind`` that
    ``copy_index`` refuses; returns its path. Test: helper."""
    index = repo / ".git" / "index"
    if kind == "symlink":
        index.symlink_to(index.rename(tmp_path / "real-index"))
    elif kind == "oversized":
        with index.open("r+b") as handle:
            handle.truncate(300 * 1024 * 1024)  # sparse: nothing is written
    elif kind == "directory":
        index.unlink()
        index.mkdir()
    else:
        index.chmod(0)
    return index


@pytest.mark.parametrize("kind", ["symlink", "oversized", "directory", "unreadable"])
async def test_a_symlinked_or_oversized_index_is_a_notice(
    repo: Path, tmp_path: Path, kind: str
) -> None:
    """V2-03: ``.git/index`` is agent-writable. A symlink, an index over
    ``INDEX_MAX_BYTES``, a directory or an unreadable index is never copied:
    both routes answer a notice, never a 500 and never a diff against an
    empty index."""
    if kind == "unreadable" and os.geteuid() == 0:
        pytest.skip("root reads a mode-000 file")
    write(repo, "docs/blueprint-a.md", "v1\n")
    commit(repo, "c1")
    index = _spoil_index(repo, tmp_path, kind)

    listed = await list_artifacts(repo, EPIC, MILESTONE)
    diffed = await milestone_diff(repo, EPIC, MILESTONE)

    for result in (listed, diffed):
        assert (result.git, result.notice, result.base, result.files) == (
            False,
            ad.NOTICE_INDEX_REFUSED,
            None,
            [],
        )
    with pytest.raises(safe_git.IndexRefused):
        safe_git.copy_index(str(index), tmp_path / "copy")
    assert not (tmp_path / "copy").exists()


async def test_a_refused_index_leaks_no_file_descriptor(repo: Path, tmp_path: Path) -> None:
    """V2-03: a refused index closes the descriptor it opened; a directory
    index used to leak one per view (``os.fdopen`` raised before owning it)."""
    fd_dir = "/proc/self/fd" if Path("/proc/self/fd").is_dir() else "/dev/fd"
    write(repo, "docs/blueprint-a.md", "v1\n")
    commit(repo, "c1")
    _spoil_index(repo, tmp_path, "directory")
    await list_artifacts(repo, EPIC, MILESTONE)  # warm up the loop's own fds
    before = len(os.listdir(fd_dir))

    for _ in range(50):
        result = await list_artifacts(repo, EPIC, MILESTONE)
        assert result.notice == ad.NOTICE_INDEX_REFUSED

    assert len(os.listdir(fd_dir)) == before


def test_filter_override_and_clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """H1 / L4: the override empties every filter command; no inherited
    ``GIT_*`` variable reaches git."""
    monkeypatch.setenv("GIT_DIR", "/nowhere")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "touch /tmp/x")
    env = safe_git.base_env()
    assert not [k for k in env if k.startswith("GIT_") and k not in safe_git._GIT_ENV]
    assert "PATH" in env
    override = safe_git.filter_override(["x", "a.b"])
    pairs = {
        override[f"GIT_CONFIG_KEY_{n}"]: override[f"GIT_CONFIG_VALUE_{n}"]
        for n in range(int(override["GIT_CONFIG_COUNT"]))
    }
    assert pairs == {
        **{f"filter.{n}.{k}": "" for n in ("x", "a.b") for k in ("clean", "smudge", "process")},
        "filter.x.required": "false",
        "filter.a.b.required": "false",
    }


async def test_an_inherited_git_dir_does_not_steer_the_diff(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    write(repo, "docs/blueprint-a.md", "one\n")
    commit(repo, "c1")
    write(repo, "docs/blueprint-a.md", "two\n")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "nope"))

    files = by_path(await milestone_diff(repo, EPIC, MILESTONE))

    assert files["docs/blueprint-a.md"].status == "modified"


async def test_a_same_size_rewrite_in_the_index_second_is_modified(repo: Path) -> None:
    """The private index keeps the real one's mtime, so git's racy-entry check
    still compares content: a same-size rewrite within the index's own
    timestamp is ``modified`` (``copyfile`` lost it: probe E)."""
    past = (1_000_000_000, 1_000_000_000)
    target = write(repo, "docs/blueprint-a.md", "one\n")
    os.utime(target, past)  # older than the index write: the entry is not smudged
    commit(repo, "c1")
    git(repo, "config", "core.trustctime", "false")  # only size + mtime + inode tell
    write(repo, "docs/blueprint-a.md", "two\n")
    os.utime(target, past)
    os.utime(repo / ".git" / "index", past)  # the index is as old: the entry is racy

    files = by_path(await milestone_diff(repo, EPIC, MILESTONE))

    assert files["docs/blueprint-a.md"].status == "modified"


async def test_many_files_do_not_overflow_argv_and_are_capped(repo: Path) -> None:
    """M1: 30k matched files: no ``E2BIG``; the first ``MAX_FILES``, with
    ``truncated`` and the cap named in the notice."""
    docs = repo / "docs"
    docs.mkdir()
    for i in range(30_000):
        (docs / f"file-number-{i:08d}-with-a-longish-name.md").write_text("x\n")
    commit(repo, "c1")
    milestone = MILESTONE.model_copy(update={"artifacts": [Artifact(path="docs/")]})

    listed = await list_artifacts(repo, EPIC, milestone)

    assert len(listed.files) == ad.MAX_FILES
    assert listed.truncated and ad.NOTICE_MAX_FILES in (listed.notice or "")


async def test_changes_are_right_across_argv_chunks(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1 / L2: with tiny argv chunks every file still gets its own counts
    and patch (numstat order pairs each patch with its path)."""
    for i in range(6):
        write(repo, f"docs/blueprint-{i}.md", "one\n")
    commit(repo, "c1")
    for i in range(6):
        write(repo, f"docs/blueprint-{i}.md", "one\n" + f"line {i}\n" * (i + 1))
    monkeypatch.setattr(safe_git, "ARGV_CHUNK_BYTES", 40)

    files = by_path(await milestone_diff(repo, EPIC, MILESTONE))

    for i in range(6):
        entry = files[f"docs/blueprint-{i}.md"]
        assert (entry.status, entry.added) == ("modified", i + 1)
        assert f"+line {i}" in (entry.diff or "") and f"blueprint-{i}.md" in (entry.diff or "")


async def test_the_response_diff_bytes_are_capped(repo: Path) -> None:
    """M1: 400 changed files of ~6 KB diff each: diff text stops at
    ``RESPONSE_DIFF_MAX_BYTES``; later files keep counts, ``diff: null``."""
    for i in range(400):
        write(repo, f"docs/blueprint-{i:03d}.md", "x\n" * 3000)
    commit(repo, "c1")
    for i in range(400):
        write(repo, f"docs/blueprint-{i:03d}.md", "y\n" * 3000)

    result = await milestone_diff(repo, EPIC, MILESTONE)

    assert len(result.files) == 400
    assert result.truncated and ad.NOTICE_MAX_BYTES in (result.notice or "")
    assert sum(len((f.diff or "").encode()) for f in result.files) <= ad.RESPONSE_DIFF_MAX_BYTES
    cut = [f for f in result.files if f.diff is None]
    assert cut and all(f.truncated and f.added == 3000 for f in cut)


@pytest.mark.parametrize(
    ("rel", "secret"),
    [
        ("docs/.env", True),
        ("docs/.env.local", True),
        ("keys/ID_RSA.pub", True),
        ("keys/id_ed25519", True),
        ("certs/server.pem", True),
        ("certs/tls.key", True),
        ("a/b.p12", True),
        ("a/b.pfx", True),
        ("home/.netrc", True),
        ("vault.kdbx", True),
        ("aws/credentials", True),
        ("docs/my-secrets.md", True),
        ("ui/.npmrc", True),
        (".pypirc", True),
        ("x/.open-maestro/config.yaml", True),
        # v4.2.0 scan V2-02
        *((rel, True) for rel in ("deploy/.pgpass", "www/.HTPASSWD", ".git-credentials")),
        *((rel, True) for rel in ("keys/id_dsa", "keys/id_ecdsa.pub", "putty/me.ppk")),
        *((rel, True) for rel in ("a/release.jks", "a/debug.keystore", "k8s/kubeconfig")),
        *((rel, True) for rel in ("k8s/prod.kubeconfig", "home/.dockercfg")),
        *((rel, True) for rel in (".docker/config.json", "home/.docker/config.json")),
        *((rel, True) for rel in ("infra/terraform.tfstate", "infra/terraform.tfstate.backup")),
        ("infra/prod.tfvars", True),
        ("docs/blueprint.md", False),
        ("src/keyboard.py", False),
        ("docs/environment.md", False),
        ("docs/config.json", False),
        ("docker/config.json", False),
        ("infra/main.tf", False),
    ],
)
def test_is_secret_name(rel: str, secret: bool) -> None:
    assert ad.is_secret_name(rel) is secret


#: One file per V2-02 deny-list addition, as a milestone glob ``docs/`` finds it.
V2_02_SECRET_FILES = (
    ".pgpass",
    ".htpasswd",
    ".git-credentials",
    "id_dsa",
    "id_ecdsa",
    "me.ppk",
    "release.jks",
    "debug.keystore",
    "kubeconfig",
    "prod.kubeconfig",
    ".dockercfg",
    ".docker/config.json",
    "terraform.tfstate",
    "terraform.tfstate.backup",
    "prod.tfvars",
)


async def test_more_secret_named_files_are_excluded_never_read(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """V2-02: each addition is listed ``excluded``, tracked or untracked, and
    its content is neither read nor served."""
    read: list[str] = []
    real_read = ad._read_untracked

    def spy(root: Path, rel: str) -> tuple[bytes, bool]:
        read.append(rel)
        return real_read(root, rel)

    monkeypatch.setattr(ad, "_read_untracked", spy)
    half = len(V2_02_SECRET_FILES) // 2
    for n, name in enumerate(V2_02_SECRET_FILES[:half]):
        write(repo, f"docs/{name}", f"leak-{n}\n")
    write(repo, "docs/blueprint-a.md", "one\n")
    commit(repo, "c1")
    for n, name in enumerate(V2_02_SECRET_FILES):
        write(repo, f"docs/{name}", f"leak-{n}-now\n")
    milestone = MILESTONE.model_copy(update={"artifacts": [Artifact(path="docs/")]})

    diffed = await milestone_diff(repo, EPIC, milestone)
    listed = await list_artifacts(repo, EPIC, milestone)

    secret = {f"docs/{name}" for name in V2_02_SECRET_FILES}
    for result in (diffed, listed):
        statuses = {f.path: f.status for f in result.files}
        assert statuses == {**dict.fromkeys(secret, "excluded"), "docs/blueprint-a.md": "unchanged"}
        assert "leak-" not in result.model_dump_json()
    assert not secret.intersection(read)


async def test_secret_named_files_are_excluded_never_read(repo: Path) -> None:
    """M2: a secret-named file is listed ``excluded`` with no text, tracked,
    untracked or deleted; its content never reaches the response."""
    write(repo, "docs/credentials.json", '{"k": "committed-secret"}\n')
    write(repo, "docs/blueprint-a.md", "one\n")
    commit(repo, "c1")
    (repo / "docs/credentials.json").unlink()
    write(repo, "docs/.env", "DB=untracked-secret\n")
    write(repo, "docs/id_rsa", "untracked-key\n")
    milestone = MILESTONE.model_copy(update={"artifacts": [Artifact(path="docs/")]})

    result = await milestone_diff(repo, EPIC, milestone)
    one = await milestone_diff(repo, EPIC, milestone, path="docs/.env")

    assert [(f.path, f.status) for f in result.files] == [
        ("docs/.env", "excluded"),
        ("docs/blueprint-a.md", "unchanged"),
        ("docs/credentials.json", "excluded"),
        ("docs/id_rsa", "excluded"),
    ]
    assert (
        "secret" not in result.model_dump_json() and "untracked-key" not in result.model_dump_json()
    )
    assert [(f.status, f.diff) for f in one.files] == [("excluded", None)]


async def test_an_odd_file_name_gets_its_diff(repo: Path) -> None:
    """L2: a quoted ``diff --git`` header (``"`` and ``\\`` in the name) and a
    repo ``diff.srcPrefix``/``noprefix`` do not lose the patch."""
    odd = 'docs/blueprint-we"ird\\name.md'
    write(repo, odd, "one\n")
    commit(repo, "c1")
    write(repo, odd, "two\n")
    git(repo, "config", "diff.srcPrefix", "SRC/")
    git(repo, "config", "diff.dstPrefix", "DST/")
    git(repo, "config", "diff.noprefix", "true")

    entry = by_path(await milestone_diff(repo, EPIC, MILESTONE))[odd]

    assert entry.status == "modified" and "+two" in (entry.diff or "")


def test_split_patch_pairs_by_order() -> None:
    patch = 'diff --git "a/x\\"y" "b/x\\"y"\n+1\ndiff --git a/z b/z\n+2\n'
    assert ad._split_patch(patch, ['x"y', "z"]) == {
        'x"y': 'diff --git "a/x\\"y" "b/x\\"y"\n+1\n',
        "z": "diff --git a/z b/z\n+2\n",
    }
    assert ad._split_patch(patch, ["only-one"]) == {}


async def test_a_new_file_keeps_a_lone_cr_in_its_line(repo: Path) -> None:
    """L1: ``splitlines`` split on ``\\r``/``\\f`` and broke the hunk count."""
    write(repo, "docs/blueprint-a.md", b"a\rb\nc\fd\n")

    entry = by_path(await milestone_diff(repo, EPIC, MILESTONE))["docs/blueprint-a.md"]

    assert entry.added == 2
    assert entry.diff is not None
    assert entry.diff.endswith("@@ -0,0 +1,2 @@\n+a\rb\n+c\fd\n")


def test_an_untracked_file_swapped_for_a_symlink_is_not_read(repo: Path, tmp_path: Path) -> None:
    """L5: ``O_NOFOLLOW``: a file replaced by a symlink after listing is refused."""
    outside = write(tmp_path, "outside.md", "outside\n")
    (repo / "docs").mkdir()
    (repo / "docs" / "blueprint-a.md").symlink_to(outside)

    with pytest.raises(OSError):
        ad._read_untracked(repo, "docs/blueprint-a.md")


async def test_an_unreadable_file_is_git_failed(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1: an ``OSError`` reading a matched file is ``GitFailed`` (500
    ``diff_failed``), a vanished one is dropped."""
    write(repo, "docs/blueprint-a.md", "x\n")
    write(repo, "docs/blueprint-b.md", "x\n")

    def broken(_root: Path, rel: str, **_kw: object) -> ad.ArtifactFileDiff:
        if rel.endswith("a.md"):
            raise FileNotFoundError(rel)
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(ad, "_new_file", broken)
    with pytest.raises(ad.GitFailed, match="blueprint-b.md"):
        await milestone_diff(repo, EPIC, MILESTONE)


async def test_a_git_that_cannot_start_is_git_failed(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1: ``E2BIG``/``EACCES`` starting git is ``GitFailed``, never a crash."""
    not_exec = write(tmp_path, "git-not-executable", "#!/bin/sh\n")
    monkeypatch.setattr(safe_git, "_GIT_ARGV", (str(not_exec),))

    with pytest.raises(ad.GitFailed):
        await milestone_diff(repo, EPIC, MILESTONE)


async def test_a_cancelled_request_kills_git(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L3: a cancelled diff (the route's request timeout) kills its git child."""
    import asyncio

    pid_file = tmp_path / "pid"
    slow = write(tmp_path, "slow-git", f"#!/bin/sh\necho $$ > {pid_file}\nexec sleep 30\n")
    slow.chmod(slow.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(safe_git, "_GIT_ARGV", (str(slow),))

    task = asyncio.create_task(milestone_diff(repo, EPIC, MILESTONE))
    for _ in range(200):
        if pid_file.exists() and pid_file.read_text().strip():
            break
        await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)
