# e2 Gates & Review: QA report

- **Date:** 2026-12-03
- **Epic / milestone:** `e2-gates-review` / `qa-integration` (close-out ahead of release v4.2.0)
- **Tested commit:** `main` at `21186ec` (after B1.5, PR #103)
- **Sources:** `docs/build-plan-e2-gates-review.md` (v0.3.18, §3 rows B1.0..B4.1), `docs/traceability-e2-gates-review.md` (v0.3.15), per-PR critic and QA reviews, `docs/qa/mae-161-live-review-2026-12-02.md`
- **Method:** each PR went through the same loop before merge: critic review, a fix pass for the findings, then QA of the observed artifacts (real routes, real files, real git) rather than of the unit tests alone. This report records the verdict of each step per PR.

## 1. Result

**e2 exit criteria: MET** (build plan §1.1: demo steps 8-9 real; a BLOCK can pause a chain).

| PR | Slice | Critic | QA | New Low follow-ups |
|---|---|---|---|---|
| #98 | B2 Gates & Review screen | APPROVE | PASS | MAE-253, MAE-254 |
| #99 | B1.4 `--critic-blocking` | APPROVE | PASS | MAE-252, MAE-255, MAE-256 |
| #101 | B1.6 artifact diff (with B2.2) | WARN (1 HIGH, fixed) | PASS | MAE-258, MAE-259, MAE-260 |
| #102 | B4.1 demo git baseline | WARN (1 HIGH, fixed) | PASS | MAE-261, MAE-265 |
| #103 | B1.5 reviews listing | BLOCK (1 CRITICAL, fixed) | PASS | MAE-262, MAE-263, MAE-264 (MAE-253 again) |

The loop caught **1 CRITICAL** (#103) and **2 HIGH** (#101, #102) findings before merge. Each was fixed on the PR branch and re-verified by QA against the real artifact. MAE-257 (found in the QA of #98, fixed by #103) is `Done`; MAE-258..265 are filed as Backlog.

Final counts on `main`: pytest 2850 passed, 1 skipped; vitest 311. Playwright demo walkthrough: 28 passed, 0 skipped (all 10 steps live). Spec `docs/spec-critic-blocking.md` v0.2.4: live review PASS (run 5, ledger `5a0160e39ab8262d`, MAE-161).

## 2. Per-PR results

### 2.1 #98: B2 Gates & Review screen

- **Critic:** APPROVE.
- **Fix pass (4 MEDIUM follow-ups, all fixed):** capped run groups; a note when a report is carried; plan and traceability rows; fixture-based tests.
- **QA verdict: PASS.** Observed artifacts: `/api/gates/docs`, `/api/gates` and `/api/gates/report` responses quoted from the running console. The sidebar lists Gates & Review above Todos & Notes. At 400 px the screen has no horizontal scroll.
- **Lows:** MAE-253 (demo persona ledger times show 10 h early), MAE-254 (mid-word wrap at 400 px).

### 2.2 #99: B1.4 `--critic-blocking`

- **Critic:** APPROVE.
- **Fix pass (2 MEDIUM test gaps, fixed):** a test for override against a live gate; a real REPL `run_interactive` test.
- **QA verdict: PASS.** Observed artifacts:
  - A pending `critic.gate` card with the message: "Critic BLOCK (gate 1) after step 1/2 (engineer): 2 findings in src/claims/rules.py, src/claims/validator.py. Approve (Yes) to continue with step 2; reject (No) stops the chain. No answer in 30 minutes = reject."
  - A post-hoc decision while the run is paused answers `409 run_in_progress`.
  - Reject: run status `failed`, error `critic_rejected`, decisions `[rejected / operator / ui]`. A post-hoc override afterwards answers 200 with two decisions.
  - Approve: the run reaches `completed`.
  - One-shot CLI: `exit=1`, with "Chain stopped after step 1/2: critic BLOCK (--critic-blocking)" in stderr and in `notices[]`.
  - Control run without the flag: `exit=0`, chain unchanged.
- **Lows:** MAE-252, MAE-255, MAE-256.

### 2.3 #101: B1.6 artifact diff (with B2.2)

- **Critic:** WARN.
  - **HIGH:** a repo-configured `filter.*.clean` command ran through `git diff`. Fixed: filters neutralised via `GIT_CONFIG_*`, `GIT_ATTR_SOURCE` set to the empty tree, and a clean `GIT_*` environment.
  - **M1:** caps of 500 files and 2 MiB, with 64 KiB argv chunks.
  - **M2:** secret-named files get status `excluded`; redactor patterns cover AWS keys, Stripe keys and URL passwords.
  - **M3:** `git_head` is persisted when the run record is opened.
  - **M4:** the picker lists completed plans.
- **Two extra bugs found during the fix pass:** the temp-index `copyfile` mtime defeated git's racy-entry check; a TanStack refetch race on `run.completed`.
- **QA verdict: PASS.** Observed artifacts:
  - Statuses `modified`, `added`, `deleted`, `untracked`, `binary`, `unchanged` and `excluded` each produced from a real repository.
  - `AWS_SECRET_ACCESS_KEY=[REDACTED]` in the rendered diff.
  - The 404 and 422 cases answered as specified.
  - `.git/index` byte-identical before and after a diff request.
  - The clean filter never ran; a control with the same filter armed proved the test could detect it.
  - A non-git project shows the notice, not an error.
- **Lows:** error precedence in non-git projects (MAE-258), untracked hunk header `+1,1` against git's `+1` (MAE-259), dot-only `run:` ids (MAE-260).

### 2.4 #102: B4.1 demo git baseline

- **Critic:** WARN.
  - **HIGH:** `~/.config/git/ignore` polluted the baseline. Fixed with `core.excludesFile` and `core.attributesFile` set to devnull plus `XDG_CONFIG_HOME` isolation. The baseline went from 5 to 10 files. DN-e2-11 was amended in place.
- **QA verdict: PASS.** Observed artifacts:
  - Baseline commit `Maestro demo <demo@open-maestro.local> chore: demo baseline`, with 10 tracked files and no hooks.
  - `git status --porcelain` is exactly `?? docs/jira-stories.csv` and `?? docs/template-spec.md`.
  - The blueprint reads `+40 −0` after design-001, with `git_head` on the run record.
  - Rehearsal Part A, steps 4-9, clicked through in Chrome.
- **Low:** one "ASGI callable returned without completing response" log line after navigation (MAE-261). MAE-265 (isolate `scripts/seed_demo_project.sh` the same way) is the related follow-up.

### 2.5 #103: B1.5 reviews listing

- **Critic:** BLOCK.
  - **CRITICAL:** a doc stem with a space or non-ASCII character plus ledger history hit an `assert` and returned 500 for the whole listing. Fixed: the id pattern was widened and uses `fullmatch`, and ids that do not match are skipped.
  - **M2:** an over-long id returned 500; it now returns 404.
  - **M3:** the `run_id` is linked by the stamped `review_doc` / `review_sha`.
  - **M4:** per-request memoisation.
  - **L5:** the report drawer opens from the persona chips.
- **QA verdict: PASS.** Observed artifacts:
  - `docs/spec claims v2.md` and `docs/spec-résumé.md` are listed.
  - Report text is identical through `/api/reviews/{id}/{persona}` and `/api/gates/report`.
  - The cli-review run is linked by `review_sha`.
  - A stale review reads `current: false`, `stale: true` (OQ-e2-4 recommendation, still Open for the product owner).
  - The `persona:` prefix is accepted (MAE-257).
  - At 400 px the table scrolls inside `.table-wrap`.
- **Lows:** long id echoed in the 404 body (MAE-262), decomposed-Unicode `?doc=` miss (MAE-263), persona chips lack a row-specific aria-label (MAE-264), MAE-253 again.

## 3. Demo and spec

| Check | Result |
|---|---|
| Playwright demo walkthrough | 28 passed, 0 skipped; all 10 steps live (steps 8-9 were skipped at the end of e1) |
| Spec `docs/spec-critic-blocking.md` v0.2.4 live review | PASS, run 5, ledger `5a0160e39ab8262d` (MAE-161) |
| pytest on `main` | 2850 passed, 1 skipped |
| vitest on `main` | 311 |

## 4. Open follow-ups from this QA

| Story | Summary | Priority |
|---|---|---|
| MAE-252 | Explain a skipped step critic on a dirty tree | Low |
| MAE-253 | Demo persona ledger timestamps are 10 h early | Low |
| MAE-254 | Gates & Review: avoid mid-word wrapping at 400 px | Low |
| MAE-255 | Chain critic gates on code files are not reachable from Gates & Review | Medium |
| MAE-256 | Run record noise during a critic pause | Low |
| MAE-258 | `/api/artifacts` error precedence in non-git projects | Low |
| MAE-259 | Untracked-file hunk headers should match git | Low |
| MAE-260 | Reject dot-only ids in the `run:` base pattern | Low |
| MAE-261 | ASGI "returned without completing response" on SSE teardown | Low |
| MAE-262 | `/api/reviews` 404 body should truncate an over-long id | Low |
| MAE-263 | `?doc=` filter should NFC-normalise doc names | Low |
| MAE-264 | Reviews persona chips need row-specific aria-labels | Low |
| MAE-265 | Isolate git identity and hooks in `scripts/seed_demo_project.sh` | Low |

None blocks the e2 exit criteria. MAE-255 (Medium) is the one a release note should mention.
