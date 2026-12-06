"""Blind-reader sampling (MAE-250, DN-e2.1-6).

One blind-reader sample is noisy: MAE-161 runs 3 and 4 gave ``blocking=0``
and then ``blocking=2`` on the byte-identical spec and the same model. The
deep review therefore runs blind-reader ``MAESTRO_BLIND_SAMPLES`` times
(default 2, one after the other) and the gate passes only when every sample
passes. When the samples disagree the gate fails, and a reconciliation note
lists the counts that differ.

The ledger gets one combined row through ``GateLedger.record_counts``: the
counts of the first failing sample (else of sample 1), plus ``samples=N``.
``verdict`` reads only the threshold keys, so the extra key never changes it.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from open_maestro.review.gate import GateError, parse_result, verdict

logger = logging.getLogger(__name__)

BLIND_READER = "blind-reader"
SAMPLES_ENV = "MAESTRO_BLIND_SAMPLES"
DEFAULT_BLIND_SAMPLES = 2
MAX_BLIND_SAMPLES = 5
# Key on the persona usage row (per-sample cost and wall time) and on the
# combined ledger row's counts (how many samples it stands for).
SAMPLES_KEY = "samples"


def blind_samples() -> int:
    """Why: DN-e2.1-6: N is configurable; N=1 restores the single sample.
    What: ``MAESTRO_BLIND_SAMPLES`` as an int in ``[1, MAX_BLIND_SAMPLES]``
    (above it: the cap and a warning, MAE-282: each sample is a full persona
    run, so a typo multiplied the cost); 2 when unset or not a number.
    Test: "" -> 2, "3" -> 3, "0" -> 1, "x" -> 2, "20" -> 5.
    """
    raw = os.environ.get(SAMPLES_ENV, "").strip()
    if not raw:
        return DEFAULT_BLIND_SAMPLES
    try:
        count = max(1, int(raw))
    except ValueError:
        logger.debug("deep review: bad %s=%r", SAMPLES_ENV, raw)
        return DEFAULT_BLIND_SAMPLES
    if count > MAX_BLIND_SAMPLES:
        logger.warning("%s=%d is over the cap; using %d.", SAMPLES_ENV, count, MAX_BLIND_SAMPLES)
        return MAX_BLIND_SAMPLES
    return count


@dataclass(frozen=True)
class SampledVerdict:
    """Why: the combined outcome of N samples of one gate, for one ledger row.
    What: ``counts`` for ``record_counts``; ``pick`` = the sample whose counts
    (and findings) the row carries; ``note`` = the reconciliation note, set
    only when the samples' verdicts differ.
    Test: combine_samples("blind-reader", [pass, fail]).pick == 1.
    """

    counts: dict[str, int]
    pick: int
    note: str | None


def combine_samples(gate: str, reports: list[str]) -> SampledVerdict:
    """Why: DN-e2.1-6: the gate passes only if every sample passes.
    What: parses each report's RESULT line; the row carries the first failing
    sample's counts (so ``record_counts`` judges it ``fail``), else sample 1's,
    plus ``samples``; a note when the verdicts differ.
    Raises ``GateError`` when a sample has no RESULT line.
    Test: tests/test_review_sampling.py (agree, disagree, one combined row).
    """
    parsed: list[dict[str, int]] = []
    for i, report in enumerate(reports, start=1):
        counts = parse_result(report)
        if counts is None:
            raise GateError(f"sample {i} report has no 'RESULT k=v ...' line (persona {gate!r})")
        parsed.append(counts)
    verdicts = [verdict(gate, counts)[0] for counts in parsed]
    pick = next((i for i, v in enumerate(verdicts) if v != "pass"), 0)
    note = _reconciliation_note(gate, parsed, verdicts) if len(set(verdicts)) > 1 else None
    return SampledVerdict({**parsed[pick], SAMPLES_KEY: len(parsed)}, pick, note)


def _reconciliation_note(gate: str, counts: list[dict[str, int]], verdicts: list[str]) -> str:
    """Why: MAE-250/AC3: disagreeing samples must say where they disagree.
    What: each sample's verdict, then every count that differs across samples
    (``blocking 0 vs 2``); equal counts are left out.
    Test: [{"blocking": 0}, {"blocking": 2}] with pass/fail -> "... sample 1
    pass, sample 2 fail; differing counts: blocking 0 vs 2."
    """
    keys = [
        k
        for k in dict.fromkeys(k for c in counts for k in c)
        if len({c.get(k) for c in counts}) > 1
    ]
    per_sample = ", ".join(f"sample {i} {v}" for i, v in enumerate(verdicts, start=1))
    differing = ", ".join(f"{k} " + " vs ".join(str(c.get(k, "?")) for c in counts) for k in keys)
    return (
        f"Reconciliation: {len(counts)} {gate} samples disagree, so the gate fails: "
        f"{per_sample}; differing counts: {differing}."
    )


def sampled_report(reports: list[str], note: str | None) -> str:
    """Why: the persisted report must keep every sample's findings, note first.
    What: ``## Sample i`` sections, preceded by *note* when there is one.
    Test: sampled_report(["a", "b"], "n") starts with "n" and holds both.
    """
    body = "\n\n".join(f"## Sample {i}\n\n{r}" for i, r in enumerate(reports, start=1))
    return f"{note}\n\n{body}" if note else body
