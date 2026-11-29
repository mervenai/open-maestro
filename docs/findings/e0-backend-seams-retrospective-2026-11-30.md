# e0 Backend seams: retrospective

- **Date:** 2026-11-30
- **Epic / milestone:** `e0-backend-seams` / `retrospective-findings` (playbook prompts `retro-001`, `retro-002`; input to `retro-003`)
- **Range:** `737426a..8264f0e` on `main`; released as [`v3.9.0`](https://github.com/mervenai/open-maestro/releases/tag/v3.9.0)
- **Sources:** `docs/qa/e0-backend-seams-test-report.md`, `docs/security/scan-report-2026-11-30.md`, `docs/build-plan-operator-console-2026-11-27.md` (§5), `git log`, `gh run list`, PR bodies #13-#37

## Context and objective

e0 put the seams under the REPL (TurnService, OperatorIO, run records, run lock, stream bridge, scripted runtime) so the Operator Console in e1 can reuse them. The exit criterion was: REPL terminal output and prompt/milestone side effects unchanged, with run records added. This document records what shipped, what worked, what did not, what is carried forward, and what to change in the playbook before e1.

## 1. What shipped

26 PRs merged (#11, #13-#37): 19 code/test PRs and 7 docs PRs. All e0 stories read `Done` in the CSV except the Phase 0 parts of MAE-130 and MAE-131, which stay `In Progress` until e1.

| Story | PR | One line |
|---|---|---|
| MAE-138 | #13 | Test sessions isolated under `tmp_path`; `dashboard.html` ignored |
| MAE-141 | #14 | Maestro permission modes mapped to valid Claude CLI values |
| Golden fixture | #16 | Characterization transcript of the REPL turn (build-003) |
| MAE-142, 143, 145 | #18 | `uv.lock` refresh, ruff baseline, golden CI guard, minimal CI |
| MAE-115 | #19 | Side-effect-free `MilestoneStore.load(create_if_missing=False)` |
| MAE-139 | #20 | `add_epic` mutation and MCP tool |
| MAE-112 | #21 | claude-cli stream bridged to `tool.call` / `tool.result` events |
| MAE-152 | #22 | Test suite made environment-independent; CI green |
| MAE-110 | #23 | `TurnService` extracted from `run_interactive` |
| MAE-131 (deps) | #25 | `prompt_toolkit` declared; `[mcp]` extra |
| MAE-130 (runtime) | #26 | Scripted runtime replaying YAML event scripts |
| MAE-113, 114 | #27 | Per-turn run records; `run_id` tagging on events |
| MAE-140 | #28 | `--review` gate made passable (`deep-review` profile) |
| MAE-148 | #29 | `--review` no longer creates a milestone plan |
| MAE-146 | #30 | Read-only turns told that writes are blocked |
| MAE-151 | #31 | Sources follow the remote default branch |
| MAE-111 | #32 | `OperatorIO` with `TerminalIO` and `HeadlessIO` |
| MAE-149 | #33 | Consistent `not_initialized` reply across milestone MCP tools |
| MAE-116 | #35 | Cross-surface run lock (dead pid reclaimed, second surface refused) |
| impl-005 | #37 | Scan report; fixes for S-02 (path traversal), S-03 (git argument injection), S-08 |

Docs-only: #11 (build plan), #15 (console preview), #17, #24, #34 (backlog and design updates), #36 (QA report).

**Exit-criteria result: MET.** The golden transcript is unchanged since #16; REPL output and side effects are unchanged; run records are written (`status: completed`, `surface: repl`); `--stream` shows claude-cli tool events; 1048 tests were green locally and under `CI=1` at QA (1064 after the scan fixes); CI is green on Python 3.11 and 3.12. Evidence: QA report §2.

## 2. What went well

1. **The golden-transcript harness was the refactor safety net.** `tests/golden/` was touched in only two commits (#16 the add, #18 a one-line README note). Across the 16 code PRs after it landed (#18-#35), including the extraction that cut `interactive.py` by about 1,350 lines, no golden data file changed. Every PR was held to "byte-identical".
2. **File-isolated parallel branches.** The build plan's "primary files" column let independent stories (#19, #20, #21, #29-#31, #33) run in parallel without merge conflicts.
3. **QA with observed runtime artifacts.** The QA report cites real run records (`runs/*.ndjson` with `run_id` on 8 lines), real `--stream` JSON, and held, stale and `kill -9` locks, not only green test counts.
4. **The review, CI and security gates found real defects.** CI caught a hermeticity bug in #35 before merge; code review on #23 found MAE-165; the impl-005 scan found S-02 (High, path-traversal delete) and S-03, which none of the SAST/SCA tools reported (scan report §3). All fixes have tests that failed on the unfixed code.

## 3. What did not go well, and lessons

| # | Issue | Evidence | Lesson |
|---|---|---|---|
| 1 | `maestro --review` could never pass | MAE-140 (#28): the gate required `noise` and `panel`, which `--review` never records; quote-context flagged the doc as its own companion (INPUT-1). Fixed structurally, but a live PASS is still unproven: MAE-158 (fidelity persona reads `.open-maestro` state mid-audit), MAE-161 | A gate that has never passed on real content is not a gate. Prove PASS on a live document before relying on it |
| 2 | CI was red for its first day | 7 failed runs on 2026-11-29 after #18 added CI. #22 found three environment-dependent root causes: git `init.defaultBranch`, a local Ollama changing client construction, and an `updated_at` tie ordered by filesystem (MAE-152). `main` was `6 failed, 890 passed` on the runner | Add CI before the refactor stories; test under a runner-faithful environment |
| 3 | Fixed-port tests flake under parallel suites | MAE-157: dashboard tests bind ports 18080/18082/18083 | Use ephemeral ports |
| 4 | The basic-memory indexer rewrote tracked `.md` files in worktrees | 3 incidents | Stage explicit paths only. Recommend excluding `open-maestro-worktrees/` from the indexer |
| 5 | `git pull` fails in the primary checkout ("multiple branches") | Seen during merges | Check the `branch.main.merge` and `pull` config |
| 6 | The harness replaced PR footers and trailers | PR #22 notes: the trailer was `Opus 5.5`, not the requested `Fable 5.1` | Verify trailers and footers after the harness runs |
| 7 | GitHub returned 504 mid-merge | It caused a branch delete and a PR reopen | Re-check PR and branch state after any merge error before retrying |
| 8 | Agents mis-ran compound shell commands | Chained `cd`, `git` and pipes ran partially or were refused | One plain command per Bash call, with absolute paths |
| 9 | One LLM review-gate run was self-referential | MAE-158: the fidelity persona read the gate ledger and earlier reviews and contradicted itself | Exclude `.open-maestro/gates` and `.open-maestro/reviews` from persona inputs |

## 4. Known issues carried forward

None of these blocks the e0 exit criterion. **One condition on 3.9.0 stays open: MAE-166 (High), rotate the dashboard API key that sat in public git history from 2026-08-31 to 2026-11-29.** Rotate it; do not rewrite history. The scan verdict was GO WITH CONDITIONS, and this is the condition.

| Group | Stories |
|---|---|
| **Security** | **MAE-166 (key rotation, High, open condition)**; MAE-167 (redact secrets in run records and the event log); MAE-168 (self-ignoring `.open-maestro/`); MAE-169 (receiver refuses to run unauthenticated on a public interface); MAE-170 (vulnerable transitive dependencies, `pip-audit` in CI). Low findings L-01..L-09 have no stories (L-01 rides with MAE-168) |
| **Bugs** | MAE-144 (prompt title for `/next`), MAE-147 (first-launch discovery never fires), MAE-150 (piped stdin joined into one draft), MAE-153 (kimi tool calls in assistant messages), MAE-159 (Clone remote repo yields `"https"`), MAE-160 (wrong `serverInfo.version`), MAE-162 (one-shot CLI writes no run record), MAE-163 (read-only guard lists tools as allowed and forbidden), MAE-164 (headless turns recorded as `repl`), MAE-165 (`/next` raises `EOFError` on non-TTY) |
| **Hygiene** | MAE-154 (show `/add-epic` in `/help`), MAE-155 (cache tokens in run records), MAE-156 (scripted runtime validates paths at load time), MAE-157 (ephemeral test ports) |
| **Phase-1 prerequisites** | MAE-158 and MAE-161 (review gate PASS on a live document); MAE-167 (shared redactor with the SSE feed, MAE-125); MAE-162 and MAE-164 (accurate run records before the UI reads them); the demo-mode and `[ui]` packaging remainders of MAE-130 and MAE-131 |

## 5. Playbook updates (retro-003 input)

Proposals only; `docs/playbooks/internal-engineering.yaml` is not edited here.

1. **`build-003`:** require a characterization (golden) test, committed and green on unmodified `main`, before any refactor story, and make it a precondition for every extraction prompt.
2. **`build-004`:** add CI in the first implementation PR and verify the suite under a runner-faithful environment (no local Ollama, no API keys, `init.defaultBranch=master`).
3. **`impl-005`:** run it before `qa-004`, so QA tests the code after the scan fixes. Here QA ran on `a600e74`, before the S-02, S-03 and S-08 fixes.
4. **`qa-004`:** require observed runtime artifacts (run records, stream output, lock files) cited in the report, not only test counts.
5. **`release-001`:** list open High findings as a blocker and name the key-rotation check (MAE-166).
6. **Review-gate prompts:** do not treat `--review` as a hard gate until a live PASS is proven (MAE-161).
7. **All agents:** stage explicit paths only (never `git add -A`); `git checkout -- '*.md'` for files you did not touch; confirm `git diff --cached | grep -c '^+permalink'` is 0; one simple command per Bash call; check trailers and PR footers after the harness runs.

## 6. Metrics

| Metric | Value |
|---|---|
| PRs merged | 26 (19 code/test, 7 docs) |
| Tests | 865 (before #18) to 1064 (after #37) |
| `interactive.py` | 2,920 to about 1,570 lines (1,572 at QA); logic moved to `src/open_maestro/turns/` |
| Golden data changes after #16 | 0 |
| CI runs (`ci.yml`) | 53: 45 success, 8 failure (7 environment-dependent on day one, 1 hermeticity bug caught on #35) |
| Review-gate LLM cost | about $0.5-1 per run x 6 = roughly $3-6 |
| Security findings | 2 High (1 fixed, 1 open), 5 Medium (1 fixed), 10 Low (1 fixed) |
