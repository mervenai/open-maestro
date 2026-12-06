# e3 Admin Build Plan

- **Date:** 2026-12-06
- **Version:** 0.1.0
- **Status:** Draft. Decisions DN-e3.1..10 await the owner; no slice has started.
- **Epic / story:** Phase 3 "Admin" of the operator console; parent story MAE-136 (stays the epic-level story); slice stories MAE-288..MAE-298; follow-up MAE-299
- **Baseline:** `main` at `ff2c232` (v4.3.0, e2.1 live-session readiness)
- **Related:** `docs/findings/e3-admin-research-2026-12-06.md` (the research; every `path:line` below comes from it unless marked *verified*), `docs/ui-operator-console-design-2026-11-26.md` §6 (Admin row, line 122), §7.3 (line 146-150), roadmap Phase 3 (line 286), D-5 (line 316), `docs/build-plan-e2.1-live-readiness.md` (format, contract conventions), `docs/traceability-e3-admin.md`, `docs/maestro-user-stories.csv`

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-06 | First draft. Seven slices S0–S6, DN-e3.1..10, OQ-e3-1..7, exit criteria X-1..X-8. MAE-288..MAE-299 filed (Backlog). Research findings committed alongside. |

---

## 1. Context and objective

MAE-136 asks for three things (CSV AC): Admin screens that show model **availability, quota and latency**; a **pinned model** that the **next run** uses; completed-run cost **broken down per milestone**. The roadmap exit is "operator changes the default model; per-milestone spend visible"; its named risk is safe YAML editing (design line 286).

What `main` has (research §A–§H):

| Seam | Where | State |
|---|---|---|
| Console default model | `ui/bootstrap.py:73-75` (`ConsoleContext.default_*`, not frozen `:54`), filled from `--model` `bootstrap.py:194-196` | Only the CLI flag. Not persisted. Switcher-spawned consoles get no `--model` (`ui/consoles.py:100-147`). A model default is a **pin** on every step (`turns/service.py:620`, MAE-191). |
| `models.yaml` | `config/models.py:171-207` (`from_file`, `load_model_config`) | **Dead**: no production caller (*verified*: grep finds only the definitions and the `config/__init__.py` re-export). `default_models.yaml:2` and design §6 still advertise it. |
| Capabilities | `config/capabilities.py:497-535` (`CapabilityRegistry.load`, project > home deep merge `:752-779`) | Re-read per call. `_load_yaml` raises on bad YAML (`:741-749`); `catalog.py:36`, `runs.py:133`, `factory.py:273,319` do not catch it. No `enabled` field exists (*verified* `capabilities.py:81-243`). |
| Quota / latency | `runtime/quota.py:28` (module set), `runtime/latency.py:40-80` | Quota in memory, per process, no reset caller (`clear()` `:75`). Latency in `~/.open-maestro/latency.yaml`, keyed by runtime identifier, unlocked writes (`:54-64`). |
| Agents | `bootstrap.py:168` (registry built once), `agents/loader.py:102-131` | Agent `model:` is a fallback only (`orchestrator/pm.py:724-743`, `chain.py:1247-1255`). `TurnService` is built per run from `ctx.registry` (*verified* `ui/runs.py:613-616`), so swapping `ctx.registry` between runs is enough to reload. |
| Sources / skills | `sources/sync.py:66-87,197-257`, `sources/config.py:47-88` | Blocking `git` with no timeout; non-atomic save; CLI-only management (`cli.py:386-428`). `SkillRegistry` is discarded inside `load_tiered_dirs` (`loader.py:58-95,133-151`). |
| MCP | `mcp/config.py:28-76`, snapshot at `bootstrap.py:180` | No API; `env` values may be secrets. |
| Usage | `turns/records.py:194-295,352-365,518-536` (keep 200), `:611-620` (milestone only for playbook) | No `/api/usage`; Dashboard sums `GET /api/runs` (newest 50, `Dashboard.tsx:221-255`). No cost basis recorded (grep `subscription\|notional` in `src`: 0). |
| Frontend | `App.tsx:47-59` (no `/admin`), `layout/Shell.tsx:104` (`PlannedNavItem … phase="P3"`), `ui/src/ds/` (no form primitives) | `useModels`/`useAgents` cached forever (`ui/src/api/runQueries.ts:104-119`). |
| Auth | `ui/auth.py:155-176,195-211,214-248` | New routes inherit Host, Origin, cookie and the 64 KB cap. MAE-179 (per-origin secret) still open. |

**Objective.** Seven slices with disjoint file ownership that run in parallel worktrees after a small shell slice (S0), and ship as **v4.4.0** (minor: new endpoints, a new project file, new record fields).

**Out of scope (explicit).** Per-agent model pins that bind (DN-e3.4, follow-up MAE-299); router preferences such as "max cost level"; adding or removing sources from the UI; editing `mcp.json`, agents or skills; MCP health probes; hub mode code (DN-e3.9); a usage ledger file; the security carry-overs MAE-166, MAE-169, MAE-170, MAE-172, MAE-173, MAE-179, MAE-180 (e2.2; MAE-179's bearing on e3 is OQ-e3-3; MAE-172/173 are inputs to S5); MAE-276, MAE-285.

### 1.1 e3 exit criteria

| # | Criterion | Check | Slice |
|---|---|---|---|
| X-1 | The default model changes without a restart | On the demo console, `PATCH /api/console/settings {"default_model":"claude-haiku"}` → 200; launch design-001; `.open-maestro/runs/<id>.yaml` shows `model: claude-haiku`; `.open-maestro/console.yaml` holds the value; restart → `GET /api/console/settings` still `claude-haiku`, `source: "file"` | S1 |
| X-2 | A bad config never breaks Launch or Ask | An invalid edit → `422 invalid_capability`, file byte-identical; a hand-corrupted `capabilities.yaml` → `GET /api/models` 200 with `config_error`, Launch shows the banner, a launch with no pin still runs | S2 |
| X-3 | Availability, quota and latency shown | Admin › Models lists every catalogue model with availability, quota state ("this console") and tok/s or "not measured"; Clear quota empties the set | S2 |
| X-4 | Registry views are honest and secret-free | Admin › Agents/Sources & skills/MCP render on the demo; no planted secret value appears in any response (S6 test) | S3, S6 |
| X-5 | Sync now is bounded and reloads agents | Sync ends `ok`/`failed`/`timeout` within 60 s; an agent added by the source is in `GET /api/agents` without a restart | S3 |
| X-6 | Per-milestone spend visible, with coverage | `GET /api/usage?group_by=milestone` on the demo: design-blueprint, execution-planning, intake-discovery and "Unattributed" rows whose sums equal the fixture records; the coverage line reads "over the last N runs since <date>"; a follow-up of a playbook run counts under its source's milestone | S4 |
| X-7 | Hub mode decided on paper | `docs/findings/hub-mode-investigation.md` merged with a go/no-go and the D-5 impact | S5 |
| X-8 | Nothing else moved | Goldens byte-identical; OpenAPI/`schema.d.ts` drift check green; full Playwright green incl. the demo walkthrough; `tests/test_ui_hardening.py` green | all |

## 2. Decisions needed from the PM / user

Each row: research evidence, options, recommendation. Status `Proposed` until the owner ratifies (OQ-e3-1).

| # | Decision | Evidence | Options | Recommendation | Status |
|---|---|---|---|---|---|
| DN-e3.1 | **Default model** (MAE-136 AC2) | No saved default; `--model` is a hard pin that binds every chain step, critic and swarm worker and bypasses the cost router (`turns/service.py:620`, MAE-191). Readers of the default: `_shape` `ui/routes/runs.py:169-173`, follow-up `ui/runs.py:405,431-432`, awaiting `ui/routes/awaiting.py:146`, catalogue `catalog.py:73-88`, header `routes/project.py:96-99`. `.open-maestro/config.yaml` holds a secret and is reset by its writer on a parse error (`supabase_publisher.py:57-73`). SPA caches `/api/models` forever (`runQueries.ts:104-119`). | A: a **persisted pin** in a new `.open-maestro/console.yaml`. B: a `pin_mode: all_steps \| router_fallback` switch. C: a router preference (bias scoring in `factory.py:160-258`). | **A, with no `pin_mode` key in v1.** `console.yaml` = `{default_model: <id\|alias>}` (runtime derived by `runtime_for_model`, `factory.py:261-300`; a console started with `--runtime` refuses a model that runtime cannot serve: `422 model_not_on_runtime`). Loaded by `build_console_context` when `--model` is absent; `--model` wins and the card says "set by --model". `GET/PATCH /api/console/settings` (If-Match etag on the file's mtime+sha, `409 drift`); PATCH validates with `unknown_pin` (`runs.py:120-141`), writes atomically (`os.replace`, as `ui/registry.py:191-205`), then sets `ctx.default_model`/`default_runtime`. `null` clears the key (the router decides). The SPA invalidates `runKeys.models` and the project query on success. The card says "Pins every step: chain, critic and swarm. Clear it to let the router choose." **Against B:** `router_fallback` would only apply when `select_for_task` returns None, which is the inert agent-`model:` behaviour (research trap 3), so it would look set and change nothing. C is a new routing product; file it if operators ask. | Proposed |
| DN-e3.2 | **`models.yaml` is dead** | `ModelResolver.from_file`/`load_model_config` (`config/models.py:171-207`) have no runtime caller; only packaged `providers:` is read (`models.py:63-75`). Design §6 line 122 and `default_models.yaml:2` advertise the override. | A: delete the loader and fix the docs. B: wire it (a third precedence rule, home beats project: trap 6). | **A.** Delete `from_file`, `load_model_config` and the re-export in `config/__init__.py`; correct the `default_models.yaml:2` comment and design §6; on console/REPL start, a `~/.open-maestro/models.yaml` or `./.open-maestro/models.yaml` gets one warning naming `capabilities.yaml`. Admin edits target **project** `capabilities.yaml` only. | Proposed |
| DN-e3.3 | **Safe YAML editing** | `_load_yaml` raises `RuntimeError` (`capabilities.py:741-749`) and `GET /api/models`, pin validation and runtime selection do not catch it (trap 4). Every writer uses `yaml.safe_dump`, so comments are lost (trap 5). Precedence: project > home (`capabilities.py:519-531`). | Write path A: rewrite project `capabilities.yaml` (validate → `.bak` → atomic replace → 409 on drift). B: a UI-owned overlay `.open-maestro/capabilities.console.yaml` merged last (keeps comments; adds a fourth tier to explain). | **A**, plus a degrade path. Per edit: load the merged registry with the candidate project file in memory, build every entry with `ModelCapability.from_dict` (`capabilities.py:213-243`), refuse with `422 invalid_capability {field, message}` on any error; else copy the current file to `capabilities.yaml.bak`, `mkstemp` + `os.replace` in `.open-maestro/`, precondition `If-Match` = sha256 of the file bytes (not mtime alone: the plan-etag TOCTOU, `mutations.py:106-115`) → `409 drift`. If the file has `#` comments the response carries `has_comments: true` and the sheet warns before saving (OQ-e3-4). **Editable in v1, per existing model only:** `capabilities.tier`, `capabilities.cost_level`, `price_input_per_million`, `price_output_per_million`. **Not editable:** `identifiers`, `aliases`, `endpoint` (`base_url`, `api_key_env`), new models, `routing.fallback_order` (home only, `quota.py:79-96`), the home file. No `enabled` flag: it does not exist and would need router exclusion; availability is shown, not set. **Degrade:** `GET /api/models` catches the load error and answers 200 `{models: <packaged only>, default, config_error: {file, message}}`; `unknown_pin` answers `422 config_error` instead of 500; Launch and Ask show a banner linking to Admin › Models. | Proposed |
| DN-e3.4 | **Per-agent pins** | The router picks first; agent `model:` is used only when `select_for_task` returns None (`pm.py:729-743`; chain `chain.py:1253-1254`). 45 bundled agents say `smart`, 2 `reasoning` (`agents/definition.py:26,113`). Binding needs PM/chain changes and REPL golden coverage. | A: out of e3; read-only display. B: build binding semantics in e3. | **A.** Admin › Agents shows each agent's declared `model:` with "Fallback only: the router picks first; used when it finds no model." Follow-up **MAE-299** (Backlog) for binding semantics. | Proposed |
| DN-e3.5 | **Quota and latency** | Quota is the console's own `_exhausted` set (`quota.py:24-28`), no counters, reset = restart. Latency is keyed by runtime identifier (`claude-haiku-4-5-20251001`), not catalogue id; EMA writes unlocked (`latency.py:54-80`, trap 8). | A: read-only plus a per-console Clear. B: persist quota. C: a latency editor. | **A.** `GET /api/admin/models` rows carry `quota: {exhausted: bool, scope: "this console since <started>"}` and `tokens_per_second`, joined through `identifiers.values()`; unmatched keys are listed raw under "Other measurements". `POST /api/admin/quota/clear` calls `quota.clear()` (`:75`) and returns the cleared keys; the button says "Clears this console only". No new persistence; no latency writer. Availability probes cost up to 2 s (`availability.py:36-60`, trap 12): the page fetches once, no polling. | Proposed |
| DN-e3.6 | **Usage rollups coverage** | Records pruned to newest 200 per finalize (`records.py:69,352-365`); only playbook runs carry `milestone_id` (`records.py:611-620`), follow-ups have none (`ui/runs.py:417-435`, `routes/awaiting.py:140-150` *verified*); claude-cli cost is notional under a login and unflagged (research §E.11); no cache tokens. `list_recent` parses every YAML per call (`records.py:507-516`). | Coverage: A: roll up the records that exist, state coverage. B: an append-only `usage.ndjson` ledger. C: raise keep to 500. Attribution: inherit the source's milestone on follow-ups. Basis: add `cost_basis`. | **A**, plus two record changes. (1) Follow-ups (Run detail and Inbox answers) copy `epic_id`/`milestone_id` from the source record (a `TurnRequest` attribution field the recorder uses instead of `state`). (2) New records carry `cost_basis: reported \| estimated \| notional \| null`: `notional` for claude-cli without `ANTHROPIC_API_KEY` in the console env (the only login signal, `availability.py:133,189`) and for scripted; `estimated` for openai-sdk (registry prices, `openai_sdk.py:408-426`); `reported` for an API-key runtime that reports cost; `null` when `cost` is null. Older records read `null` ("unknown"). `GET /api/usage?group_by=milestone\|agent\|model\|runtime` returns sums, "n of m priced", a per-basis breakdown and `coverage {runs, oldest, newest, keep: 200}`; memoised on `(runs dir mtime, count)`. Null milestone → "Unattributed". **Against C:** it moves the cliff, not removes it, and multiplies the parse cost by 2.5 on every rollup; if coverage proves short, B is the fix (new story, not e3). | Proposed |
| DN-e3.7 | **Sources and skills** | `sync_source` runs `git clone/fetch/reset --hard` with no timeout (`sync.py:66-87,182-194`); `SourceRegistry.save` is non-atomic (`config.py:74-88`); agents load once (`bootstrap.py:168`); `TurnService` is built per run from `ctx.registry` (*verified* `ui/runs.py:613-616`), and `load_agent_registry` already wraps sync + tier loading (*verified* `bootstrap.py:93-113`). | A: read-only listing + Sync now with an in-process reload. B: read-only + Sync now + "restart required" banner. C: also add/remove sources. | **A.** Feasible because the registry is read per run. `POST /api/admin/sources/{kind}/{name}/sync` → 202; refused `409 run_in_progress` while a run holds the lock and `409 sync_in_progress` while one runs; the sync runs in `asyncio.to_thread` with `subprocess.run(..., timeout=60)` added in `sync.py` (the child is killed on timeout); then `ctx.registry = ctx.reload_agents()` (a callable injected at bootstrap that re-runs `load_agent_registry` with `skip_sync=True`), swapped under the run lock. State `idle\|running\|ok\|failed\|timeout` is on `GET /api/admin/sources` and a bus event `admin.sources.synced`. `SourceRegistry.save` becomes atomic. Fallback to B if the swap shows any race in review. Add/remove stays CLI. Skills: a new `list_skills(dirs)` accessor over `SkillRegistry` (`skills/registry.py:63-130`), read-only. | Proposed |
| DN-e3.8 | **MCP view** | `load_mcp_config` resolves one of five files (`mcp/config.py:28-76`); the console uses a startup snapshot (`bootstrap.py:180`, trap 13); `env` may hold secrets; no health probe exists, and `MCPClient.__aenter__` would spawn the server. | A: read-only listing, masked. B: add a probe. | **A.** `GET /api/admin/mcp` → `{file, servers: [{name, command, args (secret-like masked), env_keys: [names], env_values: "hidden"}], differs_from_running: bool}`. Header: "Contents of <file>. The running console loaded its copy at start." No probing, no editing. | Proposed |
| DN-e3.9 | **Hub mode** | 92 `Path.cwd()` sites in code (design said 80); `EventBus` singleton (`events/bus.py:33-39`); module-global quota; no `--project` flag (`ui/launch.py:212`). | A: write-up only. B: start a `--project` flag. | **A.** `docs/findings/hub-mode-investigation.md` (S5): cwd census by file, process globals, three options (status quo per-process consoles, a `--project` flag, an in-process hub), effort, risks incl. MAE-172/173, and a go/no-go with the D-5 impact. No code. | Proposed |
| DN-e3.10 | **Secrets masking** | The API serves no secrets today (research §G). Holders: `mcp.json` env/args, `endpoint.api_key_env` targets (`capabilities.py:187-211`), `dashboard.project_token` (`supabase_publisher.py:43-73`), URL credentials (`redact.py:87`), source URLs, `OPEN_MAESTRO_UI_TOKEN`. Helpers: `is_secret_key`, `_scrub` (`events/redact.py:115-156`). Auth inherited (`ui/auth.py:155-176,214-248`; 64 KB cap `:44`). | A: one masking module used by every admin route, plus a redaction test over all routes. B: per-route ad hoc masking. | **A.** `ui/masking.py` (S0) wraps `events/redact.py`: env values → never sent (names only); `api_key_env` → `{name, set: bool}`; URLs → credentials stripped via `_URL_CREDENTIAL_RE`; any arg whose preceding flag or `KEY=` part passes `is_secret_key` → `"<redacted>"`; `config.yaml` is never read by admin routes. S6 adds `tests/test_ui_admin_redaction.py` (style of `tests/test_ui_hardening.py`) planting values in every holder and asserting none appears in any new response, plus a parametrised Origin/cookie/413 check over every new mutation route. | Proposed |

## 3. Slices

Sizes as in e2.1 (S ≈ ≤1 day / <300 lines, M ≈ 2–3 days, L ≈ 4–6 days). Delivery rule: one branch per slice `feat/e3-Sn-<slug>`, one PR, squash-merge, CI plus code-critic; characterization tests first for `turns/` and `config/`. **Contract changes follow DN-e2-10:** Pydantic models in `ui/contract.py` with `response_model=`, `scripts/dump_openapi.py` → `docs/api/openapi.json`, `npm run gen:api` → `ui/src/api/schema.d.ts` (CI drift check `.github/workflows/ci.yml:58-63`), one example per new response in `tests/fixtures/api/`, validated by `tests/test_api_contract_e2.py` and `ui/src/api/contract.test.ts`; new routes are added to `ui/src/test/routesRuns.ts` and the dev mock `ui/mock/server.mjs`. Admin UI uses native controls as Ask and Launch do (`components/ModelOptions.tsx`) and the sheet pattern of `screens/milestones/StatusActions.tsx:80-210` (etag sent back, server refusal shown, invalidate on success); no new DS form primitives.

### 3.1 Dependency order and parallelism

| Slice | Stories | Size | Depends on (hard) | Runs in parallel with |
|---|---|---|---|---|
| S0 Admin shell, masking, fixtures, hygiene | MAE-288, MAE-289 | S | — | S5 |
| S1 Console default model | MAE-290 | M | S0 (UI only; backend may start at once) | S2, S3, S4, S5 |
| S2 Models table and safe capability editing | MAE-291, MAE-292 | L | S0 | S1, S3, S4, S5 |
| S3 Agents, sources, skills, MCP + Sync now | MAE-293, MAE-294 | M | S0 | S1, S2, S4, S5 |
| S4 Usage rollups and record attribution | MAE-295, MAE-296 | M | S0 (UI only) | S1, S2, S3, S5 |
| S5 Hub-mode investigation | MAE-297 | S | — | all |
| S6 Security pass | MAE-298 | S | S1, S2, S3, S4 merged | S5 |

Merge order: S0 → (S1, S2, S3, S4 in any order, regen contracts after each rebase) → S6. S5 any time.

### S0 Admin shell, masking, fixtures, hygiene (MAE-288, MAE-289)

- **Scope.** **C** `ui/src/screens/admin/AdminLayout.tsx` (tabs Models, Agents, Sources & skills, MCP, Usage; each `/admin/<tab>`, deep-linkable), `ui/src/screens/admin/Models.tsx` (two mount points: `DefaultModelCard` for S1, `ModelsTable` for S2; placeholders until then), one placeholder file per other tab; **M** `ui/src/App.tsx:47-59` (`/admin/*`), `ui/src/layout/Shell.tsx:104` (`PlannedNavItem` → `NavItem`). **C** `src/open_maestro/ui/masking.py` (DN-e3.10). **C** demo fixture `ui/demo/fixture-project/dot-open-maestro/capabilities.yaml` (one override: `claude-haiku` `capabilities.cost_level`, with a `#` comment) and `mcp.json` (server `demo-tracker`, `env: {TRACKER_TOKEN: "demo-secret-not-real"}`, `args: ["--api-key", "demo-secret-not-real"]`). **Hygiene (DN-e3.2):** delete `ModelResolver.from_file`, `load_model_config` (`config/models.py:171-207`) and the `config/__init__.py:3-5` export; one start-up warning when a `models.yaml` exists; fix `default_models.yaml:2` and design §6 line 122.
- **Out of scope.** Any admin API route; data on the tabs.
- **API & contract.** None (no route).
- **Tests.** `tests/test_ui_masking.py` (new: env names only, `api_key_env` → `{name, set}`, URL credentials, `--api-key` arg, `KEY=value` arg); `tests/test_models_yaml_ignored.py` (new: warning once, nothing loaded); `tests/test_demo_mode.py` (the copy carries both new files); Vitest `AdminLayout.test.tsx` (new: tabs and deep links); Playwright `ui/e2e/layout.spec.ts` (Admin enabled), demo walkthrough unchanged.
- **Observable QA artifact.** "On `maestro --ui --demo`, the sidebar Admin item opens `/admin/models`; `/admin/usage` typed in the address bar opens the Usage tab; `grep -rn 'load_model_config\|from_file' src` prints nothing."
- **Exit.** X-8; shell merged before S1–S4 UI work rebases.

### S1 Console default model (MAE-290)

- **Scope.** **C** `src/open_maestro/ui/console_settings.py` (`ConsoleSettingsFile`: load, sha etag, atomic save; refuse to write a symlink), `src/open_maestro/ui/routes/settings.py` (+ one line in `ui/app.py`); **M** `ui/bootstrap.py` (read `console.yaml` when `--model` is absent; remember the source `cli\|file\|none`), `ui/contract.py`; **C** `ui/src/screens/admin/DefaultModelCard.tsx`, `ui/src/api/adminQueries.ts` (settings query + mutation; invalidates `runKeys.models` and the project query). **Step 0:** confirm on the demo that a model pin with the scripted runtime records `model: <pin>` (the opening record copies `req.model`, `records.py:611-621`) and the scripted runtime does not overwrite it at finalize; if it does, the demo QA uses `GET /api/runs/<id>` `model` from the opening record and the PR states it.
- **Out of scope.** `pin_mode`, router preferences, per-agent pins, default runtime or agent editing.
- **API & contract.** `GET /api/console/settings` → `ConsoleSettings {default_model, default_runtime, source, file, etag}`; `PATCH /api/console/settings {default_model: str \| null}` with `If-Match` → 200 `ConsoleSettings`; `422 unknown_pin`, `422 model_not_on_runtime`, `409 drift`, `409 run_in_progress` (OQ-e3-2). Fixtures `console-settings.json`.
- **Tests.** `tests/test_console_settings.py` (new: load/save, etag, symlink refused, `--model` wins, switcher-spawned console reads the file); `tests/test_ui_console_settings.py` (new: each status code; file unchanged on refusal; next `_shape` uses the new pin; follow-up and awaiting paths read the new default); Vitest `DefaultModelCard.test.tsx` (new: "pins every step" text, set by `--model` disables the select, refusal shown, invalidation); Playwright `ui/e2e/admin-models.spec.ts` (new: set `claude-haiku`, launch design-001, Run detail shows the model).
- **Observable QA artifact.** "After `PATCH /api/console/settings {\"default_model\":\"claude-haiku\"}` on the demo console, launch design-001; `.open-maestro/runs/<id>.yaml` shows `model: claude-haiku` and `.open-maestro/console.yaml` shows `default_model: claude-haiku`."
- **Exit.** X-1.

### S2 Models table and safe capability editing (MAE-291, MAE-292)

- **Scope.** **C** `src/open_maestro/config/capability_writer.py` (validate candidate, `.bak`, `mkstemp` + `os.replace`, sha etag, `has_comments`), `src/open_maestro/ui/routes/admin_models.py`, `ui/src/screens/admin/ModelsTable.tsx`, `ui/src/screens/admin/CapabilityEditSheet.tsx`, `ui/src/components/ConfigErrorBanner.tsx`; **M** `ui/routes/catalog.py` (catch the load error → `config_error`), `ui/routes/runs.py` (`unknown_pin` → `422 config_error`), `ui/contract.py`, `ui/src/screens/Launch.tsx` and `ui/src/screens/Ask.tsx` (banner mount only), `ui/src/api/adminQueries.ts` (S2 block). Latency join reads `LatencyCache.load()`; quota reads `quota.exhausted()`.
- **Out of scope.** Home `capabilities.yaml`; `identifiers`, `aliases`, `endpoint`, new models, `routing.fallback_order`; an `enabled` flag; latency writes; caching `list_runtimes`.
- **API & contract.** `GET /api/admin/models` → `AdminModels {rows: [{id, name, provider, runtimes, tier, cost_level, price_input_per_million, price_output_per_million, available, unavailable_reason, quota: {exhausted, scope}, tokens_per_second, overridden_fields, endpoint: {runtime, base_url (masked), api_key_env: {name, set}} \| null}], other_latency: [{key, tokens_per_second}], project_file: {path, exists, etag, has_comments}, config_error}`; `PATCH /api/admin/capabilities/{model_id}` (`If-Match`) `{tier?, cost_level?, price_input_per_million?, price_output_per_million?}` → 200 row; `422 invalid_capability`, `404 unknown_model`, `409 drift`; `POST /api/admin/quota/clear` → `{cleared: [..]}`; `GET /api/models` additive `config_error`. Fixtures `admin-models.json`, `models-config-error.json`.
- **Tests.** `tests/test_capability_writer.py` (new: valid edit round-trips through `CapabilityRegistry.load`; invalid enum → file byte-identical; `.bak` holds the previous bytes; stale etag; comment detection; `model_id` with `/` or `..` → 404); `tests/test_ui_admin_models.py` (new: latency join via identifiers with a temp HOME `latency.yaml`, conftest HOME isolation `tests/conftest.py:28-40`; quota clear; corrupted project file → `/api/models` 200 `config_error`, launch with no pin 202, pin → 422 `config_error`); `tests/test_capabilities.py` (unchanged, must stay green); Vitest `ModelsTable.test.tsx`, `CapabilityEditSheet.test.tsx` (new: comment warning, drift refusal), `Launch.test.tsx` (banner); Playwright `ui/e2e/admin-models.spec.ts` (edit claude-haiku `cost_level`, row and Launch card update).
- **Observable QA artifact.** "On the demo, set claude-haiku cost level to `high` in Admin › Models; `.open-maestro/capabilities.yaml` shows `cost_level: high` and `capabilities.yaml.bak` holds the old file; then write `models: [` into `capabilities.yaml` by hand and reload Launch: it shows the config-error banner and `GET /api/models` answers 200 with `config_error.file` ending `capabilities.yaml`."
- **Exit.** X-2, X-3.

### S3 Agents, sources, skills, MCP and Sync now (MAE-293, MAE-294)

- **Scope.** **C** `src/open_maestro/ui/routes/admin_registry.py` (agents, sources, skills, MCP, sync), `src/open_maestro/ui/source_sync.py` (job state, one at a time, run-lock check, thread + timeout, registry swap); **M** `sources/sync.py` (`timeout=` on every `subprocess.run`, `:66-87`), `sources/config.py` (`save` atomic), `skills/registry.py` or `agents/loader.py` (`list_skills(dirs)` accessor only), `ui/bootstrap.py` (inject `reload_agents`), `ui/contract.py`; **C** `ui/src/screens/admin/Agents.tsx`, `SourcesSkills.tsx`, `Mcp.tsx`, `ui/src/api/adminQueries.ts` (S3 block). Agent rows report the tier from `interactive._resolve_agent_tiers` (`interactive.py:1626-1640`).
- **Out of scope.** Add/remove sources; editing agents, skills or `mcp.json`; MCP health; per-agent pins (MAE-299).
- **API & contract.** `GET /api/admin/agents` → `[{id, name, role, tier, declared_model, model_note, skills, read_only}]`; `GET /api/admin/sources` → `[{name, kind, url (masked), ref, last_sync, last_remote_head, stale, sync: {state, finished_at, message}}]`; `POST /api/admin/sources/{kind}/{name}/sync` → 202 `{state: "running"}`, `404 unknown_source`, `409 run_in_progress`, `409 sync_in_progress`; SSE `admin.sources.synced {name, kind, state, agents_reloaded}`; `GET /api/admin/skills` → `[{id, name, tags, origin}]`; `GET /api/admin/mcp` (DN-e3.8). Fixtures `admin-agents.json`, `admin-sources.json`, `admin-skills.json`, `admin-mcp.json`, `event-admin-sources-synced.json`.
- **Tests.** `tests/test_sources.py` (extended: timeout kills git and raises; atomic save); `tests/test_ui_admin_registry.py` (new: tiers; `model_note`; MCP env values absent; `differs_from_running`); `tests/test_ui_admin_sync.py` (new: a local bare git repo as source adds an agent → `GET /api/agents` lists it; run active → 409; concurrent → 409; fake `git` that sleeps → `timeout`, registry unchanged); Vitest `Agents.test.tsx`, `SourcesSkills.test.tsx`, `Mcp.test.tsx` (new); Playwright `ui/e2e/admin-registry.spec.ts` (new: demo MCP tab shows `TRACKER_TOKEN` with "value hidden" and never the value).
- **Observable QA artifact.** "On the demo, Admin › MCP lists `demo-tracker` with env key `TRACKER_TOKEN` and 'value hidden'; `curl -s $C/api/admin/mcp | grep -c demo-secret-not-real` prints 0. With a local git source holding one new agent, Sync now ends `ok` and `curl -s $C/api/agents` lists that agent without a restart."
- **Exit.** X-4 (with S6), X-5.

### S4 Usage rollups and record attribution (MAE-295, MAE-296)

- **Scope.** **M** `turns/models.py` (`TurnRequest.attribution: tuple[epic_id, milestone_id] | None`), `turns/records.py` (opening record uses `attribution` when set; additive `cost_basis`), `turns/service.py` (sets `cost_basis` at finalize from the runtime kind and the console env), `ui/runs.py` (`start_follow_up` copies the source's attribution, `:417-435`), `ui/routes/awaiting.py` (answer follow-up copies it, `:140-150`); **C** `src/open_maestro/turns/usage_rollup.py` (group, sums, priced, basis breakdown, coverage, memo), `src/open_maestro/ui/routes/usage.py`; **M** `ui/contract.py`; **C** `ui/src/screens/admin/Usage.tsx`, `ui/src/api/usageQueries.ts`; **M** `ui/src/screens/Dashboard.tsx:221-255` (Usage panel reads `/api/usage`; client-side sum over `GET /api/runs` deleted; adds per-milestone spend for the current epic). Demo fixture: one follow-up record of a design-blueprint run (attributed) and `cost_basis: notional` on two existing records (others stay `null` = "unknown").
- **Out of scope.** A usage ledger file; raising `DEFAULT_KEEP`; cache tokens; back-filling `cost_basis` or milestones on old records.
- **API & contract.** `GET /api/usage?group_by=milestone|agent|model|runtime&since=<iso>` → `UsageRollup {group_by, groups: [{key, label, runs, tokens_in, tokens_out, cost, priced, unpriced, by_basis: {reported, estimated, notional, unknown}}], totals, coverage: {runs, oldest, newest, keep}}`; `422 invalid_group_by`; `GET /api/runs/{id}` additive `cost_basis`. Fixtures `usage-milestone.json`, `run-detail.json` updated.
- **Tests.** `tests/test_usage_rollup.py` (new: sums equal records; null cost → unpriced; null milestone → Unattributed; coverage at 200; memo invalidated after a finalize); `tests/test_run_records.py` (extended: `cost_basis` per runtime; older record loads `null`); `tests/test_ui_followup.py`, `tests/test_ui_awaiting.py` (extended: follow-up carries the source's milestone); `tests/test_ui_usage.py` (new); goldens unchanged; Vitest `Usage.test.tsx` (new: coverage line, notional label), `Dashboard.test.tsx`; Playwright `ui/e2e/admin-usage.spec.ts` (new).
- **Observable QA artifact.** "On the demo, `curl -s '$C/api/usage?group_by=milestone'` lists `design-blueprint`, `execution-planning`, `intake-discovery` and `Unattributed`, and `coverage.runs` equals `ls .open-maestro/runs/*.yaml | wc -l`; after a follow-up from a design-001 run, its record shows `milestone_id: design-blueprint` and the design-blueprint `runs` count rises by one."
- **Exit.** X-6.

### S5 Hub-mode investigation (MAE-297)

- **Scope.** **C** `docs/findings/hub-mode-investigation.md`: a re-run `Path.cwd()` census by file (research §F counts 92 in code), process globals (`events/bus.py:33-39`, `quota.py:28`, `ConsoleContext`, project-scoped capability/MCP resolution), options with effort and risk, MAE-172/173 assessed, a go/no-go and the D-5 change it implies.
- **Out of scope.** Any code; a `--project` flag.
- **API & contract.** None. **Tests.** None (docs).
- **Observable QA artifact.** "`docs/findings/hub-mode-investigation.md` exists on `main`, its last section is headed 'Recommendation' and states 'go' or 'no-go' with the D-5 wording to adopt."
- **Exit.** X-7.

### S6 Security pass (MAE-298)

- **Scope.** **C** `tests/test_ui_admin_redaction.py` (plants values in `mcp.json` env and args, an `endpoint.api_key_env` target, a source URL with credentials, `dashboard.project_token`, and `OPEN_MAESTRO_UI_TOKEN`; GETs every new route and `/api/models`; asserts none appears), a parametrised auth test over every new mutation route (foreign `Origin` → 403 `forbidden_origin`, no cookie → 401, 64 KB + 1 → 413); **C** `docs/security/scan-report-e3-<date>.md` (new routes; file writes: symlinks, `model_id`/source-name traversal, `.bak` permissions; sync subprocess arguments; MAE-179 status); fixes found by the scan in the owning files.
- **Out of scope.** MAE-179 itself (e2.2) unless OQ-e3-3 moves it here.
- **API & contract.** None expected.
- **Tests.** As above; `tests/test_ui_hardening.py` green.
- **Observable QA artifact.** "`uv run pytest tests/test_ui_admin_redaction.py -q` passes and `grep -c 'demo-secret-not-real' docs/security/scan-report-e3-*.md` prints 0; the report lists every new route with its auth result."
- **Exit.** X-4, X-8.

### 3.2 Shared files and owners

| Shared file | Slices | Rule |
|---|---|---|
| `ui/contract.py` | S1–S4 | each appends its own block |
| generated `docs/api/openapi.json`, `ui/src/api/schema.d.ts` | S1–S4 | never merged by hand: regen after each rebase |
| `ui/src/api/adminQueries.ts` | S1, S2, S3 | created by S1 or whichever merges first; one block per slice |
| `ui/bootstrap.py` | S1, S3 | S1 `console.yaml` read; S3 `reload_agents` injection; small, disjoint hunks |
| `ui/src/screens/admin/Models.tsx` | S0, S1, S2 | S0 owns the page; S1 and S2 fill their mount only |
| `ui/routes/runs.py` | S2 | `unknown_pin` only |
| `ui/runs.py`, `ui/routes/awaiting.py`, `turns/*` | S4 | S4 only |
| demo fixture `dot-open-maestro/` | S0, S4 | S0 new files; S4 run records only |
| `ui/mock/server.mjs`, `ui/src/test/routesRuns.ts` | S1–S4 | append only |

## 4. Contract changes

| Method / event | Slice | Change |
|---|---|---|
| `GET`/`PATCH /api/console/settings` | S1 | new; `ConsoleSettings`; fixture `console-settings.json` |
| `GET /api/admin/models` | S2 | new; `AdminModels`; fixture `admin-models.json` |
| `PATCH /api/admin/capabilities/{model_id}` | S2 | new; If-Match; `invalid_capability`, `drift`, `unknown_model` |
| `POST /api/admin/quota/clear` | S2 | new |
| `GET /api/models` | S2 | additive `config_error`; fixture `models-config-error.json` |
| `GET /api/admin/agents`, `/sources`, `/skills`, `/mcp` | S3 | new; four fixtures |
| `POST /api/admin/sources/{kind}/{name}/sync`; SSE `admin.sources.synced` | S3 | new |
| `GET /api/usage` | S4 | new; `UsageRollup`; fixture `usage-milestone.json` |
| `GET /api/runs/{id}`; run record YAML | S4 | additive `cost_basis`; follow-ups carry `epic_id`/`milestone_id` |

## 5. Open questions

| ID | Question | Owner | Needed by | Status |
|---|---|---|---|---|
| OQ-e3-1 | Ratify DN-e3.1..10 (or override per row) | Product owner via PM | before S1 starts | Open |
| OQ-e3-2 | Changing the default while a run is active: refuse (`409 run_in_progress`) or apply from the next launch? A queued follow-up and an Inbox answer read the default when they start (`ui/runs.py:431-432`, `awaiting.py:146`). Recommended: refuse; the operator waits seconds and nothing changes mid-conversation. | PM | S1 | Open |
| OQ-e3-3 | e3 adds the first routes that write project config. Must MAE-179 (per-origin session secret, e2.2) merge before v4.4.0 ships them? Recommended: yes; otherwise S6 records the accepted risk in the scan report. | PM / security | before S6 | Open |
| OQ-e3-4 | Comments in project `capabilities.yaml`: rewrite with `.bak` and a warning (recommended, DN-e3.3 A) or a UI-owned overlay file (B)? | PM | S2 | Open |
| OQ-e3-5 | Demo console writes (`console.yaml`, `capabilities.yaml`) land in the temp copy, deleted at exit. Allow them? Recommended: yes (the demo must show the change). | PM | S1, S2 | Open |
| OQ-e3-6 | Is "claude-cli with no `ANTHROPIC_API_KEY` in the console env" a good enough signal for `cost_basis: notional`? The client uses a subscription login (OQ-e2.1-2). Recommended: yes; the UI labels it "notional (login)". | PM | S4 | Open |
| OQ-e3-7 | Who takes the hub-mode go/no-go, and by when? | PM / tech lead | after S5 | Open |

## 6. Verification plan

1. **Per PR.** CI: pytest, Vitest, OpenAPI and `schema.d.ts` drift, goldens, Playwright; code-critic review; the slice's observable QA artifact pasted in the PR body.
2. **QA on the demo** (no spend) after S0–S4 merge: X-1..X-6 in order on `maestro --ui --demo`, with `curl` captures and screenshots of each Admin tab, filed as `docs/qa/e3-admin-qa-report.md`.
3. **Live check** (claude-cli login, a scratch project, under $0.50): set the default to `claude-haiku`, run one playbook prompt, confirm the record's model and `cost_basis: notional`; Sync now on the default skill source; cancel nothing.
4. **Security** after S6: the scan report, `test_ui_admin_redaction.py`, and the OQ-e3-3 outcome.
5. **Close-out:** traceability rows `MET`, plan v0.2.0, MAE-136 and MAE-288..298 → Done, release v4.4.0.

## 7. Risks

| Risk | Mitigation |
|---|---|
| A UI default silently pins every step and raises cost (trap 2) | DN-e3.1 copy on the card; S1 Vitest pins it; Launch's cost tier already reflects the default (`catalog.py:73-88`) |
| A write breaks Launch/Ask (trap 4) | Validate the full merged registry before replace; `.bak`; `config_error` degrade; X-2 |
| Comments lost on save (trap 5) | `has_comments` warning; `.bak`; OQ-e3-4 |
| Registry swap races a starting run | Swap under the run lock; sync refused while a run is active; fallback to "restart required" (DN-e3.7 B) |
| `git` hangs or rewrites sources other consoles read (trap 9) | 60 s timeout with kill; other consoles read sources at their next start only; noted in the UI |
| Per-milestone totals undercount (trap 10) | Coverage line on every rollup; follow-ups attributed; ledger is a later story |
| Mixed cost meaning (trap 11) | `cost_basis` going forward; "unknown" for older records; "n of m priced" |
| Availability probes stall the page (trap 12) | One fetch, no polling |
| Secrets leak through a new route | One masking module; S6 redaction test over all routes; OQ-e3-3 |
| Contract conflicts across four parallel slices | Append-only blocks; regen after rebase (§3.2) |

### 7.1 Deferred and carried items

| Item | Ref | Deferred to |
|---|---|---|
| Per-agent model pins that bind | DN-e3.4 | MAE-299 (Backlog) |
| Router preference / max cost level | DN-e3.1 C | new story when asked |
| Usage ledger beyond 200 runs | DN-e3.6 B | new story when coverage proves short |
| Model `enabled` flag; endpoint and alias editing | DN-e3.3 | new story |
| Add/remove sources from the UI; MCP probe | DN-e3.7, 3.8 | new stories |
| Hub mode code | DN-e3.9 | after the S5 go/no-go |
| MCP temp files never deleted (`claude_cli.py:529`) | research trap 13 | new story (not e3) |
| MAE-179, 180, 166, 169, 170 | e1/e2 scans | e2.2 (MAE-179 per OQ-e3-3) |

## 8. Story index

| Story | Summary | Slice | Status |
|---|---|---|---|
| MAE-136 | Models, agents, sources and usage admin (epic-level; ACs met through the slice stories) | all | Backlog |
| MAE-288 | Admin section shell, masking helper and demo fixtures | S0 | Backlog |
| MAE-289 | Delete the dead `models.yaml` loader and correct the docs | S0 | Backlog |
| MAE-290 | Console default model persisted in `console.yaml` and used by the next run | S1 | Backlog |
| MAE-291 | Admin › Models table: availability, quota and latency | S2 | Backlog |
| MAE-292 | Safe capability editing in project `capabilities.yaml`; `/api/models` degrades on bad config | S2 | Backlog |
| MAE-293 | Admin views for agents, sources, skills and MCP (read-only, secrets masked) | S3 | Backlog |
| MAE-294 | Sync now: bounded source sync with in-process agents reload | S3 | Backlog |
| MAE-295 | Run records attribute spend: follow-ups inherit the milestone; `cost_basis` recorded | S4 | Backlog |
| MAE-296 | Usage rollups (`GET /api/usage`), Admin › Usage and Dashboard per-milestone spend | S4 | Backlog |
| MAE-297 | Hub-mode investigation write-up with a go/no-go | S5 | Backlog |
| MAE-298 | Admin security pass: redaction and auth tests over every new route, scan report | S6 | Backlog |
| MAE-299 | Per-agent model pins bind (follow-up, not e3) | — | Backlog |
