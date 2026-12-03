"""Milestone artifact diff (e2 B1.6, MAE-134; DN-e2-6).

Build plan ``docs/build-plan-e2-gates-review.md`` §3.1 row B1.6: temp git
repos with committed, staged, unstaged and untracked artifact changes; the
base from the earliest retained run record with a ``git_head``; ``base=head``;
unborn HEAD; ``unchanged``; the detector's glob semantics; untrusted
``git_head`` values; binary and >256 KiB files; ``.git/index`` untouched.
"""

from __future__ import annotations

import os
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from open_maestro.milestones import artifact_diff as ad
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
    monkeypatch.setattr(ad, "_GIT_ARGV", (str(repo / "no-such-git"),))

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
    monkeypatch.setattr(ad, "_GIT_ARGV", (str(slow),))
    monkeypatch.setattr(ad, "GIT_TIMEOUT_S", 0.2)

    with pytest.raises(GitTimeout):
        await milestone_diff(repo, EPIC, MILESTONE)
