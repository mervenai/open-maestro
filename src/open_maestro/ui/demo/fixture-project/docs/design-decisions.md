# Design decisions (ratified, plan-002)

| ID | Decision | Date |
|---|---|---|
| D-1 | Build on `acme-claims-api`; no new backend service | 2026-11-21 |
| D-2 | Policyholder auth reuses `ClaimsAuthPolicy` (JWT) | 2026-11-21 |
| D-3 | Errors use RFC 7807 problem+json | 2026-11-21 |
| D-4 | Submissions are idempotent via an `Idempotency-Key` header | 2026-11-21 |
| D-5 | Loss types for v1: auto, property, liability | 2026-11-21 |
| D-6 | The contract is drafted in design-001 and frozen only at design-005 sign-off | 2026-11-21 |
