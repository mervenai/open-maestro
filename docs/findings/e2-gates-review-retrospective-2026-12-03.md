# e2 Gates & Review: retrospective

- **Date:** 2026-12-03
- **Epic / milestone:** `e2-gates-review` / `retrospective-findings` (input to `retro-003`)
- **Range:** B1.0 (#77) to B1.5 (#103) on `main`; release target `v4.2.0`
- **Sources:** `docs/qa/e2-gates-review-qa-report-2026-12-03.md`, `docs/build-plan-e2-gates-review.md` (v0.3.19), `docs/traceability-e2-gates-review.md`, `docs/qa/mae-161-live-review-2026-12-02.md`, `git log`, PR bodies #77-#103

## Context and objective

e2 added the review half of the Operator Console on the e1 base: a Gates & Review screen with the critic panel and acknowledge/override, the opt-in `--critic-blocking` pause (`confirm("critic.gate")`), a persona-review listing with GateLedger status, an artifact diff per milestone, Todos & Notes, and demo steps 8-9. The exit criterion (design §11 Phase 2): demo steps 8-9 real; a BLOCK can pause a chain. Both are met (QA report §1). This document records what worked, what did not, the decisions taken on the way, and the actions carried forward.

## 1. What shipped

| Slice | PR | One line |
|---|---|---|
| B1.0 | #77 | Committed API contract for e2 |
| B1.1 | #80 | Fidelity audit excludes `.open-maestro/gates` and `.open-maestro/reviews` (MAE-158) |
| B1.2 | #86 | One `chain.critic_gate` event from every critic path, kept on the run record |
| B1.3 | #96 | Acknowledge or override an ended run's critic gate; gate status on the review routes |
| B1.4a | #95 | Chains on the scripted runtime (per-agent selectors) |
| B1.4 | #99 | `--critic-blocking`: a BLOCK pauses a chain until someone approves |
| B1.5 | #96, #103 | Persona-review listing (`/api/reviews`) and the Reviews view; `persona:` prefix accepted (MAE-257) |
| B1.6, B2.2 | #101 | Artifact diff per milestone and the Artifacts view |
| B2 | #98 | Gates & Review screen |
| B3 | #97 | Todos & Notes |
| B4.1 | #102 | Isolated git baseline for the demo project; step 9 shows a real diff |

Final counts on `main`: pytest 2850 passed, 1 skipped; vitest 311; Playwright demo walkthrough 28 passed, 0 skipped.

## 2. What went well

1. **The critic, fix, QA loop caught real defects before merge.** One CRITICAL (#103: a spaced or Unicode doc stem with ledger history returned 500 for the whole listing) and two HIGH (#101: a repo-configured `filter.*.clean` ran through `git diff`; #102: `~/.config/git/ignore` polluted the demo baseline) were fixed on their branches. None reached `main`.
2. **The spec went through a live review.** `docs/spec-critic-blocking.md` v0.2.4 passed `maestro --review` (run 5, ledger `5a0160e39ab8262d`, MAE-161) before B1.4 was built, after four failed attempts that led to MAE-158 and MAE-248/249.
3. **The scripted runtime made QA zero-token.** With B1.4a, a chain, a BLOCK, a pause and every decision path could be exercised through the real console without a paid model. The Playwright walkthrough runs all 10 steps live in CI.
4. **Incremental commits survived agent kills.** Branches with small pushed commits let a replacement agent pick up where the killed one stopped.

## 3. What did not go well, and lessons

| # | Issue | Evidence | Lesson |
|---|---|---|---|
| 1 | Rate-limit kills mid-task | Agents were killed by rate limits mid-task | Recover by inspecting the worktree and the branch, then re-dispatch only the unfinished parts; do not restart the PR |
| 2 | Haiku-tier agents derailing | Haiku-tier agents derailed on assigned tasks | Reserve Haiku-tier agents for small, mechanical tasks and check their output |
| 3 | Worktrees cut before a fast-forward | Worktrees were cut before `main` had been fast-forwarded | Fast-forward `main` first, then cut the worktree; check `git log -1` in the new worktree |
| 4 | Plan and contract conflicts across parallel PRs | Parallel PRs edited the same build-plan rows and contract tables | Give each PR its own plan rows, or serialise the PRs that touch the contract |
| 5 | The version-control agent replaced the commit trailer on squash merges | The requested `Co-Authored-By` trailer was substituted with the agent's own | Same as e0 retro #6 and e1 retro #2: state the trailer once and verify it after each squash |
| 6 | The "permalink guard" was misread | The guard targets basic-memory `permalink:` front-matter lines injected into `.md` files; agents read it as GitHub permalinks | Name it in briefs as "front-matter `permalink:` lines" and give the check command |

## 4. Decisions

| ID | Decision | Effect |
|---|---|---|
| DN-e2-11 (amended in place) | The demo copy is a git repo with one isolated baseline commit, and the tree is intentionally not clean: `docs/jira-stories.csv` and `docs/template-spec.md` stay untracked | Step 9 shows a real diff; the baseline is 10 files (5 before the `~/.config/git/ignore` fix) |
| OQ-e2-4 | Stale reviews are listed and tagged `stale`, never shown as current | Built in #103; **still Open** for the product owner |
| B2 absorbed a B1.5 minimum | #98 shipped the gate-status and docs routes that the screen needed; #103 completed the reviews listing | The screen did not wait on the full listing |

## 5. Known issues carried forward

None blocks the exit criteria. See the QA report §4 for the full table.

- **Medium:** MAE-255 (chain critic gates on code files are not reachable from Gates & Review).
- **Low:** MAE-252, 253, 254, 256 (from #98 and #99); MAE-258, 259, 260 (#101); MAE-261, 265 (#102); MAE-262, 263, 264 (#103).
- **Open questions:** OQ-e2-2, OQ-e2-3, OQ-e2-4, OQ-e2-6 (release version), OQ-e1-9.

## 6. Carry-forward actions

| # | Action | Owner |
|---|---|---|
| 1 | Brief every agent to commit and push early and to keep status in the PR body, so a rate-limit kill costs minutes | PM |
| 2 | Cut worktrees only after fast-forwarding `main`; route Haiku-tier agents to small mechanical tasks only | PM |
| 3 | Split plan and contract edits so parallel PRs do not touch the same rows; check the squash trailer after every merge | PM |
| 4 | Describe the permalink guard as "front-matter `permalink:` lines" in every brief | PM |
| 5 | Triage MAE-255 first, then MAE-258..265 and MAE-252..254, 256 | Engineer |
| 6 | Decide OQ-e2-4 (stale reviews: keep listed and tagged, or hide), and OQ-e2-2, OQ-e2-3 | PO |
| 7 | Confirm the release version for e2 (OQ-e2-6; v4.2.0 proposed) and approve release notes that name MAE-255 | PO |
