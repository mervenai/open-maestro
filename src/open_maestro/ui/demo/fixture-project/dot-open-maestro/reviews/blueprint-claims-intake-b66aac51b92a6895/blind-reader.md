# Blind-reader review: docs/blueprint-claims-intake.md

Demo fixture: a seeded report, not a model call. It matches the ledger row for these bytes.

## Quiz (10 questions, answered from the blueprint alone)

| # | Question | Answer from the doc | Correct |
|---|---|---|---|
| 1 | Which endpoint takes a first notice of loss? | POST /api/claims/intake | yes |
| 2 | Which API style was chosen? | REST + OpenAPI 3.1 (D-7) | yes |
| 3 | Which header makes a POST idempotent? | Idempotency-Key | yes |
| 4 | What does a replayed POST return? | the original 201 | yes |
| 5 | What error format is used? | RFC 7807 problem+json | yes |
| 6 | Which lossType values are allowed? | auto, property, liability | yes |
| 7 | How long may a description be? | 4000 characters | yes |
| 8 | Which event is emitted on submit? | claims.intake.submitted | yes |
| 9 | What is out of scope? | adjuster assignment and payments | yes |
| 10 | Which open item still blocks? | OQ-4, document store before virus scan | yes |

## Confusions

- Section 2 marks POST /api/claims/{id}/documents `[net-new]` but section 5 emits `claims.document.quarantined`; a reader cannot tell which component quarantines. Not blocking.

RESULT correct=10 reconciles=0 blocking=0 confusions=1
