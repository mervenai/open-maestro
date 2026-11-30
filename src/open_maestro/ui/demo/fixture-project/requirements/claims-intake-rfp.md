# RFP: Claims intake modernisation (Acme Insurance, fictional)

Acme Insurance requests a replacement for its first notice of loss (FNOL) web form.

## Must have
- FR-1: a policyholder can submit a claim (policy number, loss date, loss type, contact, description).
- FR-2: a policyholder can upload supporting documents; uploads are virus scanned before use.
- FR-3: a policyholder can look up the status of a submitted claim.
- FR-4: duplicate submissions (double clicks, retries) must not create duplicate claims.

## Out of scope for v1
- Adjuster assignment, payments, and the mobile app.

## Constraints
- Reuse `acme-claims-api` (.NET) where possible; policyholder sign-in uses the existing JWT.
- Loss types for v1: auto, property, liability.
