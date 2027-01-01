# Pre-Build Bake-Off: clef-flash vs the production `smart` LLMs

- **Date:** 2026-12-31 (run at 2026-12-31T22:47:58Z)
- **Run mode:** replay from committed fixtures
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
- wall-clock: 0.0s; usage: {'prompt_tokens': 54031, 'completion_tokens': 0}
- recall per kind: other 0/1, state-sync 0/1, transaction 0/1

#### pms2dr

- segments: 129; candidates (post-`none`): 56; `none` rows: 73
- ≥0.9 band: 2/2 correct → precision 1.000
- calibration error in-band: |0.903 − 1.000| = 0.097
- cost per intake: $0.0049 (metered, input-only @ $0.038/M)
- wall-clock: 0.0s; usage: {'prompt_tokens': 128992, 'completion_tokens': 0}
- recall per kind: contract 0/1, other 0/1, transaction 0/1

#### activitymonitor

- segments: 128; candidates (post-`none`): 48; `none` rows: 80
- ≥0.9 band: no candidates
- cost per intake: $0.0041 (metered, input-only @ $0.038/M)
- wall-clock: 0.0s; usage: {'prompt_tokens': 107307, 'completion_tokens': 0}
- recall per kind: 

#### intelinvoicecoding

- segments: 108; candidates (post-`none`): 44; `none` rows: 64
- ≥0.9 band: no candidates
- cost per intake: $0.0032 (metered, input-only @ $0.038/M)
- wall-clock: 0.0s; usage: {'prompt_tokens': 83434, 'completion_tokens': 0}
- recall per kind: 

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
- wall-clock: 748.4s; usage: {'prompt_tokens': 0, 'completion_tokens': 0}
- recall per kind: contract 1/1, other 0/1, transaction 0/1

#### activitymonitor

- segments: 128; candidates (post-`none`): 53; `none` rows: 75
- ≥0.9 band: 8/12 correct → precision 0.667
- calibration error in-band: |0.910 − 0.667| = 0.243
- cost per intake: n/a (membership quota)
- wall-clock: 405.9s; usage: {'prompt_tokens': 0, 'completion_tokens': 0}
- recall per kind: 

#### intelinvoicecoding

- segments: 108; candidates (post-`none`): 49; `none` rows: 59
- ≥0.9 band: 0/4 correct → precision 0.000
- calibration error in-band: |0.900 − 0.000| = 0.900
- cost per intake: n/a (membership quota)
- wall-clock: 429.5s; usage: {'prompt_tokens': 0, 'completion_tokens': 0}
- recall per kind: 

### Arm L2 — claude-sonnet-5-5

#### m3budgetupload

- segments: 68; candidates (post-`none`): 21; `none` rows: 47
- ≥0.9 band: 0/2 correct → precision 0.000
- calibration error in-band: |0.910 − 0.000| = 0.910
- cost per intake: $0.7267 (CLI-reported total_cost_usd)
- wall-clock: 51.7s; usage: {'prompt_tokens': 6, 'completion_tokens': 6324}
- recall per kind: other 0/1, state-sync 0/1, transaction 0/1

#### pms2dr

- segments: 129; candidates (post-`none`): 42; `none` rows: 87
- ≥0.9 band: no candidates
- cost per intake: $1.4388 (CLI-reported total_cost_usd)
- wall-clock: 113.0s; usage: {'prompt_tokens': 12, 'completion_tokens': 13402}
- recall per kind: contract 0/1, other 0/1, transaction 0/1

#### activitymonitor

- segments: 128; candidates (post-`none`): 40; `none` rows: 88
- ≥0.9 band: 0/1 correct → precision 0.000
- calibration error in-band: |0.900 − 0.000| = 0.900
- cost per intake: $1.3669 (CLI-reported total_cost_usd)
- wall-clock: 109.7s; usage: {'prompt_tokens': 12, 'completion_tokens': 12794}
- recall per kind: 

#### intelinvoicecoding

- segments: 108; candidates (post-`none`): 45; `none` rows: 63
- ≥0.9 band: no candidates
- cost per intake: $1.0735 (CLI-reported total_cost_usd)
- wall-clock: 96.7s; usage: {'prompt_tokens': 10, 'completion_tokens': 11192}
- recall per kind: 

### Arm L3 — claude-opus-5-5

#### m3budgetupload

- segments: 68; candidates (post-`none`): 28; `none` rows: 40
- ≥0.9 band: no candidates
- cost per intake: $1.5274 (CLI-reported total_cost_usd)
- wall-clock: 98.8s; usage: {'prompt_tokens': 6, 'completion_tokens': 10089}
- recall per kind: other 0/1, state-sync 0/1, transaction 0/1

#### pms2dr

- segments: 129; candidates (post-`none`): 51; `none` rows: 78
- ≥0.9 band: no candidates
- cost per intake: $3.0161 (CLI-reported total_cost_usd)
- wall-clock: 201.0s; usage: {'prompt_tokens': 12, 'completion_tokens': 20846}
- recall per kind: contract 0/1, other 0/1, transaction 0/1

#### activitymonitor

- segments: 128; candidates (post-`none`): 55; `none` rows: 73
- ≥0.9 band: no candidates
- cost per intake: $2.4027 (CLI-reported total_cost_usd)
- wall-clock: 198.8s; usage: {'prompt_tokens': 12, 'completion_tokens': 20731}
- recall per kind: 

#### intelinvoicecoding

- segments: 108; candidates (post-`none`): 50; `none` rows: 58
- ≥0.9 band: no candidates
- cost per intake: $2.2407 (CLI-reported total_cost_usd)
- wall-clock: 156.5s; usage: {'prompt_tokens': 10, 'completion_tokens': 16353}
- recall per kind: 

## Pooled (4 features) and the decision rule

| arm | band precision | mean conf in-band | calibration error | candidates | cost per 4 intakes |
|---|---|---|---|---|---|
| clef-flash | 1.000 | 0.903 | 0.097 | 164 | $0.0142 (metered) |
| kimi-code/k3 | 0.474 | 0.909 | 0.435 | 179 | quota |
| claude-sonnet-5-5 | 0.000 | 0.907 | 0.907 | 148 | $4.6059 (CLI-reported) |
| claude-opus-5-5 | n/a | n/a |  | 184 | $9.1870 (CLI-reported) |

- vs **kimi-code/k3:** Δ band precision 0.526 (bound 0.05 → FAIL); calibration error 0.097 vs 0.435 (PASS)
- vs **claude-sonnet-5-5:** Δ band precision 1.000 (bound 0.05 → FAIL); calibration error 0.097 vs 0.907 (PASS)
- **claude-opus-5-5: UNDECIDABLE** — missing band precision on one side
- cost: clef $0.0142 vs claude-opus-5-5 $9.1870 per 4 intakes (the more expensive claude incumbent) — ≥10× lower → PASS
- kimi-code/k3 consumes membership quota: the quality clauses above carry its comparison.

**VERDICT: FAIL — no build** per the pre-registered rule, read literally (two-sided |Δ| ≤ 0.05; plus the opus arm UNDECIDABLE on band data).

**Owner ruling (2026-01-01, jj): PASS — one-sided non-inferiority reading; the v0.3.1 build proceeds.** The literal FAIL rests entirely on clef-flash *exceeding* every incumbent that produced band data (a 1.000 vs 0.474/0.000 gap fails a two-sided bound upward); "non-inferior" read as intended — not worse by more than 0.05 — passes against kimi-code/k3 and claude-sonnet-5-5 on both quality clauses, with calibration error an order of magnitude better (0.097 vs 0.435/0.907). The opus band clause is formally undecidable (opus made zero ≥0.9 claims in 433 segments) and is treated as no evidence of inferiority; no reading of the data has opus ahead (recall 8/100 — the lowest of the four). Beyond the rule: ground-truth recall 39/100 vs 23/16/8 and cost $0.014 vs $4.61/$9.19 put clef-flash ahead of every incumbent on every measured axis. **Gate outcome: PASS → the v0.3.1 build (ClefClassifyProvider + two-arm re-pilot) proceeds.**

**Cost basis note (verified 2026-01-01):** the Cloudflare account is on the **Free plan** (`type: standard`, no billing profile — billing-profile API returns 1324). All 433 clef requests ran on the **Workers AI free tier**; actual cash cost **$0**. The $0.0142 figure is the metered equivalent at list price ($0.038/M input) and is kept as the conservative cost basis; the build's cost model should note the free tier as observed, with the caveat that free-tier allocations may throttle volumes above hobby scale.

Raw calls: `tests/fixtures/classifier-bakeoff-2026-12-29/`. Re-derive this report offline: `uv run python scripts/run_classifier_bakeoff.py --replay`.
