# e1 Console MVP: QA & Integration test report

- **Date:** 2026-11-30
- **Epic / milestone:** `e1-console-mvp` / `qa-integration` (playbook prompt `qa-004`)
- **Tested commit:** `main` at `76781cf` (after MAE-131, PR #57)
- **Environment:** macOS (Darwin 25.5.0), Python 3.12.13, uv, pytest 9.1.1; Node 26.4.0, npm 11.17.0, Vitest 5.1.2, Playwright 1.65.1 (Chromium). CI: GitHub Actions `ci.yml`, ubuntu-latest, jobs `test (3.11)`, `test (3.12)`, `ui` (Vitest, build, Playwright e2e) and `package` (wheel check, installs with and without `[ui]`)
- **Sources:** design doc §11 Phase 1 (`docs/ui-operator-console-design-2026-11-26.md`); e1 build plan §1.1 X-1..X-9 (`docs/build-plan-e1-console-mvp.md`); programme build plan §6.1 (`docs/build-plan-operator-console-2026-11-27.md`); traceability matrix (`docs/traceability-e1-console-mvp.md`); e1 scan report (`docs/security/scan-report-e1-2026-12-01.md`)

## 1. Scope

Phase 1 covers `25f6dda..76781cf` on `main` (`git log --oneline 25f6dda..origin/main`, 22 commits: the v3.9.0 release commit, #37 and #38 from the e0 close-out, then #39-#57). Story to PR to squash-merge commit:

| Story | PR | Merge | Story | PR | Merge |
|---|---|---|---|---|---|
| MAE-119, MAE-120, MAE-168 (registry, init library, self-ignoring `.open-maestro/`) | #41 | `c0f1466` | MAE-122 milestone status and blocker mutations | #50 | `fe3b9e1` |
| MAE-167 secret redaction (scan S-04) | #42 | `4f0109e` | Slice B screens: Launch, Ask, Run detail, Inbox, Runs (MAE-123..129 frontend) | #51 | `d438bad` |
| MAE-164 `headless` default surface (DN-13) | #43 | `c07187f` | MAE-121, MAE-123..129 backend (RunManager, SSE, WebIO, routes) | #53 | `c515146` |
| Console frontend scaffold, Dashboard + Milestones (MAE-121 part 1, MAE-122 board) | #44 | `609a616` | e1 security scan (impl-005), MAE-179/180 filed | #55 | `7dd02d5` |
| MAE-117, MAE-118, MAE-131 (server, `--ui` launcher, token auth) | #45 | `d3df5d7` | MAE-130 demo mode (Acme Claims Portal fixture) | #56 | `f9740a4` |
| MAE-162 one-shot `surface: cli` records (DN-12) | #46 | `c7e49b7` | MAE-131 Playwright e2e, `package` job, wheel check | #57 | `76781cf` |
| MAE-119, MAE-120 routes (open/spawn, init endpoint) | #47 | `93f7f9e` | | | |
| MAE-119, MAE-120 Projects screen and Initialize | #49 | `0225311` | | | |

Docs-only PRs in the range: #39 (build plan, traceability), #40 (decisions DN-1..15, AC amendments for MAE-119/124/164), #48, #52, #54 (backlog MAE-171..173, 174..178, 190..199).

**MAE-140, 146, 148, 149 and 151** are not in this range. They shipped in e0 (#28-#33, before `25f6dda`), read `Done` in the CSV and were released in v3.9.0. They are listed here only because they were named in the close-out brief.

## 2. Exit criteria

| Criterion (design §11 Phase 1; build plan §1.1) | Status | Evidence |
|---|---|---|
| X-1 Operator completes intake→blueprint without a terminal | MET (scripted runtime) | PR #53 integration QA: the merged SPA (#51) driven by headless Playwright against the real backend in a temp HOME and project, **43/43 assertions** (design §9 steps 2-7 and 10, 409 holder, Ask dry run and cancel, SSE reconnect with no gap, WebIO escalation confirm, 400 px, no console errors). PR #56 demo-gate run on the Acme fixture: 47/47, as reported by the demo gate (the count is not in the PR thread; the committed spec below re-proves the same path in CI). The terminal is used only to start `maestro --ui`. **Paid runtime: PARTIAL** ([qa-003 UAT playbook](e1-console-mvp-uat-playbook.md), 2026-12-01, `claude-cli` / Haiku 4.5, about $0.17): Intake & Discovery was completed from the browser, but only after one terminal restart (D-3). The Launch escaped the pinned runtime to `kimi-cli` (D-1), intake-001 could not write its synthesis (D-2), and the blueprint was not reached. Stories MAE-200..214. **Round 2 (e1.1, `f53dd89`): FAIL on the e1.1 exit criterion** ([playbook §7](e1-console-mvp-uat-playbook.md#7-round-2-e11-2026-12-01), about $2.63). D-1, D-2, D-3, D-5, D-6, D-7 and F-3 now pass: every chain step ran on `claude-cli` / `claude-haiku`, cost is shown per step, and no restart was needed. design-001 was not reached on the pinned runtime: `plan-001` is still read-only and cannot write the Execution Planning artifact (D-14), and Claude Code subagents ran on Opus/Sonnet outside the pin (D-13). New defects D-13..D-18. **Round 3 (e1.1, `ec38348`): PASS on the e1.1 exit criterion** ([playbook §8](e1-console-mvp-uat-playbook.md#8-round-3-e11-2026-12-01), $1.96, all Haiku 4.5). design-001 was reached from Launch and Mark complete with no board bypass. Every call, subagents included, ran on `claude-cli` / Haiku, and the chained intake run's recorded cost equals the provider logs. D-13, D-14, D-15 and D-16 pass, and D-1, D-2, D-3, D-5, D-6 and D-7 still pass. X-1 itself stays PARTIAL on a paid runtime. After design-001, a read-only step's Bash write corrupted `.open-maestro/milestones.yaml`, and Dashboard, Milestones and Launch hung on "Loading…" until a terminal fix (D-22, High). Handoff runs record only the writer's spend, 44% short in total (D-19, High). New defects D-19..D-23. **Round 4 (e1.2, `2570e10`): PASS on the e1.2 exit criterion** ([playbook §9](e1-console-mvp-uat-playbook.md#9-round-4-e12-2026-12-02), $2.03, all Haiku 4.5). intake-001 → plan-001 → design-001 again ran from Launch and Mark complete alone. The handoff run's record equals its session-log spend ($0.4216 vs $0.4216), as does every completed run with a recorded cost. Read-only steps run in `dontAsk` mode, and their write attempts were denied. After design-001 the console stayed usable on a corrupted plan: every page showed **Restore last good plan**, and Restore worked. D-19..D-22 pass. X-1 on a paid runtime is now met through design-001, with one caveat: a writer agent can still corrupt `milestones.yaml` directly, and the operator recovers with one click (D-25, Medium). The chain planner also failed on every chain and fell back to a template silently (D-24, Medium). New defects D-24..D-28. |
| X-2 Demo steps 1-7 and 10 on the scripted runtime | MET | `ui/e2e/demo-walkthrough.spec.ts`: steps 01-07 and 10 pass, 08-09 are `test.skip` ("Phase 2"). Green locally (§3) and in CI run `46420480942` (`ui` job, step `Playwright e2e` = success). Step 10 asserts Mark complete succeeds **without Force** (PATCH 200) and Dashboard 26% → 35%. |
| X-3 Playwright smoke in CI | MET | `ui/e2e/smoke.spec.ts` (every v1 route renders with no console errors; `GET /api/health` 200) plus `auth`, `layout`, `no-egress` specs, run by the `ui` job's `npm run e2e` step on every push and PR. Run `46420480942`: `ui=success`. |
| X-4 SPA < 3 MB in the wheel | MET | `scripts/check_wheel.py`: wheel 2.12 MiB (2,222,893 bytes), SPA 15 files, 0.52 MiB uncompressed, limit 3.00 MiB each; `index.html` and JS bundle present; no `node_modules`, source maps or `.open-maestro`; Latin-only fonts (§3). CI `package` job step "Check the wheel" = success. |
| X-5 Without `[ui]`, `maestro --ui` prints an install hint and exits 1 | MET | `tests/test_cli_ui.py::test_ui_without_extra_prints_hint_and_exits_1`, `::test_cli_module_does_not_import_fastapi`; CI `package` step "Install the wheel with and without [ui]" = success (`scripts/smoke_wheel.sh`). |
| X-6 Wheel installs with and without `[ui]` | MET | Same CI step; the bare venv asserts `import fastapi` fails, the `[ui]` venv asserts it succeeds. |
| X-7 Node-free install path | MET | `tests/test_ui_app.py::test_fallback_page_when_spa_not_built` in the `test` job (no Node); the hatch build hook only guards, it does not run Node. |
| X-8 REPL unchanged | MET | `git diff --stat 25f6dda HEAD -- tests/golden/ ':!tests/golden/cli'` is empty. The only golden commit in the range is #46, which **added** `tests/golden/cli/*` (insertions only). REPL and CLI goldens green in the 1380-test run. |
| X-9 No secret reaches disk or the browser | MET | `tests/test_redact.py` (14 tests), `tests/test_ui_sse.py::test_secrets_redacted_and_summary_capped`, `::test_summary_is_redacted_before_it_is_cut`, `tests/test_ui_runs.py::test_run_sidecar_has_lifecycle_events_and_is_redacted`, `tests/test_ui_app.py::test_api_path_variants_never_leak_data`. PR #53 real artifact: the planted key was found in no file (`/usr/bin/grep`), a control string in 2. |
| Security scan (impl-005) | MET (GO) | `docs/security/scan-report-e1-2026-12-01.md`: "no unaddressed Critical or High findings in the e1 surface. GO for QA handoff." Medium CS-01 → MAE-179, CS-02 → MAE-180 (open); Low CS-04/05/06 fixed with tests in #55 (`tests/test_ui_hardening.py`). |
| All tests green | MET | pytest 1380 passed (local and `CI=1`), Vitest 133 passed, Playwright 21 passed / 2 skipped (§3). |
| CI green on all jobs | MET | `gh run list --workflow ci.yml --branch main --limit 3`: `46420480942 76781cf success`, `46419400517 f9740a4 success`, `46418589860 7dd02d5 success`. Run `46420480942`: `test (3.11)`, `test (3.12)`, `ui`, `package` all success. |

Per-row results are in the traceability matrix Status column (`docs/traceability-e1-console-mvp.md`): of the 34 acceptance-criterion rows, 31 are MET and 3 PARTIAL (MAE-119/AC2, MAE-125/AC1, MAE-126/AC1; see §5); X-1..X-9 and the carried security rows MAE-167/168 are MET; none is NOT MET.

## 3. Raw outputs on `main` (`76781cf`, 2026-11-30)

```
$ uv run ruff check . && uv run ruff format --check .
All checks passed!
220 files already formatted
$ uv run pytest -q | tail -2
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1380 passed, 1 warning in 73.28s (0:01:13)
$ CI=1 uv run pytest -q | tail -1
1380 passed, 1 warning in 72.11s (0:01:12)
$ cd ui && npm ci && npm test -- --run
 Test Files  20 passed (20)
      Tests  133 passed (133)
$ npm run build | tail -2
../src/open_maestro/ui/static/assets/index-C6-EZD7g.js   375.60 kB │ gzip: 115.37 kB
✓ built in 225ms
$ CI=1 npm run e2e 2>&1 | tail -6
  ✓  21 [chromium] › e2e/no-egress.spec.ts:9:1 › every request targets the console origin (4.7s)
  ✓  22 [chromium] › e2e/smoke.spec.ts:8:1 › every v1 route renders without console errors (362ms)
  ✓  23 [chromium] › e2e/smoke.spec.ts:20:1 › GET /api/health answers 200 (2ms)

  2 skipped
  21 passed (15.1s)
$ uv build && python3 scripts/check_wheel.py dist/open_maestro-3.9.0-py3-none-any.whl
check_wheel: open_maestro-3.9.0-py3-none-any.whl
  ok   wheel size: 2.12 MiB (2,222,893 bytes), limit 3.00 MiB (3,145,728 bytes)
  ok   SPA size: 15 files, 0.52 MiB (545,396 bytes) uncompressed, limit 3.00 MiB (3,145,728 bytes)
  ok   required entries: all present
  ok   SPA bundle: 1 JS file(s) under open_maestro/ui/static/assets/
  ok   no node_modules: none
  ok   no source maps: none
  ok   no .open-maestro state dir: none
  ok   Latin-only fonts: ok
check_wheel: all checks passed
$ gh run list --workflow ci.yml --branch main --limit 3
completed  success  feat(ci): Playwright demo walkthrough e2e and package job; wheel size…  CI  main  push  46420480942  1m57s  2026-11-30T12:37:50Z
completed  success  feat(ui): demo mode — Acme Claims Portal fixture and scripted demo tu…  CI  main  push  46419400517  1m28s  2026-11-30T12:31:03Z
completed  success  docs(security): e1 console scan report (impl-005); stories MAE-179..1…  CI  main  push  46418589860  1m24s  2026-11-30T12:26:03Z
```

Notes on the run:

- **First pytest run: 1 failed, 1379 passed.** `tests/test_check_wheel.py::test_real_wheel_when_built` checks the lexically last `dist/open_maestro-*.whl`, and the local `dist/` held a stale `open_maestro-3.9.0` wheel built before the SPA existed (`FAIL SPA bundle: no JS bundle`). After `npm run build` and a fresh `uv build`, the test passed (16/16 in the file) and the full suite gave the 1380/1380 above. CI builds into a clean `dist/`, so it is not affected. The cause is local build output, not a product defect; see §5 for the test's lexical sort.
- The e2e run used `CI=1` so Playwright makes no watch or HTML-report server. `global-teardown.ts` stopped the console it started (SIGINT, exit 0, temp dir removed).
- The single pytest warning is the pre-existing pydantic-settings `IncompleteFieldDefinitionWarning` for field `lifespan` (third-party).
- `git status --short` was empty after the suite and the builds.

## 4. Integration evidence (real backend, not mocks)

- **PR #53 integration gate (Slice B).** The merged SPA against the real backend, `--runtime scripted`, a 3-turn script: 43/43 assertions. The gate found and fixed four defects before merge: `073e099` (the SPA listened for event names the backend does not emit), `2a2d614` (Launch and Ask sent `claude-cli/claude-fable-5-1` on a scripted console, a **paid-model escape**), `b18066d` (chain steps escaped the scripted pin to real `claude-cli` runs) and `5acafb0` (Run detail showed every line twice on later runs, fixed with `run_seq`). A fifth fix, `1fd8192`, made the artifact regex linear after a 1 MB prompt pinned the CPU. All new routes return 401 without the cookie; a cookie from another console returns 401.
- **PR #56 demo gate.** The demo walkthrough on the Acme fixture found that step 10 needed Force: the fixture had no passing review-gate ledgers. Fixed in #56 ("seed review-gate ledgers and playbook inputs so step 10 completes without force"), pinned by `tests/test_demo_mode.py::test_step_10_mark_complete_without_force` and the e2e step 10 assertion.
- **PR #57.** The walkthrough is now committed (`ui/e2e/demo-walkthrough.spec.ts`) and runs in CI on every push. `npm run e2e:slow` (real-speed clock, `live-clock.spec.ts`) passed once on the PR branch; CI skips it.

## 5. Known issues carried to backlog

None blocks the e1 exit criteria.

| Group | Stories |
|---|---|
| **Security** | **MAE-166** (High, e0 key rotation on the Merven receiver; outside the e1 surface; still Backlog); **MAE-179** (Medium, CS-01: session cookie reaches other loopback ports); **MAE-180** (Medium, CS-02: launch token in browser argv on Linux); MAE-169, MAE-170 (e0); MAE-173 (launch token in spawn error bodies) |
| **Slice A/B/C findings** | MAE-171 (agent load order), MAE-172 (verify live console before reuse), MAE-174 (registry next milestone), MAE-175 (REPL per-turn overhead), MAE-176 (log fade-in), MAE-177 (verification scripts and the `grep` wrapper), MAE-178 (intermittent 404 on `/api/milestones` right after start) |
| **Slice B integration** | MAE-190 (persist `run_seq`), MAE-191 (chain steps honour the console runtime), MAE-192 (recover run status after a crash), MAE-193 (atomic `prompt_history.save`), MAE-194 (cancel a queued follow-up with its source), MAE-195 (live token and cost counters), MAE-196 (prune `ui-servers.yaml`), MAE-197 (one-shot awaiting count), MAE-198 (Ask toggles on a scripted console), MAE-199 (confirm sheet shows the writer hand-off) |

Gaps found by this report (no story filed):

- **MAE-125/AC1 "within 1 second"** has no timing assertion. Delivery over a real socket is proven (`tests/test_ui_sse.py::test_end_to_end_run_over_sse`) and liveness by the `@slow` e2e, but nothing asserts < 1 s.
- **MAE-126/AC1 "child process terminated"** is proven only to the record (`cancelled`) and lock release (`tests/test_ui_runs.py::test_cancel_marks_cancelled_and_releases_lock`); OQ-e1-8 is still open.
- **MAE-119/AC2** for an already-running console returns a URL without a token; a fresh browser needs that console's launch URL (OQ-e1-2 open, MAE-172).
- **`tests/test_check_wheel.py::test_real_wheel_when_built`** picks `sorted(dist/*.whl)[-1]`, a lexical sort (`3.10.0` < `3.9.0`), and fails on a stale local `dist/`.
- **e1.3 live-demo rehearsal (2026-12-02, MAE-238):** see the [rehearsal log](../demo/live-rehearsal-script.md#7-rehearsal-log-2026-12-02). design-001 completed live on Haiku and the §4-§9 cosmetics pass, but the demo is not yet repeatable (D-29..D-34). **Rehearsal 2** (same day, restructured: seed at Intake complete, live plan-001 → Execution Planning complete → design-001 started): **PASS** at a 1440 px window, $0.59 total, all Haiku, see [§8](../demo/live-rehearsal-script.md#8-rehearsal-2-2026-12-02) (new Low defects D-35..D-37).
- **qa-003 UAT playbook (added 2026-12-01):** `docs/qa/e1-console-mvp-uat-playbook.md` ran the script on a paid runtime. Verdict PARTIAL; defects D-1..D-12 and friction F-1..F-7 are filed as MAE-200..214, and MAE-191 is confirmed on a paid runtime.
- **Milestone artifacts not produced:** `docs/demo/e1-console-mvp-demo-script.md` (demo-001, demo-delivery), the `GuidedDemo.tsx` rail and the seeded Phase 2 persona reviews (MAE-130 remainder, Phase 2).

## 6. Verdict and recommendation

**Verdict: e1 QA & Integration milestone COMPLETE.** Every Phase 1 exit criterion is met on `76781cf`: 1380/1380 pytest (local and `CI=1`), 133/133 Vitest, Playwright 21 passed with steps 08-09 skipped as Phase 2, wheel 2.12 MiB with a 0.52 MiB SPA, CI green on all four jobs, security GO. X-1 is met on the scripted runtime only. On a paid runtime it is PARTIAL (see the [qa-003 UAT playbook](e1-console-mvp-uat-playbook.md); it needs MAE-191 and MAE-200..203, MAE-205 before a re-run). Round 2 on e1.1 (playbook §7) fixed those defects but still FAILS the e1.1 exit criterion, on D-14 (plan-001 read-only) and D-13 (subagents outside the pin). Round 3 (playbook §8, `ec38348`) PASSES the e1.1 exit criterion: design-001 was reached on the pin, with no off-pin spend, for $1.96. It found D-19..D-23; D-19 (handoff spend missing from records) and D-22 (corrupted plan locks the console) are High. Round 4 (playbook §9, `2570e10`) PASSES the e1.2 exit criterion: handoff spend is recorded in full, read-only steps cannot write, and the console recovers from a corrupted plan. It found D-24..D-28, none High; D-24 (silent chain-planner fallback) and D-25 (a writer agent can edit `milestones.yaml` directly) are Medium.

**Recommendation: GO for `demo-delivery`** (release-001 v4.0.0, story-sync-001). Before calling e1 closed, carry MAE-166 (High) into the release notes as open, and write the demo script.
