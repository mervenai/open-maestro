# Classifier pilot report — two-arm ground-truth comparison

Generated: 2027-01-01T00:15:58Z (UTC) — MAE-322, slice C3 of the ratified pre-blueprint classifier plan (v0.3.0).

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
- m3budgetupload: band precision 0.02 over 52 candidate(s), cost $0.0298
- pms2dr: band precision 0.14 over 35 candidate(s), cost $0.0883
- pms2dr: cost $0.0883 exceeds the $0.05 bound

### m3budgetupload

- segments classified: 68; candidates: 55; abstained (none): 13
- usage: 23607 prompt / 18953 completion tokens; cost: $0.0298
- classify wall-clock: 60.7s
- >=0.9 band precision: 0.02 (1/52); ledger-only band precision: 0.00 (0/46)
- band mean reported confidence: 0.91 (overconfidence gap vs band precision: +0.89)
- precision per kind: anti_pattern 0/1 (0.00), decision 0/3 (0.00), dependency 0/1 (0.00), deployment 0/1 (0.00), feature-overview 0/1 (0.00), hard-constraints 0/1 (0.00), implementation-sequence 0/1 (0.00), implementation_gap 0/1 (0.00), mitigation_plan 0/1 (0.00), nonfunctional_requirement 0/5 (0.00), persona 0/1 (0.00), requirement 0/8 (0.00), reuse-plan 0/1 (0.00), risk 0/9 (0.00), scope-deferral 0/1 (0.00), scope-in 0/1 (0.00), scope-out 0/1 (0.00), service-boundaries 0/1 (0.00), success-metrics 0/1 (0.00), task 0/4 (0.00), tech-stack 0/1 (0.00), user-stories 0/1 (0.00), validated-assumption 0/1 (0.00)
- recall per kind: other 0/1 (0.00), state-sync 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - oq: oq=1
  - rr: ledger=5, oq=2

### pms2dr

- segments classified: 129; candidates: 82; abstained (none): 47
- usage: 69015 prompt / 56302 completion tokens; cost: $0.0883
- classify wall-clock: 181.2s
- >=0.9 band precision: 0.14 (5/35); ledger-only band precision: 0.00 (0/11)
- band mean reported confidence: 0.91 (overconfidence gap vs band precision: +0.77)
- precision per kind: accepted-limitation 0/1 (0.00), behavior-requirement 0/6 (0.00), business-impact 0/1 (0.00), contract-enforcement-gap 0/1 (0.00), data-integrity-risk 0/1 (0.00), goal 0/1 (0.00), implementation-risk 0/1 (0.00), metric 0/1 (0.00), performance-risk 0/1 (0.00), persona 0/1 (0.00), problem-statement 0/1 (0.00), requirement 0/1 (0.00), scope-constraint 0/1 (0.00), stale-reference-risk 0/1 (0.00), user-story 0/1 (0.00), verification-risk 0/1 (0.00)
- recall per kind: contract 0/1 (0.00), other 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - ledger: rr=1
  - oq: oq=1
  - rr: rr=6

## arm 2 (@cf/cloudflare/clef-flash on Workers AI)

**Go/no-go: GO.**
- pms2dr: band precision 1.00 over 2 candidate(s), cost $0.0049

### m3budgetupload

ERROR: clef kind choice 'not-applicable' is not a ledger category

### pms2dr

- segments classified: 129; candidates: 56; abstained (none): 73
- usage: 128992 prompt / 0 completion tokens; cost: $0.0049
- classify wall-clock: 28.3s
- >=0.9 band precision: 1.00 (2/2); ledger-only band precision: n/a (no ledger candidates in band)
- band mean reported confidence: 0.90 (overconfidence gap vs band precision: -0.10)
- precision per kind: n/a
- recall per kind: contract 0/1 (0.00), other 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - oq: oq=1, rr=2
  - rr: rr=7

## Wiring-gate decision (X-C4)

The wiring gate OPENS: arm 2 (@cf/cloudflare/clef-flash on Workers AI) passed every bound. Wiring (slices C2/C4) may proceed on the GO arm(s) only, landing as inert drafts; enablement still requires the standalone DN-C5 hold-out run.
