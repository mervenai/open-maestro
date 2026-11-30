# Execution plan: Claims intake modernisation

Prompt plan-001, 2026-11-21. Verified against `acme-claims-api` @ 4e1a9c2.

## 1. Architecture
- The React intake web app calls `acme-claims-api` over REST; see `docs/claims-architecture.md`.
- Documents land in a quarantine store and are released after the scan-complete event.

## 2. Repo and service impact
| Repo | Change |
|---|---|
| acme-claims-api | extend `IntakeController`, add `DocumentsController` (net-new) |
| acme-intake-web | new FNOL flow |

## 3. Out of scope
Adjuster assignment and payments stay in the legacy claims system.

## 4. Milestones
Design blueprint next: data and API contract (design-001), UX spec (design-003), Jira stories (design-004), sign-off (design-005).
