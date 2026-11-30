# Claims architecture (current and target)

- `acme-intake-web` (React) → `acme-claims-api` (.NET 8, REST) → claims database (SQL Server).
- Policyholder sign-in: JWT, validated by `ClaimsAuthPolicy`.
- Events: `claims.intake.submitted` on the Acme event bus; consumers: adjuster queue, notifications.
- Target addition: document upload to a quarantine store, released on the scanner's scan-complete event.
