# Classifier pilot report — two-arm ground-truth comparison

Generated: 2027-01-01T00:29:43Z (UTC) — MAE-322 harness, slice C3 of the pre-blueprint classifier plan; this run is the MAE-323 re-pilot of the v0.3.1 amendment (plan v0.3.6, in force 2026-01-01): arm 1 classifies with the `none` abstention target, arm 2 runs the selected `@cf/cloudflare/clef-flash` adapter, and the >=0.9 band is scored over candidates only.

## Method

- Intake schema `{target, kind, statement, severity, blocking, anchor, confidence}` run over each feature's DN-C5 artifacts, segmented per markdown heading.
- Statement matching: deterministic token-Jaccard (containment counts as a match) at threshold 0.3; a candidate counts as correct when its target agrees with the matched register row and, for `ledger` candidates, its kind agrees too. Unmatched candidates count against precision; unmatched register rows count against recall.
- Bands scored are the DN-C2 defaults (route_high 0.9, route_low 0.6).
- Cost is usage x the capability registry's billed rates for the arm's model (`None` = no price on record). Wall-clock is the classify call per feature; the p50 is the median of the per-feature durations (two features: the midpoint).
- Lineage (DN-C5): both features ran under playbooks whose origin was M3BudgetUpload-shaped, so these numbers are a relative precision signal, not an absolute calibration; wiring stays inert until the standalone DN-C5 hold-out confirms.

## Arms

- arm 1 (deepseek-flash via openai-sdk strict structured outputs): see per-feature results below.
- arm 2 (@cf/cloudflare/clef-flash on Workers AI): see per-feature results below.

## arm 1 (deepseek-flash via openai-sdk strict structured outputs)

**Go/no-go: STOP.**
- m3budgetupload: band precision 0.10 over 10 candidate(s), cost $0.0364
- pms2dr: band precision 0.11 over 82 candidate(s), cost $0.0765
- pms2dr: cost $0.0765 exceeds the $0.05 bound

### m3budgetupload

- segments classified: 68; candidates: 44; abstained (none): 24
- usage: 23607 prompt / 24467 completion tokens; cost: $0.0364
- classify wall-clock: 77.4s
- >=0.9 band precision: 0.10 (1/10); ledger-only band precision: 0.00 (0/9)
- band mean reported confidence: 0.92 (overconfidence gap vs band precision: +0.82)
- precision per kind: anti-pattern 0/1 (0.00), architecture_decision 0/1 (0.00), business_problem 0/1 (0.00), constraint 0/1 (0.00), decision 0/1 (0.00), dependency 0/2 (0.00), design_decision 0/1 (0.00), mitigation 0/1 (0.00), plan 0/1 (0.00), risk 0/10 (0.00), scope 0/2 (0.00), scope-boundary 0/1 (0.00), scope_constraint 0/1 (0.00)
- recall per kind: other 0/1 (0.00), state-sync 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - oq: oq=1
  - rr: ledger=1, oq=2

### pms2dr

- segments classified: 129; candidates: 105; abstained (none): 24
- usage: 69015 prompt / 46527 completion tokens; cost: $0.0765
- classify wall-clock: 138.6s
- >=0.9 band precision: 0.11 (9/82); ledger-only band precision: 0.00 (0/45)
- band mean reported confidence: 0.91 (overconfidence gap vs band precision: +0.80)
- precision per kind: approval 0/1 (0.00), business_goal 0/1 (0.00), decision 0/2 (0.00), decision-record 0/1 (0.00), decision-update 0/1 (0.00), design-gate-status 0/1 (0.00), effort-summary 0/1 (0.00), epic-inventory 0/1 (0.00), epic-scope 0/3 (0.00), feedback_integration 0/1 (0.00), goal 0/1 (0.00), metric 0/1 (0.00), plan 0/1 (0.00), ratification 0/1 (0.00), ratified-decision 0/1 (0.00), register-status 0/1 (0.00), register-sync 0/1 (0.00), requirement 0/15 (0.00), resolution 0/2 (0.00), reuse 0/2 (0.00), reuse-finding 0/1 (0.00), reuse-inventory 0/2 (0.00), scope 0/2 (0.00), scope_exclusion 0/3 (0.00), status-record 0/1 (0.00), status_update 0/1 (0.00), verification-evidence 0/1 (0.00), verification-record 0/1 (0.00)
- recall per kind: contract 0/1 (0.00), other 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - oq: oq=1
  - rr: rr=8

## arm 2 (@cf/cloudflare/clef-flash on Workers AI)

**Go/no-go: GO.**
- m3budgetupload: no candidates in the >=0.9 band — precision undecidable (vacuous)
- pms2dr: band precision 1.00 over 2 candidate(s), cost $0.0049
- Measured thresholds vs DN-C2 defaults: the observed candidates stay >=0.85 correct down to confidence 0.88; the default route_high 0.9 is conservative.

### m3budgetupload

- segments classified: 68; candidates: 16; abstained (none): 52
- usage: 54031 prompt / 0 completion tokens; cost: $0.0021
- classify wall-clock: 13.2s
- >=0.9 band precision: n/a (no candidates in band); ledger-only band precision: n/a
- band mean reported confidence: 0.00 (overconfidence gap vs band precision: +0.00)
- precision per kind: contract 0/1 (0.00), not-applicable 0/1 (0.00)
- recall per kind: other 0/1 (0.00), state-sync 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - rr: rr=6

### pms2dr

- segments classified: 129; candidates: 56; abstained (none): 73
- usage: 128992 prompt / 0 completion tokens; cost: $0.0049
- classify wall-clock: 28.1s
- >=0.9 band precision: 1.00 (2/2); ledger-only band precision: n/a (no ledger candidates in band)
- band mean reported confidence: 0.90 (overconfidence gap vs band precision: -0.10)
- precision per kind: n/a
- recall per kind: contract 0/1 (0.00), other 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - oq: oq=1, rr=2
  - rr: rr=7

## Wiring-gate decision (X-C4)

The wiring gate OPENS: arm 2 (@cf/cloudflare/clef-flash on Workers AI) passed every bound. Wiring (slices C2/C4) may proceed on the GO arm(s) only, landing as inert drafts; enablement still requires the standalone DN-C5 hold-out run.
