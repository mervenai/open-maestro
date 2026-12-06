"""Usage rollups over run records (e3 S4, MAE-296, DN-e3.6).

Records are written with ``RunRecordStore`` under ``tmp_path``; each test uses
its own ``UsageRollups`` memo so no state leaks between tests.
"""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args

import pytest

from open_maestro.turns import usage_rollup
from open_maestro.turns.records import DEFAULT_KEEP, RunRecord, RunRecordStore, RunStatus
from open_maestro.turns.usage_rollup import (
    BASIS_KEYS,
    GROUP_BYS,
    UNATTRIBUTED_KEY,
    UsageRollups,
    milestone_group,
)
from open_maestro.ui.contract import UsageRollup

T0 = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


def _write(root: Path, run_id: str, minutes: int = 0, **fields: Any) -> RunRecord:
    record = RunRecord(
        id=run_id,
        status=RunStatus.COMPLETED,
        started=T0 + timedelta(minutes=minutes),
        **fields,
    )
    RunRecordStore(root)._write(record)
    return record


def _step(index: int, agent: str, runtime: str, cost: float | None, basis: str | None, **kw: Any):
    return {
        "index": index,
        "agent": agent,
        "runtime": runtime,
        "model": kw.pop("model", f"{runtime}-model"),
        "tokens": {"input": 10 * index, "output": index},
        "cost": cost,
        "cost_basis": basis,
        **kw,
    }


def _runs_dir(root: Path) -> Path:
    return RunRecordStore(root).runs_dir


def _by_key(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {g["key"]: g for g in result["groups"]}


@pytest.fixture
def mixed(tmp_path: Path) -> Path:
    """Two epics sharing milestone id ``design``, a mixed chain, and a free-form run."""
    _write(
        tmp_path,
        "A1",
        0,
        epic_id="alpha",
        milestone_id="design",
        agent="research",
        runtime="claude-cli",
        tokens={"input": 100, "output": 10},
        cost=0.5,
        cost_basis="notional",
    )
    _write(
        tmp_path,
        "B1",
        10,
        epic_id="beta",
        milestone_id="design",
        runtime="claude-cli",
        cost=0.3,
        mixed_runtimes=True,
        cost_basis="mixed",
        steps=[
            _step(1, "planner", "claude-cli", 0.1, "notional"),
            _step(2, "research", "openai-sdk", 0.15, "estimated"),
            _step(3, "qa", "openai-sdk", None, None),
        ],
    )
    _write(tmp_path, "F1", 20, agent="engineer", runtime="scripted", cost=0.02)
    return tmp_path


def test_milestone_groups_sum_per_step_and_keep_epics_apart(mixed: Path) -> None:
    result = UsageRollups().rollup(_runs_dir(mixed), "milestone")
    UsageRollup.model_validate(result)
    groups = _by_key(result)
    assert list(groups) == ["ms:alpha/design", "ms:beta/design", UNATTRIBUTED_KEY]
    alpha, beta, free = groups.values()
    assert (alpha["label"], beta["label"], free["label"]) == (
        "alpha/design",
        "beta/design",
        "Unattributed",
    )
    assert alpha["runs"] == 1 and alpha["cost"] == pytest.approx(0.5)
    assert alpha["by_basis"]["notional"] == pytest.approx(0.5)
    # Per step: the chain's planner (notional) and research (estimated) split.
    assert beta["cost"] == pytest.approx(0.25)
    assert (beta["priced"], beta["unpriced"]) == (2, 1)
    assert beta["by_basis"]["notional"] == pytest.approx(0.1)
    assert beta["by_basis"]["estimated"] == pytest.approx(0.15)
    assert (beta["tokens_in"], beta["tokens_out"]) == (60, 6)
    # A record written without a known basis sums under unknown.
    assert free["by_basis"]["unknown"] == pytest.approx(0.02)
    assert set(free["by_basis"]) == set(BASIS_KEYS)


def test_totals_equal_the_sum_of_the_groups(mixed: Path) -> None:
    for group_by in ("milestone", "agent", "model", "runtime"):
        result = UsageRollups().rollup(_runs_dir(mixed), group_by)
        totals = result["totals"]
        assert totals["cost"] == pytest.approx(sum(g["cost"] or 0 for g in result["groups"]))
        assert totals["priced"] == sum(g["priced"] for g in result["groups"])
        assert totals["runs"] == 3


def test_runtime_and_agent_groups_split_a_chain(mixed: Path) -> None:
    runtimes = _by_key(UsageRollups().rollup(_runs_dir(mixed), "runtime"))
    assert runtimes["runtime:claude-cli"]["runs"] == 2  # A1 and B1's planner
    assert runtimes["runtime:claude-cli"]["cost"] == pytest.approx(0.6)
    assert runtimes["runtime:openai-sdk"]["cost"] == pytest.approx(0.15)
    assert runtimes["runtime:openai-sdk"]["unpriced"] == 1
    agents = _by_key(UsageRollups().rollup(_runs_dir(mixed), "agent"))
    assert agents["agent:research"]["runs"] == 2
    assert agents["agent:planner"]["cost"] == pytest.approx(0.1)
    models = _by_key(UsageRollups().rollup(_runs_dir(mixed), "model"))
    assert models["model:(none)"]["runs"] == 2  # A1 and F1 recorded no model
    assert models["model:openai-sdk-model"]["cost"] == pytest.approx(0.15)


def test_coverage_states_what_was_counted(mixed: Path) -> None:
    coverage = UsageRollups().rollup(_runs_dir(mixed), "milestone")["coverage"]
    assert coverage == {
        "runs": 3,
        "oldest": "2026-11-20T09:00:00Z",
        "newest": "2026-11-20T09:20:00Z",
        "since": None,
        "keep": DEFAULT_KEEP,
        "truncated": False,
        "unattributed_runs": 1,
    }


def test_since_filters_by_start(mixed: Path) -> None:
    result = UsageRollups().rollup(_runs_dir(mixed), "milestone", T0 + timedelta(minutes=5))
    assert [g["key"] for g in result["groups"]] == ["ms:beta/design", UNATTRIBUTED_KEY]
    assert result["coverage"]["runs"] == 2
    assert result["coverage"]["since"] == "2026-11-20T09:05:00Z"


def test_truncated_at_the_retention_limit(tmp_path: Path) -> None:
    for i in range(DEFAULT_KEEP):
        _write(tmp_path, f"R{i:03d}", i, cost=0.001)
    coverage = UsageRollups().rollup(_runs_dir(tmp_path), "milestone")["coverage"]
    assert coverage["runs"] == DEFAULT_KEEP and coverage["truncated"] is True


def test_invalid_record_is_counted_not_raised(mixed: Path) -> None:
    (_runs_dir(mixed) / "BAD.yaml").write_text("id: [unclosed\n", encoding="utf-8")
    (_runs_dir(mixed) / "WORSE.yaml").write_text("status: exploded\nid: W\n", encoding="utf-8")
    result = UsageRollups().rollup(_runs_dir(mixed), "milestone")
    assert result["invalid_records"] == 2
    assert result["coverage"]["runs"] == 3


def test_empty_or_missing_runs_dir(tmp_path: Path) -> None:
    result = UsageRollups().rollup(_runs_dir(tmp_path), "milestone")
    UsageRollup.model_validate(result)
    assert result["groups"] == [] and result["totals"]["cost"] is None
    assert result["coverage"]["runs"] == 0 and result["coverage"]["oldest"] is None


def test_unknown_group_by_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        UsageRollups().rollup(_runs_dir(tmp_path), "prompt")


def test_memo_hits_until_the_runs_dir_changes(mixed: Path) -> None:
    memo = UsageRollups()
    first = memo.rollup(_runs_dir(mixed), "milestone")
    assert memo.rollup(_runs_dir(mixed), "milestone") is first
    assert memo.computed == 1
    _write(mixed, "C1", 30, epic_id="alpha", milestone_id="design", cost=0.1)
    after = memo.rollup(_runs_dir(mixed), "milestone")
    assert memo.computed == 2
    assert _by_key(after)["ms:alpha/design"]["runs"] == 2


def test_memo_sees_a_same_size_rewrite_within_one_second(mixed: Path) -> None:
    """MAE-296/AC5: the key holds st_mtime_ns, not a 1 s mtime or the size."""
    memo = UsageRollups()
    path = _runs_dir(mixed) / "A1.yaml"
    before = memo.rollup(_runs_dir(mixed), "milestone")
    text = path.read_text(encoding="utf-8")
    rewritten = text.replace("cost: 0.5\n", "cost: 0.7\n")
    assert len(rewritten) == len(text)
    stat = path.stat()
    path.write_text(rewritten, encoding="utf-8")
    # Same size, and an mtime within the same second as before.
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000))
    after = memo.rollup(_runs_dir(mixed), "milestone")
    assert after is not before
    assert _by_key(after)["ms:alpha/design"]["cost"] == pytest.approx(0.7)


def test_milestone_group_keys() -> None:
    def key(**fields: Any) -> tuple[str, str]:
        return milestone_group(RunRecord(id="x", **fields))

    assert key(epic_id="a", milestone_id="m") == ("ms:a/m", "a/m")
    assert key(epic_id="b", milestone_id="m") == ("ms:b/m", "b/m")
    assert key(epic_id="a") == ("epic:a", "a")
    assert key() == (UNATTRIBUTED_KEY, "Unattributed")


def test_a_step_that_never_ran_is_neither_priced_nor_unpriced(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "S1",
        epic_id="e",
        milestone_id="m",
        steps=[
            _step(1, "research", "scripted", 0.1, "scripted"),
            {"index": 2, "agent": "qa", "runtime": "unknown", "cost": None, "tokens": None},
        ],
    )
    (group,) = UsageRollups().rollup(_runs_dir(tmp_path), "milestone")["groups"]
    assert (group["priced"], group["unpriced"]) == (1, 0)


@pytest.mark.parametrize("bad", [".nan", ".inf", "-.inf", "-1.0"])
def test_a_non_finite_or_negative_cost_counts_as_unpriced(tmp_path: Path, bad: str) -> None:
    """Critique M1: one hostile record must not blank or shrink its milestone."""
    _write(tmp_path, "OK", 0, epic_id="e", milestone_id="m", cost=0.25, cost_basis="notional")
    _write(tmp_path, "BAD", 1, epic_id="e", milestone_id="m", cost=0.5, cost_basis="notional")
    path = _runs_dir(tmp_path) / "BAD.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("cost: 0.5", f"cost: {bad}"))
    result = UsageRollups().rollup(_runs_dir(tmp_path), "milestone")
    (group,) = result["groups"]
    assert group["runs"] == 2
    assert (group["cost"], group["priced"], group["unpriced"]) == (0.25, 1, 1)
    assert group["by_basis"]["notional"] == 0.25
    assert result["totals"]["cost"] == 0.25
    UsageRollup.model_validate(result)


def test_only_a_changed_file_is_reparsed_and_group_by_switching_is_free(mixed: Path) -> None:
    """Critique M2: the per-file parse is kept per (name, mtime_ns, size)."""
    memo = UsageRollups()
    memo.rollup(_runs_dir(mixed), "milestone")
    assert memo.parsed == 3
    for group_by in GROUP_BYS:
        memo.rollup(_runs_dir(mixed), group_by)
    assert (memo.parsed, memo.computed) == (3, 4)
    _write(mixed, "C1", 30, epic_id="alpha", milestone_id="design", cost=0.1)
    after = memo.rollup(_runs_dir(mixed), "milestone")
    assert memo.parsed == 4  # only C1
    assert _by_key(after)["ms:alpha/design"]["runs"] == 2
    (_runs_dir(mixed) / "C1.yaml").unlink()
    assert _by_key(memo.rollup(_runs_dir(mixed), "milestone"))["ms:alpha/design"]["runs"] == 1
    assert memo.parsed == 4


def test_concurrent_misses_on_one_key_compute_once(
    mixed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critique M2: the Dashboard and the Usage tab (or a StrictMode double
    fetch) asking at once share one compute."""
    entered = threading.Event()
    release = threading.Event()
    real = usage_rollup._compute

    def slow(*args: Any) -> dict[str, Any]:
        entered.set()
        assert release.wait(5)
        return real(*args)

    signed = threading.Semaphore(0)
    real_signature = usage_rollup._signature

    def signature(runs_dir: Path) -> Any:
        signed.release()
        return real_signature(runs_dir)

    monkeypatch.setattr(usage_rollup, "_compute", slow)
    monkeypatch.setattr(usage_rollup, "_signature", signature)
    memo = UsageRollups()
    results: list[dict[str, Any]] = []
    threads = [
        threading.Thread(target=lambda: results.append(memo.rollup(_runs_dir(mixed), "milestone")))
        for _ in range(2)
    ]
    threads[0].start()
    assert entered.wait(5)
    threads[1].start()
    assert signed.acquire(timeout=5) and signed.acquire(timeout=5)  # both inside rollup
    time.sleep(0.05)  # let the second reach the flight lock (or, without it, _compute)
    release.set()
    for t in threads:
        t.join(5)
    assert memo.computed == 1
    assert len(results) == 2 and results[0] is results[1]


def test_group_by_has_one_source_of_truth() -> None:
    """Critique LOW 12: the contract's Literal is the rollup's ``GroupBy``."""
    assert get_args(UsageRollup.model_fields["group_by"].annotation) == GROUP_BYS
