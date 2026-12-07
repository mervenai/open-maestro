# e3 Admin: QA report

- **Date:** 2026-12-07
- **Epic:** Phase 3 "Admin" of the operator console; MAE-136 (epic-level), slice stories MAE-288..MAE-298, MAE-179 (S7)
- **Tested commits:** each slice branch as named in its QA report; integration on `main` at `4ce85b3` (after #122..#127, `docs/qa/e3-integration-qa-2026-12-07.md`); S6 at `88ab28f` (#128); S7 at `e7d96e2` on `feat/179-session-secret` (#129, merged as `e318f63`)
- **Sources:** `docs/build-plan-e3-admin.md` (§1.1 exit criteria X-1a..X-8, §1.2 QA consoles), `docs/traceability-e3-admin.md`, per-slice critiques `docs/findings/e3-s{0,1,2,3,4,6,7}-critique-*.md`, per-slice QA reports `docs/qa/e3-s{0,1,2,3,4,7}-qa-report-*.md`, `docs/qa/e3-integration-qa-2026-12-07.md`, `docs/security/scan-report-e3-2026-12-07.md`, `docs/findings/hub-mode-investigation.md`
- **Method:** as in e2.1: each PR went through a code-critic review, a fix pass with a response table at the top of the critique, then QA of observed artifacts (HTTP status and body, files on disk, DOM text) on consoles QA started and stopped by PID. Zero tokens: every console was the scripted demo or a scratch console with `--runtime scripted` or `--dry-run` (plan §1.2). The plan's optional live claude-cli check (§6.3) was not run; see §6.

## 1. Result

**e3 exit criteria: MET** (X-1a..X-8 PASS; X-1b, X-2 and X-5 PASS with notes in §3). The release gate MAE-298/AC4 (MAE-179 on `main` before v4.4.0) is met: `git log --oneline --grep MAE-179 origin/main` lists `e318f63` (#129).

| PR | Slice | Critique verdict → response | QA | Merge |
|---|---|---|---|---|
| #121 | Plan v0.2.0, traceability, research, MAE-288..299 | plan critique BLOCKED (20 findings) → all 20 folded into v0.2.0 | n/a | `2ae7add` |
| #122 | S5 hub-mode investigation (MAE-297) | none (docs only) | X-7 check (§3) | `47aca54` |
| #123 | S0 scaffolding (MAE-288, 289) | WARN (2 HIGH, 7 MED, 5 LOW) → 13 fixed, 1 documented | PASS with notes | `2a59db8` |
| #124 | S1 console default model (MAE-290) | WARN (2 HIGH, 8 MED, 4 LOW) → 14 fixed | PASS (1 clause pytest only) | `0693d65` |
| #125 | S3 agents, sources, skills, MCP, Sync now (MAE-293, 294) | BLOCK (1 CRITICAL, 1 HIGH, 5 MED, 10 LOW) → 17 fixed | PASS after re-observation | `70255e7` |
| #127 | S4 usage rollups and attribution (MAE-295, 296) | APPROVE (5 MED, 9 LOW) → 14 fixed | PASS (F-1 test-quality, fixed) | `3ee0bae` |
| #126 | S2 Models table, capability editing, degrade (MAE-291, 292) | APPROVE (6 MED, 13 LOW) → 16 fixed, 2 deferred to close-out, 1 resolved by QA F-1 | PASS with findings (F-1 fixed) | `4ce85b3` |
| #128 | S6 security pass and release gate (MAE-298) | WARN (1 HIGH, 4 MED, 9 LOW) → 14 fixed | scan report + tests (§2.7) | `88ab28f` |
| #129 | S7 per-session secret, SSE tickets (MAE-179) | APPROVE (0 C/H/M; 7 LOW, 2 INFO) → 7 fixed, 2 accepted | PASS with one note | `e318f63` |

## 2. Per-PR results

### 2.1 #123: S0 scaffolding

- **Critic** (`e3-s0-critique-2026-12-06.md`): WARN. HIGH 1: `expected_etag` defaulted to `None`, so the drift check was opt-in; fixed by a required keyword, `428 precondition_required` when `If-Match` is missing. HIGH 2: S0 tests asserted the emptiness S1–S4 fill; the asserts were dropped. LOW 10 (`_path_locks` not re-entrant) documented, not changed.
- **QA** (`e3-s0-qa-report-2026-12-06.md`): "PASS with notes." Quoted: sidebar Admin → `AFTER_CLICK_URL /admin/models`; `'https://TOKEN@host/x?token=y#f'` → `'https://host/x'`; `stamped backups: 5`, `.bak` still `'default_model: one\n'`; full suite `3278 passed, 1 skipped`. MAE-289/AC3's literal grep also matched `default_models.yaml`; the narrowed pattern lists only the warning and `security/shell_match.py:60`.

### 2.2 #124: S1 console default model

- **Critic** (`e3-s1-critique-2026-12-06.md`): WARN, all 14 fixed. HIGH 1: a corrupt catalogue made the PATCH 500; now `422 config_error`. HIGH 2: a hand edit of `console.yaml` while running was silently overwritten; now `stale: true` and `409 stale_file` unless `confirm_overwrite`. MED 8 split the shared `REFUSAL_422` literal in `tests/test_api_contract_e2.py` into per-slice sets.
- **QA** (`e3-s1-qa-report-2026-12-06.md`): "PASS." 16 AC rows observed; one clause (picker-spawned console reads the file) not observed, pytest only. Addendum re-observed both HIGH fixes on scratch consoles.

### 2.3 #125: S3 agents, sources, skills, MCP and Sync now

- **Critic** (`e3-s3-critique-2026-12-06.md`): BLOCK. CRITICAL 1 (reproduced): a checkout directory without `.git` (a half-clone) was treated as a checkout, so git walked up to an enclosing work tree; on a HOME that is a dotfiles repo, Sync now rewrote HOME's `origin` and `reset --hard` deleted an edited tracked `.zshrc`. Fixed: `_is_checkout` = `(path/".git").is_dir()`, `GIT_CEILING_DIRECTORIES` on every git call, inherited `GIT_DIR`-family variables dropped. HIGH 2: an unreachable remote on an existing checkout reported `ok`; now `failed`. All 17 findings fixed.
- **QA** (`e3-s3-qa-report-2026-12-06.md`): PASS on every observable clause; addendum (a)–(d) re-observed the CRITICAL, HIGH and log-leak fixes: `cat $H/.zshrc` → `x` / `dirty`; unreachable remote → `"state":"failed"`; console-log grep for the planted tokens `0` (was 6). QA note 3 (demo reads the real `sources.yaml`) was withdrawn: the demo reads its sandbox HOME.

### 2.4 #127: S4 usage rollups and attribution

- **Critic** (`e3-s4-critique-2026-12-06.md`): APPROVE, 5 MED and 9 LOW, all addressed. MED 2 (memo) cut a cold rollup over 200 synthetic records from 1386 ms to 230 ms. LOW 9 kept the `truncated` heuristic, documented (§5).
- **QA** (`e3-s4-qa-report-2026-12-06.md`): "PASS." "No product defects were found." F-1 (Low, test quality): after `waitForURL(<follow-up>)` the page still shows the source run's "Status: completed"; fixed in `ui/e2e/admin-usage.spec.ts` (`waitCompleted` polls `GET /api/runs/{id}`). The same pattern remains in `ui/e2e/followup.spec.ts:44` (MAE-301).

### 2.5 #126: S2 Models table, capability editing, degrade

- **Critic** (`e3-s2-critique-2026-12-06.md`): APPROVE (0 CRITICAL, 0 HIGH). "The riskiest code, the text-level YAML editor, held up under 25+ pathological inputs." M5 wired S1's PATCH to `load_checked`; M6 moved S2's row into `REFUSAL_422_S2`. L11 and L12 deferred to this close-out (recorded in the traceability v1.0.0 deviations).
- **QA** (`e3-s2-qa-report-2026-12-06.md`): "Pass with findings." F-1 (`/api/project` lacked `config_error`) fixed on the branch (`test_project_answers_with_a_pin`); F-3 (columns cut at 1600 px) fixed (Playwright "Quota cell within 1440px viewport"); F-6 not fixed (pre-existing, §5).

### 2.6 #122: S5 hub-mode investigation

- Docs only, no source change. `docs/findings/hub-mode-investigation.md` §Recommendation: "**No-go** for an in-process hub (options C and D) in Phase 4. **Go** for option A without the front door, plus option B, as small Backlog work"; MAE-300 filed. Recorded as D-10 in the design doc by this close-out.

### 2.7 #128: S6 security pass

- **Critic** (`e3-s6-critique-2026-12-07.md`): WARN, all 14 fixed. HIGH 1: the V4-03 fix introduced a quadratic regex in `masking.py` (`_SCP_IN_TEXT_RE`); fixed by cutting free text to 8,192 chars before any regex and anchoring the match start (scan V4-14). MED 2: default-deny over-redacted benign URLs (`https://github.com/@user`); narrowed (V4-15), query and fragment still dropped (MAE-305). MED 3/4: `sources.yaml` shape guard and non-destructive skip (V4-16). MED 5: report renamed to `scan-report-e3-2026-12-07.md`.
- **Evidence:** `tests/test_ui_admin_redaction.py` (29 sentinels, REST, SSE on a live socket, log), `tests/test_ui_admin_security.py` (122 cases: 401, 403, 413, chunked 413, If-Match, traversal), `tests/test_ui_masking_properties.py` (275); suite `4065 passed, 1 skipped` (#128 commit body). Scan verdict: "GO once MAE-179 (S7, in progress) and this PR are merged; MAE-166 remains a carried user action."

### 2.8 #129: S7 per-session secret and SSE tickets (MAE-179)

- **Critic** (`e3-s7-critique-2026-12-07.md`): APPROVE. "No Critical, High or Medium findings. The cookie-only replay from another 127.0.0.1 port (CS-01 / V4-13) is closed at middleware level for every `/api/*` path." All seven Lows fixed on the branch (e.g. L-1: the S6 pinned test renamed to `test_a_mutation_without_origin_needs_the_session_header` and flipped; L-2: a rejected secret is cleared and borrowed from a sibling tab; L-3: every presented ticket is spent; L-5: OpenAPI declares the `MaestroSession` header scheme); I-1 and I-2 accepted. #129 commit body: pytest `4152 passed, 1 skipped`, Vitest `470 passed`, Playwright `52 passed`.
- **QA** (`e3-s7-qa-report-2026-12-07.md`): "PASS, with one note." Cookie only → `HTTP 401 {"error":"session_mismatch",…}` on eight routes; ticket replay and a 32 s-old ticket → 401; ticket grep on the console log `0`; Playwright `51 passed`, pytest `4146 passed, 1 skipped`. N-2: closing every tab of a console leaves the next tab on "Session expired" (§5).

## 3. Exit criteria

| # | Criterion | Console | Observed artifact (quoted from the slice QA report) | Result |
|---|---|---|---|---|
| X-1a | A saved default reaches the next run's record | demo | S1 QA row 1: PATCH `status: 200 … {"default_model":"claude-haiku",…,"source":"file"…}`; row 2: `runs/01M954J1PF0CQCR3AM2D1JSKBW.yaml`: `runtime: scripted` / `model: claude-haiku`; Run detail Model "claude-haiku" | **PASS** |
| X-1b | The saved default survives restarts; `--model` wins | scratch (`--runtime scripted`) | S1 QA row 3: `version: 1` / `default_model: claude-haiku`; `.gitignore` = `*`; r2 and r3 GET `"source":"file"`; row 5: `"default_model":"claude-sonnet",…,"source":"cli"`, PATCH → 409 `pinned_by_flag`, sha256 unchanged | **PASS** with note: the picker-spawned console (MAE-290/AC2) is pytest only (S1 QA row 4) |
| X-2 | A bad config never breaks Launch, Ask or the header | scratch (no `--runtime`, `--dry-run`) | S2 QA MAE-292 row 6: `tier:"ultra"` → 422 `invalid_capability`, file sha unchanged; row 11: `/api/models` 200, 21 models, `config_error` with `file`, `line: 2`; row 13: unpinned launch → 202, record `completed`; row 14: pinned → 422 `config_error`; row 15: `grep -ci backend` on the record → 0 | **PASS** with note: QA observed `/api/project` 200 without `config_error` (F-1, PARTIAL); fixed on the branch before merge (critique F-1, `test_project_answers_with_a_pin`), not re-observed on a console |
| X-3 | Availability, quota and latency shown | scratch (seeded HOME) | S2 QA MAE-291 row 3: `"quota":{"exhausted":true,"scope":"this console since 2026-12-06T08:02:31+00:00"}`; row 4: `"82.4 tok/s"`, `"41.0 tok/s as claude-sonnet-5-5"`; row 5: `"other_latency":[{"key":"unknown","tokens_per_second":12.5}]`; row 6: Clear → `200 {"cleared":["claude-haiku"]}`, repeat `{"cleared":[]}` | **PASS** (clear observed live, not pytest only) |
| X-4 | Registry views honest and secret-free | demo | S3 QA 293-3: `demo-tracker \| stdio \| demo-tracker-mcp / flags --api-key; 1 value hidden \| TRACKER_TOKEN (value hidden)`; 293-4: `grep -c demo-secret-not-real` … `0 in all four bodies`; integration 3.13: all GET bodies and DOM `0`; S6 `test_no_planted_secret_reaches_any_e3_response_frame_or_log` incl. a failing sync | **PASS** |
| X-5 | Sync now bounded; agents reload | scratch (seeded `sources.yaml`) + pytest | S3 QA 294-1: 202 then `"state":"ok"`, `"message":"Synced; agents reloaded."`, grep count before 0, after 1; 294-1b: `unknown_agent` → after sync 202, record `.agent = "qa-newbie"`; 294-5 timeout: pytest only by plan (`TestBoundedSync`, `test_timeout_leaves_the_registry_unchanged`); demo: `"Sync now: disabled in demo" disabled=true`, POST → 409 `disabled_in_demo` | **PASS** with note: the 65 s kill is pytest only, as the plan specifies |
| X-6 | Per-milestone spend with coverage | demo | S4 QA Item 1: `Over the last 11 runs since 2026-11-24; 1 unattributed to a milestone.`; rows `default/intake-discovery`, `default/design-blueprint`, `default/execution-planning`, `Unattributed`, sums equal "an independent per-file YAML sum, line for line"; X-6 row: "design-blueprint runs 4 → 7, coverage 11 → 14"; follow-up record `milestone_id: design-blueprint` / `attributed_from: 01M9563NTTERXV2PESX45M40VP` | **PASS** |
| X-7 | Hub mode decided on paper | — | `docs/findings/hub-mode-investigation.md` on `main` (#122, `47aca54`); last section "Recommendation" states no-go with the D-5 wording; PM decision recorded as D-10 (this close-out) | **PASS** |
| X-8 | Nothing else moved | CI + integration | S4 QA 295-5: `git diff --stat main -- tests/golden/**` is empty; integration 1b vitest `454 passed`, 1c Playwright `51 passed` ×2, 5.1 openapi "NO DRIFT (byte-identical)", 5.2 `git status --porcelain ui/src/api` → `[]`; #128 `4065 passed, 1 skipped`; #129 QA `4146 passed, 1 skipped`, Playwright `51 passed` (merge commit: `4152 passed`, `52 passed`) | **PASS** |

## 4. Integration QA (`main` at `4ce85b3`, 2026-12-07)

Full record: `docs/qa/e3-integration-qa-2026-12-07.md`. Own demo console, zero tokens.

- **Defects: 0.** "No integration defects found (no 500s, no console errors, no stale-etag drift across S1/S2, no layout collision, walkthrough intact, contract in sync)."
- **Playwright:** run 1 `51 passed (40.3s)`, run 2 `51 passed (39.1s)`, no retries, no flakes.
- **Walkthrough:** steps 2.1–2.10 PASS; total console errors `{"main":0,"usage":0,"dash":0}`.
- **Cross-slice:** an S1 save updates Launch and Ask without a reload (4.1); a run updates Usage and Dashboard in place, `$2.13` → `$2.50` (4.2); a second S1 save after an S2 edit sees no drift (3.8); the four sentinel regions are intact (5.4).
- **pytest:** `1 failed, 3602 passed`: `test_real_wheel_when_built` against a stale local `dist/` wheel built before #123; a fresh `uv build` → `check_wheel: all checks passed`. Not a code defect (N-4).
- **Notes:** N-1 (an S1 save does not refetch Admin › Models, and the table marks no default; MAE-303), N-2 (demo default-model card lists models the table below marks unavailable; MAE-304), N-3 (two sentinel regions per file is by design).

## 5. Known limitations

None blocks an exit criterion.

| # | Limitation | Source | Carried to |
|---|---|---|---|
| 1 | Under a subscription login, claude-cli cost is **notional**, not billed: `cost_basis: notional`, labelled "notional (login)". A live notional record was not produced in e3 (zero-token QA); the mapping rests on the captured init frames and `tests/test_claude_cli_cost_basis.py`. | S4 QA "Unverifiable"; OQ-e3-6 | OQ-e3-6 stays open |
| 2 | The `truncated` coverage flag is a heuristic: prune leaves no trace, so at the 200-record limit the text says older runs "may not be counted". | S4 critique LOW 9 | DN-e3.6 (ledger deferred) |
| 3 | After MAE-179, closing every tab of a console leaves the next tab on "Session expired" although the cookie is valid; the operator relaunches `maestro --ui`. | S7 QA N-2; design §7.10 | documented |
| 4 | Demo default-model card lists models the Models table marks unavailable (the scripted demo serves any model, DN-e3.1). | integration N-2 | MAE-304 |
| 5 | Model picker (`/api/models`, per runtime) and Admin › Models (per model) disagree on availability, e.g. `openai-gpt4o-mini`. Pre-existing. | S2 QA F-6 | MAE-302 |
| 6 | URL masking drops query and fragment, so `?email=a@b` and `#frag@x` lose the query. | S6 critique MED 2 / scan V4-15 | MAE-305 |
| 7 | Latency writer keys by identifier, router reads by id; shown honestly in Admin › Models ("router reads the id key"). | plan §7.1, G-6 | MAE-306 |
| 8 | The session secret is readable by script in `sessionStorage` (the cookie is `HttpOnly`), so an XSS could exfiltrate it; accepted because the AC mandates `sessionStorage` and the CSP allows no inline script. | S7 critique I-2 (accepted) | design §7.10 |

## 6. Not run

- **Live check (plan §6.3, ≤ $3.00):** not run in e3; every QA pass was zero-token by instruction. The claude-cli `notional` basis, `reported`, `estimated` and `mixed` are covered by pytest only (S4 QA "Unverifiable").
- **Sync now live:** not run against the operator's HOME by design (plan §6.3).

## 7. Follow-ups filed

MAE-301 (`followup.spec.ts:44` wait), MAE-302 (one availability source of truth, F-6), MAE-303 (Models table marks the default and refetches after an S1 save, N-1), MAE-304 (default-model card and unavailable models in demo, N-2), MAE-305 (URL masking keeps non-credential query, V4-15), MAE-306 (latency keys match the catalogue id, G-6). Deferred from the plan: MAE-299 (per-agent pins), MAE-300 (picker polish).
