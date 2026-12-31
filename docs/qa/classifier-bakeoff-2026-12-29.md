# Pre-Build Bake-Off: clef-flash vs the production `smart` LLMs

- **Date:** 2026-12-29 (run at 2026-12-29T13:25:58Z)
- **Run mode:** live calls
- **Plan:** `docs/qa/classifier-incumbent-bakeoff-plan-2026-12-29.md` (its pre-registered decision rule is applied verbatim below)
- **Schema:** v0.3.1 shape — `target: ledger|rr|oq|none`; `none` rows filtered before scoring (candidates only) in every arm
- **Quota note:** incumbent arms consume membership/subscription quota; claude reports API-equivalent `total_cost_usd` per call (CLI-reported).
- **Limitations:** CLI arms have no temperature flag (determinism by instruction only); clef item confidence is the target answer's decoder `confidence` (disclosed mapping).

## Per-arm, per-feature results

### Arm D — clef-flash

#### m3budgetupload

- segments: 68; candidates (post-`none`): 16; `none` rows: 52
- ≥0.9 band: no candidates
- cost per intake: $0.0021 (metered, input-only @ $0.038/M)
- wall-clock: 1.8s; usage: {'prompt_tokens': 54031, 'completion_tokens': 0}
- recall per kind: other 0/1, state-sync 0/1, transaction 0/1

#### pms2dr

- segments: 129; candidates (post-`none`): 56; `none` rows: 73
- ≥0.9 band: 2/2 correct → precision 1.000
- calibration error in-band: |0.903 − 1.000| = 0.097
- cost per intake: $0.0049 (metered, input-only @ $0.038/M)
- wall-clock: 3.4s; usage: {'prompt_tokens': 128992, 'completion_tokens': 0}
- recall per kind: contract 0/1, other 0/1, transaction 0/1

### Arm L1 — kimi-code/k3

#### m3budgetupload

- segments: 68; candidates (post-`none`): 23; `none` rows: 45
- ≥0.9 band: 0/1 correct → precision 0.000
- calibration error in-band: |0.950 − 0.000| = 0.950
- cost per intake: n/a (membership quota)
- wall-clock: 170.5s; usage: {'prompt_tokens': 0, 'completion_tokens': 0}
- recall per kind: other 0/1, state-sync 0/1, transaction 0/1

#### pms2dr

- segments: 129; candidates (post-`none`): 54; `none` rows: 75
- ≥0.9 band: 1/2 correct → precision 0.500
- calibration error in-band: |0.900 − 0.500| = 0.400
- cost per intake: n/a (membership quota)
- wall-clock: 897.5s; usage: {'prompt_tokens': 0, 'completion_tokens': 0}
- recall per kind: contract 1/1, other 0/1, transaction 0/1

### Arm L2 — claude-sonnet-5-5

#### m3budgetupload

- segments: 68; candidates (post-`none`): 21; `none` rows: 47
- ≥0.9 band: 0/2 correct → precision 0.000
- calibration error in-band: |0.910 − 0.000| = 0.910
- cost per intake: $0.7267 (CLI-reported total_cost_usd)
- wall-clock: 51.8s; usage: {'prompt_tokens': 6, 'completion_tokens': 6324}
- recall per kind: other 0/1, state-sync 0/1, transaction 0/1

#### pms2dr

- segments: 129; candidates (post-`none`): 42; `none` rows: 87
- ≥0.9 band: no candidates
- cost per intake: $1.4388 (CLI-reported total_cost_usd)
- wall-clock: 113.0s; usage: {'prompt_tokens': 12, 'completion_tokens': 13402}
- recall per kind: contract 0/1, other 0/1, transaction 0/1

## Pooled (both features) and the decision rule

| arm | band precision | mean conf in-band | calibration error | candidates | cost per 2 intakes |
|---|---|---|---|---|---|
| clef-flash | 1.000 | 0.903 | 0.097 | 72 | $0.0070 (metered) |
| kimi-code/k3 | 0.333 | 0.917 | 0.583 | 77 | quota |
| claude-sonnet-5-5 | 0.000 | 0.910 | 0.910 | 63 | $2.1655 (CLI-reported) |

- vs **kimi-code/k3:** Δ band precision 0.667 (bound 0.05 → FAIL); calibration error 0.097 vs 0.583 (PASS)
- vs **claude-sonnet-5-5:** Δ band precision 1.000 (bound 0.05 → FAIL); calibration error 0.097 vs 0.910 (PASS)
- cost: clef $0.0070 vs claude-sonnet $2.1655 per 2 intakes — ≥10× lower → PASS
- kimi-code/k3 consumes membership quota: the quality clauses above carry its comparison.

**VERDICT: FAIL — no build** per the pre-registered rule.

Raw calls: `tests/fixtures/classifier-bakeoff-2026-12-29/`. Re-derive this report offline: `uv run python scripts/run_classifier_bakeoff.py --replay`.
