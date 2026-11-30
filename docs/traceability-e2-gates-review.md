# e2 Gates & Review Traceability Matrix

- **Date:** 2026-12-01
- **Status:** Draft; baseline at `800d030` (every row `Not Started`)
- **Epic / milestone:** `e2-gates-review` / `build-planning` (playbook prompt `build-002`; row shape and status vocabulary per `skills/universal/quality/traceability-matrix/SKILL.md`, as in `docs/traceability-e1-console-mvp.md`)
- **Related:** `docs/build-plan-e2-gates-review.md` (build-001: slices B1-B4, PR ids B1.0..B4.2, decisions DN-e2-n, questions OQ-e2-n, exit criteria X-n), `docs/ui-operator-console-design-2026-11-26.md`, `docs/maestro-user-stories.csv`
- **Update ownership:** impl-004 updates rows as each PR merges (a PR is not done until its rows reflect it); qa-001 derives coverage from the test columns and checks every path exists; qa-004 reports pass/fail per row in `docs/qa/e2-gates-review-test-report.md`.

---

## 1. How to read this matrix

- **One row per acceptance-criterion clause** (`Req ID` = `<story>/AC<n>`), quoted verbatim from `docs/maestro-user-stories.csv` at `800d030`. Rows for the build plan's exit criteria (`X-n`, §2.1) and for design §11 Phase 2 scope items that no AC covers (§2.2) follow.
- **Paths.** `pkg/` abbreviates `src/open_maestro/`. A path is **planned** unless marked *(existing)*. Planned paths are re-checked by qa-001 before a row may become `Done`.
- **Design §** cites `docs/ui-operator-console-design-2026-11-26.md`. **Slice/PR** cites the build plan §3 tables. **Demo** cites the design §9 walkthrough step.
- **Status** is `Not Started`, `In Progress` or `Done`. At the qa-004 close-out it becomes `MET`, `PARTIAL` or `NOT MET` with the merged PR(s) and the test or CI evidence.
- **Coverage** is `Full`, or `Gap` with a pointer to §3. A `Gap` row is covered only once its decision or question is closed.

## 2. Matrix

| Req ID | Acceptance criterion (CSV, quoted) | Design § | Slice / PR | Backend files | Frontend files | Tests | Demo | Status | Coverage |
|---|---|---|---|---|---|---|---|---|---|
| MAE-132/AC1 | "Given a chain step that produced a BLOCK verdict, when the Gates panel is opened, then the findings and affected files are listed" | §5.2 (Code review), §6 (Gates & review), Appendix A | B1 / B1.0, B1.2; B2 / B2.1 | `pkg/orchestrator/chain.py` *(existing; enriched `chain.critic_gate`, `_synthesize` keeps the verdict)*, `pkg/orchestrator/critic.py` *(existing; `parse_findings`, `normalize_verdict`)*, `pkg/orchestrator/pm.py` *(existing; turn and artifact critics emit)*, `pkg/orchestrator/swarm.py` *(existing; aggregate emits)*, `pkg/turns/records.py` *(existing; `critic_gates`)*, `pkg/ui/contract.py` | `ui/src/screens/Gates.tsx`, `ui/src/screens/gates/CriticPanel.tsx` | `tests/test_chain.py` *(existing; extended: characterization first, then findings/step in the event)*, `tests/test_run_records.py` *(existing; extended)*, `tests/test_pm_critic_events.py`, `ui/src/screens/Gates.test.tsx` | 8 (WARN, same panel) | Not Started | Gap (§3 G-2) |
| MAE-132/AC2 | "Given --critic-blocking is enabled and a BLOCK verdict occurs, when the gate is reached, then the chain pauses until the operator approves or rejects, and the decision is recorded." | §7.5 (OperatorIO keys), §11 Phase 2 | B1 / B1.4 (after the spec gate, DN-e2-12); B2 / B2.3 | `pkg/cli.py` *(existing)*, `pkg/turns/models.py` *(existing; `TurnSettings.critic_blocking`)*, `pkg/turns/service.py` *(existing; hook from `io.confirm("critic.gate")`)*, `pkg/turns/io.py` *(existing; `CRITIC_GATE`)*, `pkg/orchestrator/pm.py`, `pkg/orchestrator/chain.py` *(existing; `critic_gate_hook`)*, `pkg/interactive.py` *(existing; REPL fail-closed hook)*, `pkg/ui/webio.py` *(existing; unchanged)*, `pkg/turns/records.py` | `ui/src/components/CriticGateCard.tsx`, `ui/src/components/PendingInteractionCard.tsx` *(existing)*, `ui/src/screens/Inbox.tsx` *(existing)* | `tests/test_critic_blocking.py`, `tests/test_ui_critic_gate.py`, `tests/fixtures/scripted/critic-block.yaml`, `tests/test_cli.py` *(existing; extended)*, `ui/src/components/CriticGateCard.test.tsx` | — (demo forces chain off) | Not Started | Gap (§3 G-3, G-7) |
| MAE-133/AC1 | "Given persona review outputs under .open-maestro/reviews/<doc>-<sha>/, when the review screen loads, then each persona's review is listed with its GateLedger status." | §5.2 (Blueprint approval), §6 (Gates & review) | B1 / B1.5; B2 / B2.1; B4 / B4.1 | `pkg/review/listing.py`, `pkg/ui/routes/reviews.py`, `pkg/review/gate.py` *(existing; read only)*, `pkg/review/blueprint.py` *(existing; read only)*, `pkg/ui/demo/fixture-project/dot-open-maestro/reviews/**` | `ui/src/screens/gates/PersonaReviews.tsx`, `ui/src/screens/gates/GateLedgerTable.tsx` | `tests/test_ui_reviews.py` (incl. `::test_gates_match_ledger_check`, `::test_demo_fixture_reviews_pass`), `tests/test_review_listing.py`, `ui/src/screens/gates/PersonaReviews.test.tsx`, `ui/e2e/demo-walkthrough.spec.ts` (step 08) | 8 | Not Started | Full (path note §3 G-9) |
| MAE-134/AC1 | "Given a git project where milestone artifacts changed, when the Artifacts view is opened, then a unified diff of the changed artifacts is shown" | §5.1 (no Submit PR), §6 (Artifacts / Diff) | B1 / B1.6; B2 / B2.2; B4 / B4.1 | `pkg/milestones/artifact_diff.py`, `pkg/ui/routes/artifacts.py`, `pkg/turns/records.py` *(existing; `git_head`)*, `pkg/ui/demo/__init__.py` *(existing; git baseline)* | `ui/src/screens/gates/ArtifactDiff.tsx`, `ui/src/lib/diff.ts` | `tests/test_artifact_diff.py`, `tests/test_ui_artifacts.py`, `tests/test_demo_mode.py` *(existing; extended)*, `ui/src/lib/diff.test.ts`, `ui/src/screens/gates/ArtifactDiff.test.tsx`, `ui/e2e/demo-walkthrough.spec.ts` (step 09) | 9 | Not Started | Gap (§3 G-4) |
| MAE-134/AC2 | "Given a project that is not a git repository, when the Artifacts view is opened, then a friendly notice is shown instead of an error." | §6 | B1 / B1.6; B2 / B2.2 | `pkg/milestones/artifact_diff.py`, `pkg/orchestrator/critic.py` *(existing; `in_git_repo`)* | `ui/src/screens/gates/ArtifactDiff.tsx` | `tests/test_ui_artifacts.py::test_non_git_notice`, `ui/src/screens/gates/ArtifactDiff.test.tsx` | — | Not Started | Full |
| MAE-135/AC1 | "Given the Milestones screen, when a blocker is added, then it appears in the plan summary and the Dashboard blocker count" | §6 (Milestones board, Todos & Notes), build plan e1 DN-14 | e1 C1 (#50) *(existing)*; B3 / B3.3 (Dashboard assertion) | `pkg/ui/routes/milestones.py` *(existing)*, `pkg/milestones/mutations.py` *(existing)* | `ui/src/screens/milestones/Blockers.tsx` *(existing)*, `ui/src/screens/Dashboard.tsx` *(existing)* | `tests/test_ui_milestones.py::test_blocker_round_trip` *(existing; plan summary)*, `ui/src/screens/Dashboard.test.tsx` *(existing; extended: count increments after an add)* | 3 | In Progress (backend and board done in #50; Dashboard-after-add assertion missing) | Full |
| MAE-135/AC2 | "Given a todo, when it is marked done, then todos.json is updated." | §6 (Todos & Notes) | B3 / B3.1, B3.3 | `pkg/ui/routes/todos.py`, `pkg/todos/store.py` *(existing; atomic save, `update_if`)* | `ui/src/screens/Todos.tsx`, `ui/src/api/todoQueries.ts` | `tests/test_ui_todos.py`, `tests/test_todo_store.py`, `ui/src/screens/Todos.test.tsx` | — | Not Started | Full |
| MAE-158/AC1 | "Given a review run, When fidelity audits a doc, Then `.open-maestro/gates` and `.open-maestro/reviews` are excluded from its readable sources (tool allowlist or path filter) and a test covers it." | §5.2 (Blueprint approval) | B1 / B1.1 | `pkg/review/blueprint.py` *(existing)*, `pkg/review/personas.py` *(existing)* | — | `tests/test_review.py` *(existing; extended)* | — | Not Started | Full |
| MAE-161/AC1 | "Given MAE-158 is done, When `maestro --review` runs on a short self-consistent blueprint, Then `Gate: PASS (profile deep-review...)` is recorded in the ledger and the run log is attached to the story or PR." | §11 Phase 2 (design-blueprint gate, programme plan §7.1) | design-blueprint milestone (DN-e2-12), after B1.1 | `pkg/cli.py` *(existing; `--review`)*, `pkg/review/blueprint.py` *(existing)* | — | manual: `maestro --review docs/spec-critic-blocking.md` log attached to the spec PR | — | Not Started | Gap (§3 G-8) |

### 2.1 Exit criteria (build plan §1.1)

| Req ID | Criterion | Slice / PR | Evidence (planned) | Status | Coverage |
|---|---|---|---|---|---|
| X-1 | Demo step 8 real | B4 / B4.1, B4.2 (needs B1.2, B1.3, B1.5, B2.1) | `ui/e2e/demo-walkthrough.spec.ts` step 08 | Not Started | Full |
| X-2 | Demo step 9 real | B4 / B4.1, B4.2 (needs B1.6, B2.2) | step 09 | Not Started | Gap (§3 G-6) |
| X-3 | A BLOCK can pause a chain | B1 / B1.4 | `tests/test_critic_blocking.py`, `tests/test_ui_critic_gate.py` | Not Started | Gap (§3 G-7) |
| X-4 | Flag off = chain unchanged; REPL unchanged | B1 / B1.2, B1.4 | `tests/test_chain.py::test_no_hook_output_identical`; `tests/test_interactive_golden.py`, `tests/test_cli_golden.py` byte-identical | Not Started | Full |
| X-5 | Acknowledge/override recorded in the run | B1 / B1.3 | `tests/test_ui_gates.py::test_ack_and_override_recorded` | Not Started | Full |
| X-6 | Persona reviews + ledger match `maestro --review` | B1 / B1.5 | `tests/test_ui_reviews.py::test_gates_match_ledger_check` | Not Started | Full |
| X-7 | Non-git notice | B1 / B1.6; B2 / B2.2 | `tests/test_ui_artifacts.py::test_non_git_notice` | Not Started | Full |
| X-8 | Todos and memory notes (memory absent is graceful) | B3 | `tests/test_ui_todos.py`, `tests/test_ui_memory.py` | Not Started | Gap (§3 G-5) |
| X-9 | Committed contract holds | B1 / B1.0 | CI `ui` job `git diff --exit-code ui/src/api/`; `tests/test_api_contract_e2.py` | Not Started | Full |
| X-10 | Security notes hold | B1.5, B1.6, B3.2 | `tests/test_ui_artifacts.py`, `tests/test_ui_reviews.py`, `tests/test_ui_memory.py`; impl-005 scan report | Not Started | Full |
| X-11 | Full 10-step walkthrough in CI | B4 / B4.2 | Playwright 10/10 in the CI `ui` job; `ui/e2e/no-egress.spec.ts` green | Not Started | Full |

### 2.2 Design Phase 2 scope with no acceptance criterion

| Req ID | Scope item (design §6 / §11, quoted) | Slice / PR | Tests (planned) | Status | Coverage |
|---|---|---|---|---|---|
| D2-1 | §6 Gates & review Writes: "Acknowledge/override is recorded" | B1 / B1.3; B2 / B2.1 | `tests/test_ui_gates.py`, `ui/src/screens/Gates.test.tsx` | Not Started | Gap (§3 G-1) |
| D2-2 | §2 non-goal: "changing chain semantics by default (blocking critic gates are opt-in in Phase 2)" | B1 / B1.2, B1.4 | X-4 | Not Started | Gap (§3 G-1) |
| D2-3 | §11: "blockers, todos, memory notes" (memory notes) | B3 / B3.2, B3.3 | `tests/test_ui_memory.py`, `ui/src/screens/Todos.test.tsx` | Not Started | Gap (§3 G-5) |
| D2-4 | §9: fixture with "sample persona reviews" | B4 / B4.1 | `tests/test_demo_mode.py` (extended) | Not Started | Full |
| D2-5 | §13.1 OQ-1 (target Phase 2): "Should a permission denial become a 're-run with widened allowlist' Interaction?" | — (DN-e2-13) | — (decision only) | Not Started | Gap (§3 G-10) |
| D2-6 | §13.1 OQ-2 (target Phase 2): OS notification on interaction timeout | B2 / B2.3 (DN-e2-14: in-app badge and title only) | `ui/src/components/CriticGateCard.test.tsx` | Not Started | Gap (§3 G-10) |

## 3. Gaps

| Gap | Rows | Problem | Proposed resolution | Status |
|---|---|---|---|---|
| G-1 | D2-1, D2-2 (MAE-132) | MAE-132's ACs cover only the BLOCK panel and the blocking pause. Design §6 and §11 also require advisory acknowledge/override recorded in the run, and §2 requires the default chain to stay unchanged; no AC states either. | DN-e2-15: add MAE-132 AC3 (ack/override stored in the run record) and AC4 (flag off: chain behaviour and REPL output unchanged). | Open |
| G-2 | MAE-132/AC1 | Today only the chain critic emits an event, and it carries no findings; the single-turn, artifact and swarm critics emit nothing; `ChainExecutor._synthesize` drops `critic_verdict`, so every chained run records `null`; the critic says `APPROVE` where the design says `PASS`. The AC cannot be met on `main` without backend work. | DN-e2-4/5, B1.2 (characterization first). | Open |
| G-3 | MAE-132/AC2 | "approves or rejects" is undefined for Esc, timeout, a cancelled run, and the REPL (which cannot prompt during the agent run). | DN-e2-2 (Esc/timeout = reject, fail-closed) and DN-e2-3 (REPL and CLI stop on BLOCK without prompting). Record the chosen semantics in `docs/spec-critic-blocking.md` (DN-e2-12). | Open |
| G-4 | MAE-134/AC1 | "where milestone artifacts changed" has no base: changed since when? HEAD alone shows nothing after a commit. | DN-e2-6: base = `git_head` of the milestone's earliest retained run record, else HEAD; AC1 wording amended (DN-e2-15). | Open |
| G-5 | X-8, D2-3 (MAE-135) | MAE-135 has no AC for memory notes (nor for todo create/list); Basic Memory is often absent (demo, CI, many installs). | DN-e2-8 (graceful absence, 503 `memory_unavailable`), DN-e2-15 (MAE-135 AC3). | Open |
| G-6 | X-2 | The demo project is a temp copy that is not a git repo, so MAE-134/AC2's notice, not a diff, would show at step 9. | DN-e2-11: `prepare_demo_project` makes a baseline commit; step 09 skips with a reason when `git` is missing. | Open |
| G-7 | MAE-132/AC2, X-3 | The demo forces chain and swarm off (`ui/runs.py:340-345`, OQ-e1-5), so a live blocking pause cannot appear in the Playwright walkthrough. Real-runtime chains also ignore `--runtime` (MAE-191). | Prove X-3 in pytest with the scripted runtime and a 2-step chain fixture (`tests/fixtures/scripted/critic-block.yaml`, build-003); the demo stays advisory and the demo script says so. Schedule MAE-191 before the qa-003 real-runtime check. | Open |
| G-8 | MAE-161/AC1 | The e2 design-blueprint milestone needs `docs/spec-critic-blocking.md` to pass the review gate; two live `--review` attempts failed, one self-referential (MAE-158). | DN-e2-12: MAE-158 first (B1.1), then the live PASS on the spec is MAE-161's evidence. B1.4 waits for it. | Open |
| G-9 | MAE-133/AC1 | The AC (and design §6) say `.open-maestro/reviews/<doc>-<sha>/`; the code writes `<doc-stem>-<sha16>` (`review/blueprint.py:651`); design §6 cites `review/blueprint.py:610`. | Use the code's path; design §15 entry with B1.5 (build plan §4.3 row 3). Not a coverage gap. | Open (wording) |
| G-10 | D2-5, D2-6 | Design register items OQ-1 (Medium) and OQ-2 (Low) target Phase 2 and must be closed or accepted before e2 exits. | DN-e2-13 (accept "not in v1"), DN-e2-14 (no OS notification; badge and title). | Open |

Minor notes that do not block coverage:

- **MAE-135/AC1** is already met in substance by e1 #50 (`tests/test_ui_milestones.py::test_blocker_round_trip`; `Blockers.tsx`; Dashboard KPI from the plan summary). B3.3 adds the explicit "count increments after add" assertion so the row can read MET with evidence.
- **MAE-133/AC1 "with its GateLedger status".** The ledger is keyed by the doc's sha and the gate (persona) name, so a persona report maps to exactly one ledger row on the same sha; reports for an older sha are listed as `stale`.
- **MAE-132/AC1 "Gates panel".** The panel lists every critic pass, not just chain steps (DN-e2-5); single-turn, artifact and swarm critics appear with `scope` and are acknowledgeable but never pause.

## 4. Bidirectional check (at `800d030`)

- **Forward.** Every acceptance-criterion clause of MAE-132..135 in `docs/maestro-user-stories.csv` has a row in §2 (7 rows), plus MAE-158 and MAE-161 (2 rows); every exit criterion in build plan §1.1 has a row in §2.1 (X-1..X-11); design Phase 2 scope items without an AC are in §2.2 (D2-1..D2-6).
- **Backward, stories.** MAE-132, 133, 134, 135, 158 and 161 exist in the CSV with status `Backlog`.
- **Backward, files.** Paths marked *(existing)* were confirmed present at `800d030`: `src/open_maestro/orchestrator/{chain,critic,pm,swarm}.py`, `turns/{records,service,models,io}.py`, `interactive.py`, `cli.py`, `ui/webio.py`, `ui/routes/milestones.py`, `ui/demo/__init__.py`, `review/{gate,blueprint,personas}.py`, `milestones/mutations.py`, `todos/store.py`, `ui/src/screens/{Dashboard,Inbox}.tsx`, `ui/src/screens/milestones/Blockers.tsx`, `ui/src/components/PendingInteractionCard.tsx`, `tests/test_{chain,run_records,review,demo_mode,cli,ui_milestones,interactive_golden,cli_golden}.py`, `ui/src/screens/Dashboard.test.tsx`, `ui/e2e/demo-walkthrough.spec.ts`. All other paths are planned; qa-001 verifies them before any row turns `Done`.
