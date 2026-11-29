# e0 Backend seams: QA & Integration test report

- **Date:** 2026-11-30
- **Epic / milestone:** `e0-backend-seams` / `qa-integration` (playbook prompt `qa-004`)
- **Tested commit:** `main` at `a600e74` (after MAE-116, PR #35)
- **Environment:** macOS (Darwin 25.5.0), Python 3.12.13, uv, pytest 9.1.1; CI: GitHub Actions `ci.yml`, ubuntu-latest, Python 3.11 and 3.12
- **Sources:** design doc §11 Phase 0 and §12 (`docs/ui-operator-console-design-2026-11-26.md`); build plan §5 (`docs/build-plan-operator-console-2026-11-27.md`)

## 1. Scope

Phase 0 covers `737426a..a600e74` on `main`. Story to PR to squash-merge commit:

| Story | PR | Merge | Story | PR | Merge |
|---|---|---|---|---|---|
| MAE-138 test-session isolation | #13 | `ac4a998` | MAE-110 TurnService | #23 | `87dab55` |
| MAE-141 permission-mode mapping | #14 | `8fdaeac` | MAE-130 scripted runtime (Phase 0 part) | #26 | `9ec8acc` |
| Golden REPL transcript (build-003) | #16 | `2571608` | MAE-131 deps declaration (Phase 0 part) | #25 | `dedf644` |
| MAE-142, MAE-143, MAE-145 | #18 | `dcbb460` | MAE-113 run records, MAE-114 run_id tagging | #27 | `3fe5734` |
| MAE-115 side-effect-free reads | #19 | `d3d288b` | MAE-140 review gate via `--review` | #28 | `5d9caba` |
| MAE-139 `add_epic` | #20 | `7292d68` | MAE-148 no plan created by `--review` | #29 | `b3b9ce1` |
| MAE-112 stream to EventBus bridge | #21 | `7ad426d` | MAE-146 read-only notice | #30 | `ac68218` |
| MAE-152 environment-independent suite | #22 | `e5b90f9` | MAE-151 sources default branch | #31 | `48844aa` |
| MAE-111 OperatorIO, TerminalIO, HeadlessIO | #32 | `6a66b94` | MAE-149 `not_initialized` MCP reply | #33 | `cb22c3b` |
| MAE-116 cross-surface run lock | #35 | `a600e74` | | | |

Docs-only PRs in the range: #11, #15, #17, #24, #34.

## 2. Exit criteria

| Criterion (design §11 Phase 0; build plan §5.1 rows 5-6) | Status | Evidence |
|---|---|---|
| Golden transcript added before extraction and unchanged since | MET | `tests/test_interactive_golden.py` 7/7 green. `git log --oneline -- tests/golden/` returns only `2571608` (the original add, #16) and `dcbb460` (a one-line README note, #18). No golden data file changed after #16. Later PRs changed only test code (#35 adds an assertion that `run.lock` is gone after the turns). |
| REPL terminal output and prompt/milestone side effects unchanged | MET | Golden test green in CI on every PR since #18 (CI added there) and on `a600e74`. `interactive.py` went from 2,920 lines at Phase 0 start to 1,572; the logic moved to `src/open_maestro/turns/`. |
| REPL turns also write run records under `.open-maestro/runs/` | MET | PR #27 real run on claude-cli/haiku wrote `runs/01M8KKFDA5HH54ZK4R29MFK6HZ.{yaml,ndjson,md}` with `surface: repl` and `status: completed`; `grep -c run_id` on the ndjson file gave 8. Re-checked on 2026-11-30: a piped `--dry-run` REPL turn wrote a `completed`/`repl` record and left no `run.lock`. |
| claude-cli tool events visible via `--stream` | MET | PR #21 real run, `--stream --stream-format json`: `{"event": "tool.call", "tool_name": "Bash", "input_summary": "command=grep -m1 -n '^#' README.md", ..., "source": "cli-stream"}` followed by the matching `tool.result`. |
| Scripted runtime replays `tests/fixtures/scripted/minimal.yaml` offline and deterministically | MET | `tests/test_scripted_runtime.py` passes (inside the 82-test targeted run below); `runtime/scripted.py` is registered as `scripted` in `runtime/factory.py` (#26). |
| `prompt_toolkit` declared; `[mcp]` extra exists | MET | PR #25 bare install with no extras: `import open_maestro.cli, open_maestro.interactive` prints `bare ok`; `prompt_toolkit` 3.0.53; `import mcp` raises `ModuleNotFoundError`; `maestro --mcp-serve` prints the install hint and exits 1. |
| All tests green | MET | 1048 passed, locally and with `CI=1` (§3). |
| Working tree clean after the suite; no new `.open-maestro/sessions/` files | MET | `git status --short` was empty after the suite; sessions count 0 before and 0 after. |
| CI green on 3.11 and 3.12 | MET | `gh run list --workflow ci.yml --branch main --limit 3`: `46283100223 a600e74 success`, `46280054183 6a66b94 success`, `46279565121 48844aa success`. Run 46283100223: `test (3.11)=success`, `test (3.12)=success`. |
| Run lock: dead pid reclaimed; second surface refused | MET | See §4. |

## 3. Raw outputs on `main` (`a600e74`, 2026-11-30)

```
$ uv run ruff check . && uv run ruff format --check .
All checks passed!
173 files already formatted
$ uv run pytest -q 2>&1 | tail -2
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1048 passed, 1 warning in 27.26s
$ CI=1 uv run pytest -q 2>&1 | tail -2
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1048 passed, 1 warning in 26.15s
$ wc -l src/open_maestro/interactive.py
    1572 src/open_maestro/interactive.py
$ ls src/open_maestro/turns/
__init__.py  context.py  flows.py  io.py  lock.py  models.py  prompting.py
records.py  repo_clarify.py  service.py  terminal_io.py
$ uv run pytest -q tests/test_interactive_golden.py tests/test_scripted_runtime.py \
    tests/test_stream_bridge.py tests/test_turn_service.py tests/test_run_records.py \
    tests/test_run_lock.py tests/test_mcp_optional.py | tail -1
82 passed in 4.96s
$ git log --oneline -- tests/golden/
dcbb460 chore: ruff baseline, uv.lock refresh, golden CI guard, minimal CI (MAE-142/143/145) (#18)
2571608 test(interactive): golden characterization of the REPL turn path (MAE-110 precondition) (#16)
```

The single warning comes from a third-party package: pydantic-settings `IncompleteFieldDefinitionWarning` for field `lifespan`. It is not from Maestro code.

## 4. MAE-116 run-lock verification (also covers qa-003's `run.lock` check)

Run in a fresh project with an isolated `HOME`:

- **Held lock.** A background process held `run.lock` with `{"pid": 98797, "run_id": "run_qa", "started": "...", "surface": "qa"}`. `maestro "x" --dry-run` printed `Another Maestro run is active in this project (pid 98797, surface qa, started ...). Wait for it or remove .open-maestro/run.lock if it is stale.` and exited 2. The piped REPL printed the same line and returned to the `>` prompt. No run record was written. After the holder ended, the one-shot exited 0 and `run.lock` was gone.
- **Stale lock.** A hand-written lock with `pid: 999999` was reclaimed, and the log showed `WARNING: Reclaiming stale run lock ...: pid 999999 is not running (surface ui, run_id bogus_run_zzz, ...)`. The run exited 0 and the lock was removed.
- **Crash.** After `kill -9` on the holder, the next run reclaimed the lock and exited 0.
- **Defect found and fixed before merge.** PR #35 CI first failed on both Pythons: `test_cli_refuses_with_exit_2_while_lock_held` got exit 1 with `No available runtime can satisfy the task profile`. CI has no claude or kimi binary, and runtime selection runs before the lock. The failure reproduced locally with a stripped `PATH`. The fix, commit `42b9e98`, gives the test subprocess a dummy `OPENAI_API_KEY`, following the PR #22 pattern. After it, both CI jobs passed. This was a test-hermeticity bug, not a lock bug.

## 5. Known issues carried to backlog

None of these block the e0 exit criteria.

- **From earlier slices:** MAE-144, MAE-147, MAE-150, MAE-153, MAE-154, MAE-155 to MAE-161, and MAE-162. MAE-162 is still open: the one-shot CLI now takes the run lock (#35) but still writes no run record.
- **New in this report (appended to `docs/maestro-user-stories.csv`):**
  - **MAE-163:** the read-only tool-guard text can list Bash, Edit and Write as both allowed and forbidden. `PermissionPolicy.guard_text` (appended by `orchestrator/pm.py`) does not remove blocked tools from the allowed list.
  - **MAE-164:** `TurnRequest.surface` defaults to `repl`, so `HeadlessIO` turns are recorded as `surface: repl`.
  - **MAE-165:** REPL `/next` raises `EOFError` on non-TTY stdin. Found in the PR #23 review.
- **Milestone artifacts not yet produced:**
  - `docs/security/scan-report-*.md` (impl-005; a required implementation artifact in the build plan Appendix).
  - `docs/qa/e0-backend-seams-uat-playbook.md` (qa-003; listed in §5.1). The manual `run.lock` check is covered by §4.
  - `docs/build-plan-e0-backend-seams.md` (build-planning). The build plan §5 serves this purpose.
- **Story statuses:** `docs/maestro-user-stories.csv` still shows `Backlog` for every shipped e0 story except MAE-152. Updating them is story-sync-001's job in demo-delivery.

## 6. Verdict and recommendation

**Verdict: e0 QA & Integration milestone COMPLETE.** Every checkable Phase 0 exit criterion is met on `a600e74`: 1048/1048 tests pass locally and under `CI=1`, CI is green on 3.11 and 3.12, the goldens are byte-identical, and the tree is clean after the suite. Some milestone documents are not written yet; they are listed in §5.

**Recommendation: GO for `demo-delivery`.** Before `release-001` (3.9.0):

1. Produce the impl-005 security scan report.
2. Run story-sync-001 so MAE-110 to MAE-116, MAE-138 to MAE-141, and the fixed findings (MAE-146, 148, 149, 151) read `Done` in the CSV.
3. Bump `pyproject.toml` from 3.8.0 to 3.9.0 and move the `[Unreleased]` CHANGELOG entries.
4. Tag `v3.9.0`.

demo-001 can use the §4 commands and the PR #21 and #27 transcripts as its script.
