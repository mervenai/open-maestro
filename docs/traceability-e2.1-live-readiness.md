# e2.1 Live-Session Readiness Traceability Matrix

- **Date:** 2026-12-06
- **Version:** 0.1.1 (aligned with build plan v0.1.1)
- **Status:** Decisions ratified by the owner 2026-12-06; critic edits applied; baseline `main` at `9ba54d1` (v4.2.1); every row `Not Started`
- **Epic / milestone:** `e2.1-live-readiness` / `build-planning` (playbook prompt `build-002`; row shape as in `docs/traceability-e2-gates-review.md`)
- **Related:** `docs/build-plan-e2.1-live-readiness.md` (slices S1–S6, DN-e2.1-n, OQ-e2.1-n, exit criteria X-n), `docs/maestro-user-stories.csv`, `docs/demo/live-rehearsal-script.md`
- **Update ownership:** the implementing agent updates rows as each PR merges; QA fills Evidence and sets `MET` / `PARTIAL` / `NOT MET` in `docs/qa/e2.1-live-readiness-qa-report.md`.

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-06 | First draft. |
| 0.1.1 | 2026-12-06 | Decisions ratified: every conditional decision marker removed; G-1 and G-2 closed. Rows re-aligned with the critic edits: S6 split into S6a (MAE-221) and S6b (MAE-250/251); MAE-253/AC2..AC4, MAE-251/AC3 and MAE-213/AC2 added; MAE-201, MAE-221, MAE-253 and MAE-213 clauses quoted from the edited CSV; new test files marked "(new)"; existing test files cited where the named ones did not exist. |
| 0.1.2 | 2026-12-06 | S6a delivered (PR #112): MAE-221 rows updated; AC2 awaits live QA. |
| 0.1.3 | 2026-12-06 | S6b delivered (PR #113): MAE-250 and MAE-251 rows updated; MAE-250/AC1 live log awaits live QA. |
| 0.1.4 | 2026-12-06 | S4 delivered (PR #115): MAE-273/AC1-3, MAE-253/AC1-4, MAE-274/AC1-2 rows carry the as-built files, tests and evidence; X-5 delivered, QA to confirm. |
| 0.1.6 | 2026-12-06 | S1 critique fix pass (PR #116): X-2 narrowed (chain-off previews equal the executed steps; chain-on previews state the planner decides); MAE-201/AC2 asserts each step's runtime; MAE-198 reason shown as helper text. |
| 0.1.5 | 2026-12-06 | S1 delivered (PR #116): MAE-201, MAE-199, MAE-198 and MAE-214 rows and X-2 updated; the live sheet checks await live QA. |

## 1. How to read this matrix

One row per acceptance-criterion clause (`<story>/AC<n>`), quoted from the CSV at `9ba54d1` plus MAE-272..275 as filed in this PR. `pkg/` = `src/open_maestro/`. Evidence is a placeholder until the PR merges.

## 2. Matrix

| Req ID | Acceptance criterion (CSV, condensed) | Slice | Files | Tests | Evidence | Status |
|---|---|---|---|---|---|---|
| MAE-201/AC1 | "Given a prompt whose turn will chain, Then the sheet shows the rule-based preview (mode, agents, runtime, why chain is forced off) and offers chain on/off" | S1 | `pkg/orchestrator/preview.py`, `pkg/ui/routes/runs.py`, `ui/src/components/LaunchConfirm.tsx` | `tests/test_ui_runs_preview.py` (new), `LaunchConfirm.test.tsx` (new), `ui/e2e/launch-sheet.spec.ts` (new) | PR #116; demo `POST /api/runs/preview` JSON for design-001 and plan-001 in the PR body; Playwright `launch-sheet.spec.ts` | Delivered (PR #116); live sheet screenshot awaits live QA |
| MAE-201/AC2 | "Given chain off, Then the run has one step on the confirmed runtime (test)" | S1 | `pkg/ui/routes/runs.py` | `tests/test_turn_preview.py` (new), `tests/test_ui_runs_preview.py` (new) | PR #116; `test_turn_preview.py` (X-2, chain off: preview = recorded steps, agent and runtime, for all 33 software-consulting prompts) | Delivered (PR #116) |
| MAE-199/AC1 | "Given a read-only `agent_hint` prompt, Then the sheet shows 'research → writer hand-off (data-engineer)'" | S1 | `pkg/orchestrator/preview.py`, `pkg/orchestrator/pm.py` | `tests/test_turn_preview.py` (new; demo design-001), `tests/test_pm_handoff_characterization.py` (new), `ui/e2e/launch-sheet.spec.ts` (new) | PR #116; demo preview design-001 → `mode: "handoff"`, research → data-engineer (PR body); Playwright `launch-sheet.spec.ts` | Delivered (PR #116) |
| MAE-199/AC2 | "Given the scripted runtime, Then a hand-off reuses the same scripted turn" | S1 | `pkg/runtime/scripted.py` | `tests/test_scripted_handoff.py` (new) | PR #116; `test_scripted_handoff.py` | Delivered (PR #116) |
| MAE-198/AC1 | "Given a scripted console, Then the chain/swarm toggles are disabled with a tooltip; `GET /api/models` exposes the capability" | S1 | `pkg/ui/routes/catalog.py`, `ui/src/screens/Ask.tsx` | `Ask.test.tsx`, `tests/test_scripted_chain.py`, `tests/test_ui_runs_preview.py` (new), `ui/e2e/launch-sheet.spec.ts` (new) | PR #116; demo `GET /api/models` default `chain_supported: false`, `swarm_supported: false` with the reason (PR body); Playwright `launch-sheet.spec.ts` | Delivered (PR #116) |
| MAE-214/AC1 | "Given the console default model, Then Cost tier shows its tier and cost level" | S1 | `pkg/ui/routes/catalog.py`, `LaunchConfirm.tsx` | `LaunchConfirm.test.tsx` (new), `runs.test.ts` | PR #116; demo `GET /api/models` default `cost_tier {tier: scripted, cost_level: none}` (PR body); `LaunchConfirm.test.tsx` | Delivered (PR #116) |
| MAE-214/AC2 | "Given a prompt with `artifact_target` `{{date}}`, Then the card shows the resolved path; unavailable models are hidden or grouped (test)" | S1 | `ui/src/screens/Launch.tsx`, `LaunchConfirm.tsx` | `Launch.test.tsx`, `runs.test.ts` | PR #116; `Launch.test.tsx`, `runs.test.ts` | Delivered (PR #116) |
| MAE-195/AC1 | "Given a running turn on claude-cli, When usage events arrive, Then cumulative `tokens_in`/`tokens_out`/`cost` are on `run.usage` payloads (one call's streamed usage on `runtime.usage`), output and cost are lower bounds shown with '≥' until each call's `result`, the last frame equals the run record, and they tick in the UI" (AC edited in PR #114) | S2 | `pkg/runtime/stream_parse.py`, `pkg/turns/usage_meter.py`, `pkg/turns/service.py`, `pkg/monitor/renderer.py`, `pkg/ui/contract.py`, `ui/src/state/store.ts`, `ui/src/lib/events.ts`, `RunDetail.tsx`, `Dashboard.tsx` | `tests/test_usage_meter.py` (new), `tests/test_stream_parse.py` (pinned lower bound), `tests/test_api_contract_e2.py`, `store.test.ts`, `RunDetail.test.tsx` | PR #114; demo SSE capture (6 `run.usage` frames, last = record) in the PR body; live plan-001 GIF: QA | Delivered (PR #114) |
| MAE-213/AC1 | "Given a completed run with a session, When I send a follow-up, Then a new run starts in that session with the previous result in context (e2e on the scripted runtime)" | S3 | `pkg/ui/routes/followups.py`, `pkg/ui/runs.py`, `ui/src/components/FollowUpBox.tsx` | `tests/test_ui_followup.py` (new), `ui/e2e/followup.spec.ts` (new) | _pending_ | Not Started |
| MAE-213/AC2 | "Given a run with no session, Then a fresh turn seeded from the result excerpt and artifact paths starts and is labelled" | S3 | `pkg/ui/routes/followups.py`, `pkg/turns/models.py`, `pkg/turns/service.py`, `pkg/ui/runs.py` | `tests/test_ui_followup.py` (new) | _pending_ | Not Started |
| MAE-192/AC1 | "Given a `running` record whose lock holder pid is dead, When the console starts, Then the record is finalised as `failed` with `error: process died` and the pill is idle" | S3 | `pkg/turns/records.py`, `pkg/ui/bootstrap.py` | `tests/test_run_recovery.py` (new) | _kill -9 transcript_ | Not Started |
| MAE-194/AC1 | "Given a follow-up queued behind run R, When R is cancelled, Then the follow-up is dropped and the Inbox batch is restored (test)" | S3 | `pkg/ui/runs.py`, `pkg/ui/routes/awaiting.py` | `tests/test_ui_followup_queue.py` (new) | _pending_ | Not Started |
| MAE-272/AC1 | Given a run that ended awaiting_input with 2 questions, When its follow-up starts, Then the source is amended (`answered_by/at/count`) and Run detail, Runs and the Gates header no longer read "awaiting input" | S3 | `pkg/turns/records.py`, `pkg/ui/runs.py`, `RunDetail.tsx`, `Runs.tsx` | `tests/test_ui_awaiting.py`, `RunDetail.followup.test.tsx` (new) | _pending_ | Not Started |
| MAE-272/AC2 | Given the follow-up is cancelled before it starts, Then the source record is unchanged | S3 | `pkg/ui/runs.py` | `tests/test_ui_followup_queue.py` (new) | _pending_ | Not Started |
| MAE-272/AC3 | Given a record written before the change, Then it loads as today (additive fields) | S3 | `pkg/turns/records.py` | `tests/test_run_records.py` | _pending_ | Not Started |
| MAE-273/AC1 | Given any new timestamp Maestro writes, Then it is aware UTC ISO-8601 with `Z` | S4 | `pkg/timeutil.py`, `pkg/review/gate.py`, `pkg/milestones/prompt_history.py`, `pkg/milestones/store.py`, `pkg/milestones/models.py`, `pkg/milestones/mutations.py`, `pkg/ui/registry.py`, `pkg/awaiting_input.py` | `tests/test_timeutil.py` (new), `tests/test_time_tz.py` (new; writer tests) | PR #115; grep audit in the PR body (remaining hits justified) | Delivered (PR #115) |
| MAE-273/AC2 | Given a stored naive value, Then it is read by the per-file legacy rule and never raises | S4 | `pkg/timeutil.py`, `pkg/milestones/models.py` (`PlanTime`), `pkg/milestones/prompt_history.py`, `pkg/review/listing.py` (`_ledger_time` unchanged; persona rows send `Z`), `pkg/ui/routes/prompts.py` | `tests/test_time_tz.py` (new; Auckland + Los Angeles), `tests/test_ui_reviews.py::test_an_old_naive_ledger_reads_as_local_time` | PR #115 | Delivered (PR #115) |
| MAE-273/AC3 | Given a non-UTC browser, Then Projects, Launch, Runs, Run detail and Gates times equal local wall time | S4 | `ui/src/lib/format.ts` (`fmtStamp`), `ui/src/lib/projects.ts` (`formatLastOpened` removed), `ui/src/screens/Projects.tsx`, `ui/src/screens/milestones/Blockers.tsx` | `format.test.ts`, `Projects.test.tsx` (TZ=Pacific/Auckland in `setup.ts`), `ui/e2e/timezone.spec.ts` (new; Australia/Brisbane) | PR #115; Playwright `timezone.spec.ts` green with the console in UTC, Brisbane and Los Angeles | Delivered (PR #115) |
| MAE-253/AC1 | "Given a real ledger, When a persona row is written, Then its time is aware UTC with `Z` (review/gate.py `time.strftime`)" | S4 | `pkg/review/gate.py`, `pkg/timeutil.py` | `tests/test_time_tz.py::test_gate_ledger_rows_are_utc_z` (all four writers), `tests/test_timeutil.py` | PR #115 | Delivered (PR #115) |
| MAE-253/AC2 | "Given the demo rebase `_shift` in ui/demo/__init__.py, When it shifts a naive value, Then it treats it as local time (or writes the value back with the offset) and the UI shows the intended local time" | S4 | `pkg/ui/demo/__init__.py`, demo fixture (`gates/*.json`, `milestones.yaml`, `prompt_history.yaml`: UTC-authored naive times now `Z`) | `tests/test_demo_mode.py::test_shift_moves_naive_values_as_local_time`, `::test_seeded_times_match_their_runs_in_any_zone` (TZ pinned) | PR #115 | Delivered (PR #115) |
| MAE-253/AC3 | "Given critic timestamps that carry `Z`, When the demo rebases them, Then they are unchanged in behaviour" | S4 | `pkg/ui/demo/__init__.py` | `tests/test_demo_mode.py::test_shift_moves_naive_values_as_local_time` (TZ pinned) | PR #115 | Delivered (PR #115) |
| MAE-253/AC4 | "Then a test pins naive and `Z` values across a non-zero UTC offset" | S4 | `pkg/ui/demo/__init__.py` | `tests/test_demo_mode.py::test_shift_moves_naive_values_as_local_time` (Pacific/Auckland across the 2027-04-04 DST change) | PR #115 | Delivered (PR #115) |
| MAE-274/AC1 | Given a spent fragment token and a valid cookie, When the SPA boots, Then it does not show Session expired and opens normally | S4 | `ui/src/auth.ts`, `ui/src/api/client.ts` (`onUnauthorized: false`) | `auth.test.ts`, `client.test.ts`, `ui/e2e/auth.spec.ts` (spent URL in a new tab of the same browser) | PR #115 | Delivered (PR #115) |
| MAE-274/AC2 | Given Session expired is shown, Then it offers "Reopen console" (`/`) first and relaunch advice only after that fails | S4 | `ui/src/screens/SessionExpired.tsx` | `SessionExpired.test.tsx` (new), `ui/e2e/auth.spec.ts` (Reopen with no cookie), `tests/test_ui_app.py` (401s unchanged) | PR #115 | Delivered (PR #115) |
| MAE-242/AC1 | "Given a milestone with missing required artifacts, … Then it names the prompts that produce each missing artifact and links to Launch for them" | S5 | `pkg/ui/routes/milestones.py`, `GateBox.tsx` | `tests/test_ui_milestones.py`, `GateBox.test.tsx` (new) | _pending_ | Not Started |
| MAE-242/AC2 | "Given a force-complete …, When it is used, Then it requires a reason and records it on the plan" | S5 | `pkg/milestones/mutations.py`, `StatusActions.tsx` | `tests/test_milestones.py` | _pending_ | Not Started |
| MAE-242/AC3 | "Then a UI test covers the missing-artifact guidance" | S5 | `GateBox.tsx` | `GateBox.test.tsx` (new) | _pending_ | Not Started |
| MAE-275/AC1 | Given 3 criteria with 1 ticked, When marked complete, Then ✓ only for the ticked one, "not verified" for 2, note "completed with 2 of 3 exit criteria unverified" | S5 | `pkg/milestones/mutations.py`, `Milestones.tsx` | `tests/test_ui_milestones.py`, `Milestones.test.tsx`, `demo-walkthrough.spec.ts` step 12 | _pending_ | Not Started |
| MAE-275/AC2 | Given a criterion, When ticked or unticked with the plan ETag, Then it is stored and survives a reload | S5 | `pkg/ui/routes/milestones.py`, `pkg/milestones/models.py` | `tests/test_ui_milestones.py` | _pending_ | Not Started |
| MAE-275/AC3 | Given an older plan, Then nothing is ticked and completed milestones show "not verified" | S5 | `pkg/milestones/models.py` | `tests/test_milestones.py` | _pending_ | Not Started |
| MAE-275/AC4 | Given REPL or MCP completion, Then the same note is recorded | S5 | `pkg/milestones/commands.py` | `tests/test_milestones.py` | _pending_ | Not Started |
| MAE-250/AC1 | "blind-reader is sampled twice (or N times, configurable) and the gate passes only on agreement or majority as configured" | S6b | `pkg/review/blueprint.py`, `pkg/review/sampling.py` | `tests/test_review_sampling.py` (new) | _live review log_ | Delivered (PR #113); live log awaits live QA |
| MAE-250/AC2 | "the usage line shows the extra cost" | S6b | `pkg/review/blueprint.py`, `pkg/review/run_record.py` | `tests/test_review_sampling.py` (new) | _pending_ | Delivered (PR #113) |
| MAE-250/AC3 | "a reconciliation note lists the disagreements" | S6b | `pkg/review/blueprint.py`, `pkg/review/sampling.py` | `tests/test_review_sampling.py` (new) | _pending_ | Delivered (PR #113) |
| MAE-250/AC4 | "tests cover agreement, disagreement and the cost line" | S6b | — | `tests/test_review_sampling.py` (new) | _pending_ | Delivered (PR #113) |
| MAE-251/AC1 | "the cause of `num_turns` exceeding the `max_turns` … is identified and documented" | S6b | `pkg/runtime/claude_cli.py` | `tests/test_claude_cli_turn_cap.py` (new) | _write-up in PR_ | Delivered (PR #113): cap honoured (20 model turns of 24); `num_turns` counts each tool result |
| MAE-251/AC2 | "the retry's `max_turns` is honoured, or the review record explains what the count includes; a test pins the behaviour" | S6b | `pkg/runtime/claude_cli.py`, `pkg/review/blueprint.py`, `pkg/review/run_record.py` | `tests/test_claude_cli_turn_cap.py` (new) | _pending_ | Delivered (PR #113): `model_turns` recorded beside `num_turns`; notice explains the count |
| MAE-251/AC3 | "Then a test pins the behaviour" | S6b | `pkg/runtime/claude_cli.py` | `tests/test_claude_cli_turn_cap.py` (new) | _pending_ | Delivered (PR #113) |
| MAE-221/AC1 | "a sealed call with no tools (`--tools ""`, `--max-turns 1`)" | S6a | `pkg/orchestrator/chain.py` | `tests/test_chain_planner_cost.py` (new) | _command-line capture_ | Delivered (PR #112) |
| MAE-221/AC2 | "Given the plan-001 brief, Then the planner row cost is under 10% of the run's total cost" | S6a | `pkg/orchestrator/chain.py` | live QA (record `steps[planner].cost / cost`) | _yaml excerpt_ | Prompt delivered (PR #112): plan-001 planner prompt 11,752 -> 5,793 B; cost ratio awaits live QA |

### 2.1 Exit criteria (build plan §1.1)

| Req ID | Criterion | Slice | Evidence (planned) | Status |
|---|---|---|---|---|
| X-1 | Live Part B passes with no workarounds; four §4 presenter notes deleted | all | rehearsal log in `docs/demo/live-rehearsal-script.md` §9 | Not Started |
| X-2 | Launch sheet = Run detail: chain-off previews equal the executed steps; chain-on previews state the planner decides (no step named) | S1 | `tests/test_turn_preview.py` (new): `test_every_playbook_preview_equals_the_executed_run` (chain off), `test_every_playbook_chain_preview_says_the_planner_decides` (chain on); live plan-001/design-001 | Delivered (PR #116); live plan-001/design-001 awaits live QA |
| X-3 | Counters tick | S2 | SSE capture; `RunDetail.test.tsx` | Not Started |
| X-4 | No orphan `running`; cancelled source drops its follow-up | S3 | `tests/test_run_recovery.py` (new), `tests/test_ui_followup_queue.py` (new); kill -9 transcript | Not Started |
| X-5 | Times are local | S4 | `ui/e2e/timezone.spec.ts` (new), `tests/test_time_tz.py` (new) | Delivered (PR #115); QA to confirm |
| X-6 | Completion is truthful | S5 | `demo-walkthrough.spec.ts` step 12 | Not Started |
| X-7 | Planner < 10%; blind-reader sampled | S6a, S6b | live record; live review log | Not Started |
| X-8 | Goldens, B1.4 tests, contract drift and full Playwright green | all | CI run links | Not Started |

## 3. Gaps

| ID | Gap | Closed by |
|---|---|---|
| G-1 | MAE-201/AC1 asks for planned steps before approval; the recommendation previews rules only | Closed by DN-e2.1-4 (+ AC edit) |
| G-2 | MAE-213 says nothing about runs with no session | Closed by OQ-e2.1-5: seeded fresh turn |
| G-3 | MAE-221/AC2 can only be proven live | X-7 live QA |
