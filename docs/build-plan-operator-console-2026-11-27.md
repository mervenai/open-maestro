# Operator Console Build Plan in Maestro's Lifecycle

- **Date:** 2026-11-27
- **Status:** Draft
- **Related:** `docs/ui-operator-console-design-2026-11-26.md` (design v0.2; v0.1 merged in PR #10), `docs/milestone-guided-experience-design.md`, `docs/playbooks/internal-engineering.yaml`, `docs/code-critic-gate-plan.md`, `docs/jira-sync.md`, `docs/maestro-user-stories.csv`

---

## 1. Context

The Operator Console design merged in PR #10 (`5652453`) with backlog stories MAE-110..137 (MAE-138..141 were added during design review-gate remediation). This plan schedules that work through Maestro's own 8-milestone lifecycle (`src/open_maestro/milestones/templates.py`): intake-discovery, execution-planning, design-blueprint, build-planning, implementation, qa-integration, demo-delivery, retrospective-findings. Statuses are `not_started | in_progress | blocked | completed | skipped` (`milestones/models.py`). Using Maestro to build Maestro's UI checks the lifecycle on a real project and leaves an audit trail.

Two hygiene defects found during research would interfere with the plan, so they become stories:

- **MAE-138.** The tests leak `runtime_name: fake` sessions into the real repo's `.open-maestro/sessions/` (208 files). Also, `MilestoneStore.update()` writes `dashboard.html` to the repo root, and `.gitignore` does not cover it.
- **MAE-139.** No `add_epic` mutation or MCP tool exists (`milestones/mutations.py`, `mcp/server.py`), so phase epics can only be added by hand-editing `milestones.yaml`.

Two more gaps surfaced while running the review gate on the design doc:

- **MAE-140.** The `review` gate profile requires `noise` and `panel` personas (`review/gate.py:62`) that `maestro --review` never runs (`cli.py:488`, `review/blueprint.py:58`), and quote-context self-references a document with no PRD/blueprint companion (`review/blueprint.py:441-478`), so a design doc cannot pass the gate without hand-editing the ledger.
- **MAE-141.** Maestro forwards `--permission-mode allow|yolo|read-only|auto` to `claude` unmapped (`runtime/claude_cli.py:222-223`); only `auto` is a valid `claude` value, so the other modes fail silently (design OQ-3).

## 2. Objective

- Map design-doc phases 0-3 to four work epics. Give each epic all 8 milestones, plus playbook prompts, required artifacts, checkable exit criteria and the gate that applies.
- Sequence MAE-110..141 into branches, with dependencies, primary files and verification.
- Fix one release and story-sync procedure per epic.
- Ship a forked playbook, `docs/playbooks/internal-engineering.yaml`, written for Maestro developing itself.

**Non-goals.** Hosted mode and the client portal: design-doc Phase 4 and MAE-137 are out of this plan. Auto-tracking: this plan is **not** committed to `.open-maestro/milestones.yaml`. This document is the tracking artifact, and the Appendix gives an opt-in local plan.

## 3. Programme track (`default` epic)

The `default` epic covers the project-wide phases, which run once.

| Milestone | Status | Prompts effectively executed | Satisfying artifacts |
|---|---|---|---|
| intake-discovery | completed | intake-001 (requirements folder, sales-call transcript and Merven prototype analysed); intake-002 (reuse: design §4 seams table); intake-003 (risks: design §13); intake-004 (epics: design §11 phases) | `docs/ui-operator-console-design-2026-11-26.md` §1, §4, §5, §13. The `docs/requirements/` inputs stay untracked. |
| execution-planning | completed (plan approved 2026-11-26) | plan-001 (every seam re-verified at `8564f25`, design §4); plan-002 (locked decisions, design §1) | Same doc, §1 "Locked decisions" and §4 |
| design-blueprint | in_progress | design-001 (API contract, design §7.11 and Appendix C); design-002 is not done (no diagram); design-003 (screens, design §6 and §8); design-005 is pending | Design doc §6-§10. Gate: `maestro --review docs/ui-operator-console-design-2026-11-26.md` |
| build-planning | in_progress (completes when this plan merges) | build-001 at programme level (this document) | `docs/build-plan-operator-console-2026-11-27.md` |
| implementation, qa-integration, demo-delivery | skipped (carried by the phase epics) | — | §5-§8 below |
| retrospective-findings | not_started (programme retro after e3) | retro-001..003 | `docs/findings/default-lessons-learned.md` |

**Gate state.** `/complete default/design-blueprint` waits for a passing `maestro --review` on the design doc. That review is a separate step, not part of this change. The primary checkout's ledger (`.open-maestro/gates/068da645211d8f00.json`) holds an entry for the design doc's current sha256: `blind-reader` **fail**, with 2 blocking confusions (2026-11-27T07:03). Fix those two confusions, re-run the review, and then complete the milestone (see §11 on the filename mismatch). This document matches `docs/build-plan*.md`, so it also satisfies the default track's build-planning artifact.

## 4. Phase epics: shared conventions

- **Epic ids:** `e0-backend-seams`, `e1-console-mvp`, `e2-gates-review`, `e3-admin`. They follow design §11 phases 0-3.
- **Kickoff statuses:** intake-discovery and execution-planning start as `skipped` ("satisfied by reference to the default track"), the same as `auto_populate._SKIP_BY_DEFAULT`. The rest start as `not_started` unless noted.
- **Design-blueprint in work epics:** every design-* prompt is `default_track_only`, so `/next` offers nothing here. e0 and e1 mark it `skipped` and point to design §7-§10. e2 and e3 each write a short spec addendum. Its name matches `docs/*spec*.md`, so the review gate applies naturally.
- **Delivery rule:** one story per branch `feat/MAE-nnn-<slug>` off main, one PR, squash-merge. Only the release commit goes straight to main.
- **Gates.** *Artifact check:* `/complete` refuses until the `required: true` globs exist (`handle_complete_command`). *Review gate:* fires only for `docs/blueprint*.md`, `docs/*contract*.md` and `docs/*spec*.md` (`review/blueprint.py`). *Code-critic:* advisory, after engineer turns of more than 50 lines (`orchestrator/pm.py`). *Artifact-critic:* fires on docs changes of more than 50 lines. *CI:* `uv run ruff check` and `uv run pytest` on every PR. *Playwright:* e1 onward.
- **Playbook-prompt column:** shows which prompt produces each story. impl-001 covers backend, impl-002 covers frontend (`web-ui-engineer`), impl-003 covers integration, impl-005 is the security scan, and qa-001/qa-002 are tests.

## 5. Epic e0: Backend seams (`e0-backend-seams`)

Released as v3.9.0 (2026-11-30). Epic status: `completed`. See the [e0 retrospective](findings/e0-backend-seams-retrospective-2026-11-30.md) for lessons and carried-forward issues.

### 5.1 Milestones

| # | Milestone | Kickoff | Prompts (internal adaptation) | agent_hint | Required artifacts | Exit criteria (checkable) | Gate |
|---|---|---|---|---|---|---|---|
| 1 | intake-discovery | skipped | — | — | — | Uses the default track by reference | — |
| 2 | execution-planning | skipped | — | — | — | Uses the default track by reference | — |
| 3 | design-blueprint | skipped | — (design §7.1-§7.9 is the spec) | — | — | Uses the default design-blueprint by reference | Review gate (default track) |
| 4 | build-planning | not_started | build-001; build-002; **build-003 produces the REPL golden-transcript fixture**; build-004 (local `uv sync` plus a `pytest` baseline); build-005 | research, documentation, engineer, local-ops | `docs/build-plan-e0-backend-seams.md`, `tests/fixtures/golden/**`, `tests/test_interactive_golden.py` | The golden test passes on unmodified `main`; the baseline test count is recorded | Artifact check, artifact-critic |
| 5 | implementation | completed ([security scan report](security/scan-report-2026-11-30.md): GO WITH CONDITIONS, S-01 key rotation open as MAE-166) | impl-000 (kickoff questions, in `awaiting-input.yaml`); impl-001; impl-003; impl-004; impl-005. impl-002 does not apply (no frontend). | engineer, security | `src/open_maestro/turns/**`, `src/open_maestro/bootstrap.py`, `tests/test_turn_service.py`, `docs/security/scan-report-2026-11-30.md`, `docs/security/sbom-2026-11-30.json` | The golden transcript is **unchanged**; REPL terminal output and prompt/milestone side effects unchanged; REPL turns additionally write run records under `.open-maestro/runs/` (`<id>.yaml`); `--stream` shows claude-cli `tool.call` events; `prompt_toolkit` is declared and an `[mcp]` extra exists; `runtime/scripted.py` replays the minimal unit-test script `tests/fixtures/scripted/minimal.yaml` deterministically with no network (the demo fixture project and `demo/script.yaml` are e1) | Code-critic, CI |
| 6 | qa-integration | completed ([test report](qa/e0-backend-seams-test-report.md)) | qa-001; qa-002 is replaced by the golden plus stream-fixture tests; qa-003 (manual REPL checklist, a second terminal watching `run.lock`); qa-004 | qa | `docs/qa/e0-backend-seams-test-report.md`, `docs/qa/e0-backend-seams-uat-playbook.md` | All tests green; after the suite, `git status` is clean and `.open-maestro/sessions/` gains no new files | Artifact check |
| 7 | demo-delivery | completed (tag [`v3.9.0`](https://github.com/mervenai/open-maestro/releases/tag/v3.9.0); stories synced in the CSV) | demo-001 (REPL run plus `--stream` tool log plus run record); demo-002; release-001 (3.9.0); story-sync-001 | documentation, qa, local-ops | `docs/demo/e0-backend-seams-demo-script.md`, `CHANGELOG.md` | Tag `v3.9.0` exists; MAE-110..116 and 138..141 are Done in the CSV, and the Phase 0 parts of MAE-130 (scripted runtime) and MAE-131 (dependency declaration) are merged (both stories stay open until e1); the Jira dry-run is clean | Artifact check |
| 8 | retrospective-findings | completed ([retrospective](findings/e0-backend-seams-retrospective-2026-11-30.md)) | retro-001..003 | documentation | `docs/findings/e0-backend-seams-retrospective-2026-11-30.md` | Lessons recorded; refactor surprises fed back to e1 impl-000 | — |

**e0 exit criterion: REPL terminal output and prompt/milestone side effects unchanged; REPL turns additionally write run records under `.open-maestro/runs/`.** build-003 produces the proof, a characterization transcript (new in e0; `tests/test_interactive_golden.py` does not exist today) run against a deterministic runtime that includes prompt-history and milestone side effects, plus a run-record assertion (a new `runs/*.yaml` present with status `completed`) that skips until MAE-113 lands (design §12). Commit that transcript **before** any extraction. Every e0 PR must leave it byte-identical.

### 5.2 Story breakdown

| Story | Status | Summary | Sequencing | Branch | Primary files | Verification (design §12) | Prompt |
|---|---|---|---|---|---|---|---|
| MAE-138 | Done (PR #13) | Test-session isolation; dashboard.html ignored | **First**; it blocks the golden fixture | `feat/MAE-138-test-session-isolation` | `tests/conftest.py`, `.gitignore` | Suite run → no new `.open-maestro/sessions/*`; `git check-ignore dashboard.html` | impl-001 |
| MAE-139 | Done (PR #20) | `add_epic` mutation plus MCP tool | Independent; early, so the epics need no hand edits | `feat/MAE-139-add-epic` | `milestones/mutations.py`, `mcp/server.py`, `tests/test_milestones.py`, `tests/test_mcp_server.py` | N+1 epics with 8 milestones; DriftError honoured; MCP round-trip | impl-001 |
| MAE-140 | Done (PR #28) | Review gate passable via `maestro --review` | Hygiene; independent; before any design-blueprint `/complete` | `fix/MAE-140-review-gate-profile` | `review/gate.py:62`, `cli.py:488`, `review/blueprint.py:58,441-478` | `--review` passing all personas it runs → gate PASS; no-PRD document → quote-context skipped/scoped with a message, not INPUT-1 | impl-001 |
| MAE-141 | Done (PR #14) | Map Maestro permission modes to Claude CLI values | Hygiene; before MAE-110 exposes `TurnRequest.permission_mode` | `fix/MAE-141-permission-mode-map` | `runtime/claude_cli.py:222-223`, `tests/` | Each Maestro mode maps to a valid `claude` value (documented); invalid value fails loudly; one test per mode | impl-001 |
| MAE-142 | Done (PR #18) | Refresh stale `uv.lock` | Hygiene; independent | `chore/MAE-142-refresh-uv-lock` | `uv.lock`, release checklist | `uv sync --all-extras` leaves `git status` clean; lock regenerated in release commits | impl-001 |
| MAE-143 | Done (PR #18) | Ruff lint and format baseline | Hygiene; **must land before MAE-110** | `chore/MAE-143-ruff-baseline` | repo-wide, formatting only | `ruff check .` and `ruff format --check .` exit 0; no behavioural diff; suite green | impl-001 |
| MAE-145 | Done (PR #18) | Golden test refuses `GOLDEN_UPDATE` under CI | Hygiene; independent | `fix/MAE-145-golden-ci-guard` | `tests/test_interactive_golden.py` | `CI=1 GOLDEN_UPDATE=1` fails and writes nothing; `GOLDEN_UPDATE=1` alone still regenerates | impl-001 |
| MAE-131 (deps part) | Done (PR #25) | Declare `prompt_toolkit` in core deps; add the `[mcp]` extra | **Early** (design D-7); after 138 | `feat/MAE-131-declare-deps` | `pyproject.toml` | `uv sync` clean; `import prompt_toolkit, mcp` works from a fresh venv with `[mcp]` | impl-001 |
| MAE-130 (runtime part) | Done (PR #26) | Scripted runtime `runtime/scripted.py`, registered in `runtime/factory.py` | **Early** (design D-7); after 138, before the golden fixture | `feat/MAE-130-scripted-runtime` | `runtime/scripted.py`, `runtime/factory.py`, `tests/test_scripted_runtime.py`, `tests/fixtures/scripted/minimal.yaml` | No network; deterministic replay of the minimal unit-test script (demo fixture and `demo/script.yaml` are e1) | impl-001 |
| (fixture) | Done (PR #16) | Golden transcript | After 138 and the two early parts above, before 110 | `feat/MAE-110-golden-transcript` | `tests/test_interactive_golden.py`, `tests/fixtures/golden/` | Green on main | build-003 |
| MAE-115 | Done (PR #19) | Side-effect-free milestone reads | Independent; it must land before MAE-120/122 | `feat/MAE-115-load-create-if-missing` | `milestones/store.py` | `load(create_if_missing=False)` writes nothing; 404 path tested | impl-001 |
| MAE-112 | Done (PR #21) | Stream → EventBus bridge | Independent (parallel) | `feat/MAE-112-stream-bridge` | `runtime/claude_cli.py`, `runtime/stream_printer.py` (`parse_claude_stream_line`, kimi parser) | Fixture tests: text, tool_use, tool_result, permission denials | impl-003 |
| MAE-110 | Done (PR #23) | TurnService | After the golden fixture; it blocks 111/113/114/116 | `feat/MAE-110-turn-service` | `turns/`, `bootstrap.py`, `interactive.py:2412-2943`; `TurnRequest.permission_mode` (new per-turn field; the CLI flag already reaches claude-cli via `pm.py:1087-1088` → `claude_cli.py:222-223`) | `tests/test_turn_service.py`: hint routing; awaiting batch returned, not asked; stale marker ignored; `permission_mode` reaches `AgentConfig`; golden unchanged (terminal output and prompt/milestone side effects) | impl-001 |
| MAE-111 | Done (PR #32) | OperatorIO / TerminalIO | After 110 | `feat/MAE-111-operator-io` | `turns/io.py`, `interactive.py` prompt helpers | Escalation through a stub IO; `OperatorCancelled` handled as Esc | impl-001 |
| MAE-113 | Done (PR #27) | Run records | After 110 | `feat/MAE-113-run-records` | `turns/` records, `.open-maestro/runs/`, prune(200) | REPL turns additionally write run records under `.open-maestro/runs/`; the golden run-record assertion (new `runs/*.yaml`, status `completed`) passes; cancel → `cancelled`; pruning tested | impl-001 |
| MAE-114 | Done (PR #27) | run_id contextvar tagging | After 110 | `feat/MAE-114-run-id-tagging` | `turns/`, `events/bus.py` | Chain and swarm events carry `run_id` | impl-003 |
| MAE-116 | Done (PR #35) | Cross-surface run lock | After 110 and 113 | `feat/MAE-116-run-lock` | `.open-maestro/run.lock` handling in `turns/` | A dead-pid lock is reclaimed; a second surface is refused | impl-003 |
| MAE-146 | Done (PR #30) | Read-only turns are told writes are blocked | Found in slice 1; independent | `fix/MAE-146-read-only-prompt-notice` | `orchestrator/pm.py` | A `read_only` prompt or `--permission-mode read-only` appends the notice once | impl-001 |
| MAE-148 | Done (PR #29) | `--review` creates no milestone plan | Found in slice 2; independent | `fix/MAE-148-review-no-plan-create` | `review/blueprint.py` | `--review` in an uninitialised project writes no `milestones.yaml` | impl-001 |
| MAE-149 | Done (PR #33) | Consistent `not_initialized` reply across milestone MCP tools | Found in slice 2; independent | `fix/MAE-149-mcp-missing-plan-shape` | `mcp/server.py` | All six milestone tools reply `not_initialized: ...` text | impl-001 |
| MAE-151 | Done (PR #31) | Sources follow the remote default branch | Found in slice 2; independent | `fix/MAE-151-sources-default-branch` | `sources/sync.py` | An unset `ref` clones a `master`-default repo | impl-001 |

After the merges, run impl-005 (scan) and qa-001 (branch coverage from the traceability matrix).

### 5.3 Findings during Phase 0 (slice 2)

Backlogged in the story CSV; none block the e0 exit criterion.

- **MAE-147.** `_discover_milestones_interactive` calls `store.load()` (which auto-creates) before `store.exists()`, so the first-launch discovery prompt never fires.
- **MAE-148.** The review gate (`review/blueprint.py` ~140) uses the default `load()` and silently creates a plan in uninitialised projects. Done (PR #29).
- **MAE-149.** Milestone MCP read tools replied `not_initialized: ...` text while write tools raised a tool error (`isError`); fixed: all six tools now reply `not_initialized: ...` text (Done, PR #33).
- **MAE-150.** Piped stdin to `maestro --interactive` is joined into one multi-line draft instead of one command per line.
- **MAE-151.** `GitSource.ref` defaults to `main`, so source repos whose default branch is `master` fail to clone unless `ref` is set. Done (PR #31).
- **MAE-152.** The test suite depended on the environment (Ollama, API keys, git default branch); fixed in PR #22 (Done).
- **MAE-153.** The kimi stream parser (MAE-112) misses tool calls reported inside assistant messages.
- **MAE-154.** `/add-epic` landed hidden from `/help` because the help text is pinned by the golden; show it once Phase 0 is complete.

### 5.4 Findings during Phase 0 (slice 3)

Backlogged in the story CSV; none block the e0 exit criterion.

- **MAE-155.** Run records omit cache-creation and cache-read tokens, so `tokens.input` (9) does not reconcile with the billed cost ($0.178) on claude-cli turns.
- **MAE-156.** The scripted runtime rejects invalid `write_files` paths only during replay, after events were emitted, and surfaces a traceback instead of a load-time `Error:` line.
- **MAE-157.** Dashboard tests in `tests/test_milestones.py` bind fixed ports 18080/18082/18083 and flake under concurrent suite runs.
- **MAE-158.** The fidelity persona reads `.open-maestro/gates` and `.open-maestro/reviews` mid-audit and produces self-referential contradictions.
- **MAE-159.** The 'Clone remote repo' choice parses `__clone__:<url>` with `split(":", 2)[1]` and yields `"https"`, so cloning has never worked.
- **MAE-160.** `--mcp-serve` reports the `mcp` library version in `serverInfo.version` rather than open-maestro's.
- **MAE-161.** No live `maestro --review` run has yet produced `Gate: PASS`; blocked on MAE-158.
- **MAE-162.** The one-shot `maestro "<prompt>"` path bypasses `TurnService`, so it writes no run record and gets no `run_id` tagging.

### 5.5 Findings during e0 QA & Integration

Backlogged in the story CSV; none block the e0 exit criterion. See `docs/qa/e0-backend-seams-test-report.md`.

- **MAE-163.** The read-only tool guard text (`PermissionPolicy.guard_text`, appended in `orchestrator/pm.py`) can list Bash/Edit/Write both as allowed and as forbidden.
- **MAE-164.** `TurnRequest.surface` defaults to `repl`, so headless (`HeadlessIO`) turns are recorded as `surface: repl`.
- **MAE-165.** REPL `/next` raises `EOFError` when stdin is not a TTY (questionary picker; found in the PR #23 review).

### 5.6 Findings during the e0 security scan (impl-005)

See `docs/security/scan-report-2026-11-30.md`. The verdict is GO WITH CONDITIONS: S-01 (MAE-166) must be rotated before e0 release-001. The others do not block the e0 exit criterion. Fixed in the scan PR, with tests: path-traversal delete in run-record pruning (S-02, High), git argument injection in source sync (S-03), and the non-constant-time dashboard key check (S-08).

- **MAE-166.** The shared dashboard publish key sat in public git history from 2026-08-31 to 2026-11-29. Rotate it; do not rewrite history.
- **MAE-167.** `runs/<id>.ndjson`, `<id>.md` and the record `prompt` store credentials unredacted. Share one redactor with MAE-125's SSE feed.
- **MAE-168.** `.open-maestro/` is not gitignored in client projects. Write a self-ignoring `.open-maestro/.gitignore`.
- **MAE-169.** The dashboard receiver accepts unauthenticated publishes when no key is set, and has no body cap.
- **MAE-170.** pip-audit reports 25 advisories in certifi, httpx2, mcp and pyjwt. Upgrade them and run pip-audit in CI.

### 5.7 Findings during Phase 1 slice A

Backlogged in the story CSV (found in QA of the slice A PRs, including the PR #46 CI run); none block the e1 exit criterion.

- **MAE-171.** `agents/registry.py` loads agent files in filesystem order, so keyword-less prompts pick different agents on macOS and Linux. Sort by tier, then id.
- **MAE-172.** `ui/consoles.py` treats any live pid in `ui-servers.yaml` as a console; a stale entry with a reused pid or port can send the browser to a foreign local port. Verify `GET /api/health` before reuse.
- **MAE-173.** `ui/consoles.py` redacts only the `#t=` form in `log_tail`; a child that prints the bare token would echo it in a 502/504 body. Redact the literal token.

Open question OQ-e1-2 (handing the browser to an already running console) is already recorded in `docs/build-plan-e1-console-mvp.md`; MAE-172 hardens the same reuse path.

### 5.8 Findings during Phase 1 slices B/C

Backlogged in the story CSV (found in QA of the slice B/C PRs, including PR #51); none block the e1 exit criterion.

- **MAE-174.** `ui/registry.py` summary has `current_milestone` (a list, singular name) but no `next_milestone_ids`, so fresh projects show "—"/0% in the Projects picker. Expose `next_milestone_ids` and align names with `/api/milestones`.
- **MAE-175.** A scripted-runtime REPL turn completes in 0.3 s but the process spends ~4 s in startup/shutdown waits (event-loop/executor teardown; found during MAE-167 QA). Target < 1.5 s end to end.
- **MAE-176.** `ui/src/screens/RunDetail` LogStream mounts empty and fills from the fetch, so every line of a finished run fades in. Animate only lines added after mount.
- **MAE-177.** The shell `grep` here skips git-ignored files and `.open-maestro/.gitignore` is `*`, so `grep -r` under `.open-maestro/` returns nothing. Verification docs should use `/usr/bin/grep` or Python.
- **MAE-178.** `/api/milestones` returned an intermittent 404 right after console start on a freshly initialised project (twice in #51 QA). Investigate a plan-file write/read race; add a retry or ordering guarantee with a test.

### 5.9 Findings during Phase 1 Slice B integration

Backlogged in the story CSV (found in QA and review of the Slice B backend PRs #46 and #53); none block the e1 exit criterion. IDs MAE-179..189 are reserved for the e1 security scan (a concurrent PR), so this batch starts at MAE-190.

- **MAE-190.** Persist `run_seq` in the run event log: a failed `.ndjson` write mid-run makes numbering drift between the sidecar and live SSE and can hide a log line (Medium, #53 review).
- **MAE-191.** Chain planner steps ignore `--runtime`/`TurnRequest.runtime` on real runtimes (only the scripted case was fixed in #53).
- **MAE-192.** After a crash or force-kill the run record stays `running` and a new console shows a false "Running" pill; finalise it as `failed` (`error: process died`) when the lock holder pid is dead.
- **MAE-193.** Make `prompt_history.save` atomic (tmp + rename); a crash mid-write corrupts `prompt_history.yaml` and breaks `/api/prompts` and prompt unlocking.
- **MAE-194.** A queued awaiting-input follow-up still starts after its source run is cancelled; drop it and restore the Inbox batch.
- **MAE-195.** Tokens and cost only arrive on `run.completed`; emit cumulative counters on `runtime.*` payloads so the Run detail metric strip ticks live.
- **MAE-196.** `ui-servers.yaml`: two consoles starting simultaneously lose an entry and dead pids are never pruned; use a lock or atomic merge and prune dead entries.
- **MAE-197.** The one-shot CLI run record says `awaiting: 0` even when the turn wrote an awaiting-input batch (#46 QA).
- **MAE-198.** The Ask screen's chain/swarm toggles are silently ignored on `--runtime scripted`; disable them with a tooltip and expose the capability in `GET /api/models`.
- **MAE-199.** The Launch confirm sheet says "research" although the PM hands the writing step to another agent (and on scripted runtimes the turn plays twice); show the "research → writer hand-off" and reuse the same scripted turn.

## 6. Epic e1: Console MVP (`e1-console-mvp`)

### 6.1 Milestones

| # | Milestone | Kickoff | Prompts (internal adaptation) | agent_hint | Required artifacts | Exit criteria (checkable) | Gate |
|---|---|---|---|---|---|---|---|
| 1 | intake-discovery | skipped | — | — | — | By reference | — |
| 2 | execution-planning | skipped | — | — | — | By reference | — |
| 3 | design-blueprint | skipped | — (design §6-§10, Appendices A-C) | — | — | By reference | Review gate (default track) |
| 4 | build-planning | completed ([build plan](build-plan-e1-console-mvp.md), build-001; [traceability matrix](traceability-e1-console-mvp.md), build-002; DN-1..15 decided 2026-11-30, see build plan §2 and [design v0.4](ui-operator-console-design-2026-11-26.md)) | build-001; build-002; build-003 (`ui/demo/fixture-project/`, `demo/script.yaml`); build-004 (Node and Vite toolchain smoke, `scripts/build_ui.sh`); build-005 | research, documentation, engineer, local-ops | `docs/build-plan-e1-console-mvp.md`, `tests/fixtures/**` | The bundles cover MAE-117..131; a Node-free install path is confirmed | Artifact check, artifact-critic |
| 5 | implementation | completed (Slices A, B and C merged, #41-#57, 2026-11-30; impl-005 [e1 security scan report](security/scan-report-e1-2026-12-01.md), 2026-12-01: no unaddressed Critical/High, 2 Medium open as MAE-179/MAE-180, 3 Low fixed) | **impl-000 visual-fidelity reconciliation** (below); impl-001 (FastAPI routes); impl-002 (SPA, `web-ui-engineer`); impl-003 (SSE, WebIO, RunManager); impl-004; impl-005 (auth surface) | engineer, web-ui-engineer, security | `src/open_maestro/ui/**`, `ui/src/**`, `tests/test_ui_api.py`, `docs/security/scan-report-*.md` | An operator completes intake → blueprint with no terminal; without `[ui]`, `maestro --ui` prints an install hint and exits 1 | Code-critic, CI, security |
| 6 | qa-integration | completed ([e1 test report](qa/e1-console-mvp-test-report.md), qa-004, 2026-11-30: all Phase 1 exit criteria MET at `76781cf`; [traceability](traceability-e1-console-mvp.md) closed out; [retrospective](findings/e1-console-mvp-retrospective-2026-12-01.md) drafted) | qa-001 (`tests/test_ui_api.py`, SSE); qa-002 (Playwright `ui/e2e/` against `maestro --ui --demo --no-browser --ui-port 0`); qa-003; qa-004 | qa | `docs/qa/e1-console-mvp-test-report.md`, `docs/qa/e1-console-mvp-uat-playbook.md`, `ui/e2e/**` | The Playwright smoke passes demo steps 1-7 and 10; SPA under 3 MB in the wheel; the wheel installs with and without `[ui]` | **Playwright**, artifact check |
| 7 | demo-delivery | in_progress (stories synced in the CSV by the e1 close-out; release-001 v4.0.0 next) | demo-001 and demo-002 = the **10-step walkthrough (design §9)**; release-001 (4.0.0); story-sync-001 | documentation, qa, local-ops | `docs/demo/e1-console-mvp-demo-script.md`, `CHANGELOG.md` | Dry-run notes record steps 1-7 and 10 live, with 8-9 shown as "Phase 2"; tag `v4.0.0` | Artifact check |
| 8 | retrospective-findings | not_started | retro-001..003 | documentation | `docs/findings/e1-console-mvp-lessons-learned.md` | SSE and permission-denial findings recorded | — |

**impl-000 visual-fidelity reconciliation.** For each screen in design §6, the kickoff lists every difference between the design text and the Merven prototype's Operator surface. Each difference gets a ruling or becomes a CR. The components to reconcile are the design-system set in `ui/src/ds/`: Button, CodeChip, MonoText, CountBadge, Icon, StatusBadge, DataTable, KpiCard/KpiRow, PageHeader, NavItem/Sidebar (200 px), MaskedCredential and TrustNote. They are followed by the console set: LogStream, InteractionCard, MilestoneColumn, PromptCard and LaunchConfirm. The kickoff also checks the tokens `--forest #1a3c34`, `--paper #f7f6f3` and `--teal #1fb5a5`, plus Geist and Geist Mono with their licence. It confirms the §5.1 drop list (no Gantt, no confidence score, no Submit PR). The prototype lives in the untracked `docs/requirements/` of the primary checkout, so pass its absolute path to the agent; a worktree does not contain it.

**Demo content (demo-001 and demo-002).** Script the design §9 walkthrough:

1. Projects picker
2. Dashboard KPIs
3. Milestone board
4. Launch confirm sheet (the "left-hand side" approval)
5. Live log
6. Inbox badge
7. Rule and defer → follow-up in the same session
8. Critic WARN (e2)
9. Artifact diff (e2)
10. Complete a milestone → Dashboard % moves; mention `supabase_publisher.py`

### 6.2 Story breakdown

| Story | Summary | Sequencing | Branch | Primary files | Verification | Prompt |
|---|---|---|---|---|---|---|
| MAE-117 | `maestro --ui` launcher | **Before any screen story** | `feat/MAE-117-ui-launcher` | `cli.py` (`--ui*`, `--no-browser`, `--demo`), `ui/app.py` | Free-port allocation; non-loopback host refused | impl-001 |
| MAE-118 | Loopback token auth | **Before any screen story**; security review | `feat/MAE-118-loopback-auth` | `ui/auth.py` | 401/403; foreign Host and bad Origin rejected; `config.yaml` never served | impl-001, impl-005 |
| MAE-130 (demo part) | Demo mode: fixture project, `--demo`, banner (the scripted runtime landed in e0) | Before Playwright work; **MAE-125 tests and all Playwright use the e0 runtime** | `feat/MAE-130-demo-mode` | `ui/demo/` (fixture project, `demo/script.yaml`), `cli.py` (`--demo`) | No network; seeded fixture copied to a temp dir | impl-001 |
| MAE-131 (packaging part) | Wheel packaging (`[ui]` extra; deps were declared in e0) | Skeleton early; size check last | `feat/MAE-131-ui-packaging` | `pyproject.toml`, `scripts/build_ui.sh`, hatch `force-include` | Install with and without `[ui]`; SPA < 3 MB; instructive page when assets are missing | impl-003 |
| MAE-119 | Project registry and picker | After 117/118 | `feat/MAE-119-project-registry` | `ui/registry.py`, `~/.open-maestro/projects.yaml` | Upsert; `ui-servers.yaml` reuse | impl-001, impl-002 |
| MAE-120 | Initialize from the UI | After MAE-115 | `feat/MAE-120-ui-init` | `routes/project`, explicit `MilestoneStore.load(create_if_missing=True)` (not `--discover-milestones`, which only prints suggestions) | 404 `not_initialized` → init | impl-001, impl-002 |
| MAE-121 | Dashboard KPIs | After 117/118 | `feat/MAE-121-dashboard` | `routes/`, `ui/src/` Dashboard | Vitest; KPIs match `MilestonePlan.summary` | impl-002 |
| MAE-122 | Milestone board | After MAE-115 | `feat/MAE-122-milestone-board` | `routes/milestones`, MilestoneColumn | PATCH drift → 409/DriftError | impl-001, impl-002 |
| MAE-123 | Launch with inputs | After MAE-110 | `feat/MAE-123-launch` | `routes/prompts`, `routes/runs`, LaunchConfirm | Remembered inputs; 409 single-flight; atomic write + re-read of `prompt_inputs.yaml`/`prompt_history.yaml` (design R-2) | impl-001, impl-002 |
| MAE-124 | Free-form Ask | After 123 | `feat/MAE-124-ask` | Ask screen | Toggles reach `TurnRequest` | impl-002 |
| MAE-125 | Live run log over SSE | After 112/114 (the 130 runtime is already in e0) | `feat/MAE-125-sse-log` | `ui/sse.py`, `useEventStream`, LogStream | Ordering; `Last-Event-ID` replay; redaction | impl-003 |
| MAE-126 | Cancel | After 116 and 125 | `feat/MAE-126-cancel` | `ui/runs.py` RunManager | Cancel → `cancelled` record | impl-003 |
| MAE-127 | Inbox rulings | After 123 | `feat/MAE-127-inbox` | `routes/awaiting-input`, InteractionCard | POST clears the marker and queues a follow-up | impl-001, impl-002 |
| MAE-128 | Mid-turn interactions | After MAE-111 | `feat/MAE-128-web-io` | `ui/interactions.py` (WebIO) | Interaction resolve; 30-minute timeout | impl-003 |
| MAE-129 | Runs list and detail | After MAE-113 | `feat/MAE-129-runs` | `routes/runs`, Run detail | Permission denials shown | impl-002 |

## 7. Epic e2: Gates and review (`e2-gates-review`)

### 7.1 Milestones

| # | Milestone | Kickoff | Prompts | agent_hint | Required artifacts | Exit criteria (checkable) | Gate |
|---|---|---|---|---|---|---|---|
| 1-2 | intake / execution-planning | skipped | — | — | — | By reference | — |
| 3 | design-blueprint | not_started | design-001-style addendum, run as a free-form Ask (design-* prompts are default-track only) | research | `docs/spec-critic-blocking.md` | Blocking-critic semantics ratified; flag off = chain unchanged | **Review gate** (`*spec*`) |
| 4 | build-planning | completed ([build plan](build-plan-e2-gates-review.md), build-001; [traceability matrix](traceability-e2-gates-review.md), build-002; v0.3, DN-e2-1..17 decided 2026-12-01, see build plan §2; [PR #59](https://github.com/mervenai/open-maestro/pull/59). DN-e2-1..3 pre-decide content that row 3 (design-blueprint, `docs/spec-critic-blocking.md`) is meant to ratify, so that spec reviews them rather than starting blank.) | build-001, build-002, build-003 (critic BLOCK fixtures), build-005 | research, engineer | `docs/build-plan-e2-gates-review.md`, `docs/traceability-e2-gates-review.md` | Bundles cover MAE-132..135 | Artifact check |
| 5 | implementation | not_started | impl-000, impl-001, impl-002, impl-003, impl-004, impl-005 | engineer, web-ui-engineer, security | `src/open_maestro/ui/routes/**`, `tests/test_chain.py` | A BLOCK pauses the chain through `confirm("critic.gate")` under `--critic-blocking` | Code-critic, CI |
| 6 | qa-integration | not_started | qa-001, qa-002 (Playwright steps 8-9), qa-003, qa-004 | qa | `docs/qa/e2-gates-review-test-report.md`, `docs/qa/e2-gates-review-uat-playbook.md` | Demo steps 8-9 are real in Playwright; the golden transcript is still unchanged | Playwright |
| 7 | demo-delivery | not_started | demo-001, demo-002 (full 10 steps), release-001 (4.1.0), story-sync-001 | documentation, qa, local-ops | `docs/demo/e2-gates-review-demo-script.md` | Tag `v4.1.0`; MAE-132..135 Done | Artifact check |
| 8 | retrospective-findings | not_started | retro-001..003 | documentation | `docs/findings/e2-gates-review-lessons-learned.md` | — | — |

**e1.1 hardening (before e2 implementation).** DN-e2-17, decided 2026-12-01: a patch release (v4.0.1 or v4.1.0, numbered at release time) with MAE-191, MAE-200, MAE-201, MAE-202, MAE-203 and MAE-205 ships before any e2 PR; exit: a qa-003 repeat reaches design-001 on the pinned runtime with cost visible, spend ≤ $5 ([build plan §3.0](build-plan-e2-gates-review.md)). MAE-204 folds into e2 B1.2.

### 7.2 Story breakdown

| Story | Summary | Sequencing | Branch | Primary files | Verification | Prompt |
|---|---|---|---|---|---|---|
| MAE-132 | Critic review panel plus optional blocking | After the spec review passes; needs MAE-111 | `feat/MAE-132-critic-blocking` | `orchestrator/chain.py:700-722`, `turns/io.py`, Gates screen | BLOCK pauses the chain; default mode advisory | impl-001, impl-002 |
| MAE-133 | Persona reviews plus GateLedger | Independent | `feat/MAE-133-gate-ledger-ui` | `review/gate.py`, `reviews/<doc>-<sha>/` | Ledger state matches `maestro --review` | impl-001, impl-002 |
| MAE-134 | Artifact diff | After MAE-122 | `feat/MAE-134-artifact-diff` | `git diff` over the milestone artifact globs | View-only; no remote writes | impl-001, impl-002 |
| MAE-135 | Blockers, todos and memory notes | After MAE-122 | `feat/MAE-135-housekeeping` | `todos/store.py`, Basic Memory | `bm` latency never blocks `run.completed` | impl-001, impl-002 |

## 8. Epic e3: Admin (`e3-admin`)

### 8.1 Milestones

| # | Milestone | Kickoff | Prompts | agent_hint | Required artifacts | Exit criteria (checkable) | Gate |
|---|---|---|---|---|---|---|---|
| 1-2 | intake / execution-planning | skipped | — | — | — | By reference | — |
| 3 | design-blueprint | not_started | Addendum (free-form Ask) | research | `docs/spec-admin-yaml-writes.md` | Safe YAML write rules (atomic, drift-checked, no secrets) ratified | **Review gate** |
| 4 | build-planning | not_started | build-001, build-002, build-005 | research | `docs/build-plan-e3-admin.md` | MAE-136 split into PRs | Artifact check |
| 5 | implementation | not_started | impl-000..005 | engineer, web-ui-engineer, security | `src/open_maestro/ui/routes/**` | The operator changes the default model; per-milestone spend is visible | Code-critic, CI |
| 6 | qa-integration | not_started | qa-001..004 | qa | `docs/qa/e3-admin-test-report.md`, `docs/qa/e3-admin-uat-playbook.md` | The pin is honoured by the next run (test); no secret is served | Playwright |
| 7 | demo-delivery | not_started | demo-001, demo-002, release-001 (4.2.0), story-sync-001 | documentation, qa, local-ops | `docs/demo/e3-admin-demo-script.md` | Tag `v4.2.0`; MAE-136 Done | Artifact check |
| 8 | retrospective-findings | not_started | retro-001..003 (includes the hub-mode investigation) | documentation | `docs/findings/e3-admin-lessons-learned.md` | Hub-mode recommendation recorded | — |

### 8.2 Story breakdown

| Story | Summary | Sequencing | Branch | Primary files | Verification | Prompt |
|---|---|---|---|---|---|---|
| MAE-136 (a) | Models, capabilities, latency, quota, pins | After the spec review | `feat/MAE-136-models-admin` | `config/models.yaml`, `capabilities.yaml`, `runtime/latency.py`, `runtime/quota.py` | The pinned model is used by the next run | impl-001, impl-002 |
| MAE-136 (b) | Agents, sources, skills, MCP view | After (a) | `feat/MAE-136-agents-sources` | agents registry, `sources.yaml`, `mcp.json` | Read-only views; source sync | impl-002 |
| MAE-136 (c) | Usage rollups | After MAE-113 | `feat/MAE-136-usage` | run records → per-milestone cost | Sums match the run records | impl-001, impl-002 |

## 9. Release and story-sync procedure

Each epic closes demo-delivery with `release-001` and then `story-sync-001`. The proposed versions are **e0 → 3.9.0**, **e1 → 4.0.0** (new `[ui]` extra and `--ui` flag), **e2 → 4.1.0** and **e3 → 4.2.0**. These are proposals; the maintainer confirms each version at release-001.

1. Bring main up to date with every story PR of the epic squash-merged. Run `uv run ruff check` (line-length 100, E/F/I/W/N/UP) and `uv run pytest` (asyncio auto).
2. Bump `version` in `pyproject.toml`. That is the only place it lives.
3. Add a CHANGELOG entry in Keep a Changelog format, with Jira ids:

   ```markdown
   ## [3.9.0] - 2026-12-xx

   ### Added
   - **REPL turns now run through a reusable TurnService.** ... (MAE-110, MAE-111)
   - **Every turn writes a run record** under `.open-maestro/runs/` ... (MAE-113)

   ### Fixed
   - **Tests no longer leak sessions into the repo.** ... (MAE-138)
   ```

4. Make one release commit (`release: v3.9.0 — Operator Console backend seams`), then tag it with an annotated tag: `git tag -a v3.9.0 -m "v3.9.0 — Operator Console backend seams"`. The tag message follows the existing `vX.Y.Z — headline` style.
5. After the push, run story-sync: set the epic's MAE rows to `Done` in the CSV (CRLF; never rename a Summary), run `./scripts/sync_jira.sh --dry-run`, review every transition, and only then run `--create-missing`. Commit the CSV.

## 10. Operating the plan with Maestro

**Install the playbook.** Run `cp docs/playbooks/internal-engineering.yaml .open-maestro/playbook.yaml`. An override replaces the bundled playbook entirely (`load_playbook()`), which is why the fork is a complete file. The fork removes design-004, design-006 and demo-003, rewords the client/M3 wording, and adds release-001 and story-sync-001. In impl-000, a `[maintainers]` audience does not get the hard-coded M3 marker (`awaiting_input.py:163`).

**Create the phase epics.** Don't hand-edit `milestones.yaml`. Call the maestro MCP tool `add_epic(epic_id, name)` once each for `e0-backend-seams`, `e1-console-mvp`, `e2-gates-review` and `e3-admin`. In the REPL, use `/add-epic <id> <name>`; in code, use `mutations.add_epic(session, ...)` and then `commit`. Each epic gets the 8 lifecycle milestones and the next free `order`, with `intake-discovery` and `execution-planning` `skipped`. The write is drift-guarded. Apply the Appendix's per-milestone artifacts, exit criteria and statuses with `/track` and `set_milestone_status`, or edit them in.

**Per-milestone loop.**

| Command | Use |
|---|---|
| `/next` | Offers the current milestone's prompts, with `after:` prerequisites honoured (for example, story-sync-001 after release-001) |
| `/select` | Edit a prompt before it runs; inputs are remembered in `prompt_inputs.yaml` |
| `/track <epic>/<ms> <status>` | Move a milestone to `in_progress`, or reactivate a skipped one |
| `/blocker <epic>/<ms> <reason>` | Record a dependency (for example, `e1-console-mvp/implementation "waiting on MAE-110"`) |
| `/complete <epic>/<ms>` | Artifact check, then review gate; `--force` only with a written reason in `notes` |
| `maestro --review <doc>` | Records persona verdicts in `.open-maestro/gates/` |

**Delegation pattern.** The PM session runs the prompt, and the engineer agent works in its own git worktree on the story branch. Code-critic advice from turns over 50 lines is triaged before the PR. QA attaches evidence (test counts, Playwright traces, `git status` after the suite) to `docs/qa/<epic>-test-report.md`. Kickoff questions are answered through the awaiting-input Inbox in the REPL, and in the console once e1 ships.

## 11. Risks and sequencing notes

- **Phase 0 refactor regression.** `run_interactive()` is about 545 lines inside a 2.9k-line REPL. Mitigation: commit the golden transcript first, extract one seam per PR, and never update the golden file in the same PR as an extraction.
- **Maestro running on its own repo.** `maestro` on PATH resolves to `~/.local/bin/maestro` → `~/.open-maestro/venv` (the installed wheel, `installpackage/install-maestro.sh`). Editing `src/` does not change the running operator until you reinstall. Keep the operator on the last tagged release, and exercise source changes with `uv run maestro` inside the worktree. Reinstall only after a release tag.
- **Review-gate filename mismatch.** The design doc does not match `docs/blueprint*.md`, `*contract*` or `*spec*`. As a result, `/complete` neither finds the default design-blueprint required artifacts nor enforces its ledger entry. Mitigation: the Appendix plan points design-blueprint's artifact at the design doc, and a passing `maestro --review` is a manual exit criterion. The e2 and e3 addenda use `spec-` names so the gate enforces itself.
- **The session leak must be fixed before the e0 golden tests.** Otherwise fixture runs pollute `.open-maestro/sessions/` and the golden side-effect assertions go non-deterministic. MAE-138 goes first.
- **Untracked requirements.** `docs/requirements/` is not in git, so agents in worktrees need an absolute path to the prototype.
- **Scripted runtime and dependency placement (resolved, design v0.2 D-7).** The scripted runtime (runtime part of MAE-130) and the dependency declaration (deps part of MAE-131) land first in e0, before the golden fixture. The demo UI and `[ui]` packaging parts stay in e1. The CSV rows are not split; the split is by PR as listed in §5.2 and §6.2.
- **Permission mode.** `--permission-mode` already reaches the claude-cli subprocess unmapped (`claude_cli.py:222-223`); only `auto` appears in the installed `claude --help` choices. MAE-141 maps or validates the value per runtime (design OQ-3). v1 always sends `auto`, and the Launch sheet shows it read-only with no picker; read-only prompts are constrained by the blocked-tool set (`pm.py:274-277`), not by a different permission mode (design D-6). Remote binding is not a v1 option (design D-2): MAE-117 refuses non-loopback hosts with no override.
- **Stale local plan.** The primary checkout holds a 2026-10-01 default-only `milestones.yaml` with every milestone `not_started`. Back it up before adopting the Appendix.

## 12. Story index (MAE-110 … MAE-199)

| Epic | Stories |
|---|---|
| e0-backend-seams | MAE-138 test-session isolation, MAE-139 add_epic, MAE-140 review gate via `--review`, MAE-141 permission-mode mapping, MAE-142 uv.lock refresh, MAE-143 ruff baseline, MAE-145 golden CI guard, MAE-131 deps declaration (part), MAE-130 scripted runtime (part), MAE-110 TurnService, MAE-111 OperatorIO, MAE-112 stream bridge, MAE-113 run records, MAE-114 run-id tagging, MAE-115 side-effect-free reads, MAE-116 run lock; found during Phase 0 slice 1: MAE-144 playbook prompt title for `/next`, MAE-146 read-only prompt notice; found during Phase 0 slice 2: MAE-147..154 (see §5.3); found during Phase 0 slice 3: MAE-155..162 (see §5.4); found during e0 QA & Integration: MAE-163..165 (see §5.5); found during the e0 security scan: MAE-166..170 (see §5.6) |
| e1-console-mvp | MAE-117 launcher, MAE-118 auth, MAE-119 registry, MAE-120 init, MAE-121 dashboard, MAE-122 milestone board, MAE-123 launch, MAE-124 ask, MAE-125 SSE log, MAE-126 cancel, MAE-127 inbox, MAE-128 mid-turn interactions, MAE-129 runs, MAE-130 demo mode (rest), MAE-131 packaging (rest); found during Phase 1 slice A: MAE-171..173 (see §5.7); found during Phase 1 slices B/C: MAE-174..178 (see §5.8); found during Phase 1 Slice B integration: MAE-190..199 (see §5.9; MAE-179..189 reserved for the e1 security scan) |
| e2-gates-review | MAE-132 critic blocking, MAE-133 persona reviews and ledger, MAE-134 artifact diff, MAE-135 blockers, todos and notes |
| e3-admin | MAE-136 models, agents, sources and usage admin |
| Out of plan | MAE-137 client portal and workbench (Phase 4) |

---

## Appendix. Opt-in local `milestones.yaml`

`.open-maestro/` is gitignored, so this file is never committed. It is the target state for Maestro's local tracking. Create the four work epics with `add_epic` (§10), not by pasting this file. The artifacts and exit criteria below are the per-epic detail to layer on top. The plan is valid per `models.py`: `schema_version: '2.0'`, unique orders and ids matching `^[a-z0-9_-]+$`. Artifacts default to `required: true`; milestone status defaults to `not_started`.

```yaml
project_id: open-maestro
project_name: Open Maestro
schema_version: '2.0'
epics:
- id: default
  name: Programme
  order: 1
  status: in_progress
  milestones:
  - {id: intake-discovery, name: Intake & Discovery, order: 1, weight: 10, status: completed,
     artifacts: [{path: docs/ui-operator-console-design-2026-11-26.md}]}
  - {id: execution-planning, name: Execution Planning, order: 2, weight: 10, status: completed,
     artifacts: [{path: docs/ui-operator-console-design-2026-11-26.md}]}
  - {id: design-blueprint, name: Design Blueprint, order: 3, weight: 15, status: in_progress,
     artifacts: [{path: docs/ui-operator-console-design-2026-11-26.md}],
     exit_criteria: ["maestro --review on the design doc passes for its current sha"]}
  - {id: build-planning, name: Build Planning, order: 4, weight: 10, status: in_progress,
     artifacts: [{path: docs/build-plan-operator-console-2026-11-27.md}]}
  - {id: implementation, name: Implementation, order: 5, weight: 30, status: skipped}
  - {id: qa-integration, name: QA & Integration, order: 6, weight: 15, status: skipped}
  - {id: demo-delivery, name: Demo & Delivery, order: 7, weight: 5, status: skipped}
  - {id: retrospective-findings, name: Retrospective & Findings, order: 8, weight: 5,
     artifacts: [{path: docs/findings/default-lessons-learned.md, required: false}]}
- id: e0-backend-seams
  name: Backend seams
  order: 2
  milestones:
  - {id: intake-discovery, name: Intake & Discovery, order: 1, weight: 10, status: skipped}
  - {id: execution-planning, name: Execution Planning, order: 2, weight: 10, status: skipped}
  - {id: design-blueprint, name: Design Blueprint, order: 3, weight: 15, status: skipped}
  - {id: build-planning, name: Build Planning, order: 4, weight: 10,
     artifacts: [{path: docs/build-plan-e0-backend-seams.md},
                 {path: tests/test_interactive_golden.py}],
     exit_criteria: [Golden transcript green on unmodified main]}
  - {id: implementation, name: Implementation, order: 5, weight: 30,
     artifacts: [{path: src/open_maestro/turns/**}, {path: tests/test_turn_service.py},
                 {path: docs/security/scan-report-*.md}],
     exit_criteria: [Golden transcript unchanged, REPL turns additionally write run records, scripted runtime replays minimal unit-test script offline,
                     claude-cli tool events visible via --stream]}
  - {id: qa-integration, name: QA & Integration, order: 6, weight: 15,
     artifacts: [{path: docs/qa/e0-backend-seams-test-report.md}],
     exit_criteria: [All tests green, working tree clean after the suite]}
  - {id: demo-delivery, name: Demo & Delivery, order: 7, weight: 5,
     artifacts: [{path: docs/demo/e0-backend-seams-demo-script.md}],
     exit_criteria: [v3.9.0 tagged, e0 stories Done and synced]}
  - {id: retrospective-findings, name: Retrospective & Findings, order: 8, weight: 5,
     artifacts: [{path: docs/findings/e0-backend-seams-lessons-learned.md, required: false}]}
- id: e1-console-mvp
  name: Console MVP
  order: 3
  milestones:
  - {id: intake-discovery, name: Intake & Discovery, order: 1, weight: 10, status: skipped}
  - {id: execution-planning, name: Execution Planning, order: 2, weight: 10, status: skipped}
  - {id: design-blueprint, name: Design Blueprint, order: 3, weight: 15, status: skipped}
  - {id: build-planning, name: Build Planning, order: 4, weight: 10,
     artifacts: [{path: docs/build-plan-e1-console-mvp.md}]}
  - {id: implementation, name: Implementation, order: 5, weight: 30,
     artifacts: [{path: src/open_maestro/ui/**}, {path: tests/test_ui_api.py}],
     exit_criteria: [Operator completes intake to blueprint without a terminal]}
  - {id: qa-integration, name: QA & Integration, order: 6, weight: 15,
     artifacts: [{path: docs/qa/e1-console-mvp-test-report.md}, {path: ui/e2e/**}],
     exit_criteria: [Playwright demo steps 1-7 and 10 pass, SPA under 3 MB in wheel]}
  - {id: demo-delivery, name: Demo & Delivery, order: 7, weight: 5,
     artifacts: [{path: docs/demo/e1-console-mvp-demo-script.md}],
     exit_criteria: [v4.0.0 tagged, e1 stories Done and synced]}
  - {id: retrospective-findings, name: Retrospective & Findings, order: 8, weight: 5}
- id: e2-gates-review
  name: Gates and review
  order: 4
  milestones:
  - {id: intake-discovery, name: Intake & Discovery, order: 1, weight: 10, status: skipped}
  - {id: execution-planning, name: Execution Planning, order: 2, weight: 10, status: skipped}
  - {id: design-blueprint, name: Design Blueprint, order: 3, weight: 15,
     artifacts: [{path: docs/spec-critic-blocking.md}]}
  - {id: build-planning, name: Build Planning, order: 4, weight: 10,
     artifacts: [{path: docs/build-plan-e2-gates-review.md}]}
  - {id: implementation, name: Implementation, order: 5, weight: 30,
     exit_criteria: [BLOCK pauses a chain under --critic-blocking]}
  - {id: qa-integration, name: QA & Integration, order: 6, weight: 15,
     artifacts: [{path: docs/qa/e2-gates-review-test-report.md}],
     exit_criteria: [Demo steps 8-9 real in Playwright, golden transcript unchanged]}
  - {id: demo-delivery, name: Demo & Delivery, order: 7, weight: 5,
     artifacts: [{path: docs/demo/e2-gates-review-demo-script.md}],
     exit_criteria: [v4.1.0 tagged]}
  - {id: retrospective-findings, name: Retrospective & Findings, order: 8, weight: 5}
- id: e3-admin
  name: Admin
  order: 5
  milestones:
  - {id: intake-discovery, name: Intake & Discovery, order: 1, weight: 10, status: skipped}
  - {id: execution-planning, name: Execution Planning, order: 2, weight: 10, status: skipped}
  - {id: design-blueprint, name: Design Blueprint, order: 3, weight: 15,
     artifacts: [{path: docs/spec-admin-yaml-writes.md}]}
  - {id: build-planning, name: Build Planning, order: 4, weight: 10,
     artifacts: [{path: docs/build-plan-e3-admin.md}]}
  - {id: implementation, name: Implementation, order: 5, weight: 30,
     exit_criteria: [Operator changes the default model, per-milestone spend visible]}
  - {id: qa-integration, name: QA & Integration, order: 6, weight: 15,
     artifacts: [{path: docs/qa/e3-admin-test-report.md}]}
  - {id: demo-delivery, name: Demo & Delivery, order: 7, weight: 5,
     artifacts: [{path: docs/demo/e3-admin-demo-script.md}],
     exit_criteria: [v4.2.0 tagged]}
  - {id: retrospective-findings, name: Retrospective & Findings, order: 8, weight: 5}
```
