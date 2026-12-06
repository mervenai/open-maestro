# e3 Admin (MAE-136): pre-plan research

Date: 2026-12-06 · Base: `main` @ `ff2c232` (v4.3.0) · Read-only survey; no tests or servers run. · **Corrected 2026-12-06 (plan v0.2.0, critique #17, #18):** three line numbers fixed (`quota.py:31`, `bootstrap.py:178`, `claude_cli.py:531`); the `from_file` "callers" a grep finds under `tests/` are `spec_from_file_location` false positives (`tests/test_check_wheel.py:21`, `tests/test_api_contract_e2.py:59`); there are no test callers either.
Scope: design doc §6 (Admin row, line 122), §7.3 (line 146-150), roadmap row Phase 3 (line 286), D-5 (line 316); story MAE-136 and the security carry-overs.

MAE-136 AC (CSV): (1) Admin screens show model **availability, quota and latency**; (2) a **pinned model** is used by the **next run**; (3) completed-run cost **broken down per milestone**. Roadmap exit: "operator changes the default model; per-milestone spend visible". Main risk: safe YAML editing.

**Headline findings (read these first)**
1. `models.yaml` (user/project) is **dead config**: `ModelResolver.from_file`/`load_model_config` have no production callers. Only the *packaged* `providers` table is read. Editing `models.yaml` from the UI would change nothing.
2. There is **no persisted "default model"**. The console's default is `ConsoleContext.default_model` = the `--model` CLI flag, and it is a *pin* (binds every chain step, MAE-191). With no pin, the router picks per task. A UI-set default needs a new file plus an in-process update.
3. Per-agent `model:` frontmatter is a **fallback only**: the router's `select_for_task` wins first. Agent model pins do not bind today.
4. Quota is **process memory only** (no file). Latency is `~/.open-maestro/latency.yaml`, keyed by runtime identifier, and written without a lock.
5. Run records are **pruned to 200 on every finalize**, and free-form, Ask and follow-up runs carry **no `milestone_id`**. A rollup over records undercounts long-lived projects and leaves non-playbook spend unattributed.
6. No `/api/usage`. The Dashboard "Usage" panel sums `GET /api/runs`, which returns the newest 50 by default.
7. A malformed `capabilities.yaml` **raises** in `CapabilityRegistry.load`. `GET /api/models` and pin validation do not catch it, so a bad UI write would break Launch and Ask.

---

## A. Model configuration and routing

### A1. Files, loaders, precedence

| File | Locations searched | Loader | Merge rule | Cache |
|---|---|---|---|---|
| `default_models.yaml` (packaged) | `src/open_maestro/config/default_models.yaml` | `_packaged_providers()` `config/models.py:63-72` | only `providers:` is read, at import time (`_PACKAGED_PROVIDERS`, `models.py:75`) | **module-level, import time** |
| `models.yaml` (user/project) | explicit path, then `$OPEN_MAESTRO_CONFIG`, then `~/.open-maestro/models.yaml`, then `./.open-maestro/models.yaml` (`models.py:186-207`) | `load_model_config` → `ModelResolver.from_file` (`models.py:171-183`) | **first found wins**: home shadows project (`models.py:198-207`) | none, but **no production caller** (grep: only `tests/test_check_wheel.py`, `tests/test_api_contract_e2.py`) |
| `default_capabilities.yaml` (packaged, 21 models, `aliases:`, `identifiers: {runtime: id}`, `capabilities:` incl. `price_input/output_per_million`) | `config/default_capabilities.yaml` | `CapabilityRegistry.load` `config/capabilities.py:497-535` | base | none: **re-read from disk on every call** |
| `capabilities.yaml` | `$OPEN_MAESTRO_CAPABILITIES`, then `~/.open-maestro/capabilities.yaml`, then `./.open-maestro/capabilities.yaml` (`capabilities.py:519-531`) | same | deep merge, **later wins (project > home)**; `aliases`/`identifiers` replaced, `capabilities` merged per field (`_deep_merge_models` `capabilities.py:752-779`) | none |
| `capabilities.yaml` → `routing.fallback_order` | **home only** `runtime/quota.py:79-96` | `load_fallback_order` | n/a | none |
| `latency.yaml` | `~/.open-maestro/latency.yaml` only (`runtime/latency.py:40-52`) | `LatencyCache.load` | n/a | none |
| quota | none (memory) | `runtime/quota.py:31` `_exhausted: set[str]` | n/a | process lifetime |

Dataclasses: `ModelCapability` (`capabilities.py:213-243`), `Capabilities` (`:81-118`), `ModelEndpoint` (`:187-211`, carries `api_key_env`, an env var *name*), `CapabilityRegistry` (`:478-560`). `_load_yaml` raises `RuntimeError` on a parse error (`capabilities.py:741-749`).

`CapabilityRegistry.load()` call sites (all re-read the files): `ui/routes/catalog.py:36,105`, `ui/routes/runs.py:133`, `ui/data_handling.py:113`, `runtime/factory.py:273,319`, `runtime/availability.py:67`, `runtime/openai_sdk.py:358`, `orchestrator/pm.py:1140`, plus inside `ModelResolver()` (`models.py:103-111`, which *catches* the error and falls back to `_FALLBACK_ALIASES` `models.py:26-57`). `ModelResolver()` is built per use: `pm.py:729,1120`, `chain.py:1254,1280`, `review/blueprint.py:617`, `ui/routes/runs.py:192`, and each runtime `__init__` (`claude_cli.py:322`, `claude_sdk.py:135`, `kimi_cli.py:121`, `kimi_acp.py:332`, `openai_sdk.py:271`).

### A2. How a turn's model is chosen today

1. **Console default = CLI pin.** `ConsoleContext.default_runtime/default_model/default_agent` (`ui/bootstrap.py:73-75`) are filled from `--runtime/--model/--agent` (`bootstrap.py:194-196`; flags `cli.py:118,161`). The dataclass is **not frozen** (`bootstrap.py:54`).
2. The launch route fills unset body pins from them: `_shape` `ui/routes/runs.py:169-173`. A runtime-only pin that differs from the console's runtime gets `select_for_task` (MAE-220, `runs.py:178-193`). Pins are validated by `unknown_pin` (`runs.py:120-141`). Other readers of the default: follow-up `ui/runs.py:405,431-432`, awaiting answers `ui/routes/awaiting.py:146`, header trust note `ui/routes/project.py:96-99` (`data_handling`), catalogue default `catalog.py:73-88`.
3. `TurnService._select_runtime` (`turns/service.py:410-470`): a model pin implies its runtime via `runtime_for_model` (`runtime/factory.py:261-300`). With no pin, `select_runtime_for_task(profile, …, exclude=quota.exhausted())` scores every registry model (`factory.py:160-258`, `_build_candidates` `:303+`, which loads `LatencyCache` at `:320`).
4. `pin_runtime=req.runtime is not None or req.model is not None` (`service.py:620`): **any pin binds every chain step, critic pass and swarm worker** (MAE-191).
5. Inside PM (`orchestrator/pm.py:724-743`): an explicit model wins. Otherwise `select_for_task`. `agent.model` is used **only if that returns None**. Chain steps work the same way: `_unpinned_select` `chain.py:1247-1255`, `_model_on` `:1277-1282`.
6. REPL `/model <alias>` sets `state.model` for the session only (`interactive.py:353-357`). It is not persisted.
7. The router model for LLM routing is `turn_model or "fast"` (`service.py:578`).

**Where a UI-set default must live so the next run uses it without a restart.** No existing file holds a "default model". The `default:` alias in `capabilities.yaml` does *not* steer the router (aliases matter only for the `agent.model` fallback and alias pins). Options:
- (a) mutate `ctx.default_model`/`default_runtime` in-process **and** persist to a new project file (e.g. `.open-maestro/console.yaml`), read in `build_console_context` when `--model` is absent. This is required because switcher-spawned consoles get a fixed argv without `--model` (`ui/consoles.py:100-147`).
- (b) do not reuse `.open-maestro/config.yaml`: it holds `dashboard.project_token` (secret) and `settings_sources`, and its writer resets the whole file when it cannot parse it (`milestones/supabase_publisher.py:57-73`).

**Caches to invalidate:** the server has none (registry re-read per call). The **SPA** caches `/api/models` and `/api/agents` with `staleTime: Infinity` (`ui/src/api/runQueries.ts:104-119`); `/api/project` (`data_handling` depends on the default) must also refetch.

### A3. Per-agent pins and model → runtime

- The agent frontmatter `model:` (default `"default"`) is at `agents/definition.py:26,113`. Bundled agents: 45 `model: smart` and 2 `model: reasoning` (47 files in `agents/`). It is a fallback only (A2.5), so "per-agent pins" do not exist in practice.
- Model → runtime: `runtime_for_model` (`factory.py:261-300`): registry id, then alias, then per-runtime identifier, then fallback alias table. It prefers an available runtime, else the first declared. Identifier backend indirection: `ids_backend` (`models.py:78-91`, `claude-sdk` → `claude-cli` ids).

### A4. Quota and latency

- **Quota** (`runtime/quota.py`): `classify_quota_error` (401/403/402 or a balance-like body, `:31-47`), `mark_exhausted` (`:60`), called from `pm.py:503`, `chain.py:1192`, `review/blueprint.py:919`. It is consumed as `exclude=` in selection. **No file, no counters, no reset** except process restart (`clear()` `:75` has no production caller). A console can only show *its own* process's exhausted set; REPL processes have separate sets.
- **Latency** (`runtime/latency.py`): `latency.yaml` = `{measurements: {<runtime identifier>: {tokens_per_second: float}}}` (EMA α=0.3, `:66-80`). Written by `record_result` (`:125-144`) from `pm.py:1570-1575` after every non-error call, keyed by `config.model`, i.e. the runtime identifier (`claude-haiku-4-5-20251001`, `qwen3:8b`), **not** the registry id. It is a load-modify-`write_text`: no lock, not atomic (`:54-64`). It is user-global (across projects).

### A5. Existing write paths to reuse

- Atomic plus cross-process lock: `RunRecordStore._atomic_write` (`turns/records.py:297-318`) and `_amend_lock` `flock` on `runs/.amend.lock` (`:376-392`). The drift guard is mtime-based: `milestones/mutations.py:76-116` and `plan_etag` (`ui/routes/milestones.py:131-137`, 409 `drift` `:353-389`). There is a small TOCTOU between the stat and the save (`mutations.py:106-115`).
- Atomic registry writers: `ui/registry.py:191-205` (`os.replace`) and `ui/launch.py:92-105` (mkstemp, mode 0600).
- **Non-atomic writers** of admin files: `LatencyCache.save` (`latency.py:54-64`), `SourceRegistry.save` (`sources/config.py:74-88`) and `save_project_token` (`supabase_publisher.py:57-73`).
- No REPL or MCP command mutates models or capabilities. Sources are mutated only by CLI flags (C8).
- Agents cannot write any of these files: `security/shell_match.py:45-66` protects `config.yaml`, `capabilities.yaml`, `models.yaml`, `mcp.json`, `agents/**`.

### A6. Existing API and SPA use

All routes (prefix `/api`): `catalog.py` has `GET /models` → `ModelCatalog{models: ModelInfo[id,name,runtime,tier,cost_level,available], default: ConsoleDefault{runtime, model, chain, chain_supported, swarm_supported, chain_forced_reason, cost_tier}}` (`catalog.py:56-88`, contract `ui/contract.py:894-933`) and `GET /agents` → `AgentList{agents:[{id,name,role}]}` (`catalog.py:118-127`, `contract.py:936-947`). Others: `/health`, `/project`, `/project/init`, `/projects`, `/projects/{id}/pin|open`, `/milestones` (+restore, acknowledge-external, PATCH×2, POST, DELETE), `/prompts`, `/runs` (+preview, `{id}`, cancel, follow-up, 2 more GETs), `/awaiting-input` (+2 POST), `/interactions`, `/gates`, `/gates/docs`, `/gates/report`, `/reviews`, `/reviews/{id}/{persona}`, `/artifacts`, `/artifacts/diff`, `/memory/status|search` (+POST), `/todos` CRUD, `/session/reset`. **No `/api/usage`, `/api/admin/*`, `/api/sources`, `/api/mcp`, or `/api/skills`.**
SPA use: `useModels` (Launch `screens/Launch.tsx:70`, Ask `screens/Ask.tsx:35`, `screens/gates/ReviewCommand.tsx:20`); `useAgents` (Ask only, `Ask.tsx:34`). `GET /api/models` calls `list_runtimes()` on every request, which probes binaries and makes **HTTP probes with a 2 s timeout** (ollama/local endpoints, `runtime/availability.py:36-60`). It is not cached.

## B. Agents registry

7. Tiers: bundled (`_bundled_agents` in the wheel, else repo `agents/`, `agents/loader.py:22-29`), then `~/.open-maestro/agents`, then `./.open-maestro/agents`, then git agent sources. Later wins (`loader.py:102-131`; the console uses `interactive._resolve_agent_tiers` `interactive.py:1626-1640` via `ui/bootstrap.py:93-113`). Frontmatter fields (`agents/definition.py:16-40,96-126`): `id, name, role, model, extends, tools, blocked_tools, skills, max_turns, required_capabilities, description, extra, allow_git_write`. There is no `runtime`, `read_only` or `triggers` field: read-only is inferred (`agents/registry.py:441-470`), and selection is keyword-based (`registry.py:47-106`). Inheritance: `loader.py:160-195`. Skills are appended into `instructions` (`loader.py:197-221`).
- The registry is built **once at console start** (`bootstrap.py:168`, stored in `ConsoleContext.registry`). Adding or editing an agent file needs a rebuild or restart. A reload must swap `ctx.registry` atomically while no run is active.
- Launch fetches no agent list (it uses the prompt's `agent_hint`, resolved server-side `runs.py:200-206`). Ask uses `GET /api/agents` (id, name, role only).

## C. Sources and skills

8. `~/.open-maestro/sources.yaml` = `{sources: [{name, url, kind: agents|skills, ref?, subdir?, exclude[], last_sync (ISO), last_remote_head, extra}]}` (`sources/sync.py:31-43`, `sources/config.py:118-151`). When the file is absent, the default skill source is `claude-mpm-skills` (`config.py:18-38,56-57`). Loader and saver: `SourceRegistry.load/save` (`config.py:47-88`, home only, non-atomic write).
- Sync: `sync_source` (`sync.py:197-257`). The first run does `git clone --depth 1` (`:182-185`). Later runs, if stale (TTL 24 h `:20`) or forced, do `git ls-remote`, then `fetch --depth 1` and `reset --hard` (`:188-194`) into `~/.open-maestro/sources/<kind>-<name>` (`:46-48`). **Network, blocking `subprocess.run` with no timeout** (`sync.py:66-87`). It runs at REPL, CLI and console start unless `--skip-sync` (`interactive.py:1397-1402`, `cli.py:936-945`, `bootstrap.py:81-90,101-103`). "Last synced" metadata = `last_sync` and `last_remote_head`.
- Management is CLI-only: `--add-agent-source`, `--add-skill-source`, `--remove-agent-source`, `--remove-skill-source`, `--list-sources`, `--sync-sources`, `--skip-sync` (`cli.py:386-428`, handlers `cli.py:868-927`). There are no REPL commands.
- Skills: `SkillRegistry` (`skills/registry.py:63-130`; `Skill{id,name,tags,content}` `:23-31`). It scans `*.md` recursively with excludes, from tiers `<agents dir>/../skills` plus skill sources (`loader.py:58-95,133-151`). The registry is **built and then discarded** inside `load_tiered_dirs`, and only the per-agent embedding survives. A skills list needs a new accessor. There is no registry file. Bundled `skills/` has 4 entries (2 dirs).

## D. MCP

9. `load_mcp_config` (`mcp/config.py:47-76`): first of `$OPEN_MAESTRO_MCP_CONFIG`, `./.open-maestro/mcp.json|yaml`, `~/.open-maestro/mcp.json|yaml`, `./.mcp.json|yaml` (`:28-44`). It returns `{mcpServers:{name:{command,args,env,…}}}`. **Loaded once** into `TurnSettings.mcp_servers` at console start (`ui/bootstrap.py:178`). claude-cli gets a temp file via `_write_mcp_config` (`runtime/claude_cli.py:516-536`, `NamedTemporaryFile(delete=False)`: never deleted) plus `--mcp-config` (`:440-443`). Sealed or read-only steps use `--strict-mcp-config` (`:432,438`). claude-sdk passes `mcp_servers` (`claude_sdk.py:242-251`). openai-sdk connects over stdio via `MCPClient` (`mcp/client.py`, `openai_sdk.py:534-539`). **No health or status probe exists.** `MCPClient.__aenter__` could list tools but spawns the server. `env` values may hold secrets and must be masked.

## E. Usage rollups

10. **Record fields** (`turns/records.py:194-295`, YAML at `.open-maestro/runs/<id>.yaml`): `id, surface, dry_run, status, started, ended, prompt_id, epic_id, milestone_id, agent, runtime, model, session_id, tokens{input,output}, cost, usage_partial, model_swapped, chained, mixed_runtimes, models_seen, subagent_models, steps[]{index, agent, runtime, model, tokens, cost, verdict, is_error, models_seen, handoff}`. **No cache-token fields anywhere** (grep `cache_read|cache_creation`: 0 hits). There is **no `call_id` in the record**: `call_id` exists only on bus events and `.ndjson` (`usage_meter.py:5-24`). `run.usage` frames are written to `.ndjson`.
- `epic_id/milestone_id` are set **only for playbook prompts** (`records.py:611-620`). Ask, free-form and follow-up runs (`ui/runs.py:417-435`, no `prompt_id`) have `null`.
- **Cost source:** reported by the runtime. claude-cli uses `cost_usd`/`total_cost_usd` (`claude_cli.py:692`), with resume deltas through the ledger `~/.open-maestro/claude-session-costs.json` (`runtime/session_cost.py`, max 500 entries `:58`). openai-sdk estimates from `price_*_per_million` in the capability registry (`openai_sdk.py:408-426`). scripted takes `spec.cost` (`scripted.py:698`). No central price table. kimi has no prices.
- **Existing rollups:** the Dashboard `Usage` panel sums `GET /api/runs` (`ui/src/screens/Dashboard.tsx:221-255`), default `limit=50`, max 200 (`ui/routes/runs.py:69-70,401-409`). `SessionStore` has `cost_usd`/tokens per session (`session/store.py:36-40`, prune keep 50 `:167`). There is no CLI usage command.
- **Retention:** `finalize` calls `prune()` (`records.py:352-365`), which keeps the newest **200** (`DEFAULT_KEEP` `:69`; `prune` `:518-536`). A rollup over records is a rollup over the last 200 runs.
- **Cost of aggregation:** `list_recent` parses every `*.yaml` on each call (`records.py:507-516`). That is at most about 200 files (a real demo project has 1). The `.ndjson` sidecars are not needed. Natural cache point: memoise keyed on `(runs_dir mtime, count)`, or subscribe to `run.finished` on the bus. Run-terminal events already flow through `RunRecorder`.

11. **Subscription/notional cost:** there is no flag. grep `subscription|notional|apiKeySource` in `src`: 0 hits. claude-cli reports `total_cost_usd` whether or not the login is a subscription, and the record stores it as `cost`. "$1.91 notional" appears only in prose (`docs/findings/e2.1-live-readiness-retrospective-2026-12-06.md:24`). Availability treats claude-cli without `ANTHROPIC_API_KEY` as login-based (`runtime/claude_cli.py:815`, `availability.py:133,189`). That is the only signal, and it is not recorded.

## F. Hub mode / registry

12. `~/.open-maestro/projects.yaml` = `{projects:[{id, name, path, last_opened, pinned}]}`. It is written atomically by `ui/registry.py:191-205` (corrupt file moved to `.bak` `:164-189`) and by `register_cwd_if_initialized` (`:208`). `~/.open-maestro/ui-servers.yaml` = `{servers:[{pid, port, path, started}]}`, mode 0600, written by `ui/launch.py:92-125` (`record_server`). `ui/consoles.py:50-69` (`live_servers`) reads it and **prunes dead pids** but trusts any live pid (MAE-172 open). The picker opens a project by reusing a live entry or spawning `maestro --ui --no-browser --ui-port 0` with `cwd=<path>`, token in `OPEN_MAESTRO_UI_TOKEN` (`consoles.py:100-147`, `routes/projects.py:78-...`).
- `Path.cwd()` today: **94 occurrences, 92 in code** (design said 80). Top files: `interactive.py` 25, `orchestrator/pm.py` 22, `cli.py` 15, `chain.py` 7, `swarm.py` 7, `mcp/config.py` 4, then 1 each in `config/models.py`, `config/capabilities.py`, `agents/loader.py`, `session/store.py`, `todos/store.py`, `runtime/{tools,scripted,kimi_acp}.py`, `ui/launch.py:212`, `ui/registry.py:213`, `ui/demo`, `milestones/server.py`, `dashboard_server/store.py`.
- Other blockers: the `EventBus` singleton via `__new__` (`events/bus.py:33-39`); the quota set as a module global (`quota.py:31`); project-scoped capabilities and MCP resolved from cwd at call time; `ConsoleContext` is per-process. There is **no `--project`/`--cwd` flag** (grep `cli.py`: none); the project root = `Path.cwd().resolve()` (`ui/launch.py:212`).

## G. Security / secrets surface

13. **Holders of secrets:** `.open-maestro/config.yaml` → `dashboard.project_token` (`supabase_publisher.py:43-73`); env vars `MAESTRO_DASHBOARD_API_KEY` (`cli.py:331,761`), `MAESTRO_SUPABASE_URL`, `MAESTRO_SUPABASE_ANON_KEY` (`cli.py:317`, `supabase_publisher.py:92-105`), `OPENAI_API_KEY` (set from `--api-key` `cli.py:713`, `interactive.py:1394`), `ANTHROPIC_API_KEY`, every `endpoint.api_key_env` target (`capabilities.py:187-211`, `availability.py:86,200`), `mcp.json` `mcpServers.*.env.*` (and possibly `args`/`headers`), `TurnSettings.api_key`/`base_url` (`turns/models.py:143-144`), and the console launch token in `OPEN_MAESTRO_UI_TOKEN`.
- **The API serves none of these today.** grep `environ|api_key|token|secret` in `ui/routes/*.py` finds only docstrings and the memory secret-refusal (`routes/memory.py:42-51`). `/api/project` returns runtime_kind and providers only.
- An Admin screen must mask or omit: `api_key_env` *values* (show the name and "set/unset" only), `mcp env` values and any `args` matching `redact.is_secret_key`/`_scrub` (`events/redact.py:115-123,142-156`; `_SECRET_WORDS` `:46-49`), `dashboard.project_token`, `TurnSettings.api_key`, URL credentials in `base_url`/source `url` (`_URL_CREDENTIAL_RE` `redact.py:87`), and source URLs with tokens.
- **Mutations inherit auth automatically:** `SessionAuthMiddleware` (`ui/auth.py:214-248`) → `AuthState.check` (`:155-176`): Host must be the console's loopback (403 `forbidden_host`); non-GET/HEAD/OPTIONS with an `Origin` must match (403 `forbidden_origin`); `/api/*` needs the session cookie (401). Bodies are capped at 64 KB (`:44`, `body_too_large` `:195-211`). A missing `Origin` passes (cookie plus Host still required). MAE-179 (per-origin session header) is still open and will apply to new routes for free.

## H. Frontend

14. Router: `ui/src/App.tsx:47-59` has `/`, `milestones`, `projects`, `launch`, `ask`, `runs`, `runs/:id`, `gates`, `inbox`, `todos`, `*`. **There is no `/admin` route.** Sidebar: `ui/src/layout/Shell.tsx:93-104`. Admin is a disabled placeholder `<PlannedNavItem icon="admin" label="Admin" phase="P3" />` (`:104`).
- DS (`ui/src/ds/`): `Button`, `CodeChip`, `CountBadge`, `DataTable`, `DemoBanner`, `Icon`, `KpiCard`, `KpiRow`, `MonoText`, `NavItem`/`PlannedNavItem`, `PageHeader`, `Sidebar`, `StatusBadge`, `ThemeToggle`, `Toast`/`toastStore`. There are **no form primitives** (select, input, switch). Ask and Launch use native `<select>` (`components/ModelOptions.tsx`).
- Form precedent: `screens/milestones/StatusActions.tsx:80-210`: a sheet with a reason `<textarea>`, `etag` sent back, server refusal shown, `useMutation` and invalidate.
- Client: `apiFetch<T>(path, {method, json, signal, headers})` `ui/src/api/client.ts:89-...` (same-origin credentials, `ApiError` with code `:11-50`). Queries live per area in `ui/src/api/*Queries.ts`.
- Contract pipeline: Pydantic models in `src/open_maestro/ui/contract.py`. `scripts/dump_openapi.py` writes `docs/api/openapi.json` (`create_app(REPO_ROOT, token="openapi-dump", …)` `:33-40`). `npm run gen:api` runs `openapi-typescript` and writes `ui/src/api/schema.d.ts` (`ui/package.json:20`). CI drift checks for both are at `.github/workflows/ci.yml:58-63`. Fixtures are in `tests/fixtures/api/*.json`; the SPA test route table is `ui/src/test/routesRuns.ts:18-19`; the dev mock is `ui/mock/server.mjs:419-420` (it omits `default`).

---

## Seams table

| Admin area | Read source | Write path | Cache to invalidate | Test fixture / location |
|---|---|---|---|---|
| Model catalogue + availability | `CapabilityRegistry.load` + `list_runtimes` (`catalog.py:30-53`) | n/a | SPA `runKeys.models` (`staleTime: Infinity`) | `tests/test_ui_runs_preview.py`, `tests/test_capabilities.py`, `tests/fixtures/api/` |
| Console default model/runtime | `ConsoleContext.default_*` (`bootstrap.py:73-75`) | **build**: persisted file + in-process set; reuse `_atomic_write` pattern | SPA `models`, `project` (data_handling) | `tests/test_ui_bootstrap.py`, `tests/test_ui_runs.py` |
| Capability overrides (tier, aliases, prices) | `CapabilityRegistry.load` (project > home) | **build**: validate with `ModelCapability.from_dict` *before* atomic replace; mtime etag like `plan_etag` | none server-side; SPA `models` | `tests/test_capabilities.py` (HOME isolated by `tests/conftest.py:28-40`) |
| Per-agent model pin | agent frontmatter `model:` | **build** (and change PM semantics, A3); `.open-maestro/agents/*.md` is protected from agents, not from the API | `ctx.registry` rebuild | `tests/test_agent_loader.py`, `tests/test_agent_inheritance.py` |
| Quota | `quota.exhausted()` (in memory) | **build**: "clear" = `quota.clear()` per process | n/a | `tests/test_quota.py` |
| Latency | `LatencyCache.load()` | read-only (runtime writes, unlocked) | n/a | write a temp `latency.yaml` under test HOME |
| Agents browser | `ctx.registry.list()` | none (v1) | n/a | `tests/test_ui_runs.py` (fixture agents) |
| Sources | `SourceRegistry.load()` | existing `SourceRegistry.save` (non-atomic) + `sync_source` (git, no timeout); reuse CLI handler logic `cli.py:868-927` | `ctx.registry` rebuild after sync | `tests/test_sources.py` |
| Skills | **build** accessor (registry discarded in `load_tiered_dirs`) | none | n/a | `skills/` bundled, `tests/test_sources.py` |
| MCP view | `load_mcp_config()` (+ `TurnSettings.mcp_servers` snapshot) | none (v1) | settings snapshot | `tests/test_mcp.py` |
| Usage rollups | `RunRecordStore.list_recent(DEFAULT_KEEP)` | none | memo on runs dir mtime / `run.finished` | `tests/fixtures/cost/`, `tests/test_run_records.py` |
| Hub mode | `projects.yaml`, `ui-servers.yaml` | existing (`registry.py`, `launch.py`) | n/a | `tests/test_project_registry.py`, `tests/test_ui_projects.py` |

## Traps

1. **`models.yaml` is inert.** A slice that "edits models.yaml" passes its own tests and changes nothing. The docstring at `default_models.yaml:2` and the design doc §6 both still advertise it. Decide: delete it or wire it.
2. **The "default model" is a pin.** Setting `ctx.default_model` forces *every* chain step, critic and swarm worker onto that model (`service.py:620`, MAE-191) and bypasses the cost router. "Default" and "pin" are different products, and the AC wording ("pinned model … next run") hides this.
3. **Agent `model:` does not bind** (router first, `pm.py:729-743`; `chain.py:1253-1254`). An "agent pin" UI needs a PM/chain behaviour change and REPL golden-test impact, not just a frontmatter write.
4. **A bad YAML write breaks Launch and Ask.** `CapabilityRegistry.load` raises (`capabilities.py:741-749`); `catalog.py:36`, `runs.py:133` (pin validation) and `factory.py:273,319` do not catch it. Validate fully, round-trip, then do the atomic replace. Keep a `.bak`.
5. **Comments and ordering are lost.** Every writer uses `yaml.safe_dump`, so user-authored `capabilities.yaml` comments disappear on the first UI save. Consider writing a UI-owned overlay file instead of rewriting the user's file.
6. **Precedence is inconsistent.** models.yaml: home beats project. capabilities.yaml: project beats home. `routing.fallback_order`: home only. latency, sources, quota: user-global. The UI must say *which* file a change lands in.
7. **Quota is per process.** The Admin view shows only the console's set. The REPL and other consoles differ. There is nothing to "reset" on disk.
8. **Latency keys are runtime identifiers**, not catalogue ids. Joining them to `/api/models` rows needs `identifiers.values()`. Writes are unlocked load-modify-write, so concurrent runs can lose an EMA update (harmless). Do not add a UI writer.
9. **Source sync is blocking git with no timeout** (`sync.py:75`). It must run in a worker thread with a timeout, under the run lock or refused while a run is active. Afterwards `ctx.registry` must be rebuilt (agents are loaded once). `reset --hard` rewrites `~/.open-maestro/sources/*`, which other live consoles read at their next start only.
10. **Per-milestone spend undercounts.** Records are pruned to 200 on every finalize (`records.py:364`). Ask, free-form and follow-up runs have `milestone_id: null`. A follow-up of a playbook run is not attributed to its milestone. Without a ledger, the "per-milestone" totals are "last 200 runs, playbook only".
11. **Cost semantics are mixed.** Claude costs are runtime-reported (notional under a subscription, unflagged). openai-sdk costs are estimates from registry prices. kimi has none (`cost: null`, `usage_partial`). Totals must show "n of m priced", as the Dashboard does with `priced` (`Dashboard.tsx:232`).
12. **Availability probes cost up to 2 s or more per request** (`availability.py:36-60`). An Admin page that polls `/api/models` will stall. Cache with a short TTL.
13. **MCP temp files leak** (`claude_cli.py:531`, `delete=False`), and the MCP config is a startup snapshot (`bootstrap.py:178`). A "view" must say it shows the file, not what the running console uses, or it must reload both.
14. **`config.yaml` is shared with a secret.** The supabase writer resets the whole file when it cannot parse it (`supabase_publisher.py:62-67`). Do not co-locate Admin settings there.
15. **The design doc's 80 cwd sites is now 92**, plus several module or process globals. Hub mode remains an investigation, not a slice.

## Open questions for the plan

1. **What does "change the default model" mean: pin or router preference?** *Recommend:* a persisted console default pin (`.open-maestro/console.yaml`, `{default_runtime, default_model}`), applied in-process under a lock and refused while a run is active. Label it "pins every step". Defer "router preference / max cost level" to a later slice.
2. **`models.yaml`: delete or wire?** *Recommend:* delete the dead loader and docs references in a small hygiene slice. Admin writes only `capabilities.yaml`-shaped overlays.
3. **Which file does an Admin capability edit write?** *Recommend:* project `.open-maestro/capabilities.yaml` only, merged as today (project wins). Validate, back up, atomic replace, mtime etag with 409 `drift`. Never write the home file from a project console.
4. **Per-agent model pins in scope?** *Recommend:* out of e3 core. Show the agent's `model:` as a "fallback alias" read-only in the agents browser and file a story for binding semantics, which needs REPL golden coverage.
5. **Per-milestone spend source?** *Recommend:* aggregate records on request with memoisation, show "last N runs" coverage explicitly, and inherit `epic_id/milestone_id` on follow-ups from the source record (small records change). Add an append-only `usage.ndjson` ledger only if 200-run retention proves insufficient.
6. **Quota and latency "shown": what counts?** *Recommend:* read-only columns on the models table: measured tok/s (joined via identifiers), and "exhausted this session" from `quota.exhausted()` with a "Clear" action calling `quota.clear()`. State that it is per console.
7. **Source sync from the UI?** *Recommend:* yes, as `POST /api/admin/sources/{kind}/{name}/sync` in a thread with a 60 s timeout, refused (409) while a run is active, rebuilding `ctx.registry` after. Add and remove sources stay CLI-only in e3.
8. **Hub mode?** *Recommend:* an investigation write-up only (cwd census plus singleton list plus a `--project` flag sketch). D-5 stays locked. No code in e3.
