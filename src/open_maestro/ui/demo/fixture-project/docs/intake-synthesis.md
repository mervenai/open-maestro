# Intake synthesis: Claims intake modernisation

Source: `requirements/claims-intake-rfp.md` (prompt intake-001, 2026-11-18).

## Scope
- IN: FNOL web intake (FR-1), document upload with virus scan (FR-2), status lookup (FR-3), idempotent submission (FR-4).
- OUT: adjuster assignment, payments, mobile app.

## Key findings
- `acme-claims-api` already accepts a claim submission in `IntakeController` and serves status in `ClaimStatusController`.
- Document upload is net-new; Acme runs an S3 quarantine bucket for another product.

## Sprint-blocking open questions
- OQ-1: who owns the policy-number format? (answered: Acme policy admin, `ABC-1234567`)
- OQ-2: is GraphQL in scope for v1? (carried into design as OQ-3)
