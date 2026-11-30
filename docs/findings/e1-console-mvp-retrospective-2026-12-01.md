# e1 Console MVP: retrospective

- **Date:** 2026-11-30 (file dated 2026-12-01 to match the e1 scan report)
- **Epic / milestone:** `e1-console-mvp` / `retrospective-findings` (playbook prompts `retro-001`, `retro-002`; input to `retro-003`)
- **Range:** `25f6dda..76781cf` on `main` (#39-#57); release target `v4.0.0`
- **Sources:** `docs/qa/e1-console-mvp-test-report.md`, `docs/security/scan-report-e1-2026-12-01.md`, `docs/build-plan-e1-console-mvp.md`, `docs/traceability-e1-console-mvp.md`, `git log`, `gh run list`, PR bodies #39-#57

## Context and objective

e1 built the Operator Console on the e0 seams: `maestro --ui` serves a local React console with loopback token auth, a project registry, a milestone board, playbook launch, a live SSE run log, an Inbox, run records, and a zero-token demo on the scripted runtime. The exit criterion (design §11 Phase 1): operator completes intake→blueprint without a terminal; demo steps 1-7 and 10 on the scripted runtime; Playwright smoke test; SPA < 3 MB in the wheel. This document records what shipped, what worked, what did not, what is carried forward, and what to change in the playbook.

## 1. What shipped

19 PRs merged (#39-#57): 13 code/test PRs and 6 docs PRs (#55 is a docs PR that also fixed three Low findings). All 17 e1 stories in scope read `Done` in the CSV after this close-out (MAE-130 and MAE-131 were already `Done`).

| Story | PR | One line |
|---|---|---|
| build-001/002 | #39 | e1 build plan (slices A/B/C) and traceability matrix |
| DN-1..15 | #40 | Phase 1 decisions; AC amendments for MAE-119, MAE-124, MAE-164 |
| MAE-119, 120, 168 | #41 | Project registry, init library, self-ignoring `.open-maestro/` |
| MAE-167 | #42 | Secrets redacted in run records and `--stream` output (scan S-04) |
| MAE-164 | #43 | `headless` default surface; REPL passes `repl` explicitly |
| MAE-121 (part 1), 122 (board) | #44 | React 19 + Vite scaffold; Dashboard and Milestones screens |
| MAE-117, 118, 131 | #45 | Local console server, `--ui` launcher, single-use token auth |
| MAE-162 | #46 | One-shot runs write `surface: cli` records with run-id-tagged events |
| MAE-119, 120 | #47 | Registry routes; open/spawn a per-project console; init endpoint |
| MAE-119, 120 | #49 | Projects screen (open/spawn/pin); Initialize from NotInitialized |
| MAE-122 | #50 | Milestone status and blocker mutations; artifact gate on Complete |
| MAE-123..129 (frontend) | #51 | Launch, Ask, Run detail (SSE log), Inbox, Runs screens |
| MAE-121, 123..129 (backend) | #53 | RunManager, SSE feed, WebIO interactions, prompts/runs/awaiting routes |
| impl-005 | #55 | e1 scan report: GO; MAE-179/180 filed; CS-04/05/06 fixed |
| MAE-130 | #56 | Demo mode: Acme Claims Portal fixture and scripted demo turns |
| MAE-131 | #57 | Playwright demo walkthrough in CI; `package` job; wheel size check |

Docs-only backlog PRs: #48 (MAE-171..173), #52 (MAE-174..178), #54 (MAE-190..199).

**Exit-criteria result: MET** (QA report §2), with X-1 met on the scripted runtime only.

## 2. What went well

1. **File-isolated parallel streams.** Slice A, Slice B groundwork and the carried security stories ran in parallel from the build plan's per-PR file lists. Six code PRs (#41, #45, #47, #44, #49, #43) merged within 50 minutes (02:39-03:29 UTC, 2026-11-30) without hand-resolved merge conflicts.
2. **Contract-first frontend with a mock.** The SPA (#44, #51) was built against the REST contract in build plan §4.2 and a mock client, while the backend (#53) was built against the same table. The two met in #53's integration gate; the mismatches found there (event names in `073e099`, the per-run sequence in `5acafb0`) were fixed on that branch instead of forcing a rewrite.
3. **The integration gate caught real defects.** Driving the merged SPA against the real backend (#53, 43/43) found four defects before merge, including a **paid-model escape**: on a scripted console, Launch and Ask sent `claude-cli/claude-fable-5-1` (`2a2d614`), and chain steps escaped the scripted pin to real `claude-cli` runs (`b18066d`). Neither showed up in unit tests or the mock.
4. **Security gates ran before QA.** The e0 retro asked for impl-005 before qa-004; it happened (#55 merged before this report). The scan found two Medium issues (MAE-179, MAE-180) and fixed three Lows with tests. MAE-167 (redaction) and MAE-168 (self-ignoring state dir) landed before any screen read run data.
5. **The demo gate caught the Force-complete issue.** Running the walkthrough end to end found that step 10 only worked with Force, because the fixture had no passing review-gate ledgers. #56 seeded them, and both a unit test and e2e step 10 now assert "without Force".
6. **CI stayed green.** 57 `ci.yml` runs in the window: 56 success, 1 failure (on the MAE-162 branch, fixed before merge). Compare e0's first day with 7 red runs.

## 3. What did not go well, and lessons

| # | Issue | Evidence | Lesson |
|---|---|---|---|
| 1 | Rate limits killed about 15 agents across 3 resets | Work was recovered from git state (branches, worktrees, PR bodies), not from agent memory | Agents should commit early and often to a pushed branch, and the PR body should hold the running status, so a killed agent costs minutes |
| 2 | Attribution-trailer overrides | #51, #53 (PR notes): the harness replaced the requested `Claude Fable 5.1` trailer with `Claude Opus 5.5` (#53 notes) | Same as e0 retro #6. State the trailer rule once in the playbook and check it after commit |
| 3 | The worktree guard rejected `.github` and `.gitignore` mentions | Agents working on CI and ignore rules were blocked by the guard on path strings in their commands | Allow-list these paths in the guard, or give CI and ignore-file stories to the primary checkout |
| 4 | The shell `grep` wrapper | Verification scripts got wrong results from a `grep` alias; agents switched to `/usr/bin/grep` (MAE-177) | Use `/usr/bin/grep` in all verification commands; MAE-177 tracks fixing the scripts |
| 5 | Duplicate toast | A UI action showed the same toast twice | Toasts come from one store with de-duplication; add a test per toast-emitting action |
| 6 | Contract drift between the frontend and the backend | Event names (`notice`, `blocker.added/resolved`) and fields differed between #51 and #53 | Resolved by posting the contract table on the PR. Next time, commit the contract as a file both sides import or test against (`impl-002` below) |
| 7 | Agents polled for hours | Gated agents waited on PR merges by polling | Poll with a hard cap and report back instead of holding a slot; prefer an orchestrator-side gate |
| 8 | A stale `dist/` broke a local test | `tests/test_check_wheel.py::test_real_wheel_when_built` checks the lexically last local wheel (QA report §3) | Build into a clean directory in tests, or pick the wheel matching the current version |

## 4. Known issues carried forward

None blocks the e1 exit criterion. **MAE-166 (High, e0 key rotation) is still open** and must be listed in the v4.0.0 release notes.

| Group | Stories |
|---|---|
| **Security** | **MAE-166** (High, open); **MAE-179** (Medium, session cookie reaches other loopback ports); **MAE-180** (Medium, launch token in browser argv on Linux); MAE-169, MAE-170, MAE-173 |
| **Slice A/B/C** | MAE-171, 172, 174, 175, 176, 177, 178 |
| **Slice B integration** | MAE-190..199 (`run_seq` persistence, chain runtime pin, crash recovery, atomic `prompt_history.save`, queued follow-up cancel, live counters, `ui-servers.yaml` pruning, one-shot awaiting count, Ask toggles on scripted, confirm-sheet writer hand-off) |
| **Partial ACs** | MAE-119/AC2 (existing console without token; OQ-e1-2), MAE-125/AC1 (no 1 s timing assertion), MAE-126/AC1 (child termination not asserted; OQ-e1-8) |
| **Not produced** | qa-003 UAT playbook; demo-001 script `docs/demo/e1-console-mvp-demo-script.md`; `GuidedDemo.tsx` rail and seeded Phase 2 persona reviews |

## 5. Playbook updates (retro-003 input)

Proposals only; `docs/playbooks/internal-engineering.yaml` is not edited here.

1. **`impl-002` (frontend):** code against a committed contract file (types or a JSON schema generated from the backend routes), not a table in a doc. Both the SPA mock and the backend tests import it, so drift fails CI instead of surfacing at integration.
2. **`qa-004`:** require an integration run of the merged frontend against the real backend, and a run of the demo walkthrough, with counts and fix commits cited. Unit tests and mocks alone did not catch the paid-model escape or the Force-complete issue.
3. **`release-001`:** state who has push authority for the release commit and tag (direct to `main` is the documented exception, as for `90aa02c`), and list open High findings (MAE-166) in the notes.
4. **All agents:** commit and push early so a rate-limit kill loses little; keep status in the PR body; cap polling; `/usr/bin/grep` in verification; check trailers after commit.

## 6. Metrics

| Metric | Value |
|---|---|
| PRs merged | 19 (#39-#57): 13 code/test, 6 docs |
| pytest | 1064 (end of e0, after #37) → 1380 (at `76781cf`) |
| Vitest | 0 → 133 tests in 20 files |
| Playwright | 6 spec files: 21 passing tests and 2 skipped (steps 08-09, Phase 2), plus 1 `@slow` real-speed test outside CI |
| SPA bundle | JS 375.60 kB (115.37 kB gzip), CSS 22.84 kB (5.69 kB gzip) |
| Wheel | 2.12 MiB; SPA 0.52 MiB uncompressed (limit 3 MiB each) |
| CI runs (`ci.yml`, window) | 57: 56 success, 1 failure (fixed on its branch) |
| Integration gates | #53: 43/43, 4 defects fixed + 1 CPU hang; #56 demo gate: 47/47 (reported by the gate), Force-complete fixed |
| Security findings (e1 scan) | 0 Critical, 0 High, 2 Medium (open: MAE-179, MAE-180), Low fixed: CS-04/05/06 |
