# e3 Admin: retrospective

- **Date:** 2026-12-07
- **Epic:** Phase 3 "Admin" (MAE-136; slices MAE-288..MAE-298, MAE-179)
- **Range:** plan #121 (`2ae7add`) to S7 #129 (`e318f63`) on `main`; release target `v4.4.0` (pending)
- **Sources:** `docs/qa/e3-admin-qa-report.md`, `docs/build-plan-e3-admin.md` (v1.0.0, §11 outcome, §12 corrections), `docs/traceability-e3-admin.md` (v1.0.0), `docs/findings/e3-admin-research-2026-12-06.md`, `docs/findings/e3-admin-plan-critique-2026-12-06.md`, `docs/findings/e3-s{0,1,2,3,4,6,7}-critique-*.md`, `docs/qa/e3-s{0,1,2,3,4,7}-qa-report-*.md`, `docs/qa/e3-integration-qa-2026-12-07.md`, `git log v4.3.0..main`

## Context and objective

e3 built the Admin section of the operator console: a saved console default model that the next run uses, the model catalogue with availability, quota and latency, safe edits to the project `capabilities.yaml`, read-only and masked views of agents, sources, skills and MCP with a bounded Sync now, and per-milestone spend. The exit criteria X-1a..X-8 are met (QA report §3). This document records what changed the plan, what the critic caught, how the process held, and the rules e4 should adopt.

## 1. What shipped

| Slice | PR | One line |
|---|---|---|
| Plan | #121 | Build plan v0.2.0, traceability, research and critique; MAE-288..299 filed |
| S5 | #122 | Hub-mode investigation: no-go on an in-process hub, go on picker polish (MAE-297; MAE-300 filed) |
| S0 | #123 | Admin shell, `safe_write` with mandatory `If-Match`, masking, demo fixtures; dead `models.yaml` loader removed (MAE-288, 289) |
| S1 | #124 | Console default model in `.open-maestro/console.yaml`, applied to the next run (MAE-290) |
| S3 | #125 | Agents, sources, skills and MCP views, secrets masked; Sync now with one deadline, process-group kill, ceiling-dir guard (MAE-293, 294) |
| S4 | #127 | `GET /api/usage` with stated coverage; follow-ups inherit milestone attribution; per-step `cost_basis` (MAE-295, 296) |
| S2 | #126 | Models table; capability edits via `If-Match` with a comment-preserving writer; bad `capabilities.yaml` degrades instead of breaking Launch, Ask or the header (MAE-291, 292) |
| S6 | #128 | Auth, body-cap, traversal and redaction tests over every e3 route; masking hardened; scan report (MAE-298) |
| S7 | #129 | Per-session secret on every request, single-use SSE tickets; a cookie alone no longer authorises (MAE-179) |

## 2. What the research changed

The pre-plan research (`e3-admin-research-2026-12-06.md`, "Headline findings") turned three premises of MAE-136 into decisions before any slice was planned:

1. **`models.yaml` was dead config.** `ModelResolver.from_file` and `load_model_config` had no production caller; editing that file from the UI would have changed nothing. DN-e3.2 deleted the loader, fixed four doc sites and added a start-up warning (S0).
2. **There was no saved default model.** The console default was only the `--model` flag, and it is a pin on every step. DN-e3.1 added `console.yaml` holding only `default_model`, with `--model` winning (`409 pinned_by_flag`) and card text naming what the pin bypasses (S1).
3. **Agent model pins do not bind.** An agent's `model:` is used only when the router finds nothing. DN-e3.4 kept them display-only ("Fallback only") and deferred binding to MAE-299, which is why MAE-136 closes with per-agent pins deferred.

## 3. What the critic caught

### 3.1 Before code

The plan critique (`e3-admin-plan-critique-2026-12-06.md`) returned **BLOCKED** on v0.1.0 with 20 findings (2 CRITICAL, 10 HIGH, 5 MEDIUM, 3 LOW), all text edits: X-1 could not pass on the demo console (finding 1) and "a launch with no pin still runs" was false on a real console (finding 2). All 20 were folded into v0.2.0 (plan §10), which split X-1 into X-1a/X-1b, moved X-2/X-3/X-5 to scratch consoles, added `load_checked()`, the shared writer-safety module, the one-deadline sync and the S0 file-ownership table.

### 3.2 After code

| Slice | Verdict | Findings | Response |
|---|---|---|---|
| S0 #123 | WARN | 14 (2 H, 7 M, 5 L) | 13 fixed, 1 documented |
| S1 #124 | WARN | 14 (2 H, 8 M, 4 L) | 14 fixed |
| S3 #125 | **BLOCK** | 17 (1 C, 1 H, 5 M, 10 L) | 17 fixed |
| S4 #127 | APPROVE | 14 (5 M, 9 L) | 14 fixed |
| S2 #126 | APPROVE | 19 (6 M, 13 L) | 16 fixed, 2 deferred to close-out, 1 resolved by QA F-1 |
| S6 #128 | WARN | 14 (1 H, 4 M, 9 L) | 14 fixed |
| S7 #129 | APPROVE | 9 (7 L, 2 Info) | 7 fixed, 2 Info accepted |

Totals: 1 BLOCK, 3 WARN, 3 APPROVE; 1 CRITICAL and 6 HIGH, all fixed before merge. Two findings stand out:

- **S3 CRITICAL: the half-clone hazard.** A checkout directory without `.git` (left by a hard kill or a failed cleanup) was treated as a checkout, so git walked up to an enclosing work tree. The critic reproduced it on a HOME that is a dotfiles repo: Sync now rewrote HOME's `origin` and `reset --hard` deleted an edited tracked `.zshrc`. The code was older than e3; S3 put it behind a button. Fixed with `(path/".git").is_dir()`, `GIT_CEILING_DIRECTORIES` on every git call and dropped `GIT_DIR`-family variables; re-observed live (S3 QA addendum (a)).
- **S6 HIGH: a quadratic regex introduced by a security fix.** The V4-03 masking fix widened the scp-user pattern in `ui/masking.py` so a match could start after `=`, `,` or `:`; with no `@` in a long run the engine rescanned from every delimiter. Fixed by cutting free text to 8,192 chars before any regex and anchoring the match start (scan V4-14), with a linear-time sweep test.

QA found one product gap the critic had not (S2 F-1, `/api/project` without `config_error`), and one test-wait race (S4 F-1, a status-badge wait passing on the source run).

## 4. Process

1. **Parallel worktrees and the file-ownership table held.** S1–S4 ran in parallel from S0's merge. No slice reported a conflict in a slice-owned source file; `ui/contract.py` merged "without a textual conflict" (S2 critique M6). The two shared points the table missed were caught in review: the `REFUSAL_422` literal in `tests/test_api_contract_e2.py`, split into per-slice `REFUSAL_422_S1..S4` sets (S1 critique MED 8, S2 M6, S4 LOW 12), and the generated `openapi.json`/`schema.d.ts`, regenerated on each rebase as the plan required.
2. **Ownership drifted at the edges.** S2 edited S0- and S1-owned files to wire `load_checked` (S2 critique L11, M5), and S2 and S4 each split code out of `ui/runs.py` (`ui/followup_seed.py`, `ui/run_attribution.py`). All are recorded in traceability v1.0.0 §5.
3. **Rate-limit kill.** One QA agent was killed by a rate limit and re-dispatched with its state (resume protocol, plan §3.3). This comes from the orchestrator's account; no repository artifact records it.
4. **Attribution trailer substitution.** The e3 brief asked every merge to carry `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`. `git log --format='%h %(trailers:key=Co-Authored-By)' v4.3.0..main` shows it on eight of the nine merges; the one substitution is **#128 (`88ab28f`, S6)**, which carries `Claude Opus 5.5 <noreply@anthropic.com>`. #121..#127 and #129 carry the requested trailer.
5. **A stale `dist/` wheel produced a false failure.** Integration pytest reported `1 failed, 3602 passed`: `test_real_wheel_when_built` read a local `dist/open_maestro-4.3.0-py3-none-any.whl` built before #123, which lacked the new demo fixtures. A fresh `uv build` passed (integration QA 1a', N-4).
6. **Zero-token QA throughout.** Every slice and the integration pass ran on the scripted demo or scratch consoles; the plan's live check (§6.3) was not run, so `notional` cost under a login is proven by captured init frames and pytest only.

## 5. Lessons and rules for e4

| # | Lesson | Evidence | Rule for e4 |
|---|---|---|---|
| 1 | Reading the code before planning removed three false premises from the epic story | §2; research headline findings 1–3 | Every e4 plan starts from a read-only research note whose headline findings cite `path:line`; the story AC is corrected before the plan is ratified |
| 2 | The ownership table covered source files but missed shared test literals | `REFUSAL_422` (S1 MED 8, S2 M6, S4 LOW 12) | S0 of e4 lists every shared literal (test sets, fixture lists, route inventories) and splits it into per-slice sections before slices start |
| 3 | New buttons expose old hazards, and security fixes can add new ones | S3 CRITICAL half-clone; S6 HIGH quadratic regex | A slice that puts existing code behind a UI action gets a critic lens "what can the old code do now that it is one click away"; any regex added for masking ships with a linear-time test on a 100 KB input |
| 4 | Environment state produced a false failure | stale `dist/` wheel (integration N-4) | Integration QA deletes or rebuilds `dist/` before pytest and states the wheel's build time when `test_check_wheel` fails |
| 5 | Merge metadata slips without a check | trailer substitution (§4.4); e2.1's placeholder title | The merge step prints and verifies the trailer as it already does the title (plan §3.4): `git log -1 --format='%(trailers:key=Co-Authored-By)' origin/main` must equal the repository trailer |

## 6. Carried forward

- **New Backlog:** MAE-301 (`followup.spec.ts:44` wait), MAE-302 (one availability source of truth, F-6), MAE-303 (Models table marks the default and refetches, N-1), MAE-304 (default-model card and unavailable models in demo, N-2), MAE-305 (URL masking and non-credential queries, V4-15), MAE-306 (latency keys match the catalogue id, G-6).
- **Deferred:** MAE-299 (agent pins), MAE-300 (picker polish, D-10), latency key mismatch (G-6, MAE-306).
- **Open questions:** OQ-e3-4 (comments in `capabilities.yaml`), OQ-e3-6 (`notional` signal, pending a live check).
- **Security:** MAE-166 remains a carried user action; MAE-180 Backlog (scan report).
