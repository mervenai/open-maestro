# Reuse assessment (intake-002)

| Capability | Existing code | Verdict |
|---|---|---|
| Claim submission | `IntakeController.cs:112` (`ClaimSubmissionDto`) | reuse, extend DTO |
| Status lookup | `ClaimStatusController.cs:40` | reuse as is |
| Policyholder auth | `ClaimsAuthPolicy` (JWT) | reuse |
| Document upload | none | net-new |
| Idempotency | action filter on two endpoints | reuse pattern |
