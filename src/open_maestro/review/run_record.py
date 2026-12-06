"""What ``maestro --review`` spent (MAE-248): a summary line and a run record.

The review personas are paid model calls. ``deep_review`` sums each persona's
usage into ``DeepReviewResult.persona_usage``; this module turns that into the
one-line summary the command prints after the verdict and into a
``RunRecord`` (``surface: cli-review``) under ``.open-maestro/runs/`` so the
console's Runs list shows review spend next to turns.

The record is written directly through ``RunRecordStore`` (open, then
finalize), not ``RunRecorder``: a review emits no bus events and has no
``TurnOutcome``, so there is nothing for the recorder to subscribe to.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from open_maestro.review.blueprint import DeepReviewResult
from open_maestro.review.gate import sha
from open_maestro.review.sampling import SAMPLES_KEY
from open_maestro.runtime.base import COST_BASIS_KEY, MODEL_TURNS, cost_basis_of
from open_maestro.turns.critic_gates import Verdict
from open_maestro.turns.records import (
    RunRecord,
    RunStatus,
    RunStep,
    TokenUsage,
    record_cost_basis,
)

SURFACE = "cli-review"
AGENT = "review"

# The run record speaks the critic-gate vocabulary (DN-e2-5: PASS | WARN |
# BLOCK); a persona's or the gate's ``fail`` is blocking, so it reads BLOCK.
_RECORD_VERDICT: dict[str, Verdict] = {"pass": "PASS", "fail": "BLOCK"}


def _seat(row: dict[str, Any]) -> str:
    """Why/What: ``runtime/model`` of a persona row, ``?`` for an unknown part.
    Test: {"runtime": "kimi-cli", "model": None} -> "kimi-cli/?"."""
    return f"{row.get('runtime') or '?'}/{row.get('model') or '?'}"


def _cost(value: float | None) -> str:
    """Why/What: a persona's cost as ``$0.012``, or ``$?`` when unreported.
    Test: _cost(0.031) == "$0.031"; _cost(None) == "$?"."""
    return "$?" if value is None else f"${value:.3f}"


def usage_partial(review: DeepReviewResult) -> bool:
    """Why: kimi often reports no usage; a total must not read as complete then.
    What: True when any persona that ran reported no cost.
    Test: rows with cost 0.1 and None -> True; all with costs -> False."""
    return any(row.get("cost") is None for row in review.persona_usage.values())


def total_cost(review: DeepReviewResult) -> float | None:
    """Why/What: sum of the reported persona costs; None when none reported one.
    Test: costs 0.012 and 0.031 -> 0.043; all None -> None."""
    costs = [r["cost"] for r in review.persona_usage.values() if r.get("cost") is not None]
    return sum(costs) if costs else None


def _usage_part(persona: str, row: dict[str, Any]) -> str:
    """Why: MAE-250/AC2: a sampled persona must show what its extra samples cost.
    What: ``<persona> <seat> $<cost>``; with N > 1 samples, ``<persona> ×N
    <seat> $<all samples> (extra sample $<samples 2..N>, +<their wall time>s)``.
    Test: tests/test_review_sampling.py::test_usage_line_shows_the_extra_sample_cost.
    """
    samples = row.get(SAMPLES_KEY) or []
    if len(samples) < 2:
        return f"{persona} {_seat(row)} {_cost(row.get('cost'))}"
    extra = samples[1:]
    costs = [s.get("cost") for s in extra]
    extra_cost = None if None in costs else sum(costs)
    seconds = sum(s.get("seconds") or 0 for s in extra)
    plural = "s" if len(extra) > 1 else ""
    return (
        f"{persona} ×{len(samples)} {_seat(row)} {_cost(row.get('cost'))} "
        f"(extra sample{plural} {_cost(extra_cost)}, +{seconds:.0f}s)"
    )


def usage_line(review: DeepReviewResult) -> str | None:
    """Why: the operator must see what a review spent, per persona and in total.
    What: ``review: <persona> <runtime>/<model> $<cost> · ... · total $<sum>``
    (``(usage partial)`` appended when a persona reported no cost); None when
    no persona ran.
    Test: tests/test_review_cli.py::test_review_prints_persona_usage_after_the_verdict.
    """
    if not review.persona_usage:
        return None
    parts = [_usage_part(persona, row) for persona, row in review.persona_usage.items()]
    total = f"total {_cost(total_cost(review) or 0.0)}"
    if usage_partial(review):
        total += " (usage partial)"
    return "review: " + " · ".join([*parts, total])


def open_record(
    run_id: str,
    doc_arg: str,
    pin: tuple[str, str | None] | None,
    project: Path | None = None,
) -> RunRecord:
    """Why/What: the ``running`` record a review opens with: surface
    ``cli-review``, agent ``review``, prompt ``--review <doc>`` and the pin;
    with ``project``, ``review_doc`` (the doc's project-relative POSIX path)
    and ``review_sha`` (its sha16) so the reviews listing links the review
    exactly. Both stay None for a doc outside the project or unreadable.
    Test: open_record("A", "d.md", None).surface == "cli-review";
    tests/test_ui_reviews.py::test_open_record_stamps_the_reviewed_doc.
    """
    record = RunRecord(
        id=run_id,
        surface=SURFACE,
        prompt=f"--review {doc_arg}",
        agent=AGENT,
        runtime=pin[0] if pin else None,
        model=pin[1] if pin else None,
    )
    if project is not None:
        try:
            doc = (project / Path(doc_arg).expanduser()).resolve()
            record.review_doc = doc.relative_to(project.resolve()).as_posix()
            record.review_sha = sha(doc)
        except (OSError, ValueError):  # outside the project, or unreadable
            record.review_doc = record.review_sha = None
    return record


def _step(index: int, persona: str, row: dict[str, Any], review: DeepReviewResult) -> RunStep:
    """Why/What: one persona's ``RunStep``: where it ran, its tokens/cost and
    its verdict (the ledger's ``pass``/``fail`` as ``PASS``/``BLOCK``; an
    errored persona has none and is marked ``is_error``).
    Test: a row with no input/output -> tokens None; ledger "fail" -> "BLOCK"."""
    verdict = review.persona_verdicts.get(persona)
    tokens = (
        None
        if row.get("input") is None and row.get("output") is None
        else TokenUsage(input=row.get("input"), output=row.get("output"))
    )
    return RunStep(
        index=index,
        agent=persona,
        runtime=row.get("runtime"),
        model=row.get("model"),
        tokens=tokens,
        cost=row.get("cost"),
        cost_basis=cost_basis_of(row.get("runtime"), row.get(COST_BASIS_KEY), row.get("cost")),
        verdict=_RECORD_VERDICT.get(verdict[0]) if verdict else None,
        is_error=bool(row.get("is_error")) or persona in review.errors,
        models_seen=list(row.get("models_seen") or []),
    )


def _sum(values: list[int | None]) -> int | None:
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def _turn_cap_notice(persona: str, row: dict[str, Any]) -> str | None:
    """Why: MAE-249: a persona retried after its turn cap must say so in the
    record (``RunStep`` has no turns field, so it is a record notice).
    What: ``<persona>: turns: <capped> → retried at <budget>`` plus
    `` (finished in N)`` when the last attempt reported its turns; None
    without a retry. MAE-251: with a claude-cli model-turn count, that is the
    figure shown, and the notice says what ``num_turns`` also counts.
    Test: {"turn_cap_retry": {"num_turns": 13, "max_turns": 24}, "num_turns": 19}
    -> "fidelity: turns: 13 → retried at 24 (finished in 19)".
    """
    retry = row.get("turn_cap_retry")
    if not retry:
        return None
    first = retry.get("num_turns")
    notice = (
        f"{persona}: turns: {'?' if first is None else first} → retried at {retry['max_turns']}"
    )
    model_turns = row.get(MODEL_TURNS)
    if model_turns is not None:
        notice += (
            f" (finished in {model_turns} model turns; claude-cli num_turns "
            f"{row.get('num_turns')} also counts each tool result)"
        )
    elif row.get("num_turns") is not None:
        notice += f" (finished in {row['num_turns']})"
    return notice


def complete_record(record: RunRecord, review: DeepReviewResult, gate_passed: bool) -> None:
    """Why: MAE-248: the Runs list must show what a review spent.
    What: fills *record* from *review*: one step per persona, summed
    tokens/cost, ``usage_partial``, ``critic_verdict`` PASS, or BLOCK when the
    gate failed, ``models_seen`` = the union of the steps', a notice per turn-cap
    retry, and status ``failed`` when a persona errored or the gate failed,
    else ``completed`` (MAE-249). With no pin the top-level runtime/model are
    the personas' when they all agree, else ``mixed_runtimes``; with a pin,
    ``runtime_mismatch`` flags a persona seated off the pinned runtime and
    ``model_swapped`` one moved off the pinned model (quota fallback).
    Test: tests/test_review_cli.py::test_review_writes_a_run_record.
    """
    steps = [
        _step(i, persona, row, review)
        for i, (persona, row) in enumerate(review.persona_usage.items(), start=1)
    ]
    record.steps = steps
    ins = _sum([s.tokens.input if s.tokens else None for s in steps])
    outs = _sum([s.tokens.output if s.tokens else None for s in steps])
    record.tokens = None if ins is None and outs is None else TokenUsage(input=ins, output=outs)
    record.cost = total_cost(review)
    record.cost_basis = record_cost_basis(  # type: ignore[assignment]
        [s.cost_basis for s in steps if s.cost is not None]
    )
    record.usage_partial = usage_partial(review)
    record.critic_verdict = "PASS" if gate_passed else "BLOCK"
    if review.errors:
        record.error = "; ".join(f"{p}: {e}" for p, e in review.errors.items())[:500]
    ran = [s for s in steps if s.runtime]
    runtimes = {s.runtime for s in ran}
    models = {s.model for s in ran}
    if record.runtime is None:
        if len(runtimes) == 1 and len(models) == 1:
            record.runtime, record.model = ran[0].runtime, ran[0].model
        else:
            record.mixed_runtimes = len(runtimes) > 1
    else:
        record.runtime_mismatch = any(s.runtime != record.runtime for s in ran)
        record.model_swapped = record.model is not None and any(
            s.model != record.model for s in ran
        )
    record.models_seen = sorted({m for s in steps for m in s.models_seen})
    record.notices = [
        *record.notices,
        *(
            n
            for persona, row in review.persona_usage.items()
            if (n := _turn_cap_notice(persona, row)) is not None
        ),
    ]
    failed = bool(review.errors) or not gate_passed
    record.status = RunStatus.FAILED if failed else RunStatus.COMPLETED
