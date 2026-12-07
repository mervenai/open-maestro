# e3 Admin Build Plan

- **Date:** 2026-12-06 (v0.2.0); 2026-12-07 (v1.0.0)
- **Version:** 1.0.0
- **Status:** **Delivered.** Slices S0–S7 merged (#122..#129; outcome §11); exit criteria X-1a..X-8 PASS (`docs/qa/e3-admin-qa-report.md`); release v4.4.0 pending. DN-e3.1..10 were built as recommended; a formal OQ-e3-1 ratification is not recorded in the repository. The v0.2.0 text below is kept as planned; corrections are in §12.
- **Epic / story:** Phase 3 "Admin" of the operator console; parent story MAE-136 (stays the epic-level story); slice stories MAE-288..MAE-298, MAE-179 (S7); follow-ups MAE-299, MAE-300, MAE-301..306
- **Baseline:** `main` at `ff2c232` (v4.3.0, e2.1 live-session readiness)
- **Related:** `docs/findings/e3-admin-research-2026-12-06.md` (research; line numbers corrected in v0.2.0), `docs/findings/e3-admin-plan-critique-2026-12-06.md` (critique of v0.1.0, findings #1–#20; its `path:line` claims override v0.1.0), `docs/findings/e2.1-live-readiness-retrospective-2026-12-06.md` (lessons 1–5), `docs/ui-operator-console-design-2026-11-26.md` §6 (Ask row line 115, Admin row line 122), §7.3 (line 146-150), roadmap Phase 3 (line 286), D-5 (line 316), `docs/DEPLOY.md:363-368`, `docs/traceability-e3-admin.md`, `docs/maestro-user-stories.csv`

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-06 | First draft. Seven slices S0–S6, DN-e3.1..10, OQ-e3-1..7, exit criteria X-1..X-8. MAE-288..MAE-299 filed (Backlog). |
| 1.0.0 | 2026-12-07 | Delivered. §11 per-slice outcome (PR, merge SHA, critique verdict and fixes, QA result) and §12 plan corrections added; §3.1 adds S7 (MAE-179, after OQ-e3-3 made it a release condition); §5 OQ-e3-3 and OQ-e3-7 closed; §8 statuses Done; §9 gaps closed (G-6 carried). Evidence: `docs/traceability-e3-admin.md` v1.0.0, `docs/qa/e3-admin-qa-report.md`, `docs/findings/e3-admin-retrospective-2026-12-07.md`. |
| 0.2.0 | 2026-12-06 | Critique #1–#20 folded (§10). X-1 split (demo pin, scratch-console restart); X-2/X-3/X-5 restated and moved to a scratch scripted console (§1.2); `load_checked()` and a project-override parameter on `CapabilityRegistry.load` (S2); PATCH writes only `default_model`, ids only, `409 pinned_by_flag`; shared writer safety module (S0); one 60 s sync deadline with process-group kill; masking by `urlsplit` and allowlists; `cost_basis` per step with a `scripted` basis; `relative_cost` editable; S0 becomes the scaffolding slice with a file-ownership table (§3.2); Resume protocol and Merge-title check (§3.3, §3.4); live check at ≤ $3.00 with `--no-memory`; OQ-e3-2/3/5 decided-pending-PM; MAE-290/292/293/294/295/296/298/299 AC updated in place. |

---

## 1. Context and objective

MAE-136 asks for three things (CSV AC): Admin screens that show model **availability, quota and latency**; a **pinned model** that the **next run** uses; completed-run cost **broken down per milestone**. The roadmap exit is "operator changes the default model; per-milestone spend visible"; its named risk is safe YAML editing (design line 286).

What `main` has (research §A–§H; critique corrections applied):

| Seam | Where | State |
|---|---|---|
| Console default model | `ui/bootstrap.py:73-75` (`ConsoleContext.default_*`, not frozen `:54`), filled from `--model` `bootstrap.py:194-196` | Only the CLI flag; `--model` alone leaves `default_runtime=None` (`:194-195`). Not persisted. Switcher-spawned consoles get no `--model` (`ui/consoles.py:100-147`). A model default is a **pin** on every step (`turns/service.py:620`, MAE-191) and bypasses `max_cost_level`, `prefer_local`, escalation confirm and quota exclusion (`service.py:420-428`). The pin reaches the record on every runtime (`service.py:592`, `turns/records.py:738`; `_drive` replaces only runtime/chain/swarm, `ui/runs.py:641-646`). |
| `models.yaml` | `config/models.py:171-207` (`from_file`, `load_model_config`) | **Dead**: no production or test caller (the `tests/` grep hits are `spec_from_file_location`, `tests/test_check_wheel.py:21`, `tests/test_api_contract_e2.py:59`). Still advertised by `default_models.yaml:2`, design lines 115 and 122, `docs/DEPLOY.md:363-368`. |
| Capabilities | `config/capabilities.py:497-535` (`load`: packaged, then `user_paths`, env, home, `Path.cwd()` project file; later wins) | Re-read per call. `_load_yaml` raises `RuntimeError` (`:741-749`). Unguarded callers: `ui/routes/catalog.py:36,105`, `ui/routes/runs.py:133`, `ui/data_handling.py:113,158`, `runtime/factory.py:273,319`. No `enabled` field. Router sort key is `relative_cost` first, then tier and latency (`factory.py:241-245,417-425`); `cost_level` drives floor/ceiling and a score term (`factory.py:368-386`); prices matter only to openai-sdk estimates (`openai_sdk.py:419-426`). |
| Quota / latency | `runtime/quota.py:31` (`_exhausted`, module set), `runtime/latency.py:40-80` | Quota in memory, per process, `clear()` `:75` has no caller. Latency in `~/.open-maestro/latency.yaml`: the writer keys by runtime identifier (`orchestrator/pm.py:1570`), the router reads by registry id (`factory.py:408`); scripted calls record under `"unknown"` (`pm.py:1570-1575`). |
| Agents | `bootstrap.py:168` (registry built once; a test may inject `registry=`), `agents/loader.py:102-131` (merge drops provenance) | Agent `model:` is a fallback only (`orchestrator/pm.py:724-743`, `chain.py:1247-1255`). `TurnService` is built per run from `ctx.registry` (`ui/runs.py:613-616`), so swapping `ctx.registry` between runs reloads. |
| Sources / skills | `sources/sync.py:66-87,197-257`, `sources/config.py:47-88` | Up to six `git` calls per sync, no timeout; non-atomic save; CLI-only management (`cli.py:386-428`). `SkillRegistry` is discarded inside `load_tiered_dirs` (`loader.py:58-95,133-151`). |
| MCP | `mcp/config.py:28-76` (returns no path), snapshot at `bootstrap.py:178` (`--mcp-config` not kept) | No API; `env`, `args`, `url` and `headers` may hold secrets; non-dict servers are not checked (`:67-72`). |
| Usage | `turns/records.py:194-295` (per-step `runtime`/`model`/`cost`, `mixed_runtimes`, `:231-257`), `:352-365,518-536` (keep 200), `:611-620` (milestone only for playbook) | No `/api/usage`; Dashboard sums `GET /api/runs` (newest 50, `Dashboard.tsx:221-255`). No cost basis recorded. |
| Frontend | `App.tsx:47-59` (no `/admin`), `layout/Shell.tsx:104` (`PlannedNavItem … phase="P3"`), `ui/src/events.ts:19-63` (`SUBSCRIBED_EVENTS` filter) | `useModels`/`useAgents` cached forever (`ui/src/api/runQueries.ts:104-119`). |
| Auth | `ui/auth.py:155-176,195-211,214-248` | New routes inherit Host, Origin, cookie and the 64 KB cap (`:44`). The launch token is single-use. MAE-179 (per-origin secret) still open. |

**Objective.** Seven slices with disjoint file ownership (§3.2): S0 lays every shared edit point, then S1–S4 run in parallel worktrees; ship as **v4.4.0** (minor: new endpoints, a new project file, new record fields).

**Out of scope (explicit).** Per-agent model pins that bind (DN-e3.4, MAE-299); router preferences such as "max cost level"; adding or removing sources from the UI; editing `mcp.json`, agents or skills; MCP health probes; hub mode code (DN-e3.9); a usage ledger file; MAE-179 implementation (a release dependency, OQ-e3-3) and the other security carry-overs MAE-166, 169, 170, 172, 173, 180 (MAE-172/173 are inputs to S5); MAE-276, MAE-285.

### 1.1 e3 exit criteria

**Status (2026-12-07):** X-1a..X-8 PASS; X-1b, X-2 and X-5 with notes (one clause each covered by pytest only). Quoted evidence per criterion: `docs/qa/e3-admin-qa-report.md` §3.

| # | Criterion | Check | Slice |
|---|---|---|---|
| X-1a | A saved default reaches the next run's record | **Demo:** `PATCH /api/console/settings {"default_model":"claude-haiku"}` → 200 (no `model_not_on_runtime`: the check is skipped on demo/scripted consoles, DN-e3.1); launch design-001; `.open-maestro/runs/<id>.yaml` shows `model: claude-haiku`. The Launch card cost tier stays `SCRIPTED_TIER` on the demo (`ui/routes/catalog.py:~100-105`); not checked. | S1 |
| X-1b | The saved default survives restarts | **Scratch console (§1.2, `--runtime scripted`):** PATCH → 200; `.open-maestro/console.yaml` holds `default_model: claude-haiku` and `.open-maestro/.gitignore` exists; stop and restart twice → `GET /api/console/settings` `{default_model: "claude-haiku", source: "file"}` each time; with `--model claude-sonnet` added → `source: "cli"` and PATCH → `409 pinned_by_flag`. | S1 |
| X-2 | A bad config never breaks Launch, Ask or the header | Invalid edit → `422 invalid_capability`, file byte-identical. **Scratch console without `--runtime`, with `--dry-run`** and `models: [` written into the project `capabilities.yaml`: `GET /api/models` 200 with `config_error.file` naming the file; `GET /api/project` 200 (also with a saved default); an unpinned launch → 202 and its record is not aborted (dry run, no spend); a pinned launch → `422 config_error`; any abort text names "capability file <file> is invalid", never "no backend". | S2 |
| X-3 | Availability, quota and latency shown | **Scratch console with a seeded HOME** (§1.2): Admin › Models lists every catalogue model with availability (and reason when unavailable), quota state "this console since <start>", tok/s for the seeded keys or "not measured", the unmatched key under "Other measurements"; Clear quota empties the set when S2 step 0 proves a scripted quota error marks a model, else pytest only (stated in the QA report). | S2 |
| X-4 | Registry views are honest and secret-free | Admin › Agents/Sources & skills/MCP render on the demo; no planted secret appears in any response or SSE frame (S6 test, incl. a failing sync) | S3, S6 |
| X-5 | Sync now is bounded and reloads agents | **Scratch console** with a HOME `sources.yaml` naming a local bare repo: Sync now ends `ok` and the new agent is in `GET /api/agents` without a restart; a fake `git` that spawns a sleeping grandchild ends `timeout` within 65 s wall-clock (60 s overall deadline + 5 s TERM grace), no process of the group survives, no `*.lock` or half-clone remains, registry unchanged (pytest). On the demo the button reads "disabled in demo" and POST → `409 disabled_in_demo`. | S3 |
| X-6 | Per-milestone spend visible, with coverage | Demo: `GET /api/usage?group_by=milestone` lists `default/design-blueprint`, `default/execution-planning`, `default/intake-discovery` and "Unattributed" rows whose sums equal the fixture records; coverage reads "over the last N runs since <date>"; a follow-up of a playbook run counts under its source's epic/milestone | S4 |
| X-7 | Hub mode decided on paper | `docs/findings/hub-mode-investigation.md` merged with a go/no-go and the D-5 impact | S5 |
| X-8 | Nothing else moved | Goldens byte-identical; OpenAPI/`schema.d.ts` drift check green; full Playwright green incl. the demo walkthrough; `tests/test_ui_hardening.py` and `tests/test_capabilities.py` green | all |

### 1.2 QA consoles and curl

Two consoles; every QA artifact names which one.

- **Demo** (no spend, no persistence): `maestro --ui --demo`. Forces `runtime=scripted`, `skip_sync`, `no_memory` (`ui/demo/__init__.py:288-296`), copies the fixture into a `mkdtemp` deleted at exit (`:315-337`). Writes land in the temp copy (OQ-e3-5). Nothing persists across a restart.
- **Scratch** (no spend, persistent): `P=$(mktemp -d); H=$(mktemp -d); git -C "$P" init -q; cd "$P" && HOME="$H" OPEN_MAESTRO_SCRIPT=<script> maestro --ui --runtime scripted --no-memory --skip-sync`. X-2 drops `--runtime scripted` and adds `--dry-run` (the scripted pin short-circuits runtime selection, `turns/service.py:427-428`, so it would prove nothing). Seeds live in `$H/.open-maestro/` (`latency.yaml`, `sources.yaml`); the scripts and seeds are committed under `tests/fixtures/e3-qa/` by the owning slice.
- **curl:** `C=<console URL>`; exchange the printed launch token once, before the browser does (single-use): `curl -s -c jar -H 'Content-Type: application/json' -X POST $C/api/auth -d "{\"token\":\"$T\"}"`; then `curl -s -b jar …` for GETs and `curl -s -b jar -H "Origin: $C" -H 'Content-Type: application/json' -X PATCH|POST …` for mutations. Every artifact below assumes this prefix.

## 2. Decisions (decided-pending-PM)

Each row: evidence, options, recommendation. Status `Proposed` until OQ-e3-1.

| # | Decision | Evidence | Options | Recommendation | Status |
|---|---|---|---|---|---|
| DN-e3.1 | **Default model** (MAE-136 AC2) | No saved default; `--model` binds every chain step, critic and swarm worker and bypasses the router's cost ceiling, prefer-local and quota skipping (`turns/service.py:420-428,620`). Readers: `_shape` `ui/routes/runs.py:169-173`, follow-up `ui/runs.py:405,431-432`, awaiting `ui/routes/awaiting.py:146`, catalogue `catalog.py:73-88`, header `routes/project.py:96-99`. Writing `default_runtime` would change follow-up resume (`ui/runs.py:405-412`), the MAE-220 branch (`ui/routes/runs.py:178-193`) and header classification (`ui/data_handling.py:208-213`). Aliases are ambiguous (`fast` on two models; first match wins, `factory.py:277-281`). Sync routes run in the threadpool. | A: a persisted pin in `.open-maestro/console.yaml`. B: `pin_mode`. C: a router preference. | **A, no `pin_mode`.** `console.yaml = {default_model: <catalogue id>}`. PATCH **assigns only `ctx.default_model`** (one assignment, atomic for readers); `default_runtime` is never written (derived by `runtime_for_model` at validation only). Value must be a catalogue id: alias or runtime identifier → `422 use_model_id`; unknown → `422 unknown_pin`. `model_not_on_runtime` (console started with `--runtime` that cannot serve the model) is **skipped when `ctx.demo` or `default_runtime == "scripted"`** (the script serves any model). `source: cli\|file\|none`; when `cli`, PATCH → `409 pinned_by_flag` and writes nothing. While a run holds the run lock → `409 run_in_progress` (OQ-e3-2; reuses `RUN_IN_PROGRESS`, `ui/routes/runs.py:61`). `If-Match` = sha256 of the file → `409 drift`. Written through `ui/safe_write.py` (DN-e3.3 writer rules). `null` clears the key. Loaded by `build_console_context` when `--model` is absent. The SPA invalidates `runKeys.models` and the project query. Card text: "Pins every step: chain, critic and swarm, and bypasses the cost ceiling, prefer-local and quota skipping. Clear it to let the router choose." **Against B:** `router_fallback` is the inert agent-`model:` path (`pm.py:729-743`). C is a new routing product. | Proposed |
| DN-e3.2 | **`models.yaml` is dead** | `from_file`/`load_model_config` (`config/models.py:171-207`) have no caller in `src` or `tests`; only packaged `providers:` is read (`models.py:63-75`). Advertised by `default_models.yaml:2`, design lines 115 and 122, `docs/DEPLOY.md:363-368`. | A: delete and fix the docs. B: wire it (a third precedence rule). | **A.** Delete both and the `config/__init__.py:3-5` export; fix all four doc sites; one start-up warning (console and REPL) when `~/.open-maestro/models.yaml` or `./.open-maestro/models.yaml` exists, naming `capabilities.yaml`. Admin edits target **project** `capabilities.yaml` only. | Proposed |
| DN-e3.3 | **Safe YAML editing** | `_load_yaml` raises (`capabilities.py:749`); unguarded callers listed in §1 (a corrupt file aborts an unpinned launch with "no backend", `service.py:430-445`, and 500s `GET /api/project`). `load(user_paths=)` puts candidates *before* the cwd project file, which then wins (`capabilities.py:515-531`). `.open-maestro/` self-ignores only after `ensure_state_gitignore` (`project_state.py:15-45`). A team may track `.open-maestro/capabilities.yaml` (`default_capabilities.yaml:1-3`). | Write path A: rewrite project `capabilities.yaml`. B: a UI-owned overlay. | **A**, plus a degrade path. **Loader (S2):** `CapabilityRegistry.load(default_path=None, user_paths=None, *, project_path=None, project_override=None)`: `project_path` replaces `Path.cwd()/…` (admin routes pass `ctx.project_root/.open-maestro/capabilities.yaml`); `project_override: dict` replaces that file's contents in memory (the candidate). `load_checked(...) -> (registry, config_error \| None)`: on any load error returns the **packaged-only** registry plus `{file, message}` (`message` through `redact_text`); `load()` stays strict. Characterization tests first. **Per edit:** `load(project_override=candidate)` → every entry built by `ModelCapability.from_dict` → `422 invalid_capability {field, message}` or write. **Writer rules (`ui/safe_write.py`, S0, used by S1 and S2):** `ensure_state_gitignore(project_root/.open-maestro)` before any write; `git ls-files --error-unmatch <file>` lists it → `409 tracked_by_git` unless `confirm_tracked: true`; `capabilities.yaml.bak` written only if absent (keeps the original), later backups `capabilities.yaml.bak.<utc>` (newest 5 kept); in-process `threading.Lock` plus the `flock` pattern of `turns/records.py:376-392` around read-check-replace; `mkstemp` + `os.replace` in the same directory; target mode preserved; symlink → `409 symlink_refused`; sha256 `If-Match` → `409 drift`, required (missing → `428 precondition_required`; `UNCONDITIONAL` only for a first write with no prior read); `.gitignore` missing or not covering the file → `409 state_not_ignored`; identical bytes → no write, no backup. Comments → `has_comments: true`, sheet warns (OQ-e3-4). **Editable, per existing model:** `capabilities.relative_cost` ("Routing order (relative cost)": the router's primary sort key), `capabilities.tier` and `capabilities.cost_level` (floors, ceiling, score), and `price_input/output_per_million` **on openai-sdk rows only** (read-only elsewhere: claude-cli cost is runtime-reported). **Not editable:** `identifiers`, `aliases`, `endpoint`, new models, `routing.fallback_order`, the home file. **Degrade:** `GET /api/models`, `GET /api/project` (`data_handling`), pin validation and runtime selection (`factory.py:273,319`) use `load_checked`; pinned launch → `422 config_error`; Launch and Ask show a banner linking to Admin › Models. | Proposed |
| DN-e3.4 | **Per-agent pins** | Router picks first; agent `model:` only when `select_for_task` returns None (`pm.py:729-743`; `chain.py:1253-1254`). 45 bundled agents say `smart`, 2 `reasoning`. | A: out of e3, display only. B: bind in e3. | **A.** Admin › Agents shows declared `model:` with "Fallback only: the router picks first; used when it finds no model." MAE-299 for binding. | Proposed |
| DN-e3.5 | **Quota and latency** | Quota is the console's `_exhausted` set (`quota.py:31`), reset = restart. Availability is boolean only (`availability.py:143-215`); `is_model_available` probes Ollama per model (2 s, `:36-49,89-107`). Writer/reader latency keys differ (§1). | A: read-only plus per-console Clear. B: persist quota. C: latency editor. | **A.** Rows carry `available`, `unavailable_reason` from a new `availability_reason(runtime, model) -> str \| None` beside `is_model_available` (characterization test), with `_ollama_models()` fetched **once per request**; `quota: {exhausted, scope: "this console since <started>"}`; `tokens_per_second` joined by `model.id` first (the key the router reads), then `identifiers.values()`, with the note "router reads the id key"; unmatched keys under "Other measurements". `POST /api/admin/quota/clear` → `{cleared}`; button "Clears this console only". The key mismatch is a follow-up story (§7.1). One fetch, no polling. | Proposed |
| DN-e3.6 | **Usage rollups** | Records pruned to 200 (`records.py:69,352-365`); `list_recent` parses all files regardless of limit (`:507-516`). Milestone only for playbook runs (`:611-620`); follow-ups have their own `ConversationState` (`ui/runs.py:~425`); the Inbox path builds `req` before `source_run_id` (`awaiting.py:143-155`). Records are multi-runtime (per-step `runtime/model/cost`, `:231-257`; costs known in `_apply_steps` `:796-885`). The claude-cli child env is `{**os.environ, **extra_env}` (`claude_cli.py:557-563`). `422 invalid_since` is already taken (`ui/routes/runs.py:66,499`). | Coverage A: roll up what exists, state coverage. B: ledger. C: keep 500. | **A** plus two record changes. (1) **Attribution:** `TurnRequest.attribution: (epic_id, milestone_id) \| None`; `start_follow_up` and the Inbox path read the source record and set it; `awaiting.py` resolves `source_run_id` **before** building `req`; no source record (REPL-sourced batch) → unattributed. (2) **`RunStep.cost_basis`** per step: `reported` (claude-cli whose child env has `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN` or `CLAUDE_CODE_USE_BEDROCK`/`_VERTEX`, or init-frame `apiKeySource` naming a key), `notional` (claude-cli otherwise: subscription login), `estimated` (openai-sdk from registry prices), `scripted` (scripted runtime: fixture numbers), `null`/`unknown` (no cost). The claude-cli runtime puts the basis in `AgentResult.metadata["cost_basis"]`; `_apply_steps` stores it. Record-level `cost_basis` = the single step value or `mixed`; older records read `unknown`. `apiKeySource` values come from a real frame captured at S4 step 0. Rollups **sum per step**: `GET /api/usage?group_by=milestone\|agent\|model\|runtime&since=<iso>` → groups keyed `(epic_id, milestone_id)` labelled "epic/milestone", "n of m priced", `by_basis {reported, estimated, notional, scripted, unknown}`, `coverage {runs, oldest, newest, keep: 200}`; bad `since` → `422 invalid_usage_since`. Memo key = tuple of `(name, st_mtime_ns, st_size)` over `runs/*.yaml`. **Against C:** moves the cliff, 2.5× parse cost. | Proposed |
| DN-e3.7 | **Sources and skills** | `_run_git` has no timeout (`sync.py:66-87`); a sync runs up to six git calls (`:197-257`); `subprocess.run(timeout=)` kills only the direct child with SIGKILL, leaving `*.lock` files and half-clones that the next sync treats as a checkout (`:210`); `asyncio.to_thread` cannot be cancelled. `reset --hard` runs in the HOME checkout (`sync.py:46-48`), never the project. Demo HOME has no `sources.yaml`; the default source is GitHub (`sources/config.py:18-38,56-57`). | A: listing + Sync now + in-process reload. B: + "restart required". C: add/remove. | **A.** `POST /api/admin/sources/{kind}/{name}/sync` → 202; `409 run_in_progress`, `409 sync_in_progress`, `409 disabled_in_demo` (`ctx.demo`). **One overall deadline of 60 s (monotonic)** shared by all git calls of a sync; each call `start_new_session=True`; on deadline `os.killpg` SIGTERM, 5 s, SIGKILL; then remove a first-clone directory and `*.lock` under its `.git`; the worker checks a cancel flag between calls, so no call starts after the deadline. Then `ctx.registry = ctx.reload_agents()` under the run lock (`reload_agents` re-runs `load_agent_registry(skip_sync=True)` with the original `agents_dir`/`skills_dir`; a no-op when the registry was injected, `bootstrap.py:166-168`). State `idle\|running\|ok\|failed\|timeout`; message from a fixed vocabulary plus `masking.url_text`. Bus event `admin.sources.synced`. `SourceRegistry.save` atomic. Fallback to B if review finds a race. Skills: `list_skills(dirs)` read-only. | Proposed |
| DN-e3.8 | **MCP view** | `load_mcp_config` returns no path (`mcp/config.py:47-76`); snapshot `bootstrap.py:178`; http/sse servers `{type, url, headers}` pass through to claude-cli (`claude_cli.py:516-536`). | A: read-only, masked. B: probe. | **A.** `resolve_mcp_config() -> (path, data)` (S0; `load_mcp_config` delegates) and `ConsoleContext.mcp_config_path`. `GET /api/admin/mcp` → `{file, servers: [projection], differs_from_running}`; projection by allowlist (DN-e3.10). Header: "Contents of <file>. The running console loaded its copy at start." | Proposed |
| DN-e3.9 | **Hub mode** | 92 `Path.cwd()` sites; `EventBus` singleton (`events/bus.py:33-39`); quota module global (`quota.py:31`); no `--project` flag (`ui/launch.py:212`). | A: write-up. B: `--project` flag. | **A.** S5 write-up with a go/no-go and the D-5 impact. No code. | Proposed |
| DN-e3.10 | **Secrets masking** | `_URL_CREDENTIAL_RE` masks only `user:PASSWORD@` and keeps the user (`redact.py:87-89`); token-only userinfo and `?private_token=` pass; `_run_git` errors embed the full URL (`sync.py:66-87`); REST is not redacted, SSE is (`ui/sse.py`). Users paste keys into `api_key_env` (`capabilities.py:205-210`). `_SECRET_WORDS` lacks auth/key/pat/bearer (`redact.py:46-49`). Module constant `[REDACTED]`. | A: one default-deny masking module + a redaction test over all routes. B: ad hoc. | **A.** `ui/masking.py` (S0): **URLs** `urlsplit` → `scheme://host[:port]/path` (userinfo and query dropped; unparsable → `[REDACTED]`); `url_text(s)` masks every URL substring of free text. **`api_key_env`** → `{name, set}`, `name` shown only if it matches `^[A-Za-z_][A-Za-z0-9_]*$` and is not secret-shaped, else `"<not an environment variable name>"`. **MCP server** → allowlist `{type, command, args_count, flags (names only, e.g. `--auth`), env_keys, header_names, url (masked)}`; no arg values ("N values hidden"); non-dict server → `{invalid: true}`. **Env values** never sent. `config.yaml` never read. Every free-text field (`config_error.message`, sync message) passes `redact_text` + `url_text`. Wording everywhere: `[REDACTED]`. | Proposed |

## 3. Slices

Sizes as in e2.1 (S ≈ ≤1 day, M ≈ 2–3 days, L ≈ 4–6 days). One branch per slice `feat/e3-Sn-<slug>`, one PR, squash-merge, CI plus code-critic; characterization tests first for `turns/`, `config/`, `runtime/`. **Contract changes follow DN-e2-10:** Pydantic models in `ui/contract.py` with `response_model=`, `scripts/dump_openapi.py` → `docs/api/openapi.json`, `npm run gen:api` → `ui/src/api/schema.d.ts` (CI drift check `.github/workflows/ci.yml:58-63`), one example per new response in `tests/fixtures/api/` (validated by `tests/test_api_contract_e2.py:76-86` and `contract.test.ts`). Admin UI uses native controls (`components/ModelOptions.tsx`) and the sheet pattern of `screens/milestones/StatusActions.tsx:80-210`; no new DS form primitives.

### 3.1 Dependency order and parallelism

| Slice | Stories | Size | Depends on (hard) | Parallel with |
|---|---|---|---|---|
| S0 Scaffolding: shell, masking, writer safety, fixtures, hygiene | MAE-288, MAE-289 | M | — | S5 |
| S1 Console default model | MAE-290 | M | S0 merged | S2, S3, S4, S5 |
| S2 Models table, safe capability editing, degrade | MAE-291, MAE-292 | L | S0 merged | S1, S3, S4, S5 |
| S3 Agents, sources, skills, MCP + Sync now | MAE-293, MAE-294 | M | S0 merged | S1, S2, S4, S5 |
| S4 Usage rollups and record attribution | MAE-295, MAE-296 | M | S0 merged; `ui/src/api/normalize.ts`/`runTypes.ts` hunks (if any) after S2 | S1, S2, S3, S5 |
| S5 Hub-mode investigation | MAE-297 | S | — | all |
| S6 Security pass + release gate | MAE-298 | S | S1–S4 merged; MAE-179 on `main` (OQ-e3-3) | S5 |
| S7 Per-session secret (added in v1.0.0, §12 C-3) | MAE-179 | M | S6 merged | — |

Merge order: S0 → (S1, S2, S3, S4 in any order) → S6. S5 any time. Traceability evidence is written **once at close-out** by QA, not per slice.

### S0 Scaffolding (MAE-288, MAE-289)

- **Scope.** Shell: **C** `ui/src/screens/admin/AdminLayout.tsx` (tabs Models, Agents, Sources & skills, MCP, Usage at `/admin/<tab>`), `Models.tsx` (imports `DefaultModelCard` and `ModelsTable`; never edited again), stubs `DefaultModelCard.tsx`, `ModelsTable.tsx`, `Agents.tsx`, `SourcesSkills.tsx`, `Mcp.tsx`, `Usage.tsx`; **M** `App.tsx:47-59`, `Shell.tsx:104`. **Shared edit points (F12):** `ui/app.py` registers four empty routers (`ui/routes/settings.py`, `admin_models.py`, `admin_registry.py`, `usage.py`, each `router = APIRouter(prefix="/api")`) plus imports; `ui/contract.py` gets four sentinel sections `# --- e3-S1 ---` … `# --- e3-S4 ---` each defining `_E3_S<n>_EXAMPLES = {}` / `_E3_S<n>_EVENTS = {}`, spread once into `_EXAMPLES` and `event_payloads()` (`contract.py:1156-1238`); the same four sections in `ui/src/api/contract.test.ts`, `ui/src/events.ts`, `ui/mock/server.mjs`, `ui/src/test/routesRuns.ts`; `ConsoleContext` fields `console_settings_source`, `reload_agents`, `mcp_config_path` (defaults) filled by calls to stub functions in slice-owned modules `ui/console_settings.py` (`initial_default(args, root)`, S1) and `ui/source_sync.py` (`make_reload_agents(args, injected)`, S3); empty per-slice query files `consoleSettingsQueries.ts`, `adminModelsQueries.ts`, `adminRegistryQueries.ts`, `usageQueries.ts`; per-slice Playwright specs `admin-default-model.spec.ts`, `admin-models.spec.ts`, `admin-registry.spec.ts`, `admin-usage.spec.ts` (one `test.skip` each). **C** `ui/masking.py` (DN-e3.10), `ui/safe_write.py` (DN-e3.3 writer rules), `mcp/config.py` `resolve_mcp_config`. **Demo fixture:** `dot-open-maestro/capabilities.yaml` (one commented override on `claude-haiku`), `mcp.json` (`demo-tracker` stdio server with `env: {TRACKER_TOKEN: "demo-secret-not-real"}`, `args: ["--api-key", "demo-secret-not-real"]`; plus `demo-http` `{type: "http", url: "https://demo-secret-not-real@example.invalid/mcp?token=demo-secret-not-real", headers: {Authorization: "Bearer demo-secret-not-real"}}`). **Hygiene (DN-e3.2):** delete `from_file`, `load_model_config`, the export; start-up warning in `ui/bootstrap.py` and `interactive.py`; fix `default_models.yaml:2`, design lines 115 and 122, `docs/DEPLOY.md:363-368`.
- **Out of scope.** Any admin route body; data on the tabs.
- **API & contract.** Empty routers only; no schema change (drift check stays green).
- **Tests.** `tests/test_ui_masking.py` (new: token-only userinfo, `user:pass@`, `?private_token=`, unparsable URL, `api_key_env` holding `sk-…`, `--auth hunter2`, http server headers, non-dict server); `tests/test_safe_write.py` (new: `.gitignore` created first, tracked file → refused, `.bak` kept + timestamped backups capped at 5, symlink refused, mode preserved, two threads → one `drift`); `tests/test_models_yaml_ignored.py` (new); `tests/test_demo_mode.py` (both files copied); Vitest `AdminLayout.test.tsx`; Playwright `layout.spec.ts`, demo walkthrough unchanged.
- **Observable QA artifact.** "Demo: sidebar Admin opens `/admin/models`; typed `/admin/usage` opens Usage; `grep -rn 'load_model_config\|from_file' src` prints nothing; `grep -rn '\(^\|[^_]\)models\.yaml' docs/DEPLOY.md docs/ui-operator-console-design-2026-11-26.md src` (the pattern skips `default_models.yaml`) lists only the ignored-file warning in `config/models.py` and `security/shell_match.py:60`."
- **Exit.** X-8; S1–S4 branch from S0's merge commit.

### S1 Console default model (MAE-290)

- **Scope.** Bodies of `ui/console_settings.py` (load, `initial_default`, save via `safe_write`), `ui/routes/settings.py`, the S1 sections of `contract.py`/`contract.test.ts`/mocks, `DefaultModelCard.tsx`, `consoleSettingsQueries.ts`, `admin-default-model.spec.ts`; fixture `console-settings.json`.
- **Out of scope.** `pin_mode`, router preferences, per-agent pins, writing `default_runtime`.
- **API & contract.** `GET /api/console/settings` → `ConsoleSettings {default_model, derived_runtime, source, file, etag}`; `PATCH {default_model: str \| null, confirm_tracked?: bool}` + `If-Match` → 200; `422 unknown_pin`, `422 use_model_id`, `422 model_not_on_runtime` (not on demo/scripted), `409 pinned_by_flag`, `409 run_in_progress`, `409 drift`, `409 tracked_by_git`, `409 symlink_refused`.
  PATCH requires `If-Match`; missing → 428 `precondition_required`; mismatch → 409 `drift`.
- **Tests.** `tests/test_console_settings.py` (new: load/save, `--model` wins, switcher-spawned console reads the file, restart twice on a tmp root); `tests/test_ui_console_settings.py` (new: every code; file unchanged on refusal; `ctx.default_runtime` never changes; demo and scripted consoles skip `model_not_on_runtime`; next `_shape`, follow-up and awaiting read the new default); Vitest `DefaultModelCard.test.tsx` (card text, `source: cli` disables the select); Playwright `admin-default-model.spec.ts`.
- **Observable QA artifact.** "Demo (X-1a): PATCH `claude-haiku` → 200; launch design-001; `runs/<id>.yaml` `model: claude-haiku`. Scratch (X-1b): PATCH → 200; `cat .open-maestro/console.yaml` and `.open-maestro/.gitignore`; restart twice, `GET /api/console/settings` → `source: file`; restart with `--model claude-sonnet`, PATCH → `409 pinned_by_flag`."
- **Exit.** X-1a, X-1b.

### S2 Models table, safe capability editing, degrade (MAE-291, MAE-292)

- **Scope.** **M** `config/capabilities.py` (`load(..., project_path=, project_override=)`, `load_checked`), `runtime/factory.py:273,319` (`load_checked`), `runtime/availability.py` (`availability_reason`, one Ollama fetch per request), `ui/data_handling.py:113,158`, `turns/service.py:430-445` (abort text "capability file <file> is invalid"), `ui/routes/catalog.py`, `ui/routes/runs.py:133` (`422 config_error`), `ui/launch.py` (one log warning when `Path.cwd().resolve() != project_root`), `ui/src/api/normalize.ts` and `runTypes.ts` (`config_error` survives `catalogOf`), `Launch.tsx`/`Ask.tsx` (banner mount); **C** `config/capability_writer.py` (candidate validation, `has_comments`, uses `safe_write`), `CapabilityEditSheet.tsx`, `components/ConfigErrorBanner.tsx`; bodies of `admin_models.py`, `ModelsTable.tsx`, `adminModelsQueries.ts`, `admin-models.spec.ts`, S2 contract sections; fixtures `admin-models.json`, `models-config-error.json`; QA seeds `tests/fixtures/e3-qa/home/latency.yaml`, script `e3-quota.yaml`. **Step 0:** confirm whether a scripted turn with `is_error: true` and a quota-shaped message reaches `quota.mark_exhausted` (`orchestrator/pm.py:503`); the PR states the result (X-3 clear clause on scratch or pytest only). No production env hook.
- **Out of scope.** Home `capabilities.yaml`; non-editable fields (DN-e3.3); an `enabled` flag; latency writes; fixing the latency key mismatch.
- **API & contract.** `GET /api/admin/models` → `AdminModels {rows: [{id, name, provider, runtimes, tier, cost_level, relative_cost, price_input_per_million, price_output_per_million, prices_editable, available, unavailable_reason, quota, tokens_per_second, latency_key, overridden_fields, endpoint: {runtime, base_url (masked), api_key_env: {name, set}} \| null}], other_latency, project_file: {path, exists, etag, has_comments, tracked}, config_error}`; `PATCH /api/admin/capabilities/{model_id}` (`If-Match`) `{relative_cost?, tier?, cost_level?, price_input_per_million?, price_output_per_million?, confirm_tracked?}` → 200 row; `422 invalid_capability`, `422 field_not_editable`, `404 unknown_model`, `409 drift`, `409 tracked_by_git`, `409 symlink_refused`; `POST /api/admin/quota/clear` → `{cleared}`; `GET /api/models` additive `config_error`.
  PATCH requires `If-Match`; missing → 428 `precondition_required`; mismatch → 409 `drift`.
- **Tests.** `tests/test_capabilities.py` (characterization first: precedence, `user_paths` order; then `project_path`, `project_override` replaces the file, `load_checked` → packaged + error); `tests/test_capability_writer.py` (new: round-trip; invalid → byte-identical; `.bak` keeps the original after two edits; `model_id` with `/` or `..` → 404; price on a claude-cli row → `field_not_editable`; lowering B's `relative_cost` below A's flips `select_runtime_for_task`); `tests/test_availability.py` (reason; one Ollama call per request); `tests/test_ui_admin_models.py` (new, temp HOME: latency id-then-identifier join; quota clear; corrupt project file on a console without a runtime pin → `/api/models` 200, `/api/project` 200 with a saved default, unpinned dry-run launch 202 not aborted, pinned → 422); Vitest `ModelsTable`, `CapabilityEditSheet`, `Launch` (banner); Playwright `admin-models.spec.ts`.
- **Observable QA artifact.** "Demo: set claude-haiku 'Routing order' to 0.9; `.open-maestro/capabilities.yaml` shows `relative_cost: 0.9`, `capabilities.yaml.bak` holds the original; a second edit leaves `.bak` unchanged and adds `capabilities.yaml.bak.<utc>`. Scratch without `--runtime`, `--dry-run` (X-2): write `models: [`; `GET /api/models` and `GET /api/project` → 200 with `config_error.file`; unpinned launch → 202, record not aborted. Scratch with seeded HOME (X-3): table screenshot."
- **Exit.** X-2, X-3.

### S3 Agents, sources, skills, MCP and Sync now (MAE-293, MAE-294)

- **Scope.** **M** `agents/definition.py` (additive `origin`), `agents/loader.py` + `agents/registry.py` (tag `origin` before merge: bundled, home, project or source name), `skills/registry.py` (`list_skills(dirs)`), `sources/sync.py` (overall deadline, process group, cleanup, cancel flag), `sources/config.py` (atomic save); bodies of `ui/source_sync.py` (job state, one at a time, run-lock check, `make_reload_agents`), `admin_registry.py`, `Agents.tsx`, `SourcesSkills.tsx`, `Mcp.tsx`, `adminRegistryQueries.ts`, `admin-registry.spec.ts`, S3 sections of `contract.py`, `contract.test.ts`, mocks, and `events.ts` (`admin.sources.synced` in `SUBSCRIBED_EVENTS`; invalidates `runKeys.agents`, which is `staleTime: Infinity` at `runQueries.ts:114-119`, and the admin sources key); fixtures `admin-agents.json`, `admin-sources.json`, `admin-skills.json`, `admin-mcp.json`, `event-admin-sources-synced.json`; QA seeds `tests/fixtures/e3-qa/home/sources.yaml` + a script that builds the local bare repo.
- **Out of scope.** Add/remove sources; editing agents, skills or `mcp.json`; MCP health; MAE-299.
- **API & contract.** `GET /api/admin/agents` → `[{id, name, role, origin, declared_model, model_note, skills}]`; `GET /api/admin/sources` → `[{name, kind, url (masked), ref, last_sync, last_remote_head, stale, sync: {state, finished_at, message}}]`, plus `sync_enabled: false` on the demo; `POST /api/admin/sources/{kind}/{name}/sync` → 202; `404 unknown_source`, `409 run_in_progress`, `409 sync_in_progress`, `409 disabled_in_demo`; SSE `admin.sources.synced {name, kind, state, agents_reloaded}`; `GET /api/admin/skills` → `[{id, name, tags, origin}]`; `GET /api/admin/mcp` (DN-e3.8).
- **Tests.** `tests/test_sources.py` (deadline across calls; fake `git` spawning a sleeping grandchild → group killed, `*.lock` and half-clone removed, next sync clones fresh; atomic save); `tests/test_ui_admin_registry.py` (origins; `model_note`; MCP projection incl. http server; `differs_from_running`; injected registry → reload no-op); `tests/test_ui_admin_sync.py` (local bare repo adds an agent → `GET /api/agents` lists it; 409s; timeout leaves registry unchanged; failing sync against `https://TOKEN@127.0.0.1:9/x.git` → `TOKEN` absent from REST and SSE); Vitest per tab; Playwright `admin-registry.spec.ts` (demo MCP tab shows `TRACKER_TOKEN` "value hidden"; Sync button disabled).
- **Observable QA artifact.** "Demo: Admin › MCP lists `demo-tracker` (env key `TRACKER_TOKEN`, 'value hidden', '1 value hidden') and `demo-http` (url `https://example.invalid/mcp`, header `Authorization`); `curl -s -b jar $C/api/admin/mcp | grep -c demo-secret-not-real` → 0; Sync now reads 'disabled in demo'. Scratch with seeded `sources.yaml` (X-5): Sync now ends `ok`; `curl -s -b jar $C/api/agents` lists the new agent without a restart."
- **Exit.** X-4 (with S6), X-5.

### S4 Usage rollups and record attribution (MAE-295, MAE-296)

- **Scope.** **M** `turns/models.py` (`TurnRequest.attribution`; `RunStep.cost_basis`, optional, default `None`), `turns/records.py` (opening record uses `attribution`; `_apply_steps` stores step `cost_basis`; record-level value), `runtime/claude_cli.py` (`metadata["cost_basis"]` from the child env built at `:557-563` and the init frame's `apiKeySource`), `ui/runs.py` (`start_follow_up` sets attribution from the source record), `ui/routes/awaiting.py:143-155` (resolve `source_run_id` before `req`); **C** `turns/usage_rollup.py`, body of `ui/routes/usage.py`, `Usage.tsx`, `usageQueries.ts`, `admin-usage.spec.ts`; **M** `Dashboard.tsx:221-255` (reads `/api/usage`; client-side sum deleted). S4 alone updates existing fixtures `runs.json`, `run-detail.json`, `ui/src/test/fixturesRuns.ts` (the serialized schema makes defaulted keys required, `records.py:201`). Demo fixture: one attributed follow-up record; `cost_basis: scripted` on its steps. S4 does **not** edit `turns/service.py` (S2 owns it in e3). **Step 0:** capture one real claude-cli `system/init` frame under the client-equivalent login (`claude -p "ok" --model claude-haiku --output-format stream-json --verbose`, ≈ $0.01), scrub it, commit as `tests/fixtures/stream/claude-init-login.ndjson`; derive the `apiKeySource` mapping from it, not from guesses.
- **Out of scope.** A ledger; raising `DEFAULT_KEEP`; cache tokens; back-filling old records.
- **API & contract.** `GET /api/usage?group_by=…&since=<iso>` → `UsageRollup {group_by, groups: [{key, label, runs, tokens_in, tokens_out, cost, priced, unpriced, by_basis: {reported, estimated, notional, scripted, unknown}}], totals, coverage}`; `422 invalid_group_by`, `422 invalid_usage_since`; `GET /api/runs/{id}` additive record and step `cost_basis`.
- **Tests.** `tests/test_usage_rollup.py` (sums equal records; per-step sums for a chain with claude-cli planner and openai-sdk steps → record `mixed`, groups split by basis; two epics with the same milestone id stay apart; memo invalidated by a same-size rewrite within one second); `tests/test_run_records.py` (each basis; old record → `unknown`); `tests/test_claude_cli_cost_basis.py` (new: env and init-frame cases incl. Bedrock); `tests/test_ui_followup.py`, `tests/test_ui_awaiting.py` (attribution; REPL-sourced batch unattributed); `tests/test_ui_usage.py`; goldens unchanged; Vitest `Usage`, `Dashboard`; Playwright `admin-usage.spec.ts`.
- **Observable QA artifact.** "Demo: `curl -s -b jar \"$C/api/usage?group_by=milestone\"` lists `default/design-blueprint`, `default/execution-planning`, `default/intake-discovery`, `Unattributed`; `coverage.runs` equals `ls .open-maestro/runs/*.yaml | wc -l`; `by_basis.scripted` carries the demo spend; after a follow-up from a design-001 run its record shows `milestone_id: design-blueprint` and that group's `runs` rises by one."
- **Exit.** X-6.

### S5 Hub-mode investigation (MAE-297)

- **Scope.** **C** `docs/findings/hub-mode-investigation.md`: fresh `Path.cwd()` census by file, process globals (`events/bus.py:33-39`, `quota.py:31`, `ConsoleContext`, project-scoped capability/MCP resolution), three options with effort and risk, MAE-172/173, go/no-go and the D-5 change. **Out of scope.** Code. **Tests.** None.
- **Observable QA artifact.** "The doc is on `main`; its last section 'Recommendation' states 'go' or 'no-go' with the D-5 wording."
- **Exit.** X-7.
- **Outcome.** MAE-297 recommendation: no-go hub, go picker polish → MAE-300 filed.

### S6 Security pass and release gate (MAE-298)

- **Scope.** **C** `tests/test_ui_admin_redaction.py`: plants `mcp.json` env, args (`--api-key`, `--auth hunter2`), an http server `url` with `?token=` and an `Authorization` header, a non-dict server, an `api_key_env` holding `sk-test-planted`, a source URL `https://TOKEN@host/x.git` (healthy listing and **failing sync**), a corrupt capability file whose error echoes a value, `dashboard.project_token`, `OPEN_MAESTRO_UI_TOKEN`; GETs every new route and `/api/models`, `/api/project`, runs the failing sync and captures SSE; asserts no planted value anywhere. Parametrised auth over every new mutation (foreign `Origin` 403, no cookie 401, 64 KB + 1 413). **C** `docs/security/scan-report-e3-<date>.md` (routes + auth; writer rules from `safe_write.py`: gitignore, tracked files, symlinks, mode, backups, locks; `model_id`/source-name traversal; sync process-group kill and cleanup; MAE-179 status). **Release dependency check (OQ-e3-3):** MAE-179 merged on `main` before the v4.4.0 tag (`git log --oneline --grep MAE-179 main`); if absent, the release waits. Fixes found by the scan go into the owning files.
- **Out of scope.** Implementing MAE-179 (e2.2).
- **Observable QA artifact.** "`uv run pytest tests/test_ui_admin_redaction.py -q` passes; `grep -c 'demo-secret-not-real\|hunter2\|sk-test-planted' docs/security/scan-report-e3-*.md` → 0; the report lists every new route with its auth result and the MAE-179 commit."
- **Exit.** X-4, X-8.

### 3.2 File ownership

One owner per file. "S0 → Sn" means S0 creates a stub or sentinel section and Sn owns the body; no other slice edits it. Files not listed are not touched in e3.

| File | Owner |
|---|---|
| `ui/app.py`, `ui/bootstrap.py`, `ui/src/App.tsx`, `ui/src/layout/Shell.tsx`, `AdminLayout.tsx`, `Models.tsx`, `ui/masking.py`, `ui/safe_write.py`, `mcp/config.py`, `config/models.py`, `config/__init__.py`, `config/default_models.yaml`, `interactive.py` (warning only), `docs/DEPLOY.md`, design doc lines 115/122, demo `dot-open-maestro/{capabilities.yaml,mcp.json}` | S0 |
| `ui/contract.py`, `ui/src/api/contract.test.ts`, `ui/src/events.ts`, `ui/mock/server.mjs`, `ui/src/test/routesRuns.ts` | S0 sentinels → section `e3-S<n>` owned by Sn |
| `ui/console_settings.py`, `ui/routes/settings.py`, `DefaultModelCard.tsx`, `consoleSettingsQueries.ts`, `admin-default-model.spec.ts`, `console-settings.json` | S0 → S1 |
| `config/capabilities.py`, `config/capability_writer.py`, `runtime/factory.py`, `runtime/availability.py`, `ui/data_handling.py`, `turns/service.py`, `ui/routes/catalog.py`, `ui/routes/runs.py`, `ui/launch.py`, `ui/src/api/normalize.ts`, `ui/src/api/runTypes.ts`, `Launch.tsx`, `Ask.tsx`, `CapabilityEditSheet.tsx`, `ConfigErrorBanner.tsx`, `tests/test_capabilities.py`, `admin-models.json`, `models-config-error.json` | S2 |
| `ui/routes/admin_models.py`, `ModelsTable.tsx`, `adminModelsQueries.ts`, `admin-models.spec.ts` | S0 → S2 |
| `agents/definition.py`, `agents/loader.py`, `agents/registry.py`, `skills/registry.py`, `sources/sync.py`, `sources/config.py`, `admin-agents/sources/skills/mcp.json`, `event-admin-sources-synced.json` | S3 |
| `ui/source_sync.py`, `ui/routes/admin_registry.py`, `Agents.tsx`, `SourcesSkills.tsx`, `Mcp.tsx`, `adminRegistryQueries.ts`, `admin-registry.spec.ts` | S0 → S3 |
| `turns/models.py`, `turns/records.py`, `turns/usage_rollup.py`, `runtime/claude_cli.py`, `ui/runs.py`, `ui/routes/awaiting.py`, `Dashboard.tsx`, `runs.json`, `run-detail.json`, `ui/src/test/fixturesRuns.ts`, demo `dot-open-maestro/runs/`, `usage-milestone.json` | S4 |
| `ui/routes/usage.py`, `Usage.tsx`, `usageQueries.ts`, `admin-usage.spec.ts` | S0 → S4 |
| `docs/findings/hub-mode-investigation.md` | S5 |
| `tests/test_ui_admin_redaction.py`, `docs/security/scan-report-e3-*.md` | S6 |
| `tests/test_ui_admin_shell.py`, `ui/src/screens/admin/AdminLayout.test.tsx`, `tests/test_safe_write.py`, `tests/test_ui_masking.py` | S0; slices may only *add* assertions |
| `ui/src/ds/NavItem.tsx`, `ui/src/ds/components.css`, `ui/src/ds/console.css`, `tests/test_models_yaml_ignored.py`, `tests/test_check_wheel.py`, `scripts/check_wheel.py`, `ui/demo/__init__.py`, `tests/test_demo_mode.py` (demo isolation only) | S0 |
| `docs/traceability-e3-admin.md`, `docs/qa/e3-admin-qa-report.md`, this plan | close-out (QA / PM) |
| generated `docs/api/openapi.json`, `ui/src/api/schema.d.ts` | each PR regenerates (CI drift check needs it); never hand-merged: on rebase discard both and rerun `scripts/dump_openapi.py && npm run gen:api` |

### 3.3 Resume protocol (retro lesson 1)

e2.1 lost five agents to rate limits with unresumable briefs. For every slice agent:

1. The brief names the worktree path, the branch, the files the slice owns (§3.2) and the test files it creates.
2. Commit and push after each file or test group as `wip: e3-Sn <what>`; never hold more than one file of uncommitted work.
3. On a dead agent the orchestrator first inspects the worktree (`git -C <wt> log --oneline main..`, `git -C <wt> status --short`, last test run), then re-dispatches **only the unfinished parts** with that state pasted into the new brief. Never restart a slice from scratch while its branch has commits.
4. Squash-merge removes the `wip:` history; the PR body lists what each resumed agent finished.

### 3.4 Merge-title check (retro lesson 2)

A placeholder squash title reached `main` in e2.1. Before every merge the merging agent prints the exact title and body it will pass (`gh pr view <n> --json title -q .title`), checks it starts with `feat(e3-Sn)`/`fix(e3-Sn)`/`docs(e3)` and names the stories, then merges with `gh pr merge <n> --squash --subject "<that title>"`, then verifies `git log -1 --format=%s origin/main` equals it.

## 4. Contract changes

| Method / event | Slice | Change |
|---|---|---|
| `GET`/`PATCH /api/console/settings` | S1 | new; `ConsoleSettings` |
| `GET /api/admin/models`; `PATCH /api/admin/capabilities/{model_id}`; `POST /api/admin/quota/clear` | S2 | new |
| `GET /api/models` | S2 | additive `config_error` |
| `GET /api/admin/agents`, `/sources`, `/skills`, `/mcp`; `POST /api/admin/sources/{kind}/{name}/sync`; SSE `admin.sources.synced` | S3 | new |
| `GET /api/usage` | S4 | new; `UsageRollup` |
| `GET /api/runs/{id}`; run record YAML | S4 | additive record and step `cost_basis`; follow-ups carry `epic_id`/`milestone_id` |

## 5. Open questions

| ID | Question | Owner | Needed by | Status |
|---|---|---|---|---|
| OQ-e3-1 | Ratify DN-e3.1..10 (or override per row) | Product owner via PM | before S1 starts | Open |
| OQ-e3-2 | Change the default while a run is active? | PM | S1 | **Decided-pending-PM:** refuse with `409 run_in_progress` (the existing code for "a run holds the lock"); a queued follow-up and an Inbox answer read the default when they start (`ui/runs.py:431-432`, `awaiting.py:146`), so refusing keeps a conversation on one model. |
| OQ-e3-3 | Must MAE-179 merge before v4.4.0 ships the first config-writing routes? | PM / security | before S6 | **Closed:** yes. The S6 scan sized it (~350–450 lines, ~25 files) and made it a release condition; delivered in e3 as S7 (#129). |
| OQ-e3-4 | Comments in project `capabilities.yaml`: rewrite with backups and a warning (A) or an overlay (B)? | PM | S2 | Open (recommended A; the first `.bak` now keeps the commented original) |
| OQ-e3-5 | Demo console writes land in the temp copy, deleted at exit. Allow? | PM | S1, S2 | **Decided-pending-PM:** yes; persistence is shown on the scratch console (X-1b). |
| OQ-e3-6 | Is the child env plus `apiKeySource` a good enough `notional` signal? | PM | S4 | Open (recommended yes after the S4 step 0 capture; label "notional (login)") |
| OQ-e3-7 | Who takes the hub-mode go/no-go, and by when? | PM / tech lead | after S5 | **Closed 2026-12-07:** no-go on an in-process hub, D-5 reaffirmed, picker polish MAE-300; recorded as D-10 in the design doc §13.1. |

## 6. Verification plan

1. **Per PR.** CI: pytest, Vitest, OpenAPI and `schema.d.ts` drift, goldens, Playwright; code-critic review; the slice's observable QA artifact pasted in the PR body with the console it ran on (§1.2); §3.4 title check.
2. **QA** after S0–S4 merge, no spend: X-1a, X-4, X-6 on the demo; X-1b, X-2, X-3, X-5 on scratch consoles (§1.2); curl captures with the cookie jar and a screenshot per tab, filed as `docs/qa/e3-admin-qa-report.md`.
3. **Live check** (client-equivalent claude-cli login, scratch project `P` from §1.2 with a real `HOME`): cap **≤ $3.00 incl. one follow-up** (6 Dec rehearsal measured $1.91 for design-001 + one follow-up; design-001 alone $1.08). Start `maestro --ui --no-memory --skip-sync --runtime claude-cli --model claude-haiku`. Before: `git -C "$P" status --porcelain` saved. Check `GET /api/console/settings` → `source: cli` and PATCH → `409 pinned_by_flag`; launch design-001, then one follow-up; records show `model: claude-haiku`, step and record `cost_basis: notional`, the follow-up carries `milestone_id: design-blueprint`; `GET /api/usage?group_by=milestone` matches the two records. After: `git status --porcelain` shows no tracked-file change and `.open-maestro/.gitignore` exists. Sync now is not run live (it touches the operator's HOME sources).
4. **Security** after S6: scan report, `test_ui_admin_redaction.py`, MAE-179 on `main`.
5. **Close-out:** traceability Files/Tests/Evidence and `MET` written once; plan v0.3.0; MAE-136 and MAE-288..298 → Done; release v4.4.0 (§3.4 for the release commit).

## 7. Risks

| Risk | Mitigation |
|---|---|
| A UI default silently pins every step, bypassing cost ceiling and quota skipping | DN-e3.1 card text; S1 Vitest pins it |
| A write breaks Launch, Ask or the header | `project_override` validation; `load_checked` at every reader; X-2 on a non-demo console |
| A writer touches a client's tracked file or leaves untracked files | `safe_write`: `ensure_state_gitignore`, `tracked_by_git`, live-check `git status` |
| Comments or the original lost | First `.bak` kept forever; timestamped backups (5); `has_comments` warning |
| Registry swap races a starting run | Swap under the run lock; sync refused while a run is active; fallback DN-e3.7 B |
| `git` hangs, orphans helpers or leaves locks | One 60 s deadline, process-group kill, lock/half-clone cleanup, cancel flag |
| Credentials leak through a sync error or a pasted key | `urlsplit` masking, `url_text` on free text, `api_key_env` shape check, S6 failing-sync test |
| Per-milestone totals undercount or mislabel spend | Coverage line; follow-up attribution; per-step `cost_basis` with `scripted` and `mixed` |
| Parallel slices conflict | §3.2 ownership; S0 sentinels; one regen rule |
| Agents die mid-slice | §3.3 resume protocol |

### 7.1 Deferred and carried items

| Item | Ref | Deferred to |
|---|---|---|
| Per-agent model pins that bind | DN-e3.4 | MAE-299 (Backlog) |
| Router preference / max cost level | DN-e3.1 C | new story when asked |
| Usage ledger beyond 200 runs | DN-e3.6 B | new story when coverage proves short |
| Latency writer keys by identifier, router reads by id (`pm.py:1570` vs `factory.py:408`) | DN-e3.5 | MAE-306 (Backlog) |
| Model `enabled` flag; endpoint and alias editing | DN-e3.3 | new story |
| Add/remove sources from the UI; MCP probe | DN-e3.7, 3.8 | new stories |
| Hub mode code | DN-e3.9 | after the S5 go/no-go |
| MCP temp files never deleted (`claude_cli.py:531`) | research trap 13 | new story (not e3) |
| MAE-179 (release dependency), 180, 166, 169, 170 | e1/e2 scans | e2.2 |

## 8. Story index

| Story | Summary | Slice | Status |
|---|---|---|---|
| MAE-136 | Models, agents, sources and usage admin (epic-level) | all | Done |
| MAE-288 | Admin shell, masking, writer safety, demo fixtures, shared scaffolding | S0 | Done |
| MAE-289 | Delete the dead `models.yaml` loader and correct the docs | S0 | Done |
| MAE-290 | Console default model persisted in `console.yaml` and used by the next run | S1 | Done |
| MAE-291 | Admin › Models table: availability, quota and latency | S2 | Done |
| MAE-292 | Safe capability editing incl. routing order; config errors degrade to the packaged catalogue | S2 | Done |
| MAE-293 | Admin views for agents, sources, skills and MCP (read-only, masked) | S3 | Done |
| MAE-294 | Sync now: bounded source sync with in-process agents reload | S3 | Done |
| MAE-295 | Run records attribute spend: follow-ups inherit epic/milestone; per-step `cost_basis` | S4 | Done |
| MAE-296 | Usage rollups, Admin › Usage and Dashboard per-milestone spend | S4 | Done |
| MAE-297 | Hub-mode investigation write-up with a go/no-go | S5 | Done |
| MAE-298 | Admin security pass and release gate | S6 | Done |
| MAE-179 | Bind the console session to its own port (per-session secret, SSE tickets) | S7 | Done |
| MAE-299 | Per-agent model pins bind (follow-up, not e3) | — | Backlog |
| MAE-300 | Projects picker polish (MAE-297 follow-up) | — | Backlog |
| MAE-301..306 | Close-out follow-ups (QA report §7) | — | Backlog |

## 9. Traceability gaps (status)

| ID | Gap | Status |
|---|---|---|
| G-1 | Per-agent pins do not bind | Closed: DN-e3.4; MAE-299 |
| G-2 | Rollups cannot cover runs older than the newest 200 | Closed: DN-e3.6 coverage line |
| G-3 | Quota has no persisted state | Closed: DN-e3.5 per-console, labelled; Clear observed live (S2 QA) |
| G-4 | MAE-179 open while e3 adds config writers | Closed: S7 (#129) |
| G-5 | Pin reaching the record on the scripted runtime | **Resolved:** `turns/service.py:592` `outcome.model=turn_model`, `turns/records.py:738`; `_drive` keeps the model (`ui/runs.py:641-646`) |
| G-6 | Latency writer/router key mismatch (§7.1) | Carried: shown honestly in Admin › Models; follow-up MAE-306 (Backlog) |

## 10. Critique response

Critique: `docs/findings/e3-admin-plan-critique-2026-12-06.md`. All 20 accepted; two partial deviations are stated in the row.

| Finding | Change made (section / story) |
|---|---|
| 1 X-1 impossible on the demo | DN-e3.1 skips `model_not_on_runtime` when `ctx.demo` or `default_runtime == scripted`; X-1 split into X-1a (demo, pin reaches record) and X-1b (scratch scripted console, restart twice); §1.2 defines the scratch console; G-5 resolved (§9); S1 tests add demo/scripted cases; MAE-290 AC updated. The critic's `MAESTRO_SCRIPT` is `OPEN_MAESTRO_SCRIPT` in code (`runtime/scripted.py:15`). |
| 2 Degrade misses `/api/project` and launch paths | DN-e3.3 `load_checked()` returns packaged + error; S2 scope adds `config/capabilities.py`, `runtime/factory.py:273,319`, `ui/data_handling.py:113,158`, `turns/service.py:430-445` abort text; X-2 restated across `/api/models`, `/api/project`, unpinned launch on a scratch console with no runtime pin (`--dry-run`, no spend); MAE-292 AC updated. |
| 3 Default model ≠ `--model`; non-atomic; aliases | DN-e3.1: PATCH assigns only `default_model`; `default_runtime` never written; catalogue id only (`422 use_model_id`); `409 pinned_by_flag` when `source == cli`; card names the bypassed router guards; MAE-290 AC updated. |
| 4 No in-memory candidate API; cwd vs project root | `CapabilityRegistry.load(..., project_path=, project_override=)` and characterization tests first (S2, `tests/test_capabilities.py`); writer and admin readers pass `ctx.project_root`; `ui/launch.py` warns when cwd differs. A hard assertion is not used: tests build consoles on tmp roots without `chdir` (critique #4's own evidence). |
| 5 Writer safety | `ui/safe_write.py` (S0) shared by S1 and S2: `ensure_state_gitignore` first, `409 tracked_by_git` / `confirm_tracked`, first `.bak` kept + `.bak.<utc>` cap 5, `threading.Lock` + `flock` pattern (`records.py:376-392`), symlink refused, mode preserved; S6 scan lists them; `tests/test_safe_write.py`. |
| 6 60 s bound false; kill leaves state | DN-e3.7 one overall monotonic deadline, `start_new_session` + `killpg` TERM→KILL, lock and half-clone cleanup, cancel flag; X-5 restated (65 s wall-clock); grandchild fake-git test; MAE-294 AC updated. |
| 7 Artifacts the demo cannot produce; curl 401 | X-1b/X-2/X-3/X-5 on scratch consoles with seeded HOME (§1.2); Sync disabled on the demo (`409 disabled_in_demo`); quota producer via S2 step 0 (no production hook); every curl uses the cookie jar (§1.2). |
| 8 S3 files miss provenance, MCP path, events | S3 adds `agents/definition.py`/`loader.py`/`registry.py` (`origin`), S0 adds `resolve_mcp_config` and `ConsoleContext.mcp_config_path`/`reload_agents`, S3 owns its `events.ts` section (`SUBSCRIBED_EVENTS`, invalidates `runKeys.agents`); reload is a no-op for an injected registry; MAE-293 AC uses `origin`. |
| 9 URL masking and sync error leak | DN-e3.10 `urlsplit` drops userinfo and query, `url_text` over free text, fixed sync vocabulary; S3 and S6 failing-sync tests over REST and SSE; `[REDACTED]` everywhere (MAE-288, MAE-293). |
| 10 Secrets in echoed fields; MCP shapes | `api_key_env` name shape check; MCP allowlist projection incl. `url` (masked) and `header_names`; flag names only, no arg values; non-dict → `invalid`; demo fixture adds an http server; S6 plants each. |
| 11 `cost_basis` single-valued; wrong signal | `RunStep.cost_basis` per step, record `mixed`, rollups per step; fifth basis `scripted`; signal from the child env (`claude_cli.py:557-563`) and `apiKeySource` from a real init frame captured at S4 step 0; MAE-295/296 AC updated. |
| 12 Shared literal edit points; double-created files | S0 becomes scaffolding: four empty routers, sentinel sections in `contract.py`, `contract.test.ts`, `events.ts`, mocks, `ConsoleContext` fields, stub components, per-slice query and spec files; §3.2 file-ownership table; traceability written once at close-out; S4 alone updates `RunRecord` fixtures. **Partial:** S1–S4 PRs *do* carry regenerated `openapi.json`/`schema.d.ts`, because the CI drift check (`.github/workflows/ci.yml:58-63`) fails a PR without them; the rule is "never hand-merge, regenerate on rebase". |
| 13 Editable fields do not tune routing | `capabilities.relative_cost` editable as "Routing order"; prices editable only on openai-sdk rows; a routing-flip test; MAE-292 keeps "tune routing" truthfully. |
| 14 `unavailable_reason`, probes, latency key | `availability_reason` in `runtime/availability.py` (S2), one Ollama fetch per request, join by id first then identifiers with the note; key mismatch filed as a follow-up (§7.1). |
| 15 Rollup memo, epic collision, follow-up plumbing, error code | Memo on `(name, st_mtime_ns, st_size)` tuples; group key `(epic_id, milestone_id)`; plumbing in DN-e3.6 and S4 scope; `422 invalid_usage_since`; X-6 labels `default/<milestone>`. |
| 16 Live check repeats retro failures | §6.3: ≤ $3.00 incl. one follow-up (6 Dec measured $1.91), `--no-memory --skip-sync --runtime claude-cli --model claude-haiku`, `git status --porcelain` before/after, `.gitignore` check. The critic's "$1.00, read-only intake prompt" is replaced by the brief's envelope because the check must also exercise follow-up attribution. |
| 17 Doc sweep incomplete; premise overstated | S0/MAE-289 add `docs/DEPLOY.md:363-368` and design line 115; AC3 grep made explicit; research and §1 corrected (no test callers). |
| 18 Three wrong line numbers | `quota.py:31`, `bootstrap.py:178`, `claude_cli.py:531` fixed in plan, research and MAE-291. |
| 19 Story contradictions | MAE-290 (`--model` vs PATCH, demo), MAE-292 (launch on a non-demo console), MAE-293 (`origin` source), MAE-288/293 `[REDACTED]`, MAE-294 (overall deadline), MAE-299 ("design decided before In Progress"); MAE-297's PM-decision clause kept last and non-gating. |
| 20 No resume protocol or merge-title check | §3.3 Resume protocol; §3.4 Merge-title check; both cited in §6. |

## 11. Outcome (v1.0.0)

Merge order on `main`: S5, S0, S1, S3, S4, S2, S6, S7 (§3.1 allowed S1–S4 in any order). Critique files: `docs/findings/e3-s<n>-critique-*.md` (response table at the top); QA files: `docs/qa/e3-s<n>-qa-report-*.md`.

| Slice | Stories | PR | Merge SHA | Critique verdict → response | QA result |
|---|---|---|---|---|---|
| Plan v0.2.0 | MAE-288..299 filed | #121 | `2ae7add` | BLOCKED (20 findings on v0.1.0) → all 20 folded (§10) | — |
| S5 Hub-mode investigation | MAE-297 | #122 | `47aca54` | — (docs only) | X-7 PASS (no-go, D-10) |
| S0 Scaffolding | MAE-288, 289 | #123 | `2a59db8` | WARN (0 C, 2 H, 7 M, 5 L) → 13 fixed, 1 documented (LOW 10) | PASS with notes |
| S1 Console default model | MAE-290 | #124 | `0693d65` | WARN (0 C, 2 H, 8 M, 4 L) → 14 fixed | PASS (picker clause pytest only) |
| S3 Registry views + Sync now | MAE-293, 294 | #125 | `70255e7` | BLOCK (1 C, 1 H, 5 M, 10 L) → 17 fixed | PASS, CRITICAL/HIGH re-observed (addendum) |
| S4 Usage rollups | MAE-295, 296 | #127 | `3ee0bae` | APPROVE (5 M, 9 L) → 14 fixed | PASS (F-1 test wait fixed) |
| S2 Models + capability editing | MAE-291, 292 | #126 | `4ce85b3` | APPROVE (6 M, 13 L) → 16 fixed, 2 deferred to close-out (L11, L12), 1 resolved by QA F-1 (L13) | PASS with findings (F-1, F-3 fixed; F-6 pre-existing) |
| S6 Security pass | MAE-298 | #128 | `88ab28f` | WARN (0 C, 1 H, 4 M, 9 L) → 14 fixed | scan report + 122 security / 29-sentinel redaction tests; integration QA 0 defects (`main` at `4ce85b3`) |
| S7 Per-session secret | MAE-179 | #129 | `e318f63` | APPROVE (0 C/H/M; 7 L, 2 Info) → 7 fixed, 2 Info accepted | PASS with one note (N-2) |

## 12. Plan corrections

| # | Plan said (v0.2.0) | What happened | Source |
|---|---|---|---|
| C-1 | MAE-289/AC3: `grep -rn 'models.yaml' …` lists only the warning and `shell_match.py:60` | The literal pattern also matches `default_models.yaml`; the AC and S0 artifact were narrowed to `'\(^\|[^_]\)models\.yaml'` | S0 QA note 4; #123 |
| C-2 | S6 creates `docs/security/scan-report-e3-<date>.md` | First written as `scan-report-v4.4.0-2026-12-07.md`; renamed with `git mv` to `scan-report-e3-2026-12-07.md` before merge | S6 critique MED 5 |
| C-3 | MAE-179 out of scope (e2.2); S6 only checks it | The S6 scan (§10, ~350–450 lines, ~25 files) made it a release condition under OQ-e3-3; it became slice **S7** (#129) inside e3 | scan report §10; #129 |
| C-4 | §3.2: `ui/runs.py` owned by S4 | S2 extracted the seeded follow-up helpers to `ui/followup_seed.py` (814 → 744 lines) and S4 the follow-up attribution to `ui/run_attribution.py`; S2 also extracted `config/capability_files.py` | S2 critique (file-size note), S4 critique LOW 12 |
| C-5 | §3.2 lists the files each slice touches | S2 also edited S0- and S1-owned files (`config/models.py`, `ui/console_settings.py`, `ui/routes/settings.py`) and unlisted ones; S1 split the shared `REFUSAL_422` literal into per-slice sets; full list in traceability v1.0.0 §5 | S2 critique L11, M5; S1 critique MED 8 |
| C-6 | DN-e3.7: "Demo HOME has no `sources.yaml`" | Held: S3 QA note 3 ("the demo reads the real `sources.yaml`") was withdrawn after re-observation; the demo reads `<tmp>/home` | S3 QA addendum (d) |
| C-7 | S2 scope: `ui/launch.py` warns when cwd ≠ project root | Dropped: it fired on every `--demo` start and could never fire otherwise | S2 critique L1 |
| C-8 | X-2: `GET /api/project` 200 | Also carries `config_error` (MAE-292/AC5 wording), added after QA F-1 | S2 QA F-1 |
| C-9 | X-3 Clear quota "else pytest only" | S2 step 0 found a scripted quota producer; Clear was observed on a scratch console | S2 QA MAE-291 row 6 |
| C-10 | MAE-292/AC4: the sheet warns comments "will be removed" | The in-place writer keeps comments when it can; the sheet says so (OQ-e3-4 stays open) | S2 QA F-4 |
| C-11 | §6.3 live check (≤ $3.00) | Not run; every QA pass was zero-token. `notional` rests on captured init frames and pytest | QA report §6 |
| C-12 | §7.1: latency key mismatch "filed at close-out" | Missed in the first close-out draft, filed in its review as MAE-306 (Backlog); carried as G-6 | traceability v1.0.0 §4 |
