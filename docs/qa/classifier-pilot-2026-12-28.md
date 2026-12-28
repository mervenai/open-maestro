# Classifier pilot report — two-arm ground-truth comparison

Generated: 2026-12-27T22:45:17Z (UTC) — MAE-322, slice C3 of the ratified pre-blueprint classifier plan (v0.3.0).

## Method

- Intake schema `{target, kind, statement, severity, blocking, anchor, confidence}` run over each feature's DN-C5 artifacts, segmented per markdown heading.
- Statement matching: deterministic token-Jaccard (containment counts as a match) at threshold 0.3; a candidate counts as correct when its target agrees with the matched register row and, for `ledger` candidates, its kind agrees too. Unmatched candidates count against precision; unmatched register rows count against recall.
- Bands scored are the DN-C2 defaults (route_high 0.9, route_low 0.6).
- Cost is usage x the capability registry's billed rates for the arm's model (`None` = no price on record). Wall-clock is the classify call per feature; the p50 is the median of the per-feature durations (two features: the midpoint).
- Lineage (DN-C5): both features ran under playbooks whose origin was M3BudgetUpload-shaped, so these numbers are a relative precision signal, not an absolute calibration; wiring stays inert until the standalone DN-C5 hold-out confirms.

## Arms

- Arm 2 (decision-model class member): **DEFERRED** — no decision-model class member is accessible from this environment at C3 start (DN-C3 selection order checked: Clef-Flash on Workers AI needs a Cloudflare token — none set; Clef-Flash self-host has no Ollama library image; pplx-decider via OpenRouter needs OPENROUTER_API_KEY — not set; Laya self-host not provisioned; Jev hosted requires a trial signup). Adapter built and recorded-stub tested; a measured arm-2 run is a precondition for adopting any arm-2 provider later.
- Per DN-C3 the arm-1 go/no-go is independent of arm 2; a measured arm-1-vs-arm-2 comparison is now a precondition for adopting any arm-2 provider later.
- arm 1 (deepseek-flash via openai-sdk strict structured outputs): see per-feature results below.

## arm 1 (deepseek-flash via openai-sdk strict structured outputs)

**Go/no-go: STOP.**
- m3budgetupload: band precision 0.05 over 40 candidate(s), cost $0.0347
- pms2dr: band precision 0.05 over 91 candidate(s), cost $0.0891
- pms2dr: cost $0.0891 exceeds the $0.05 bound
- Measured thresholds vs DN-C2 defaults: the observed candidates stay >=0.85 correct down to confidence 0.97; the default route_high 0.9 is looser than the data supports.

### m3budgetupload

- segments classified: 68; candidates: 68
- usage: 23400 prompt / 23060 completion tokens; cost: $0.0347
- classify wall-clock: 74.1s
- >=0.9 band precision: 0.05 (2/40); ledger-only band precision: 0.00 (0/31)
- band mean reported confidence: 0.93 (overconfidence gap vs band precision: +0.88)
- precision per kind: architecture 0/1 (0.00), architecture-decision 0/1 (0.00), artifact-inventory 0/1 (0.00), business-impact 0/1 (0.00), constraint 0/2 (0.00), convention 0/1 (0.00), decision 0/1 (0.00), dependency 0/1 (0.00), document-header 0/1 (0.00), document-metadata 0/1 (0.00), document_metadata 0/2 (0.00), engineering-gap 0/1 (0.00), error-handling 0/3 (0.00), feature-overview 0/1 (0.00), feature_identity 0/1 (0.00), feature_summary 0/1 (0.00), finding 0/1 (0.00), functional-requirement 0/2 (0.00), gap-list 0/3 (0.00), goal 0/1 (0.00), implementation-sequence 0/1 (0.00), implementation_asset 0/1 (0.00), implementation_sequence 0/1 (0.00), infrastructure 0/1 (0.00), learnings 0/2 (0.00), metric 0/1 (0.00), next-step 0/1 (0.00), non-functional-requirement 0/5 (0.00), non-goal 0/1 (0.00), persona 0/2 (0.00), problem-statement 0/1 (0.00), provenance 0/1 (0.00), reference-section 0/1 (0.00), requirement 0/1 (0.00), scope_in 0/1 (0.00), scope_out 0/2 (0.00), section_heading 0/1 (0.00), source_classification 0/1 (0.00), success-metric 0/1 (0.00), tech_stack 0/2 (0.00), user-story 0/1 (0.00), ux-flow 0/2 (0.00)
- recall per kind: other 0/1 (0.00), state-sync 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - ledger: rr=1
  - oq: oq=1
  - rr: rr=1

### pms2dr

- segments classified: 129; candidates: 129
- usage: 68601 prompt / 57126 completion tokens; cost: $0.0891
- classify wall-clock: 184.6s
- >=0.9 band precision: 0.05 (5/91); ledger-only band precision: 0.00 (0/67)
- band mean reported confidence: 0.92 (overconfidence gap vs band precision: +0.87)
- precision per kind: action 0/1 (0.00), assessment-metadata 0/1 (0.00), asset 0/1 (0.00), behaviour 0/7 (0.00), codebase-verification 0/1 (0.00), constraint 0/1 (0.00), context 0/2 (0.00), contract 0/2 (0.00), decision 0/4 (0.00), definition 0/1 (0.00), dependency 0/1 (0.00), document-metadata 0/3 (0.00), epic 0/4 (0.00), estimate 0/1 (0.00), evidence 0/1 (0.00), feedback-integration 0/1 (0.00), finding 0/5 (0.00), functional-requirement 0/5 (0.00), gap 0/1 (0.00), goal 0/1 (0.00), governance-note 0/1 (0.00), integration-note 0/2 (0.00), integration-summary 0/1 (0.00), limitation 0/1 (0.00), metadata 0/2 (0.00), metric 0/1 (0.00), milestone-exit-criteria 0/1 (0.00), milestone-status 0/1 (0.00), nfr 0/1 (0.00), out-of-scope 0/1 (0.00), persona 0/1 (0.00), plan 0/2 (0.00), ratified-decision 0/1 (0.00), rating-methodology 0/1 (0.00), rationale 0/1 (0.00), recommendation 0/1 (0.00), register-status 0/1 (0.00), requirement 0/4 (0.00), review-scope 0/1 (0.00), revision-history 0/1 (0.00), scope 0/2 (0.00), scope-exclusion 0/1 (0.00), status-summary 0/2 (0.00), status-update 0/4 (0.00), summary 0/1 (0.00), traceability-map 0/1 (0.00), user-story 0/1 (0.00), ux-flow 0/1 (0.00), ux-overview 0/1 (0.00), verdict 0/1 (0.00), verification 0/1 (0.00), verification-finding 0/2 (0.00), verification-pass 0/4 (0.00), verification-record 0/1 (0.00)
- recall per kind: contract 0/1 (0.00), other 0/1 (0.00), transaction 0/1 (0.00)
- target confusion (actual -> predicted):
  - rr: rr=6

## Wiring-gate decision (X-C4)

The wiring gate stays SHUT: no arm passed every bound. Slices C2/C4 remain unopened; the next pilot run decides.

## Erratum (2026-12-28)

**The arm-2 deferral reason recorded above is factually wrong.** The report states no decision-model class member was accessible — specifically "Clef-Flash self-host has no Ollama library image" and (by implication) no Workers AI path. In fact `@cf/cloudflare/clef-flash` was listed on the Workers AI catalog all along at $0.038/M input. The error: the catalog's `GET ai/models/search` endpoint silently ignores the `query` parameter and returns an unfiltered page, and the first page was read as the whole answer. The full catalog (paginated, 2026-12-28) hosts six class members: `clef` ($0.24/M), `clef-2` ("Cloudflare's most accurate", $0.24/M), `clef-omni` ($0.15/M), `clef-flash` ($0.038/M, 9B, 24.5k context), and the Clairic family (`clairic`/`clairic-flash`, $0.10/M — a typed-`fields` sibling interface, research preview).

**Consequence:** the deferral was avoidable; had the catalog been read correctly, arm 2 could have run in this round. The measured arm-1 STOP stands (it does not depend on arm 2) and remains the wiring-gate decision of record for the pre-amendment schema. Arm 2's interface was verified live on 2026-12-28 (see the plan's v0.3.1 amendment, DN-C3) and both arms re-run in the C3 re-pilot after the amendment passes review.

Everything else in this report — the arm-1 measurements, the batching/event-loop fixes they motivated, and the diagnosis that the intake schema lacks an abstention channel — is unaffected by this erratum.
