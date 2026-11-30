# e1 Console MVP Build Plan

- **Date:** 2026-11-30
- **Status:** Slices A, B and C Done (#41-#57); QA closed out at `76781cf` (`docs/qa/e1-console-mvp-test-report.md`)
- **Epic / milestone:** `e1-console-mvp` / `build-planning` (playbook prompt `build-001`; the matrix is `build-002`)
- **Baseline:** `main` at `8264f0e` (Phase 0 complete: MAE-110..116, MAE-130/131 Phase 0 parts; QA in `docs/qa/e0-backend-seams-test-report.md`, scan in `docs/security/scan-report-2026-11-30.md`)
- **Related:** `docs/ui-operator-console-design-2026-11-26.md` (design v0.3.4; §6-§13, Appendices A-C), `docs/build-plan-operator-console-2026-11-27.md` (§6 e1 milestones and story rows), `docs/traceability-e1-console-mvp.md` (build-002), `docs/prototypes/operator-console-preview.html` (visual-fidelity target), `docs/playbooks/internal-engineering.yaml`, `docs/maestro-user-stories.csv`

---

## 1. Context and objective

Phase 0 delivered the seams the console needs: `TurnService.run(req, state)` (`src/open_maestro/turns/service.py:184`), the `OperatorIO` protocol with `HeadlessIO` (`turns/io.py`), the stream-to-bus bridge, `run_id` tagging (`events/context.py`), run records (`turns/records.py`), the cross-surface `RunLock` (`turns/lock.py`), side-effect-free milestone reads (`MilestoneStore.load(create_if_missing=False)`, `milestones/store.py:115`) and the scripted runtime (`runtime/scripted.py`). e1 builds the local console on top of them: a FastAPI app served in-process by `maestro --ui`, and a React/Vite SPA shipped in the wheel behind a `[ui]` extra.

**Objective.** Sequence MAE-117..131 (plus MAE-162 and MAE-164, and the carried security stories MAE-167 and MAE-168) into three independently mergeable slices, name every file, endpoint and test, and surface the decisions that the PM must take to the user before implementation starts.

**Non-goals for e1** (design §2, §11): Gates & review, artifact diff, todos/notes (e2); Admin, usage rollups, hub mode (e3); hosting, non-loopback binding, multiple users (Phase 4).

### 1.1 e1 exit criteria

Design §11, Phase 1 row, verbatim: *"Operator completes intake→blueprint without a terminal; demo steps 1-7 and 10 on the scripted runtime; Playwright smoke test; SPA < 3 MB in wheel"*. Each clause, plus the e1 milestone rows of the programme build plan (§6.1), is made checkable below.

| # | Criterion | Check (evidence attached to `docs/qa/e1-console-mvp-test-report.md`) |
|---|---|---|
| X-1 | Operator completes intake→blueprint without a terminal | UAT (qa-003): in a fresh, uninitialised real project, `maestro --ui` → Initialize → Launch each intake-discovery, execution-planning and design-blueprint prompt → answer Inbox questions → mark each milestone complete. The terminal is touched only to type `maestro --ui`. Recorded in `docs/qa/e1-console-mvp-uat-playbook.md` with run ids. |
| X-2 | Demo steps 1-7 and 10 on the scripted runtime | `ui/e2e/demo-walkthrough.spec.ts` passes against `maestro --ui --demo --no-browser --ui-port 0`; one `test()` per step, named `step 01 ...` to `step 10 ...` (8-9 `test.skip` with reason "Phase 2"). |
| X-3 | Playwright smoke test | `ui/e2e/smoke.spec.ts` (boot, auth handoff, every v1 route renders, no console errors) is green in the CI `ui` job on every PR. |
| X-4 | SPA < 3 MB in wheel | `scripts/check_wheel.py dist/*.whl --max-spa-bytes 3145728` exits 0 in the CI `package` job; it also asserts `open_maestro/ui/static/index.html` is present (MAE-131 AC). |
| X-5 | Without `[ui]`, `maestro --ui` prints an install hint and exits 1 | CI `package` job: a fresh venv with the bare wheel runs `maestro --ui; test $? -eq 1` and greps the hint `pip install 'open-maestro[ui]'`; `maestro --version` and `maestro --list-runtimes` exit 0 (MAE-117, MAE-131 ACs). |
| X-6 | The wheel installs with and without `[ui]` | Same CI job: `pip install dist/*.whl` and `pip install "dist/*.whl[ui]"` in two venvs; `python -c "import open_maestro.ui.app"` succeeds only in the second. |
| X-7 | A Node-free install path is confirmed (programme plan §6.1 row 4) | The existing `test` job (`uv sync --all-extras`, no Node on the runner path it uses) runs every `tests/test_ui_*.py` and `maestro --ui --no-browser --ui-port 0` serves the instructive fallback page (`tests/test_ui_app.py::test_fallback_page_when_spa_missing`). |
| X-8 | REPL unchanged | `tests/test_interactive_golden.py` green and byte-identical goldens (`git log -- tests/golden/` shows no e1 commit). |
| X-9 | No secret reaches disk or the browser (design R-3, scan S-04) | `tests/test_redaction.py` and `tests/test_ui_sse.py::test_sse_redacts_secrets` feed a fake `sk-ant-` key through tool input, tool result and `runtime.text`; it appears in no file under `.open-maestro/runs/` and in no SSE frame. `GET /config.yaml` and `GET /api/../.open-maestro/config.yaml` return 404. |

## 2. Decisions needed from the PM / user

**All DN-1..DN-15 decided 2026-11-30 (owner: user via PM).** DN-6 overrides the recommendation (`sse-starlette`). Slice A and Slice B groundwork start in parallel (2026-11-30).

Each row has a recommendation and, since 2026-11-30, a recorded decision. Rows 1-10 are the questions raised at kickoff; rows 11-15 surfaced while reading the Phase 0 code. Items marked **§15** change plan-of-record or locked design text and need a design change-history entry when accepted.

| # | Decision | Recommendation | Why | Status |
|---|---|---|---|---|
| DN-1 | Node version pin | **Node 24 LTS**: `ui/.nvmrc` = `24`, `package.json` `"engines": {"node": ">=24 <27"}`; CI uses `actions/setup-node` with `node-version-file: ui/.nvmrc`. Re-check the Node release schedule at impl-000. | Node 22 leaves maintenance in April 2027, inside Phase 2/3. Node 24 is supported until April 2028 and is mature for Vite, Vitest and Playwright. Only UI contributors and CI need Node (§5.4). | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-2 | Package manager | **npm** with a committed `ui/package-lock.json`; CI runs `npm ci`; `setup-node` `cache: npm`, `cache-dependency-path: ui/package-lock.json`. | `npm ci` is as deterministic as `pnpm install --frozen-lockfile` (it fails on lock drift). npm ships with Node, so there is no corepack or `pnpm/action-setup` step, and `setup-node` caches it natively. pnpm's wins (disk, speed, strict hoisting) matter for monorepos, not one SPA with about 25 direct dependencies. Python-first contributors meet one tool fewer. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-3 | Is the built SPA committed? | **No.** Build output goes to `src/open_maestro/ui/static/` (git-ignored). CI runs `scripts/build_ui.sh` before `uv build`. Hatch includes the ignored files through `artifacts` (not `force-include`, which fails the build when the directory is missing). A small hatch build hook **checks but never runs Node**: it fails the build only when `OPEN_MAESTRO_REQUIRE_SPA=1` (set in the release job) and `index.html` is missing. With no build, the server answers `/` with an instructive fallback page generated in Python, so no `.gitkeep` or placeholder file is committed. | Committing build output bloats history and causes merge conflicts. Running Node inside the hook would make every `pip install` from an sdist need Node, against design §10. `artifacts` applies to the sdist too, so a release sdist builds a complete wheel without Node. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-4 | React 18 vs 19 | **React 19** (§15: design §8 says React 18). | New code with no legacy; TanStack Query v5, react-router v7, Vitest and Testing Library support 19. React 18 receives no new features. Falling back to 18 costs nothing if the user prefers the design text. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended; design §8 updated (v0.4). |
| DN-5 | TanStack Query + Zustand vs simpler | **Keep both, as designed** (§8). Query owns REST caching and invalidation; one Zustand store (`ui/src/state/live.ts`) owns the live slice (active run, log lines per run, pending interactions). | The `EventSource` handler lives outside React and must update state and invalidate queries; Zustand's `getState()` and Query's `queryClient.invalidateQueries` do exactly that. Together they add about 15 KB gzipped against a 3 MB budget. A hand-rolled context plus reducer saves little and loses devtools. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-6 | `sse-starlette` vs hand-rolled SSE | **Hand-rolled** `StreamingResponse` in `src/open_maestro/ui/sse.py` (about 80 lines) (§15: design §7.2 is a locked section and lists `sse-starlette` in the `[ui]` extra). If the user does not want to touch a locked section, use `sse-starlette` pinned `>=2.1,<3`. | The frame format is three lines; the hard parts (ring buffer, `Last-Event-ID` replay, heartbeat, disconnect) are ours either way. `sse-starlette` adds a global shutdown flag and hooks uvicorn's exit handling, which complicates the in-process server (DN-7). One fewer dependency in the extra. | **DECIDED** 2026-11-30, owner: user via PM. **Overrides the recommendation:** use `sse-starlette` (`>=2.1,<3`), not a hand-rolled `StreamingResponse`; `sse-starlette` stays in the `[ui]` extra, so design §7.2 is unchanged. Test shutdown against DN-7 (`timeout_graceful_shutdown=3`). |
| DN-7 | uvicorn in-process on Maestro's loop | **Confirmed feasible.** `main()` is `asyncio.run(main_async())` (`cli.py:976-977`), and `--mcp-serve` already awaits a long-lived server inside that loop (`await _mcp_server.run_stdio_async()`, `cli.py:635`). `--ui` does the same with `await uvicorn.Server(config).serve(sockets=[sock])`, never `uvicorn.run()` (which calls `asyncio.run` again and raises). Bind the socket ourselves (`127.0.0.1`, port or 0) so the real port is known before the browser opens and before `ui-servers.yaml` is written. Config: `access_log=False`, `log_level="warning"`, `lifespan="on"`, `timeout_graceful_shutdown=3` (open SSE streams otherwise hold shutdown). | Same loop means `TurnService`, the bus and the SSE feed share one thread with no locking. Cost: any blocking call in the turn path stalls HTTP and SSE (source sync and memory init run before `serve()`; R-7 already says memory must not block). | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-8 | Where `maestro --ui` lives in `cli.py` | **Mode flags, no subcommand**: `--ui`, `--ui-port`, `--ui-host` (loopback only), `--no-browser`, `--demo`, added to `_build_parser()` (`cli.py:80`) and dispatched in `main_async` before `if args.interactive:` (`cli.py:690`). `--demo` and `--no-browser` without `--ui` are argument errors. | The CLI is flags-only (69 `add_argument` calls, no subparsers) and design §7.2, a locked section, names flags. A subcommand would be the CLI's first and would need its own design change. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-9 | How UI tests run in CI | **One new `ui` job** in `.github/workflows/ci.yml` (ubuntu-latest, Python 3.12, Node per DN-1): `npm ci` → `npm run typecheck` → `npm run lint` → `npm test` (Vitest) → `npm run build` → `uv sync --extra ui --extra dev` → `npx playwright install --with-deps chromium` → `npm run e2e` (headless Chromium, `retries: 1` on CI, `trace: on-first-retry`) → `actions/upload-artifact` of `ui/playwright-report/` and `ui/test-results/` `if: always()`, retention 7 days. **One new `package` job** (needs `ui`): build the SPA, `uv build`, `scripts/check_wheel.py`, bare and `[ui]` installs (X-4..X-6). The existing `test` job is unchanged and keeps proving the Node-free path. No path filters: both jobs run on every PR so they can be required checks. | Chromium only keeps the job near 4 minutes; Firefox/WebKit add nothing for a loopback-only operator tool. Traces on failure make SSE timing flakes diagnosable. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-10 | Demo fixture location and size | **`src/open_maestro/ui/demo/`**: `fixture-project/` (about 25 files, under 150 KB), `script.yaml`, `projects.yaml` (picker seed). The fixture's state directory is stored as `fixture-project/dot-open-maestro/` and renamed to `.open-maestro/` when copied to the temp directory. | It must ship in the wheel (`maestro --ui --demo` runs from an install), so it lives in the package, not in the top-level `ui/` Vite project (the programme plan's "`ui/demo/fixture-project/`" is read as this path). The root `.gitignore` ignores `.open-maestro/`, `data/` and `dist/` at any depth, and hatch honours `.gitignore`, so a literal `.open-maestro/` in the fixture would be neither committed nor packaged. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-11 | Multi-turn demo replay | **Add optional turn ids to the script** (`ScriptTurn.id`) and a `turn_id=` argument to `ScriptedRuntime`; demo mode passes a `runtime_factory` that picks the turn from the request (`design-001` → `design`, a synthesized rulings follow-up → `rulings`, free-form Ask → `ask`). | `TurnService` builds a new runtime every turn (`service.py:394`), so the scripted runtime's in-memory cursor restarts at turn 0 each time: the step 7 follow-up would replay the kickoff questions forever. Selecting by id is deterministic and independent of the order in which the presenter clicks. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-12 | MAE-124 dry run vs run records | **Keep writing a run record for dry runs** and amend the AC to "no session, prompt history or result artifact is saved" (CSV edit). | Phase 0 writes a record for every turn, dry runs included (QA report §2 re-check), and the golden test pins the REPL's records. Skipping records only for the UI would split one rule into two. If the user wants none, `TurnService` needs a `record=False` path (S). | **DECIDED** 2026-11-30, owner: user via PM. Accepted; MAE-124 AC amended (`dry_run: true` record, no session, no model call). |
| DN-13 | MAE-164 `headless` surface | **Add `"headless"` to `TurnRequest.surface` and `records.Surface`, default `TurnRequest.surface` to `"headless"`, and make the REPL pass `surface="repl"` explicitly** (§15: Appendix B enum). The UI passes `"ui"`. | The AC wants headless turns recorded as `headless` or `ui`, never `repl`. Today the literal is `repl | ui | cli` (`turns/models.py:80`) and the REPL relies on the default. The golden asserts `surface == "repl"`, which the explicit argument keeps true. | **DECIDED** 2026-11-30, owner: user via PM. Accepted; MAE-164 AC amended (`repl|cli|ui|headless`, default `headless`); design v0.4 §15. |
| DN-14 | Blocker mutation endpoints | **Ship `POST`/`DELETE` blocker endpoints in Slice C** as thin wraps of `mutations.add_blocker` / `resolve_blocker`; the blocker management UI stays in MAE-135 (e2). | Demo step 3 shows a blocker and the board is the natural place to raise one; the API is about 40 lines plus tests. If the user prefers strict phase scope, drop them; nothing in e1 depends on them. | **DECIDED** 2026-11-30, owner: user via PM. Accepted as recommended. |
| DN-15 | Registry writes from the REPL | **The REPL and one-shot CLI also upsert `~/.open-maestro/projects.yaml`** (best effort, silent on error). | MAE-119's AC says "two projects have been opened with maestro", not "with the console". The golden does not snapshot `HOME`, so REPL output is unchanged. | **DECIDED** 2026-11-30, owner: user via PM. Accepted; MAE-119 AC amended; design v0.4 §15. |

## 3. Slices

Sizes: **S** ≈ 1 day or under 300 changed lines; **M** ≈ 2-3 days; **L** ≈ 4-6 days. Delivery rule (programme plan §4): one story per branch `feat/MAE-nnn-<slug>`, one PR, squash-merge; CI and code-critic on every PR; impl-005 scans the auth surface before e1 closes. Before any PR that changes Phase 0 code, add or extend a characterization test first and keep the golden byte-identical.

```mermaid
flowchart LR
  subgraph A["Slice A: Serve something"]
    A1[A1 MAE-131 skeleton] --> A2[A2 MAE-117 launcher] --> A3[A3 MAE-118 auth]
    A3 --> A5[A5 MAE-119 registry]
    A4[A4 MAE-168 gitignore] --> A6[A6 MAE-120 init + reads]
    A3 --> A6 --> A7[A7 MAE-121 dashboard p1]
  end
  subgraph B["Slice B: Run a turn"]
    B1[B1 bootstrap.py] --> B5
    B2[B2 run_id inject + MAE-164] --> B5
    B3[B3 MAE-167 redactor] --> B4[B4 MAE-125 SSE]
    B4 --> B5[B5 RunManager + MAE-126]
    B5 --> B6[B6 MAE-123 Launch] --> B8[B8 MAE-127 Inbox]
    B5 --> B7[B7 MAE-129 Runs]
    B5 --> B9[B9 MAE-128 WebIO]
    B6 --> B10[B10 MAE-124 Ask]
    B8 --> B11[B11 MAE-121 dashboard p2]
    B12[B12 MAE-162 CLI records]
  end
  subgraph C["Slice C: Milestones + demo"]
    C1[C1 MAE-122 board] --> C3
    C2[C2 MAE-130 demo] --> C3[C3 Playwright walkthrough] --> C4[C4 MAE-131 size gate]
  end
  A3 --> B5
  A7 --> C1
  B11 --> C3
```

**Parallel tracks.** B1, B2, B3 and B12 touch only Phase 0 backend code and can start alongside Slice A. Frontend work (impl-002, `web-ui-engineer`) runs one PR behind its backend endpoint, always against generated types (§5.3). C2's fixture and script (build-003) can be authored during Slice B.

### 3.1 Slice A: "Serve something" (size **L**)

**Goal.** `maestro --ui` opens an authenticated console on a real project and shows its milestone KPIs; an uninitialised project offers Initialize; without the SPA build, an instructive page appears instead of a 500.

**Stories.** MAE-117, MAE-118, MAE-119, MAE-120, MAE-121 (part 1: milestone KPIs), MAE-131 (packaging part), and the carried security story MAE-168.

| PR | Story | Size | Files (create **C** / modify **M**) | Endpoints | Tests |
|---|---|---|---|---|---|
| A1 | MAE-131 (skeleton); **Done** (#45) | M | **M** `pyproject.toml` (`ui = ["fastapi>=0.115", "uvicorn>=0.30"]`; hatch `artifacts`, `[tool.hatch.build.hooks.custom]`), `uv.lock` (regenerate, MAE-142 rule), `.gitignore` (`/src/open_maestro/ui/static/`), `.github/workflows/ci.yml` (`ui` job: build + Vitest; `package` job); **C** `hatch_build.py` (guard hook, DN-3), `scripts/build_ui.sh`, `scripts/check_wheel.py`, `src/open_maestro/ui/__init__.py` (no FastAPI import), `src/open_maestro/ui/app.py` (`create_app(project_root, settings)`, static mount, SPA history fallback, Python-generated fallback page), `ui/` Vite scaffold (`package.json`, `package-lock.json`, `.nvmrc`, `vite.config.ts`, `tsconfig.json`, `index.html`, `src/main.tsx`, `src/App.tsx`) | `GET /` and `/assets/*` (static) | `tests/test_ui_app.py` (fallback page 200 with build hint; SPA `index.html` served when present; unknown `/api/*` → JSON 404 not the SPA), `tests/test_check_wheel.py` (the size and presence checker against a synthetic wheel) |
| A2 | MAE-117; **Done** (#45) | M | **M** `src/open_maestro/cli.py` (flags per DN-8; `--ui` branch with the `ImportError` → install hint → `return 1`); **C** `src/open_maestro/ui/launch.py` (`async serve_ui(args)`: loopback check, pre-bound socket, `uvicorn.Server.serve`, `webbrowser.open(f"http://127.0.0.1:{port}/#t={token}")` unless `--no-browser`, machine-readable first stdout line `Maestro console: <url>`, `~/.open-maestro/ui-servers.yaml` upsert and removal on exit), `src/open_maestro/ui/settings.py` (`UISettings`: root, port, token, demo) | — | `tests/test_ui_cli.py` (non-loopback `--ui-host 0.0.0.0` refused with exit 2; `--ui-port 0` yields a free port recorded in `ui-servers.yaml`; browser URL carries `#t=` and host `127.0.0.1` (patched `webbrowser.open`); with `fastapi` hidden via `sys.modules`, `--ui` prints the hint and returns 1; `--demo` without `--ui` is an argparse error) |
| A3 | MAE-118; **Done** (#45) | M | **C** `src/open_maestro/ui/auth.py` (token compare with `secrets.compare_digest`; cookie `om_session_<port>`, `HttpOnly; SameSite=Strict; Path=/`; Host allow-list `127.0.0.1:<port>`, `localhost:<port>`, `[::1]:<port>`; Origin check on non-GET; no CORS middleware), `ui/src/api/client.ts` (fragment → `POST /api/auth` → `history.replaceState` to drop the fragment) | `POST /api/auth` | `tests/test_ui_auth.py` (no cookie → 401 on every `/api/*`; wrong token → 401; foreign Host → 403; POST with `Origin: http://evil.test` → 403; GET without Origin allowed; cookie name is per port; token never appears in captured logs; `/config.yaml`, `/.open-maestro/config.yaml` and path-traversal variants → 404) |
| A4 | MAE-168 (carried, scan S-05); **Done** (#41) | S | **C** `src/open_maestro/project_state.py` (`ensure_state_dir(root)` writes `.open-maestro/.gitignore` = `*` once); **M** callers that create `.open-maestro/`: `milestones/store.py` (`save`), `turns/records.py` (`RunRecordStore._write`/`append_event`), `turns/lock.py` (`acquire`), `awaiting_input.py` (`write`), `milestones/prompt_history.py` (`save`), `turns/flows.py` (`_save_prompt_inputs`); `turns/lock.py` `pid_alive` treats `OverflowError`/`ValueError` as stale (L-01) | — | `tests/test_project_state_gitignore.py` (first write creates the ignore file; `git status --porcelain` in a temp repo shows nothing under `.open-maestro/`; root `.gitignore` untouched), `tests/test_run_lock.py` (extend: huge pid reclaimed) |
| A5 | MAE-119 (library #41, routes #47; `LiveServers`/`spawn_console` landed as `ui/consoles.py`); **Done** (#41, #47, screen #49) | M | **C** `src/open_maestro/ui/registry.py` (pure Python, no FastAPI: `ProjectRegistry` over `~/.open-maestro/projects.yaml`, atomic write; `LiveServers` over `ui-servers.yaml` with dead-pid pruning; `spawn_console(path)` runs `maestro --ui --no-browser --ui-port 0` with `cwd=path` and the new token in env `OPEN_MAESTRO_UI_TOKEN`, never argv), `src/open_maestro/ui/routes/projects.py`; **M** `src/open_maestro/interactive.py` and `cli.py` one-shot path (best-effort registry upsert, DN-15); **C** `ui/src/screens/Projects.tsx` | `GET /api/projects`, `POST /api/projects/{id}/open` | `tests/test_ui_registry.py` (upsert idempotent; two opened projects listed with `overall_completion` read via `load(create_if_missing=False)`, uninitialised → `null`; live server reused from `ui-servers.yaml`; dead pid pruned; spawn invoked with `cwd` and no token in argv, `subprocess.Popen` patched), `ui/src/screens/Projects.test.tsx` |
| A6 | MAE-120 + reads (library #41, routes #47; reads #45; second init answers 200 `already_initialized: true`, not 409); **Done** (#41, #45, #47, screen #49) | S | **C** `src/open_maestro/ui/routes/project.py`, `src/open_maestro/ui/routes/milestones.py` (GET only in this PR; `ETag` from `st_mtime_ns`); **C** `ui/src/screens/InitializeProject.tsx` | `GET /api/project`, `POST /api/project/init`, `GET /api/milestones` | `tests/test_ui_api.py` (GET milestones on an empty project → `404 {"error":"not_initialized"}` and the directory stays empty; init creates the 8-milestone plan and `.open-maestro/.gitignore`; second init → 409 `already_initialized`) |
| A7 | MAE-121 (part 1); **Done** (#44) | M | **C** `ui/src/ds/` (tokens and the design-system set, §5.1), `ui/src/layout/Shell.tsx` (Sidebar 200 px, PageHeader, lock pill placeholder), `ui/src/screens/Dashboard.tsx` (overall %, current and next milestone, active blockers from `summary`), `ui/src/api/schema.d.ts` (generated) | (uses A6) | `ui/src/screens/Dashboard.test.tsx` (KPIs equal a fixture `summary`), `ui/src/ds/*.test.tsx` (StatusBadge maps the five statuses; CountBadge lit state), `tests/test_ui_api.py::test_milestones_summary_matches_plan` |

**Demo steps covered (§9).** 1 (Projects picker), 2 (Dashboard, milestone KPIs only; Inbox count and cost arrive in B11).

**Exit check.** In a scratch project: `maestro --ui` opens the browser on the Dashboard; in a second terminal, `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:<port>/api/milestones` prints `401`; with `ui/` unbuilt, `/` shows the fallback page; `uv run pytest -q` and the golden are green.

**Risks.** Cookie collisions between consoles on different ports (cookies ignore ports): per-port cookie names. Spawned child consoles outliving the parent: the child is independent by design (one project per process); `ui-servers.yaml` pruning handles dead ones. Windows `webbrowser`/signal differences: out of CI scope; manual check only.

### 3.2 Slice B: "Run a turn" (size **L**, the largest)

**Goal.** From the browser, launch a playbook prompt with remembered inputs, watch the live log, cancel, answer kickoff questions and mid-turn interactions, and browse runs, all through `TurnService` with run records marked `surface: ui`.

**Stories.** MAE-121 (part 2), MAE-123, MAE-124, MAE-125, MAE-126, MAE-127, MAE-128, MAE-129, MAE-162, MAE-164, and the carried security story MAE-167.

| PR | Story | Size | Files | Endpoints | Tests |
|---|---|---|---|---|---|
| B1 | enabler (design §7.1); **Done** (#53: as `src/open_maestro/ui/bootstrap.py` `ConsoleContext`/`build_console_context`; `interactive.py` untouched so the REPL golden cannot move; tests in `tests/test_ui_bootstrap.py`) | M | **C** `src/open_maestro/bootstrap.py` (`async build_turn_service(args, *, project_root, io, renderer, runtime_factory, skip_sync)` returning the registry, session store, memory, search, budget, bus and `TurnService`; logic moved from `interactive.py:1332-1407`); **M** `src/open_maestro/interactive.py` (calls it) | — | `tests/test_bootstrap.py` (no agents → error result; `--no-memory` → `memory is None`; the `TurnService` gets the given `io`); golden unchanged |
| B2 | Phase 0 touch-ups + MAE-164; **Done** (MAE-164 #43; `run(..., run_id=, on_started=)` #53) | S | **M** `src/open_maestro/turns/service.py` (`run(req, state, *, run_id: str \| None = None)`, defaulting to `new_run_id()`), `turns/models.py` and `turns/records.py` (DN-13 `headless`), `interactive.py` (explicit `surface="repl"`) | — | `tests/test_turn_service.py` (extend: given `run_id` is used for the record and the contextvar; HeadlessIO turn with default surface → record `surface: headless`; `surface="ui"` → `ui`), `tests/test_run_records.py` (extend) |
| B3 | MAE-167 (carried, scan S-04); **Done** (#42) | S-M | **C** `src/open_maestro/events/redact.py` (`redact_text`, `redact_payload`: `api_key`/`token`/`authorization` keys, `sk-…`, `ghp_…`, `AKIA…`, PEM blocks, `KEY=value` env lines; truncates `input_summary` to 100 chars); **M** `turns/records.py` (`append_event`, `.md`, `prompt` through the redactor) | — | `tests/test_redaction.py` (stream-json fixtures with a fake key; nothing under `.open-maestro/runs/` contains it) |
| B4 | MAE-125; **Done** (backend #53; frontend #51; frames are flat `{seq, run_id, ts, event, …payload}`, plus `run_seq` on run-tagged frames) | M | **C** `src/open_maestro/ui/sse.py` (`EventFeed`: `on("*")` subscriber, ring buffer of 2,000 `{seq, run_id, ts, type, payload}` frames, redaction via B3, normalises scripted `tool_input` into `input_summary`; `stream(since)` async generator with 15 s heartbeat comments and disconnect detection), `ui/src/events.ts` (`useEventStream`), `ui/src/state/live.ts`, `ui/src/components/LogStream.tsx` | `GET /api/events?since=` | `tests/test_ui_sse.py` (generator-level: ordering, replay from `since` and from `Last-Event-ID` with no gap or duplicate, buffer overflow sends a `reset` event, heartbeat; one real-socket test with uvicorn on port 0 and `httpx` streaming: emit→receive under 1 s, redaction), `ui/src/events.test.ts` (reconnect resumes from the last id; `run.completed` invalidates queries) |
| B5 | MAE-126 + RunManager (MAE-123/129 backend); **Done** (#53; one 409 code `run_in_progress` with `holder` for both own-run and foreign-lock refusals) | M | **C** `src/open_maestro/ui/runs.py` (`RunManager`: one `ConversationState` per process; `start(req)` pre-checks `RunLock` for a live holder (409 `run_locked`) and its own task (409 `run_active`), creates the run id, spawns `asyncio.create_task(service.run(req, state, run_id=rid))`, emits `run.started`/`run.completed`; depth-1 follow-up queue; `cancel(id)` → `task.cancel()`; lifespan shutdown cancels and awaits), `src/open_maestro/ui/routes/runs.py` | `POST /api/runs`, `GET /api/runs`, `GET /api/runs/{id}`, `GET /api/runs/{id}/events`, `POST /api/runs/{id}/cancel` | `tests/test_ui_runs.py` (202 with a 26-char ULID; second POST → 409 `run_active`; foreign live `run.lock` → 409 `run_locked` and no record; `permission_mode` other than `auto` → 422; cancel mid-script → record `cancelled`, lock released; cancel with no active run → 409; record `surface: ui`; bad run id → 404, uses `RunRecordStore.path` validation from S-02) |
| B6 | MAE-123; **Done** (backend #53; frontend #51; `GET /api/prompts?milestone=` takes `<milestone>` or `<epic>/<milestone>`; `prompt_history.save` atomicity left as is) | M | **C** `src/open_maestro/ui/routes/prompts.py`; **M** `src/open_maestro/milestones/commands.py` (new `list_milestone_prompts(project_path, epic_id, milestone_id, history)` returning every prompt with `prerequisites_met` and `after`; the existing `/next` helper is unchanged), `turns/flows.py` (`_save_prompt_inputs` atomic temp-file + rename, re-read and merge per prompt id: R-2), `milestones/prompt_history.py` (`save` atomic: R-2); **C** `ui/src/screens/Launch.tsx`, `ui/src/components/PromptCard.tsx`, `ui/src/components/LaunchConfirm.tsx` (agent, model, runtime, inputs, permission mode shown read-only as `auto`: D-6) | `GET /api/prompts?epic=&milestone=` | `tests/test_ui_prompts.py` (history per prompt; unmet `after` listed with its prerequisite; remembered answers pre-filled; POST runs saves new answers to `prompt_inputs.yaml`; concurrent REPL write merged, not lost; a prompt with `agent_hint` produces a record whose `agent` is the hint), `tests/test_playbook.py` (extend for `list_milestone_prompts`), `ui/src/screens/Launch.test.tsx` |
| B7 | MAE-129; **Done** (backend #53; screens #51) | M | **C** `ui/src/screens/Runs.tsx`, `ui/src/screens/RunDetail.tsx` (prompt, result from `<id>.md`, LogStream from `/events` for finished runs and SSE for live ones, permission denials, tokens, cost, Cancel) | (B5) | `tests/test_ui_runs.py::test_lists_repl_and_ui_runs` (records of both surfaces listed with status, model, cost), `ui/src/screens/RunDetail.test.tsx` (denials rendered) |
| B8 | MAE-127; **Done** (backend #53, tests in `tests/test_ui_awaiting.py`; screens #51) | M | **C** `src/open_maestro/ui/routes/awaiting.py` (GET via `awaiting_input.load`; POST checks `batch_id == created_at`, maps `"DEFER"` → `awaiting_input.DEFER`, `format_answers_message`, `clear`, queues `TurnRequest(text=msg, synthesized=True, surface="ui")` in the same `ConversationState`), `ui/src/screens/Inbox.tsx`, `ui/src/components/InteractionCard.tsx` | `GET /api/awaiting-input`, `POST /api/awaiting-input` | `tests/test_ui_api.py` (scripted turn writes the marker → GET returns 1 batch and `run.completed` carries `awaiting`; POST clears the marker and starts a follow-up with the same `session_id`; deferred question formatted as `DECLINED to rule`; stale `batch_id` → 409), `ui/src/screens/Inbox.test.tsx` (badge count) |
| B9 | MAE-128; **Done** (#53: as `ui/webio.py`, tests in `tests/test_ui_interactions.py`; timeout and decline end the turn `cancelled` via Esc; notify event `notice`) | M | **C** `src/open_maestro/ui/interactions.py` (`WebIO`: `confirm/select/checkbox/text` create a `PendingInteraction`, emit `interaction.requested`, await a Future resolved by the API, 30-minute timeout → `OperatorCancelled`; `rulings` returns `None` so the run finishes as `awaiting_input` and the Inbox owns rulings; `notify` emits `run.notice`; clone/org choices (`__clone__*`, `__org__`) removed, as `gh` cloning is disabled in v1), `src/open_maestro/ui/routes/interactions.py` | `GET /api/interactions`, `POST /api/interactions/{id}` | `tests/test_ui_webio.py` (escalation confirm card appears via `interaction.requested`; decline → outcome `Escalation cancelled.` with no traceback and record `cancelled`; timeout cancels; resolving twice → 409; clone choices filtered) |
| B10 | MAE-124; **Done** (backend #53; models from the capability registry; screen #51) | S-M | **C** `src/open_maestro/ui/routes/catalog.py` (`GET /api/agents` from the registry, `GET /api/models` from `config/default_models.yaml` plus user override), `ui/src/screens/Ask.tsx` | `GET /api/agents`, `GET /api/models` | `tests/test_ui_runs.py::test_ask_toggles_reach_turn_request` (agent, model, chain, swarm, dry_run reach `TurnRequest`; dry run returns the plan and saves no session or prompt history, see DN-12), `ui/src/screens/Ask.test.tsx` |
| B11 | MAE-121 (part 2); **Done** (#51) | S | **M** `ui/src/screens/Dashboard.tsx` (Inbox count, run cost rollup from `GET /api/runs`, live-run card, header lock pill) | (B5, B8) | `tests/test_ui_api.py::test_dashboard_figures_match_records`, `ui/src/screens/Dashboard.test.tsx` (extend) |
| B12 | MAE-162; **Done** (#46) | S | **M** `src/open_maestro/cli.py` one-shot path (`cli.py:960`): set the `run_id` contextvar with the id it already passes to `RunLock`, wrap `ProjectManager.handle` in `RunRecorder` with `surface="cli"`; no move to `TurnService` | — | `tests/test_cli_run_records.py` (one-shot run → record `surface: cli`, events in `<id>.ndjson` carry the run id); golden unchanged |

**Demo steps covered.** 4 (Launch confirm sheet), 5 (live log), 6 (Inbox badge), 7 (rule and defer, follow-up in the same session), all verified at API level with the scripted runtime here and end to end in C3.

**Exit check.** `tests/test_ui_runs.py`, `test_ui_sse.py`, `test_ui_webio.py` and `test_ui_prompts.py` green; manual run on a real project with claude-cli: a launched prompt streams tool events, Cancel terminates the child (R-1 evidence for claude-cli), and a REPL in a second terminal is refused while the UI run holds `run.lock`.

**Risks.** R-1 (cancel on `kimi-acp`/`openai-sdk`): MAE-126 records a manual check per runtime in the QA report; partial artifacts appear in the record's `artifact_warning`. SSE drops (design §11 main risk): replay tests plus the `reset` event when a client falls behind the buffer. Event-loop stalls from blocking calls in the turn path: B5 logs slow callbacks in debug mode (`loop.slow_callback_duration`). Headless permission denials (D-6): shown on Run detail, never prompted.

### 3.3 Slice C: "Milestones + demo" (size **M**)

**Goal.** The milestone board with drift-safe status changes, the token-free demo, and the automated walkthrough that proves the exit criteria.

**Stories.** MAE-122, MAE-130 (demo part), MAE-131 (size gate), Playwright e2e.

| PR | Story | Size | Files | Endpoints | Tests |
|---|---|---|---|---|---|
| C1 | MAE-122; **Done** (#50; board #44) | M | **M** `src/open_maestro/ui/routes/milestones.py` (`PATCH` requires `If-Match` with the GET `ETag`; opens a `MutationSession`, compares the ETag with the session's baseline mtime before mutating → 409 `drift`; maps `DriftError` → 409, `UnknownRefError` → 404/422, `NoPlanError` → 404; blocker endpoints per DN-14); **C** `ui/src/screens/Milestones.tsx`, `ui/src/components/MilestoneColumn.tsx` | `PATCH /api/milestones/{epic}/{ms}`, `POST /api/milestones/{epic}/{ms}/blockers`, `DELETE /api/milestones/{epic}/{ms}/blockers/{blocker_id}` | `tests/test_ui_api.py` (complete → persisted via `set_milestone_status` and survives reload; file touched after GET → 409 and the file is byte-identical; missing `If-Match` → 428; invalid status → 422), `ui/src/screens/Milestones.test.tsx` (drift message shown) |
| C2 | MAE-130 (demo part); **Done** (MAE-130 PR: `ui/demo/__init__.py` `prepare_demo_project()`; the fixture's epic id is `default`, because design-001 is `default_track_only`; script turns `default`/`design-001`/`rulings`/`ask`; registry isolation through a sandbox `HOME` instead of an in-memory registry, so no `projects.yaml` seed; tests in `tests/test_demo_mode.py`; the existing `ds/DemoBanner.tsx` reads `demo`; the fixture ships passing deep-review ledgers for the gated docs' final bytes (step 10 needs no Force) and a project `playbook.yaml` declaring design-001's inputs. Not done: the `GuidedDemo.tsx` rail (frontend) and the seeded Phase 2 persona reviews) | M | **C** `src/open_maestro/ui/demo/fixture-project/` (Acme Claims Portal per the preview: one epic "Claims intake modernisation", 8 milestones with intake-discovery and execution-planning completed, design-blueprint in progress at 40%, blocker RR-2 on build-planning, 10 past run records with the preview's ULIDs and figures, `prompt_history.yaml` for design-003/004, `prompt_inputs.yaml` for design-001, seeded docs and Phase 2 persona reviews; state in `dot-open-maestro/`, DN-10), `src/open_maestro/ui/demo/script.yaml` (turns `design` (preview's design script: tool log, blueprint write, critic WARN event, two kickoff questions OQ-3/OQ-4), `rulings`, `ask`), `src/open_maestro/ui/demo/projects.yaml`, `src/open_maestro/ui/demo/__init__.py` (`prepare_demo()`: copy to `tempfile.mkdtemp`, rename the state dir, `os.chdir`, force `runtime=scripted`, `chain=False`, `swarm=False`, `MAESTRO_CRITIC_GATE=off`, `no_llm_route=True`, `no_memory=True`, `skip_sync=True`, in-memory project registry that never writes `~/.open-maestro/projects.yaml`); **M** `src/open_maestro/runtime/scripted.py` (optional `ScriptTurn.id`, `turn_id=` constructor argument: DN-11); **C** `ui/src/components/DemoBanner.tsx`, `ui/src/components/GuidedDemo.tsx` (the preview's 10-step rail; steps 8-9 tagged "Phase 2 preview") | `GET /api/project` gains `demo: true` | `tests/test_ui_demo.py` (fixture copied to a temp dir and the package copy untouched; banner flag set; a launched run uses the scripted runtime; `socket.socket.connect` to any non-loopback address raises during the whole demo run; nothing is written under `HOME`), `tests/test_scripted_runtime.py` (extend: turn selection by id; unknown id → load-time `ScriptError`) |
| C3 | Playwright e2e; **Done** (MAE-131 PR: `ui/e2e/` specs `demo-walkthrough` (steps 01-07 and 10; 08-09 `test.skip` "Phase 2"), `smoke`, `auth` (fragment stripped, HttpOnly SameSite=Strict cookie, spent token → Session expired), `layout` (400 px, six screens; dark theme), `no-egress`, and an `@slow` real-speed clock test run only with `E2E_SLOW=1`; `global-setup.ts` builds nothing, spawns `uv run maestro --ui --demo --no-browser --ui-port 0` with `OPEN_MAESTRO_SCRIPT_FAST=1` and shares a session cookie; `global-teardown.ts` sends SIGINT and asserts exit 0 and the temp dir gone. The walkthrough and auth specs start their own console (fresh token, pristine state, so a CI retry is clean). Step 04 asserts design-001's two remembered inputs are prefilled (the fixture's `playbook.yaml` declares them); step 10 asserts Mark complete succeeds without Force (PATCH 200) and no browser console errors) | M | **C** `ui/playwright.config.ts`, `ui/e2e/global-setup.ts` (spawns `uv run maestro --ui --demo --no-browser --ui-port 0` with `OPEN_MAESTRO_SCRIPT_FAST=1`, parses the `Maestro console:` line, stores the URL), `ui/e2e/smoke.spec.ts`, `ui/e2e/demo-walkthrough.spec.ts`; **M** `.github/workflows/ci.yml` (`ui` job runs `npm run e2e`, uploads report and traces) | — | the two specs (X-2, X-3) |
| C4 | MAE-131 (size gate); **Done** (MAE-131 PR: `scripts/check_wheel.py` (wheel ≤ 3 MiB, SPA ≤ 3 MiB uncompressed, `index.html` + JS bundle + `ui/demo/` present, no `node_modules`/`.map`/`.open-maestro`, Latin-only fonts; `tests/test_check_wheel.py`) and `scripts/smoke_wheel.sh` (bare and `[ui]` installs). X-6 checks `import fastapi` in the bare venv instead of `import open_maestro.ui.app`, which imports FastAPI lazily and succeeds without the extra. First measurement: wheel 2.12 MiB, SPA 0.52 MiB) | S | **M** `.github/workflows/ci.yml` (`package` job: X-4..X-6), `scripts/check_wheel.py` (fonts subset check: only `latin` woff2 shipped) | — | CI `package` job; `tests/test_check_wheel.py` (extend) |

**Demo steps covered.** 3 (board, 8 columns, two complete, one blocker), 10 (mark complete, Dashboard % moves), and the full 1-7 + 10 walkthrough in Playwright. Steps 8-9 are shown as "Phase 2" (design §9).

**Exit check.** All of §1.1 X-1..X-9.

**Risks.** Chain and critic paths calling a real model in demo mode: forced off in `prepare_demo()` and guarded by the no-network test. Fixture drift from the preview's data: impl-000 lists every number the walkthrough reads, and the Playwright spec asserts them. The fixture state directory naming (DN-10) must be covered by `tests/test_ui_demo.py` because a mistake there only shows up in the installed wheel.

### 3.4 Deferred from design §7 and §8

| Item | Design ref | Deferred to | Note |
|---|---|---|---|
| `GET /api/sessions`, `POST /api/session/reset` | §7.11 | e2 (OQ-e1-6) | e1 keeps one `ConversationState` per console process; restarting the console starts a fresh conversation. |
| `usage`, `todos`, `memory` endpoints | §7.11 | e3 (usage), e2 (todos, memory) | MAE-135, MAE-136. |
| reviews, gates, artifacts/diff | §7.11, §6 | e2 | MAE-132..134; demo steps 8-9. |
| Blocker management UI | §6 | e2 (MAE-135) | The API ships in C1 (DN-14). |
| Gates & Review, Todos & Notes, Admin, Settings screens | §8 layout | e2/e3 | Shown as disabled "P2/P3" nav items, as in the preview. |
| Theme toggle (dark tokens) | preview only | impl-000 ruling | The preview defines dark tokens; include them in `ds/tokens.css` only if impl-000 rules them in (cost is small). |
| OS notification on interaction timeout | OQ-2 | e2 | — |
| Re-run with a widened allowlist | OQ-1 | e2 | D-6 stands: denials are listed, not re-run. |
| Hub mode (several projects per process) | §7.3, D-5 | e3 | — |
| `gh` repo cloning in the web flow | §7.5 | later | WebIO filters the clone choices (B9). |
| `milestone.*` bus events | §8 | not planned | Milestone queries are invalidated on `run.completed` and after the UI's own PATCH. |

## 4. Backend file map and REST contract

### 4.1 Module map

| Module (new unless marked) | Responsibility | Phase 0 API it calls |
|---|---|---|
| `src/open_maestro/ui/__init__.py` | Package marker; imports nothing from FastAPI so `registry.py` and `demo/` load without the extra | — |
| `ui/app.py` | `create_app(project_root, settings)`: routers, auth middleware, static files, SPA fallback, lifespan (start `EventFeed`, shut down `RunManager`) | — |
| `ui/launch.py` | `serve_ui(args)`: loopback check, socket bind, uvicorn on the current loop, browser, `ui-servers.yaml` | `bootstrap.build_turn_service` |
| `ui/settings.py` | `UISettings` dataclass (root, host, port, token, demo, static dir) | — |
| `ui/auth.py` | Token → cookie, Host and Origin checks | — |
| `ui/registry.py` | `projects.yaml`, `ui-servers.yaml`, `spawn_console` | `MilestoneStore.load(create_if_missing=False)` |
| `ui/sse.py` | `EventFeed` ring buffer and SSE generator | `EventBus.on("*")`, `events.redact`, `events.context.RUN_ID_KEY` |
| `ui/runs.py` | `RunManager`: single flight, follow-up queue, cancel, shutdown, `run.started`/`run.completed` | `TurnService.run(req, state, run_id=)`, `RunLock` (pre-check via `_read`-equivalent public `holder()` added in B5), `TurnRequest`, `ConversationState`, `new_run_id` |
| `ui/interactions.py` | `WebIO` (implements `OperatorIO`), `PendingInteraction` | `turns.io` keys, `OperatorCancelled`, `Choice` |
| `ui/routes/project.py` | project info, init | `MilestoneStore.exists/load(create_if_missing=True)`, `project_state.ensure_state_dir`, `RunLock` holder |
| `ui/routes/projects.py` | registry list, open | `ui.registry` |
| `ui/routes/milestones.py` | read, status PATCH, blockers | `MilestoneStore.load(create_if_missing=False)`, `mutations.open_session/commit/set_milestone_status/add_blocker/resolve_blocker`, `DriftError`, `NoPlanError` |
| `ui/routes/prompts.py` | prompts for a milestone with history, inputs and prerequisites | `milestones.commands.list_milestone_prompts` (new), `load_playbook`, `PromptHistoryStore`, `turns.flows._load_prompt_inputs` |
| `ui/routes/runs.py` | launch, list, detail, event log, cancel | `RunManager`, `RunRecordStore.list_recent/get/path` |
| `ui/routes/awaiting.py` | Inbox batch and rulings | `awaiting_input.load/clear/format_answers_message/DEFER` |
| `ui/routes/interactions.py` | pending interactions, resolve | `WebIO` |
| `ui/routes/catalog.py` | agents and models for Ask | `AgentRegistry.list()`, model config loader |
| `ui/demo/__init__.py` | `prepare_demo()` | `runtime.scripted`, `TurnSettings` |
| `src/open_maestro/bootstrap.py` | Shared start-up (REPL and UI) | `SourceRegistry`, `AgentLoader`, `SessionStore`, `create_memory_client`, `ContextBudget`, `EventBus`, `TurnService` |
| `src/open_maestro/events/redact.py` | One redactor for run logs and SSE | — |
| `src/open_maestro/project_state.py` | `.open-maestro/.gitignore` | — |
| **M** `turns/service.py`, `turns/models.py`, `turns/records.py`, `turns/flows.py`, `turns/lock.py`, `milestones/commands.py`, `milestones/prompt_history.py`, `runtime/scripted.py`, `interactive.py`, `cli.py` | Phase 0 touch-ups listed per PR in §3 | characterization test first in each PR |

### 4.2 REST contract (`/api`)

Shapes are the plan of record for the OpenAPI schema; FastAPI's generated `/openapi.json` is the source of the frontend types (§5.3). Every endpoint except `POST /api/auth` needs the session cookie (401 otherwise); every mutation needs a matching `Origin` (403); every request needs an allowed `Host` (403). Errors use `{"error": "<code>", "detail": "...", ...}`.

| Method and path | Slice | Request | 2xx response | Errors |
|---|---|---|---|---|
| `POST /api/auth` | A | `{"token": "..."}` | `204` + `Set-Cookie: om_session_<port>=...` | `401 bad_token` |
| `GET /api/project` | A | — | `{"name", "root", "registry_id", "initialized": bool, "demo": bool, "version", "lock": {"surface", "run_id", "pid", "started"} \| null, "active_run_id": str \| null}` | — |
| `POST /api/project/init` | A | — | `201 {"initialized": true, "already_initialized": false, "project_id", "epics": int, "milestones": int, "overall_completion", "suggestions"}`; `200` with `already_initialized: true` when a plan exists (nothing written) | `409 project_missing`, `500 plan_unreadable` |
| `GET /api/projects` | A | — | `{"projects": [{"id", "name", "path", "last_opened", "pinned", "initialized", "missing", "summary": {"overall_completion", "current_milestone": [str]} \| null, "live": {"port", "pid"} \| null}]}` | — |
| `POST /api/projects/{id}/pin` | A | `{"pinned": bool}` | the updated project item | `404 unknown_project` |
| `POST /api/projects/{id}/open` | A | — | `{"url", "mode": "existing" \| "spawned", "port", "pid"}`; `existing` is `http://127.0.0.1:<port>/` without a token (OQ-e1-2: works with the browser's existing session there; a fresh browser needs that console's own, single-use launch URL, else restart that console), `spawned` carries `#t=<token>` | `404 unknown_project`, `409 project_missing`, `502 spawn_failed`, `504 spawn_timeout` (both with `log_tail`) |
| `GET /api/milestones` | A | — | `200` + `ETag`; `{"project_id", "project_name", "summary": {"overall_completion", "current_milestone_ids", "next_milestone_ids", "active_blockers": [...]}, "epics": [{"id", "name", "completion", "milestones": [{"id", "name", "status", "order", "completion", "exit_criteria", "artifacts", "blockers"}]}], "gate_advisory": str}` (`gate_advisory` from `milestones/commands.py:162`) | `404 not_initialized` |
| `PATCH /api/milestones/{epic}/{ms}` | C | `If-Match: <etag>`; `{"status": "completed", "note": str \| null}` | `{"milestone": {...}, "etag"}` | `404 not_initialized \| unknown_ref`, `409 drift`, `422 invalid_status`, `428 if_match_required` |
| `POST /api/milestones/{epic}/{ms}/blockers` | C | `If-Match`; `{"description"}` | `201 {"blocker": {...}, "etag"}` | as PATCH |
| `DELETE /api/milestones/{epic}/{ms}/blockers/{blocker_id}` | C | `If-Match`; `{"resolution"}` | `{"blocker": {...}, "etag"}` (resolved, history kept) | as PATCH |
| `GET /api/prompts?milestone=` | B | `<milestone>` or `<epic>/<milestone>`; defaults to the `/next` target | `{"milestone": {"id", "name", "epic_id"} \| null, "prompts": [{"id", "title", "agent_hint", "read_only", "after", "after_satisfied", "tags", "artifact_target", "text", "inputs": [{"key", "label", "default", "remembered": str \| null}], "history": {"last_run_at", "status", "cost", "run_count"} \| null}]}` | `404 not_initialized` (nothing created), `404 unknown_milestone`, `500 plan_unreadable` |
| `POST /api/runs` | B | `{text?, prompt_id?, input_answers?, agent_id?, model?, runtime?, chain?, swarm?, dry_run?, read_only?, prefer_local?, edited?, permission_mode?: "auto"}` | `202 {"run_id": "<ULID>"}` | `409 run_in_progress {run_id, holder: {pid, surface, started}}` (own run or a live foreign `run.lock`), `404 not_initialized \| unknown_prompt`, `422` (neither `text` nor `prompt_id`; `permission_mode` other than `auto`) |
| `GET /api/runs?limit=50` | B | — | `{"runs": [RunRecord]}` (Appendix B fields; newest first) | — |
| `GET /api/runs/{id}` | B | — | `RunRecord` + `"result_text": str \| null` (from `<id>.md`) | `404 unknown_run` (includes ids rejected by `RunRecordStore.path`) |
| `GET /api/runs/{id}/events` | B | — | `{"events": [{"seq", ...ndjson record}]}` from `<id>.ndjson` (already redacted by MAE-167; `seq` = line number) | `404 unknown_run` |
| `POST /api/runs/{id}/cancel` | B | — | `202 {"run_id", "status": "cancelling"}` | `409 not_running` |
| `GET /api/awaiting-input` | B | — | `{"batch": {"id": "<created_at>", "created", "source", "source_run_id", "questions": [{"id": "1", "register_id", "prompt", "recommendation", "blocks", "audience", "options"}]} \| null}` | — |
| `POST /api/awaiting-input` | B | `{"batch_id", "answers": {"<question id or register id>": "text" \| "DEFER"}}` | `202 {"run_id"}` (follow-up started, or queued behind the batch's still-finishing source run) | `404 no_batch`, `409 stale_batch`, `409 run_in_progress`, `422 unknown_question` |
| `GET /api/interactions` | B | — | `{"pending": [{"id", "run_id", "key", "kind", "message", "choices"?: [{"value", "label"}], "default", "created"}]}` | — |
| `POST /api/interactions/{id}` | B | `{"value": ...}` (`null` = Esc) | `204` | `404 unknown_interaction`, `409 already_resolved`, `422 invalid_value` |
| `GET /api/events?since=<seq>` | B | `Last-Event-ID` header wins over `since` | `text/event-stream`; frames `id: <seq>\nevent: <name>\ndata: {"seq", "run_id", "ts", "event", ...payload}\n\n`; `: hb` every 15 s; `event: reset` `{oldest}` when `since` is older than the buffer or from a previous console process | — |
| `GET /api/agents`, `GET /api/models` | B | — | `{"agents": [{"id", "name", "role"}]}`, `{"models": [{"id", "name", "runtime", "tier", "cost_level", "available"}], "default": {"runtime", "model"}}` (`default` = the console's `--runtime`/`--model` pins, the pickers' initial choice) | — |

New bus events emitted by e1 (Appendix A rows "proposed"): `run.started {run_id, surface, prompt_id, agent, runtime, model}` and `run.completed {run_id, status, tokens, cost, critic_verdict, awaiting}` from `RunManager` (after `TurnService.run` returns; the REPL emits neither, and nothing in Phase 0 does today); `interaction.requested` / `interaction.resolved` from `WebIO`; `notice {level, message}` from `WebIO.notify` (new; shown in the LogStream); `awaiting.updated {count, source_run_id}` from `RunManager` after a run that leaves questions and `awaiting.cleared {batch_id}` from `POST /api/awaiting-input` (Inbox badge, PR #51 contract). Run routes, `/api/events`, `/api/interactions` and `/api/agents` answer `503 console_unavailable` on an app built without a `ConsoleContext` (tests only; `maestro --ui` always builds one).

### 4.3 Drift between design Appendix C / §7 and the code on `main`

Recorded here so the OpenAPI schema follows the code. Each needs a §15 note in the design doc when Slice B lands.

| # | Design says | Code says | Plan |
|---|---|---|---|
| 1 | `run_id` like `run-20261126-142233-7f3a` | 26-char ULID (`turns/context.py:new_run_id`) | ULID everywhere. |
| 2 | `prompt_id: "design-blueprint/contract"` | Playbook ids are `design-001`… (`milestones/playbooks/software-consulting.yaml`) | Use playbook ids; epic and milestone travel separately (query or `ConversationState`). |
| 3 | SSE `payload.name` | Bridge events use `tool_name` (+ `input_summary`, `tool_use_id`, `source`); scripted events carry raw `tool_input` | SSE keeps `tool_name`; `EventFeed` derives `input_summary` (100 chars) when only `tool_input` is present. |
| 4 | `TurnService.run` returns the id | The id is created inside `run()` (`service.py:184-191`) | B2 adds `run_id=` so `POST /api/runs` can answer `202` immediately. |
| 5 | Lock refusal surfaces as 409 | A held lock makes `TurnService.run` return `executed=False` with `error`, and writes no record | `RunManager` pre-checks the lock for `409 run_locked`; a race that slips past maps the same outcome to `run.completed {status: "refused"}`. |
| 6 | `TurnRequest` fields (§7.4) | Also `prompt_title`, `reasoning`, `fast`, `synthesized`, `surface`; `swarm` defaults to `True` | API exposes `reasoning`, `fast`; `synthesized` and `surface` are server-set; the API default for `swarm` is `false` (explicit in Appendix C). |
| 7 | `batch_id` on awaiting-input | `AwaitingInputBatch` has `created_at`, no id | `batch_id` = `created_at`; mismatch → 409. |
| 8 | Rulings `"DEFER"` | Sentinel `awaiting_input.DEFER = "__defer__"` | API accepts `"DEFER"` and maps it. |
| 9 | `run.started` / `run.completed` emitted by `TurnService` | Not emitted anywhere | Emitted by `RunManager` (UI only), keeping the REPL path unchanged. |
| 10 | Appendix B `surface: repl \| ui \| cli` | Same literal | Add `headless` (DN-13). |
| 11 | `bootstrap.py` "takes over the startup sequence" (§7.1) | Not created in Phase 0; start-up is still in `interactive.py:1332-1407` | B1. |
| 12 | `get_current_or_next_milestone_prompts` serves Launch (§6) | It calls `store.load()` (auto-creates) and hides gated prompts | B6 adds `list_milestone_prompts` (no auto-create, gated prompts returned with their prerequisite). |

## 5. Frontend

### 5.1 File map (`ui/`)

```
ui/
  .nvmrc                      # 24 (DN-1)
  package.json                # scripts: dev, build, typecheck, lint, test, e2e, gen:api
  package-lock.json           # npm ci (DN-2)
  vite.config.ts              # outDir ../src/open_maestro/ui/static, emptyOutDir, base "/", dev proxy /api -> 127.0.0.1:$MAESTRO_UI_PORT
  tsconfig.json               # strict
  index.html
  playwright.config.ts
  e2e/
    global-setup.ts           # spawns maestro --ui --demo --no-browser --ui-port 0
    smoke.spec.ts
    demo-walkthrough.spec.ts  # steps 1-7 and 10
  src/
    main.tsx  App.tsx  router.tsx      # react-router: /, /projects, /milestones, /launch, /ask, /runs, /runs/:id, /inbox
    api/
      schema.d.ts             # generated by openapi-typescript (committed)
      openapi.json            # dumped from create_app().openapi() (committed)
      client.ts               # fetch wrapper: cookie, error envelope, auth handoff
      queries.ts              # TanStack Query hooks per endpoint
    events.ts                 # useEventStream(): one EventSource, Last-Event-ID resume, query invalidation
    state/live.ts             # Zustand: activeRun, logLines by run, pending interactions, inboxCount
    ds/                       # Merven-named design system (design §8)
      tokens.css              # --forest #1a3c34, --paper #f7f6f3, --teal #1fb5a5 (+ the preview's full palette)
      fonts.ts                # @fontsource Geist / Geist Mono, latin subset, OFL licence copied to static/
      Button.tsx CodeChip.tsx MonoText.tsx CountBadge.tsx Icon.tsx StatusBadge.tsx DataTable.tsx
      KpiCard.tsx KpiRow.tsx PageHeader.tsx NavItem.tsx Sidebar.tsx MaskedCredential.tsx TrustNote.tsx
    components/               # console-specific
      LogStream.tsx InteractionCard.tsx MilestoneColumn.tsx PromptCard.tsx LaunchConfirm.tsx
      DemoBanner.tsx GuidedDemo.tsx LockPill.tsx
    layout/Shell.tsx          # 200 px sidebar, sticky header, guide rail (<= 720 px stacks)
    screens/
      Projects.tsx InitializeProject.tsx Dashboard.tsx Milestones.tsx Launch.tsx Ask.tsx
      Runs.tsx RunDetail.tsx Inbox.tsx
      *.test.tsx              # Vitest + Testing Library, msw for REST
```

The preview (`docs/prototypes/operator-console-preview.html`) is the fidelity target for every screen above: the sidebar's v1 items plus disabled P2/P3 items, the header's project switcher, lock pill and trust note, the KPI row and live card, the guided-demo rail with "Phase 2 preview" tags, and the log line layout (`ts`, `type`, `msg`). impl-000 lists each difference between the preview and design §6/§8 and rules on it (programme plan §6.1), now against this tracked file instead of the untracked Merven export.

### 5.2 Build pipeline

- `scripts/build_ui.sh`: `cd ui && npm ci && npm run build`; fails if `src/open_maestro/ui/static/index.html` is missing afterwards; prints the SPA byte total.
- `pyproject.toml`: `[tool.hatch.build] artifacts = ["src/open_maestro/ui/static/**"]`; `[tool.hatch.build.hooks.custom]` → `hatch_build.py` (DN-3 guard). The existing `force-include` of `agents`/`skills` is unchanged.
- CI (DN-9): `test` (unchanged, Node-free), `ui` (Vitest, build, Python UI tests, Playwright), `package` (wheel checks). The release job (`release-001`) sets `OPEN_MAESTRO_REQUIRE_SPA=1`.

### 5.3 Generated types

`npm run gen:api` runs `uv run python -c "from open_maestro.ui.app import create_app; ..."` to dump `ui/src/api/openapi.json`, then `openapi-typescript` to `schema.d.ts`. Both are committed so the frontend builds without Python. The `ui` CI job regenerates them and fails on `git diff --exit-code ui/src/api/`.

### 5.4 The "no Node for Python-only contributors" guarantee

1. `uv sync --all-extras && uv run pytest` never needs Node: UI API tests use `create_app` with no static directory.
2. `maestro --ui` from a source checkout without a build serves the fallback page (`GET /` 200) explaining `scripts/build_ui.sh`; all `/api/*` routes work.
3. Wheels and sdists from CI contain the built SPA; `pip install open-maestro[ui]` never invokes Node.
4. The frontend types are committed, so a Python change that alters the API is caught by the `ui` job, not by Python contributors' local runs.

## 6. Test plan (design §12)

- **Characterization first.** Every PR that touches Phase 0 code (B1, B2, B3, B6, B12, C2, A4) adds or extends the tests for the current behaviour before changing it, and `tests/test_interactive_golden.py` stays byte-identical (`tests/golden/` unchanged).
- **Import guard.** Every `tests/test_ui_*.py` starts with `pytest.importorskip("fastapi")`, so a contributor without `[ui]` sees skips, not failures. CI's `uv sync --all-extras` runs them.
- **API tests.** `httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(tmp_path, settings)), base_url="http://127.0.0.1:<port>")` with a fixture that performs the auth handoff and sets `Origin`. `tests/conftest.py`'s autouse isolation already chdirs into `tmp_path` and points `HOME` at a per-test home, so registry and `ui-servers.yaml` writes stay contained.
- **Runs with the scripted runtime.** A `scripted_service` fixture builds `TurnService` with `runtime_factory` returning `ScriptedRuntime(script_path=...)` (single-turn scripts such as `tests/fixtures/scripted/minimal.yaml`; `turn_id=` once C2 lands), `OPEN_MAESTRO_SCRIPT_FAST=1`, and `HeadlessIO`/`WebIO`. Cancel tests use a script with `delay_ms` and fast mode off.
- **SSE.** `ASGITransport` buffers whole responses, so an infinite stream cannot be read through it. Test the `EventFeed.stream()` generator directly (ordering, replay, `reset`, heartbeat with an injected clock) and run one real-socket test: uvicorn `Server.serve(sockets=[sock])` on port 0 inside the test loop, `httpx.AsyncClient.stream("GET", ...)`, emit on the bus, assert the frame arrives within 1 s, drop the connection, reconnect with `Last-Event-ID`, assert no gap and no duplicate.
- **Redaction.** `tests/test_redaction.py` (files) and `tests/test_ui_sse.py::test_sse_redacts_secrets` (frames) share the fixtures in `tests/fixtures/stream/` plus a fake key.
- **Frontend unit.** Vitest + Testing Library + msw; `ui/src/events.test.ts` uses a fake `EventSource`.
- **E2E.** Playwright (Chromium, headless) against `maestro --ui --demo --no-browser --ui-port 0`, `OPEN_MAESTRO_SCRIPT_FAST=1` for the smoke test and normal delays for the walkthrough's live-log step (asserts lines appear incrementally).
- **Packaging.** `scripts/check_wheel.py` plus bare and `[ui]` installs in CI (X-4..X-6).
- **Manual (qa-003).** A real project in `auto` mode with claude-cli; a REPL in a second terminal observing `run.lock`; Cancel on claude-cli, and on `kimi-acp`/`openai-sdk` where installed (R-1); intake→blueprint without a terminal (X-1).

Planned test files are listed per story in `docs/traceability-e1-console-mvp.md`.

## 7. Security notes carried from the e0 scan

| Item | e1 handling |
|---|---|
| S-04 / MAE-167: run logs store secrets | B3 lands the shared redactor **before** B4 exposes the same events over SSE (scan report "Before e1 starts"). `<id>.md` and `prompt` are redacted too. |
| S-05 / MAE-168: `.open-maestro/` not ignored | A4 lands before A6, because `POST /api/project/init` is the console's first write into a client repo. L-01 (huge pid) rides along. |
| S-06 / MAE-169: dashboard receiver fails open | Not applicable to e1: the console does not use `dashboard_server`; it stays a separate story. |
| S-02: run id path traversal | Already fixed; `GET /api/runs/{id}` must go through `RunRecordStore.path()` so the validation applies (test in B5). |
| Token handling | `secrets.token_urlsafe(32)` per process; only in the URL fragment (never sent in requests), the `POST /api/auth` body and the HttpOnly cookie. uvicorn access log off; no log line, record or SSE frame contains it (test in A3). Spawned consoles get it through the environment, not argv (`ps` shows argv). `ui-servers.yaml` stores port and pid only (OQ-e1-2). |
| Never serve `config.yaml` | Static serving is rooted at `src/open_maestro/ui/static/`; no route reads project config; traversal tests in A3. The `GET /api/project` response never includes the publish token or API keys (masked by omission). |
| Loopback only | `--ui-host` accepts `127.0.0.1`, `::1`, `localhost`; anything else exits 2 (D-2). Host allow-list blocks DNS rebinding. |
| Run-lock interaction | The UI never deletes another surface's `run.lock`; it reports the holder (pid, surface, started) in the 409 and the lock pill. |
| e1 scan (impl-005, 2026-12-01) | [`docs/security/scan-report-e1-2026-12-01.md`](security/scan-report-e1-2026-12-01.md): no unaddressed Critical/High. Fixed in the scan PR: security headers (CS-04), 64 KiB body cap with 413 (CS-05), `since` 422 (CS-06). Open: MAE-179 (session cookie reaches every loopback port), MAE-180 (launch token in browser argv on Linux). `::1` is not accepted by `--ui-host` (the "Loopback only" row above is ahead of the code). |

## 8. Open questions register (e1)

| ID | Question | Owner (role) | Needed by | Status |
|---|---|---|---|---|
| OQ-e1-1 | Accept DN-1..DN-15 as recommended (several need a design §15 entry: DN-4, DN-6, DN-13) | Product owner (with user) | impl-000 | Closed 2026-11-30: DN-1..15 decided (DN-6 overrides the recommendation) |
| OQ-e1-2 | How does `POST /api/projects/{id}/open` hand the browser to an **already running** console whose token this process does not know? Options: store the token in `ui-servers.yaml` (mode 0600), or have the child accept a one-time handoff code from the parent over loopback | Security reviewer | A5 | Open |
| OQ-e1-3 | Should the UI restore the latest project session at start-up like the REPL (`_restore_latest_session`), or start fresh? Recommendation: restore, for parity | Product owner | B1 | Open |
| OQ-e1-4 | When the depth-1 follow-up queue is full (rulings posted while a run is active), reject with 409 or replace the queued follow-up? Recommendation: 409 | Tech lead | B8 | Open |
| OQ-e1-5 | Does chain mode (`chain=True`, the REPL default) behave with the scripted runtime, or must the demo force `chain=False`? The plan forces it off; verify whether the preview's "chain=true · critic=artifact-critic" line should be faked by the script instead | Tech lead | C2 | **Answered** (MAE-130): demo mode forces `chain=False`/`swarm=False` per run in `RunManager`, and the critic WARN is a scripted `chain.critic_gate` event (`critic: artifact-critic`, `mode: advisory`, two findings). Even unchained, design-001 goes through the PM's read-only→writer handoff, so the scripted runtime replays an id-selected turn's effects once per runtime instance |
| OQ-e1-6 | Is a "New conversation" button (session reset) needed in e1? Plan: no (deferred) | Product owner | B5 | Open |
| OQ-e1-7 | MAE-124 AC wording for dry runs (DN-12) | Product owner | B10 | Closed 2026-11-30: MAE-124 AC amended (DN-12) |
| OQ-e1-8 | MAE-126 AC "runtime child process is terminated" cannot be automated in CI (no claude binary); accept the manual qa-003 evidence per runtime (R-1) plus the existing claude-cli cancel tests? | Tech lead | B5 | Open |
| OQ-e1-9 | Interaction timeout (30 min) and the run lock: a pending interaction holds the lock for up to 30 minutes. Acceptable for v1? | Product owner | B9 | Open |
| OQ-e1-10 | Release version for e1 (programme plan §9 proposes 4.0.0) | Maintainer | release-001 | Open |
