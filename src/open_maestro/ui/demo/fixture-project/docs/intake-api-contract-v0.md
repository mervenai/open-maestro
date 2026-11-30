# Intake API contract v0 (superseded draft)

The pre-engagement sketch Acme shared at kickoff. Kept for reference; the design blueprint (design-001) replaces it.

- `POST /claims` with a free-form JSON body
- `GET /claims/{id}`
- No idempotency, no document upload, errors as plain text
