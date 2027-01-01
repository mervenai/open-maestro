# Pre-Build Bake-Off: clef-flash vs the production `smart` LLMs

- **Date:** 2026-12-29 (amended 2026-12-31 — expansion to four features; amended 2026-01-01 — arm L3, claude-opus-5-5)
- **Status:** amended after rounds 1–2 — owner-directed expansion and strengthening
- **Gate relationship:** pre-build verification, evaluation-only. Owner gate (2026-12-29): no v0.3.1 build (no `ClefClassifyProvider`, no wiring, no intake changes) until the decision model is measured against the LLM maestro already uses for blueprint decisions. This bake-off is that measurement; it ships no product code.

## Amendment 2026-01-01: arm L3 — claude-opus-5-5 as a third incumbent

Owner challenge: "is sonnet the best model to compare to?" — sonnet stays the *rule-bound* incumbent because it is what production resolves `smart` to (the gate's question is "better than the LLM maestro already uses for blueprint decisions"). But the stronger question — "better than the strongest model in the loop" — is answered by adding **arm L3 = claude-opus-5-5** (the `reasoning` alias; our adversarial-review seat) across all four features, same transport and scoring as L2. Recorded consequence: the decision rule's "each incumbent" clause now covers L1 (kimi-k3), L2 (claude-sonnet-5-5), and L3 (claude-opus-5-5) — the gate gets stricter, and the cost clause (≥10× lower than the claude incumbent) is evaluated against the *more expensive* of L2/L3 per intake.

## Amendment 2026-12-31: four features, not two

Round 1 (2026-12-29) ran the pilot's two features (M3BudgetUpload, PMS2DR) and surfaced a decisive weakness: the ≥0.9 band held n≤3 candidates per arm — too few to distinguish band precision. The owner directed expansion to the four features worked on rather than repeated runs on the same two. The four: **M3BudgetUpload** and **PMS2DR** (round-1 baseline; fixtures reused via replay — no repeated spend) plus **M3RFP/ActivityMonitor** and **M3RFP/IntelInvoiceCoding** (new; live run). `~/projects/M3PMS2Daily` is the working twin of PMS2DR (same PRD, no register of its own) — excluded as duplicate lineage; BankRecon, FormulaAdmin(±Merven), PMStoDaily, and Merven have no intake registers and cannot be scored. Everything else is unchanged: arms, schema, rule, integrity measures. One disclosed caveat: unlike PMS2DR's frozen-at-acceptance registers, the two new registers were living documents (rows resolved/revised over time); ground-truth rows are quoted as-of each document's last-updated date.

## Outcome (recorded 2026-01-01)

**Owner ruling: PASS** under the one-sided non-inferiority reading of the pre-registered rule — the literal two-sided bound fails only because clef-flash exceeds every measurable incumbent (band precision 1.000 vs 0.474/0.000; recall 39/100 vs 23/16/8; calibration error 0.097 vs 0.435/0.907; cost $0.014 vs $4.61/$9.19; the opus arm made zero ≥0.9 claims, its band clause undecidable and treated as no evidence of inferiority). The v0.3.1 build proceeds per the plan's PASS outcome. Full record: `docs/qa/classifier-bakeoff-2026-12-31.md` (round 1: `docs/qa/classifier-bakeoff-2026-12-29.md`).

**Cloudflare billing finding (verified 2026-01-01):** the account is on the Free plan (`type: standard`; no billing profile — API 1324). All 433 clef requests ran on the Workers AI free tier; actual cash cost $0. The metered-equivalent figure ($0.0142 at list price) is retained as the conservative cost basis; free-tier allocations may throttle hobby-scale-above volumes.

## Decision question

On the pre-blueprint classification task (the C3 pilot's task, unchanged), is `@cf/cloudflare/clef-flash` superior to the production `smart`-alias models under the pre-registered rule below?

## Pre-registered decision rule (owner-set 2026-12-29)

Measured pooled over all four ground-truth features, with per-feature breakdowns reported:

- **Quality non-inferiority:** clef-flash's ≥0.9-band precision (candidates only, post-`none` filter) is within 0.05 of *each* incumbent's pooled band precision (L1, L2, L3).
- **Calibration no worse:** clef-flash's in-band calibration error — |mean reported confidence − empirical band precision| over ≥0.9-band candidates — is ≤ each incumbent's.
- **Cost ≥10× lower:** clef-flash's metered cost per intake is ≤ 1/10 of the most expensive claude incumbent arm's (L2/L3) cost per intake at list prices (external figures, marked). The kimi-k3 arm consumes membership quota (no metered cash); its consumption is reported in tokens/calls for the record, not ratioed.
- **Wall-clock:** reported, informational (X-C4's ≤10 min p50 bound cited for context).

Outcomes:

- **PASS** (rule met vs both incumbents) → the v0.3.1 build proceeds (adapter + two-arm re-pilot) exactly as amended; the paused amendment review resumes per the ratification rule.
- **FAIL vs either incumbent** → no decision-model adapter is built. The report goes to the owner with the numbers; the classifier question itself re-opens (fallbacks are "no classifier" or a chat-LLM classifier at its own re-pilot — not decided here).
- No partial-credit outcome: matching one incumbent and not the other is a FAIL overall, reported as such.

## Inputs & scoring — inherited unchanged from the C3 pilot (MAE-322)

- Features, artifact paths, segmentation, ground truth (19 M3BudgetUpload + 30 PMS2DR rows), the token-Jaccard matcher (threshold 0.30), the ≥0.9 band, and cost/wall-clock scoring are reused by **importing** `open_maestro.classifier_pilot` — the harness is not edited for this eval.
- Classification schema per item: `{target: ledger|rr|oq|none, kind, statement, confidence}` — the v0.3.1 abstention shape ("one design serves both arms"), so the incumbent arms get the identical `none` option rather than the pre-amendment force-fit.
- **Prompt parity:** incumbent arms carry the same instruction content as arm 1's prompt (task, schema, honest-confidence-on-non-claims instruction), differing only in transport serialization.
- **Inherited property, disclosed:** the pilot's input artifacts include the features' own synthesis / risk-register documents (the ground-truth rows quote them). The task is therefore partly extraction over documents that already contain the answers. That is the pilot's committed design (X-C4/DN-C5 lineage) and is identical for every arm — it does not discriminate between them.

## Arms

| arm | model | transport (verified 2026-12-29) | batching | structured output |
|---|---|---|---|---|
| D | `@cf/cloudflare/clef-flash` | POST `/ai/run/...` via httpx; Cloudflare global key from macOS Keychain into env in-run only | 1 request per segment (interface-defined) | native: `choice` answer + per-option `probabilities` + decoder `confidence` |
| L1 | `kimi-code/k3` | `kimi -m kimi-code/k3 -p` | 25 segments/call, mirroring arm-1 batching | prompt-embedded JSON schema; pydantic-validated; ≤3 retries |
| L2 | `claude-sonnet-5-5` | `claude -p --model claude-sonnet-5-5 --max-turns 1 --output-format json --json-schema` | 25 segments/call | native `--json-schema` |

- Determinism: temperature 0 where the transport allows it; the CLI arms have no temperature flag — this is a disclosed limitation, equal across L1/L2.
- Retries: schema-invalid or unparseable responses retried up to 3× per call, then recorded as provider failures. Failure rate itself is reported as a finding.

## Integrity

- Raw responses for every call committed as fixtures under `tests/fixtures/classifier-bakeoff-2026-12-29/` so scoring re-runs offline, deterministically, without live calls.
- Segments are identical strings across arms; ground truth never enters any prompt.
- Cloudflare key is read from Keychain (`security find-generic-password`) into the environment inside the run command only; never printed, never committed.

## Deliverable

`docs/qa/classifier-bakeoff-2026-12-29.md` — per-arm per-feature: band precision (candidates only), calibration error, candidate and `none` counts, provider failure rate, cost (metered; list-price figures marked external), wall-clock. The decision rule applied verbatim, with the explicit PASS/FAIL and what it unblocks (or not).

## Non-goals

No changes to `src/open_maestro/classifier.py` or `classifier_pilot.py`; no Jira story; no C2/C4 wiring; no DN-C5 hold-out run.

## Cost & duration estimate

- Segments: ~197 total (68 M3BudgetUpload / 129 PMS2DR in the 2026-12-28 run; recount at run time).
- Arm D: ~400k input tokens → ~$0.02 metered.
- Arm L2: ~8 batched calls; a cold CLI session carries ~47k cache-creation tokens (observed 2026-12-29) → ≤ ~$1.5 cash at sonnet list prices (external).
- Arm L1: membership quota only, no metered cash.
- **Total cash ≤ ~$2; wall-clock < 30 min** with modest parallelism (≤8 threads for D, ≤4 concurrent calls for L1/L2).
