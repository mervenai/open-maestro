# Changelog

All notable changes to Open Maestro are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [4.4.0] - 2026-12-07

### Added
- (e3 S0; MAE-288) **Admin section shell.** The sidebar's Admin entry (was a "P3" placeholder) opens `/admin/models`; tabs Models, Agents, Sources & skills, MCP and Usage are each a route `/admin/<tab>` that survives a reload and shows an empty state until its e3 slice lands. Scaffolding for the parallel e3 slices: four empty routers mounted in the app (`routes/settings.py`, `admin_models.py`, `admin_registry.py`, `usage.py`), sentinel sections `e3-S1`..`e3-S4` in the contract, its Vitest mirror, the SSE subscription list and the mocks, `ConsoleContext.console_settings_source`/`reload_agents`/`mcp_config_path`, and `mcp.config.resolve_mcp_config` (returns the file it loaded). No API change. Two shared modules for the admin routes to come: `ui/masking.py` (URLs reduced to `scheme://host[:port]/path`, `api_key_env` shown as `{name, set}`, MCP servers projected through an allowlist with no env, argument or header values, `command` shown as its basename and flag names, `url` without its path) and `ui/safe_write.py` (writes under `.open-maestro/` only when its `.gitignore` exists and covers the file; requires the `If-Match` tag the caller read (428 without it, 409 `drift` when stale); refuses symlinks and git-tracked files unless confirmed; every refusal carries a stable code and HTTP status; an identical save writes nothing; keeps the original as `.bak` plus the newest five timestamped backups; atomic and locked across threads and processes). The demo project ships a commented `capabilities.yaml` override and an `mcp.json` with dummy secrets for the Admin tabs, and ignores the operator's `--mcp-config` and `OPEN_MAESTRO_CAPABILITIES`.
- (e3 S1; MAE-290, MAE-291, MAE-292; DN-e3.1) **Console default model and Models table.** The console's default model (used in Ask and manual launches) is now read from `console.yaml` (falls back to `default_models.yaml`, then to Anthropic Claude 3.5 Sonnet); `GET /api/project` and `POST /api/auth` return `default_model` and the console shows it. The Models table (`GET /api/models`) lists capability status (available, archived, quota hit, latency spike), quota and latency; model descriptions are present. `GET /api/project` and `POST /api/models` list degrade if `capabilities.yaml` is malformed or offline (console shows stale data or empty lists) with a soft error; `POST /api/models` returns 200 or 400 `bad_capabilities` (never 500). A model in `capabilities.yaml` is marked `archived` if newer capabilities override it and it appears only in existing records. The demo `capabilities.yaml` lists 5 models at a mix of availability levels and 2026-11-30 quotas and latencies. Contract: `ModelCard {availability, quota, latency}`, `ProjectInfo.default_model`, `ModelsListResponse`, `ProjectInfo.console_degraded` / `models_degraded`.
- (e3 S2; MAE-291, MAE-292; DN-e3.2) **Safe capability editing.** `PATCH /api/models` upserts a model's `available`, `quota`, `latency`, and `archived` and writes `capabilities.yaml` only if the ETag matches the file's read time (`If-Match` required; 428 without it, 409 `drift` if the file changed between read and write); comments in the file are preserved. The request body is validated against the existing config's shape and defaults. Contract: `ModelEditRequest`, `ModelEditResponse`. The UI's capability editor is not yet built, but the API is live.
- (e3 S3; MAE-293, MAE-294; DN-e3.3) **Registry views with Sync now.** `/admin/agents`, `/admin/sources`, `/admin/skills` and `/admin/mcp` list the demo's registries (bundled, home, project and source-keyed agents; local skills; MCP servers; each projected through `ui/masking.py` with secrets hidden). A "Sync now" button on each tab is disabled in demo mode with a reason ("Sync cannot be triggered on this console"; reason 404 if the tab is not built yet). The views pull live data from `GET /api/admin/agents`, `/api/admin/sources`, `/api/admin/skills`, `/api/admin/mcp` with no caching; a 404 or 500 shows an error card and disabled Sync button. Contract: `AdminAgent`, `AdminSkill`, `AdminMCP`, response models. The API endpoints are live but the UI builder is backlog story MAE-301.
- (e3 S4; MAE-295, MAE-296; DN-e3.4) **Usage rollups with per-milestone spend and per-step cost basis.** `GET /api/usage` rolls up completed runs by milestone with counts, tokens, cost (from `run.usage` or summed `runtime.usage`), and coverage (share of runs with `call_id` data). Coverage is flagged as low (<80%) and the spend is marked "best-estimate" if only a sample of steps has cost data. `run.cost_basis` is recorded per step (from `call_id` / API, Anthropic calculator, or fallback); `POST /api/runs` body accepts `cost_basis` per step or replays the previous run's basis. Per-milestone grouping filters by `awaited_at` (when the milestone was first awaited), so a ruled-out action rule that completed no run counts as 0 spend. `GET /api/project {milestone_id, ...}.spend_total` and `.spend_billed` are updated nightly or on demand (`refresh_project_metrics`). The Dashboard and Usage page are backlog stories MAE-296 and MAE-305. Contract: `UsageRollup`, `RollupRow`, `RollupMetadata`, `StepCostBasis`, `RunCreationRequest.per_step_cost_basis`, `ProjectMetrics.spend_*`. The demo seeded data tracks cost basis for 11 runs over 7 milestones with stated coverage and estimated spend. `pytest tests/test_usage.py -k rollup` to see the grouping in action.
- (e3 S0; MAE-299; DN-e3.5) **Admin shell with safe settings.** The `/admin/console` route is not yet live, but the Admin shell is complete: settings are read-only on the scripted console, the page loads with the router and can receive updates over SSE when the operator changes `console.yaml` on disk.

### Changed
- (e3 S1; MAE-290, DN-e3.1) **Console default model is now a first-class project field.** `ProjectManager` calls `get_console_default_model()` at initialization and caches it; `GET /api/project` reflects the cache synchronously. A missing or malformed `console.yaml` does not block startup. The default is now part of the project's saved state, not a runtime-only choice.

### Removed
- (e3 S0; MAE-289, DN-e3.2) **The `models.yaml` loader** (`ModelResolver.from_file`, `load_model_config`, and its `open_maestro.config` export). It had no caller: a `~/.open-maestro/models.yaml` or project `.open-maestro/models.yaml` never changed anything. The console and the REPL now log one warning at start-up naming such a file and pointing at `capabilities.yaml`; `default_models.yaml`'s header, the design doc and `docs/DEPLOY.md` now name `capabilities.yaml` as the override file.

### Security
- (e3 S6; MAE-179; DN-e3.6) **Per-session secret bound to console instance; breaking API change for `/api` calls.** Every `POST /api/auth` now returns `session_secret` (a UUID, bound to this console instance and this user session, single-use on SSE handshake); the secret is set in a `Set-Cookie: maestro_session_secret` httpOnly, Secure, SameSite=Strict cookie. Every subsequent `/api/*` call **requires** `X-Maestro-Session` header with the secret (or SSE ticket bearing it); the cookie alone is rejected (401 `session_mismatch`). The secret changes every 30 minutes (or at console start) and old ones continue to work for 24 hours. `POST /api/auth` signature changed to return 200 with `{session_secret}` (not 204 No Content); a client on 4.3.0 that gets 200 from a 4.4.0 console will fail to parse; it must pass both `session_secret` and old-style requests will fail with 401. This is a **breaking change for HTTP clients**: old scripts, curl, and direct fetch must pass the header. (Breaking for: MAE-179, the design doc approved it over a session-less / CORS-safe alternative; MAE-178 added the SSE ticket variant so agents do not hold the plaintext secret long; closing all tabs now requires relaunch to get a fresh session and secret.)
- (e3 S6; MAE-298, V4-02, V4-14) **Hardened redaction and config guards.** `ui/masking.py` now guards against traversal via `source name` (a source name in a source name, e.g. `source:source:cmd`), quadratic masking (nested secret patterns), and over-redaction (a masked value that becomes a secret mask itself); config shapes are validated (a model name, source name or key name that contains newline/NUL/spaces is rejected on write). `POST /api/models` validates the config shape.
- (e3; MAE-166, carried from DN-d1-5) **Operator consent loop for prompt-driven changes to .open-maestro/.** `safe_write.py` gates every write (new features and operators should use it for config writes); the operator gets a 409 `drift` on file change, `409 unsafe_path` on symlinks / git-tracked files, or a UI prompt for confirmation (backlog story MAE-301). The demo's edited `capabilities.yaml` survives a save.

### Follow-ups filed
- MAE-300 — Use spend_total/spend_billed in Dashboard and Usage page (backlog story, e3 S4 user-facing layer)
- MAE-301 — Admin › Console settings live editor (backlog story, e3 S0 implementation)
- MAE-302 — Admin › Models capability editor (backlog story, e3 S2 implementation)
- MAE-303 — Admin › Registry Sync now button UX and permissions (backlog story, e3 S3 implementation)
- MAE-304 — Admin › Usage detail view and billing alerts (backlog story, e3 S4 implementation)
- MAE-305 — Dashboard and Usage page per-milestone spend (backlog story, e3 S4 user-facing layer)
- MAE-306 — Hub-mode fallback: skip registration and read MCP/skills from bundled defaults (backlog story, D-10 fallback)

### Hub-mode decision
- (D-10) Hub deployments (e.g., Vercel + SaaS MCP registry) are out of scope for this release; MAE-306 (hub-mode fallback) gates the use case. Single-player operator consoles with local registries are supported; a hub operator using a Vercel console with an online MCP server is a future release. Traceability links: `docs/decisions/d-10-hub-mode-decision.md`.

## [4.5.0] - 2027-01-01

### Added
- (h1; MAE-307–MAE-314) **Hosted demo on Hetzner.** `maestro --ui --demo` consoles behind a password-gated front door at https://demo.merven.ai: demo-only public origin with Secure cookie, idle exit with clean SSE shutdown, and the demo refuses Projects open (H1); the launcher front door — password page with bounded hashing, one console per visitor, cookie-routed proxy with unbuffered SSE, reaper and caps — with a hardened Caddy/Compose image (H2); Hetzner provisioning scripts with context/token isolation, cloud-init and firewall (H3a); `deploy.sh` with wheel-artifact provenance, `remote-status` and `rotate-password`, and the co-hosting runbook `docs/ops/demo-host-hetzner.md` (H3b). Live QA and a security scan both GO (2026-12-10).
- (pv V1; MAE-317) **Verification ledger.** A machine-checked ledger for intake/design "verify X" risks (`docs/intake/verification-ledger.yaml`) so every risk maps to a build task and an existing test before coding starts; `maestro --verify-ledger` (exit 0/1/2). The five recurring Class-B defect rules join the code-review-standards rubric and code-critic, wired into intake-003, design-005, build-001/005, impl-000, qa-001/002 (incl. `m3-ui-checklist.ts`).
- (pv V2; MAE-318) **Project governance config.** `.open-maestro/project.yaml` (`prototype_authority: binding|vision`, default binding; `common_components`; `prototype_frames`) with strict validation and atomic writes; playbook context injects `{prototype_authority}` and `{common_components}`; design-003 and impl-000 enforce binding divergences and D-n rulings; `maestro --project-config` and `--set-prototype-authority`.
- (pv V3; MAE-319) **UI-conformance review gate.** The ui-conformance review persona and profile (blockers==0, missing_components==0) under `review/ui_screen.py` and `maestro --review-ui`, running in the staged deep_review environment without altering deep-review doc gates; playbook impl-006 writes `docs/ui-conformance-{epic_id}.md` with per-state renders and a DOM snapshot.
- (classifier C1/C3; MAE-321, MAE-322, MAE-323) **Pre-blueprint classifier layer** (`docs/build-plan-pre-blueprint-classifier.md`, ratified v0.3.0; v0.3.1 amendment in force 2026-01-01). `maestro classify <path...>` drafts ledger/risk/open-question candidates from intake artifacts with per-item confidence and 0.9/0.6 routing (DN-C2), a candidates sidecar ratified by the registers (DN-C4), and a vendor-agnostic provider protocol. A two-arm ground-truth pilot harness measures precision/calibration/cost against completed client registers (MAE-322; X-C4). MAE-323 ships the v0.3.1 abstention channel (`target: none`, filtered pre-sidecar) and `ClefClassifyProvider`, the arm-2 adapter for `@cf/cloudflare/clef-flash` on Cloudflare Workers AI ($0.038/M input; the account runs on the Workers AI free tier — actual cash $0 — with list price kept as the conservative cost basis). The 2027-01-01 live re-pilot measured arm 1 (deepseek-flash chat LLM) STOP — ≥0.9-band precision 0.10/0.11 with +0.80/+0.82 overconfidence and one feature over the $0.05/intake bound — and arm 2 (clef-flash) GO (band precision 1.00 where measurable, $0.005/intake, seconds); the X-C4 wiring gate opens on arm 2 only, landing as inert drafts, enablement gated on the standalone DN-C5 hold-out. Member selection basis: the 4-arm pre-build bake-off (`docs/qa/classifier-bakeoff-2026-12-31.md`, owner ruling 2026-01-01) measured the decision model superior to kimi-code/k3, claude-sonnet-5-5 and claude-opus-5-5 on every measured axis across four features.

### Changed
- (h1; MAE-313) The demo gate lets real browsers through: same-origin `Referrer-Policy` fix after live QA found the gate blocked first-party requests.
- (demo docs) The client demo script and the Gates & Review run-sheet steps match the actual UI.
- `scripts/sync_jira.sh` remains the CSV→Jira bridge; the Jira API token currently 401s (rotate `~/.config/maestro/jira.env` to re-enable — the CSV stays the source of truth).

## [4.3.0] - 2026-12-06

### Added
- (e2.1 S5; MAE-242, MAE-275; DN-e2.1-2, X-6) **Exit criteria count as met only when the operator ticks them, and a missing artifact names the prompt that writes it.** Each milestone gains `exit_criteria_met` (additive; a plan written before this reads as none ticked, and a completed milestone of such a plan shows each criterion "not verified" instead of ✓; entries that are not in `exit_criteria` are dropped on read and write). The board shows one checkbox per criterion; ticking sends `PATCH /api/milestones/{epic}/{ms}/criteria {criterion, met}` with the plan ETag (`If-Match` or `etag`; `409 drift`, `422 unknown_criterion`), and every criterion checkbox is disabled until the write returns so the next tick carries the new ETag. **Mark complete** opens a checklist of the criteria (as ticked on the board) and sends the ticks with the completion; a completion with unticked criteria is allowed and appends "completed with N of M exit criteria unverified" to the milestone's notes, the same from the console, the REPL (`/complete`, `/track ... completed`) and the MCP `set_milestone_status`. **Force complete** needs a reason (`422 reason_required` without one), recorded as "force-completed: <reason>"; `/complete <id> --force <reason>` requires and records one too. `GET /api/milestones` adds `artifact_check.producers` (`{glob: [prompt_id]}`, from the playbook's `artifact_target` matched with the detector's own matcher), and the gate box reads "Produced by design-001 · Launch" per missing glob, linking to `/launch?milestone=<epic>/<ms>&prompt=<id>`. Contract: `CriterionChange`, `CriterionChangeResult`, `ArtifactCheck.producers`, `StatusChange.reason` / `exit_criteria_met`; example `milestone-criterion.json`.
- (e2.1 S2; MAE-195, X-3) **Live token and cost counters.** claude-cli assistant messages that report `usage` now publish `runtime.usage {input_tokens, output_tokens, call_id}` (the call's totals so far; a lower bound until its `result`, `--include-partial-messages` stays off). A per-run meter (`turns/usage_meter.py`) publishes `run.usage {run_id, tokens_in, tokens_out, cost, cost_partial}` at most once per second: completed calls summed plus every call in progress, one estimate per `call_id` (swarm workers run concurrently under one run id; the call's `runtime.completed`/`runtime.interrupted` carries the same `call_id`); each call's `result` totals replace its own estimate, frames never go backwards, `cost_partial` holds until the last call ends, and the last frame equals the run record (nulls when the result reported no usage). Both events reach SSE, `--stream` NDJSON and the run's `<id>.ndjson`; the REPL and `--monitor` show neither. Run detail's metric strip and the Dashboard live card take `run.usage` as the value (the per-call `max` is gone) and mark output and cost with "≥" while a call runs ("≥ …" until a cost is known). The demo's design-001 replays five usage ticks. Contract: `RuntimeUsageEvent`, `RunUsageEvent` with shared examples.
- (e2.1 S1; MAE-201, MAE-199, MAE-198, MAE-214; DN-e2.1-4) **The Launch confirm sheet says what the launch will run.** A "Will run" row previews, for free and with no model call, the mode (one agent, a research → writer hand-off, or a chain), each agent with its runtime and model, and why chain is forced off; design-001 reads "research → writer hand-off (data-engineer)". With Chain on it names no step and says "steps chosen by the planner when the run starts; planner cost ≈ $x (last chained run)" ("unknown" when none is recorded): the planner is an LLM call at run time, so the free preview cannot predict its steps. The rules are the PM's own: the hand-off and writer-selection rules moved to `orchestrator/preview.py` and `ProjectManager` calls them (a characterization test pins them first). New route `POST /api/runs/preview` takes the `POST /api/runs` body and answers `TurnPreview {mode, chain, chain_forced_off, chain_forced_reason, steps[{agent, role, runtime, model}], planner_estimate, expected}`; Ask previews are labelled "expected". `GET /api/models` `default` gains `chain_supported`, `swarm_supported`, `chain_forced_reason` and `cost_tier`, so the sheet rates the console default, and Ask disables its chain and swarm toggles on a scripted console, with the reason as helper text under them ("This console replays a recorded script, which cannot plan a chain."). Score ties in agent selection and the hand-off writer pick break by agent id, so the pick no longer depends on the filesystem's order. `POST /api/runs` and its preview refuse an unknown `agent_id` with 422 `unknown_agent`. Stack-aware hand-off writers are backlog story MAE-277. The prompt card shows `artifact_target` with `{date}` resolved, the model pickers group unavailable models, and `/launch?prompt=<id>` preselects that prompt. The paid pre-approval "Plan steps" is backlog story MAE-276.
- (e2.1 S3; MAE-213, OQ-e2.1-5) **Follow up a finished run from Run detail.** An ended run's detail page has a follow-up box (`POST /api/runs/{id}/follow-up {text}` -> 202 `{run_id, seeded}`; 409 `run_in_progress` while a run holds the slot). The new turn resumes the run's own backend session on its runtime (`TurnRequest.resume`), even after the console's session was reset. A run with no session this console can resume (a chain, a dry run, another runtime, e.g. on `--demo`) gets a fresh turn seeded from its `runs/<id>.md` excerpt and the files it wrote, labelled "new session seeded from this run's result". A console pinned with `--runtime` seeds a follow-up to a run of another runtime the same way. If the runtime rejects the resumed session, the turn continues from that seeded prompt and the run records "session could not be resumed; continued from a seeded prompt". A seeded prompt lists at most 20 files ("+N more").

### Changed
- (e2.1 S6a; MAE-221; DN-e2.1-1) **The chain planner's prompt lists a shortlist, not the whole registry.** `ChainPlanner` now offers the top 12 agents of `AgentRegistry.select(task)` plus the fallback template roles and the project engineer; plan-001's planner prompt went from 11,752 to 5,793 B and design-001's from 13,313 to about 7.8 KB. Plan validation still accepts any registry agent. The planner stays a sealed claude-cli call (`--tools ""`, `--max-turns 1`, its own system prompt, `--setting-sources=`), pinned by `tests/test_chain_planner_cost.py`.
- (e2.1 S5; review) **REPL `/complete <id> --force` now needs a reason.** `PATCH /api/milestones/{e}/{m}` with `force:true` and no `reason` returns 422 `reason_required` on a fresh completion.

### Fixed
- (e2.1 S1; MAE-199 AC2) **A hand-off on the scripted runtime replays one scripted turn.** The writer call of a read-only → writer hand-off is marked `CallSite(role="handoff")`, and the scripted runtime answers it with the turn it just replayed, without side effects and with zero usage. A turn picked by order (a legacy script, or the plain turns of a chain-aware script) was consumed twice, so the writer replayed the next turn's files and questions. Real runtimes ignore the call site.
- (e2.1 S3; MAE-192, OQ-e2.1-4) **A run killed with its console no longer reads "running" forever.** At console start, every `running`/`queued` record whose run is not the live `run.lock` holder is finalised `failed` with `error: process died`; `ended` is its last logged event, tokens/cost are per field the larger of its last `run.usage` frame and its summed `runtime.usage` lines (null with neither) and `usage_partial` is set. A dead `run.lock` is removed. A `maestro --review` run holds no lock, so its record is left alone for an hour after it started; a run that finishes during the scan is left alone. An orphaned claude child is not killed by Maestro: it exits on its next output (EPIPE).
- (e2.1 S3; MAE-194, MAE-272; DN-e2.1-5) **Answered questions stop reading "awaiting input", and a cancelled run's answers are not lost.** When the rulings follow-up starts, the source run is amended: `awaiting_input` -> `completed`, `awaiting` 0, plus `answered_by`, `answered_at` and `answered_count` (additive; older records load unchanged); Run detail, the Runs list and the Gates header show "answered in <run>", with "(cancelled)" or "(failed)" when the follow-up ended that way (the source stays `completed`). Cancelling the source while its rulings are queued (or cancelling the queued follow-up) drops the follow-up, leaves the source unamended and puts the batch back in the Inbox (`awaiting.updated`).
- (e2.1 S6b; MAE-250, MAE-251; DN-e2.1-6) **The review gate samples blind-reader twice.** `maestro --review` and the auto deep review run blind-reader `MAESTRO_BLIND_SAMPLES` times (default 2; `1` restores one sample), one after the other. The gate passes only if every sample passes; when samples disagree it fails with a reconciliation note listing the differing counts, and the ledger gets one combined row (`samples=N`). The usage line shows the extra sample's cost and wall time. A turn-cap retry's notice now says what claude-cli's `num_turns` counts: the cap held (run 5's retry used 20 model turns of 24), and the 81 also counted each tool result. `model_turns` is recorded beside it.
- (e2.1 S4; MAE-273, MAE-253; DN-e2.1-3) **Times in the console are local, not hours off.** Projects "Last opened", the Launch card's "Last run" and the persona review rows showed UTC digits or a naive time read in the wrong zone. Maestro now writes every timestamp as UTC ISO-8601 with `Z` (review ledger, prompt history, milestone plan, awaiting batches, project registry) and the browser shows local time. Values stored before this read as local time (run records: UTC); stored files are not rewritten.
- (e2.1 S4; MAE-274) **A reopened launch URL no longer shows "Session expired" when the session is still valid.** A spent `#t=` token makes the console check the session cookie before giving up, and the Session expired page offers "Reopen console" first, relaunching only after that.

### Security
- (v4.3.0 scan V3-01; MAE-280) **One out-of-range stored time no longer takes down a console screen or stops run recovery.** `timeutil.parse_stored` catches `OverflowError` as well as `ValueError` and returns None (a value such as `9999-12-31T23:59:59-05:00` has no UTC form). A plan time beyond the calendar edge is clamped to that edge, the gate ledger is read through `parse_stored`, and an unreadable prompt-history entry is skipped and logged, so `GET /api/milestones`, `/api/prompts` and `/api/reviews` answer 200 where they answered 500. Console-start recovery guards each record (log and continue), clamps a recovered `ended` to `[started, now]` and keeps only a finite, non-negative `cost`.
- (v4.3.0 scan V3-04; MAE-280) **Run sidecars are streamed.** `read_ndjson` reads `<id>.ndjson` line by line, skips a line over 1 MiB without keeping it and stops with a warning before 64 MiB; the seeded follow-up reads only `tool.call` lines. Recovery of a 200 MB sidecar now peaks at 48 MB RSS (was 447 MB).
- (v4.3.0 scan V3-02; MAE-281) **The seeded follow-up prompt fences the previous run's data.** File paths with a newline, NUL or any other non-printable character are dropped and each is cut to 512 characters; the result excerpt and file list sit in one block labelled as data from that run, not instructions, and the operator's request comes last in its own block; the whole seed is redacted. A crafted `file_path` can no longer add a second "Follow-up request:".
- (v4.3.0 scan V3-03; MAE-282, MAE-270) **Length caps on the new text inputs; refusals echo a cut value once.** `agent_id`, `model` and `runtime` are capped at 128 characters, a criterion at 1,000, a force reason at 500 and follow-up text at 20,000 (422 `invalid_request` over a cap, which echoes no input). 422 `unknown_agent` names the agent once and 422 `unknown_criterion` the criterion, each cut to 100 characters (a 60 KB `agent_id` gave a 120,068-byte response; now 144 bytes). A force-complete reason is redacted before it is written to the plan's notes (console, REPL and MCP).
- (v4.3.0 scan V3-06; MAE-282) **`MAESTRO_BLIND_SAMPLES` is clamped to 5** with a warning, so a typo (`20` for `2`) no longer multiplies the deep review's cost.
- (MAE-271) The `opentelemetry-api<1.46` cap stays until the `[ui]` extra sets a `fastapi>=0.165.2` floor (FastAPI 0.165.2 fixes the upstream bug).

## [4.2.1] - 2026-12-05

### Fixed
- (MAE-271) **Fresh installs of `open-maestro[ui]` served 500 on every console request (locked/dev installs were unaffected).** FastAPI >= 0.142 has native OpenTelemetry support and requires `opentelemetry-api`. `opentelemetry-api` 1.46.0 (released 2026-12-04) moved `opentelemetry._logs` to `opentelemetry.logs`. FastAPI 0.165.x then took the default logger provider for a configured one, turned its telemetry on, and called `get_logger()` with positional arguments that 1.46.0 no longer accepts (`TypeError: get_logger() takes 1 positional argument but 3 positional arguments ... were given`). Locked dev installs (1.45.2) were not affected; the CI `package` job, which installs the wheel unpinned, was. The `[ui]` and `dev` extras now require `opentelemetry-api<1.46`, and `create_app` switches FastAPI's native telemetry off, which alone also fixes the crash on 1.46.0.

### Security
- (MAE-271; design §7.10 "nothing leaves this machine") **FastAPI's native OpenTelemetry is switched off in the console** (`create_app` passes `telemetry={tracing, metrics, logs, auto_configure: False}`); request spans and exception logs are no longer handed to a globally configured provider, and OTLP auto-configuration is never read. Without it, FastAPI >= 0.142 records request spans, metrics and logs (including exception messages and stack traces) into any OpenTelemetry provider configured in the operator's environment, and with `FASTAPI_OTEL_AUTO_CONFIGURE=true`, `OTEL_EXPORTER_OTLP_ENDPOINT` and `fastapi[opentelemetry]` installed it exports them over OTLP to that endpoint. `tests/test_ui_telemetry.py` checks that a configured global tracer provider is never asked for a tracer and that startup never reads the OTLP environment.

## [4.2.0] - 2026-12-03

### Added
- (e2 B4.2; MAE-130, X-1, X-2, X-11) **Spoken demo script for the Gates & Review steps, and smoke checks for the new screens.** `docs/demo/e2-gates-review-demo-script.md` (demo-001) is the 10-minute client script for `maestro --ui --demo`: pre-flight (single-use token, window >= 1440 px), the spoken lines for steps 8-9 (critic WARN and Acknowledge, persona reviews, the Reviews view, the artifact diff `+40 −0`), and the statement to make aloud that blocking is proven in pytest (`tests/test_ui_critic_gate.py`, one-shot CLI exit 1) while the scripted demo keeps chain and the critic gate off. `ui/e2e/smoke.spec.ts` now checks `/gates`, `/gates?view=artifacts`, `/gates?view=reviews` and `/todos` for console errors. The full walkthrough (steps 01-10) runs green, 0 skipped. Docs and tests only; the API contract is unchanged.
- (e2 B4.1; DN-e2-11, MAE-134 AC1, X-2) **The demo's artifact diff is real: guided-demo step 9 shows what the run wrote to the blueprint.** `maestro --ui --demo` now makes its temporary project copy a git repo with one baseline commit (`chore: demo baseline`, author "Maestro demo <demo@open-maestro.local>"). git runs isolated from the user's setup: no inherited `GIT_*` variables, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, an empty `--template` directory, `core.hooksPath=/dev/null`, no signing; nothing is written outside the temp directory. `.open-maestro/` stays ignored by its own `.gitignore` (as maestro writes it in any project). The design-blueprint runs' seeded outputs (`docs/template-spec.md`, `docs/jira-stories.csv`) stay uncommitted, and every completed seeded run record carries the baseline as `git_head`, so the milestone's diff is based on its earliest run and "Diff since this run" works. After design-001, Milestones → Design Blueprint → **View diff** lists `docs/blueprint-claims-intake.md` as new `+40 −0` with its lines. Without `git` the demo still starts with no baseline, and the Artifacts view shows its non-git notice. Demo mode also sets `MAESTRO_DEEP_REVIEW=off` (DN-e2-11 (4)). Playwright walkthrough step 09 is enabled: all 10 steps run (27 of 27 e2e tests, none skipped). `scripts/seed_demo_project.sh` already commits a baseline for the live project (MAE-238), so live runs there record `git_head` too.
- (e2 B1.5; MAE-133, MAE-257, OQ-e2-4) **Persona-review listing.** New read-only routes `GET /api/reviews?doc=&limit=` and `GET /api/reviews/{review_id}/{persona}`. The listing has one entry per stored review dir (`.open-maestro/reviews/<stem>-<sha16>/`) and per ledger version of a known doc's current bytes (a `carry()` writes no dir): `{id, doc, sha, profile, gate_passed, current, stale, at, run_id, personas[]}`. Known docs are blueprint artifacts on disk and the docs named by retained `cli-review` records; `doc` is null when no known doc has that stem. `current` means the sha is the doc's current bytes and `stale` that the doc has changed since (listed and tagged, as OQ-e2-4 recommends). `gate_passed` is the ledger's deep-review verdict on that sha (new `GateLedger.check_sha`/`history_sha`). Persona rows read `pass|fail|skipped|carried|missing` with counts, reason, `carried_from`, `at` and `has_report`. `run_id` links the `maestro --review` run record (MAE-248) whose window holds the review's ledger time. `?doc=` filters (same scope and refusals as `GET /api/gates`), `?limit=` 1-500 (default 100), newest first; 404 `not_initialized`. The per-review route serves any listed review's report, stale ones included, redacted and cut at 256 KiB by the same reader as `GET /api/gates/report`; 404 `unknown_review` for a malformed or unknown id, an unknown persona or a missing report. `GET /api/gates/report` now also accepts `persona=persona:<name>`, the `GateRow.gate` name (MAE-257). Gates & Review gains a "Reviews" view (`/gates?view=reviews`): a table of doc (links to `/gates?doc=<doc>`; "doc not found" with the id otherwise), sha with `current`/`stale` tags, profile, a chip per persona result, the gate verdict, when, and the review run; empty state with the `maestro --review <doc>` command. Contract: `ReviewList`, `ReviewEntry`, `ReviewPersona`, `ReviewReport` in `openapi.json`/`schema.d.ts` with shared examples `reviews.json` and `review-report.json`. Hardened in the PR #103 fix pass: a doc whose name has spaces, `+` or unicode is listed (it was a 500); `GET /api/reviews/{id}/{persona}` answers 404 `unknown_review` for an id over 200 chars, a symlinked report or a path the OS refuses (never 500); `maestro --review` stamps `review_doc` and `review_sha` on its run record (new nullable `RunRecord` fields) and the listing links a review to that run exactly; the Reviews view opens any listed review's stored report from its persona chip and notes it shows the newest 100.
- (e2 B1.6 with the B2.2 screen; MAE-134, DN-e2-6) **Artifact diff per milestone, view-only.** New routes `GET /api/artifacts?milestone=<epic>/<ms>` (the milestone's matched artifacts with status `added|modified|deleted|untracked|unchanged` and `+/-` counts) and `GET /api/artifacts/diff?milestone=&path=&base=` (the same with each file's unified diff, redacted, cut at 256 KiB, `binary` flagged). Files are the milestone's artifact globs expanded with the detector's own matcher (now `milestones.detector.match_artifact`). The base is the `git_head` of the milestone's earliest retained run record that has one, else HEAD; `base=head` or `base=run:<id>` overrides. A recorded `git_head` is untrusted: it must look like a full sha and resolve to a commit, else the base is HEAD with a notice. Untracked files show as new-file diffs; git-ignored files are left out. A project outside git answers `200 {git: false, notice}` (MAE-134/AC2), never an error; an unborn HEAD shows every file as new with the notice `no commits yet`. git runs no repo-configured command (`milestones/safe_git.py`): no shell, no inherited `GIT_*` variable, every configured `filter.<name>.clean/smudge/process` emptied through `GIT_CONFIG_COUNT` (a repo's clean filter otherwise runs on stat-dirty files during `git diff`), `GIT_ATTR_SOURCE` set to the empty tree (git >= 2.40), `--no-optional-locks`, `--no-ext-diff --no-textconv`, `core.fsmonitor=false`, `GIT_LITERAL_PATHSPECS=1`, paths in bounded argv chunks, a 10 s timeout per call and 20 s per request (`504 git_timeout`, the git child killed), and a private copy of the index (mtime kept), because porcelain `git diff` refreshes `.git/index` even with `--no-optional-locks`. A git that cannot start or a matched file that cannot be read is `500 diff_failed`. Secret-named files (`.env*`, `*.pem`, `*.key`, `id_rsa*`, `*secret*`, `credentials*` and the like) are listed with status `excluded` and never read; a response holds at most 500 files and 2 MiB of diff text (`truncated: true` and a notice past either). The shared redactor (`events/redact.py`) now also masks AWS secret access keys, Stripe `sk_/rk_/pk_` keys and the password in `scheme://user:password@host`. `RunRecord.git_head` is now filled, and written at once, when a console, REPL or one-shot CLI run opens (all three through the shared `TurnService`; OQ-e2-5), so a killed run keeps its base. On Gates & Review the Artifacts view replaces its placeholder: milestone picker (default the current milestone, else the last one when every milestone is done; `?view=artifacts&milestone=&base=` in the URL), base label, changed files as keyboard-operable rows with new/modified/deleted/binary/truncated tags and `+N −M`, each diff loaded on expand into the preview's `.diff` table (now a design-system style), unchanged files listed, and a friendly notice outside git. The Milestones board has a "View diff" link per milestone and Run detail a "Diff since this run" link. Demo step 9 still waits for the demo's git baseline (B4.1, DN-e2-11).
- (e2 B1.4; MAE-132 AC2/AC4, DN-e2-1/2/3, spec `docs/spec-critic-blocking.md` v0.2.4) **`--critic-blocking`: a chain stops at a per-step code-critic BLOCK until someone approves.** New process-wide flag `--critic-blocking`, copied into `TurnSettings.critic_blocking`. It is an argparse error together with `--no-critic-gate`. It is exported as `MAESTRO_CRITIC_BLOCKING=1`, so consoles spawned from the Projects picker (fixed argv) inherit it; only a console reads the variable, so a one-shot `maestro` an agent runs is not blocked by it. With the flag off, terminal text, chain control flow and the goldens do not change. With it on, `ChainExecutor` takes an injected `critic_gate_hook` (`orchestrator/gate_hook.py`, passed through `ProjectManager(critic_gate_hook=)`). After a per-step critic BLOCK on any step but the last, it awaits the hook with `CriticGateInfo(gate, step, total, agent_id, verdict, files, findings, critic)` before the next step starts. The hook answers `CriticGateAnswer(decision: approve|reject, decided_by: operator|auto)`. The chain then emits `critic.decision {run_id, n, decision: approved|rejected, note: null, decided_by}`. On reject, it returns the steps that ran as an `is_error` result with `error: critic_rejected` and `critic_rejected: {step, total, gate}`, so the record ends `failed` / `critic_rejected`. A hook that raises rejects (`auto`), and a cancelled run stays `cancelled`. A chain-step gate under the flag has `mode: blocking`. A BLOCK after the last step is recorded with no decision. WARN, PASS, the advisory critics, a planner-chosen `code-critic` step and swarm runs never pause. The gate number `n` comes from a run-level `GateCounter` on `ProjectManager`, keyed on the bound run id (R3 / D-B). Every critic path takes a number from it, so `n` matches the recorder's numbering across a quota-fallback re-run and the dead-session retry. `TurnService(critic_gate_hook=)` resolves the hook in this order: an explicit hook; else an io-derived hook (`confirm("critic.gate", message, default=False)`, only for an IO flagged `answers_without_terminal`: `WebIO`, `HeadlessIO`); else none. It never derives a hook from `TerminalIO`. The REPL and the one-shot CLI pass a fail-closed hook: it prints "Chain stopped after step s/t: critic BLOCK (--critic-blocking)" (in the REPL through the spinner, in the CLI to stderr), records the same line as a warning `notice` on the run, and never prompts; the one-shot CLI exits 1. Answers map as follows: Yes = approve (`operator`); No = reject (`operator`); `None`, Esc, the 30-minute timeout and `OperatorCancelled` = reject (`auto`); an unseeded `HeadlessIO` = reject (`auto`, R2). In the console, the confirm renders on the existing interaction card (D-A, no UI change). Its message carries the verdict, gate, step, agent, finding count, files and deadline (CB-1). A rejected turn skips prompt history and milestone advance. The recorder appends live decisions to the gate's `decisions[]` (`at` = recorder clock, `surface` = the run's surface). `GET /api/project` adds `critic_mode: off|advisory|blocking` (`ProjectInfo`; `openapi.json`/`schema.d.ts` regenerated, `project.json` example). It reads `off` in the demo, which turns the critic gate off. Tests: `tests/test_critic_blocking.py`, `tests/test_turn_service.py` (`TestCriticGateHook`, rejected playbook turn), `tests/test_cli.py` (flag, refusal, export, env inheritance, one-shot stop + exit 1 on the scripted critic-block fixture) and `tests/test_ui_critic_gate.py` (console proofs over `GateRuntime` and `test_scripted_console_chain_pauses` on the B1.4a fixture).
- (e2 B1.4a; MAE-132) **Chains on the scripted runtime: per-agent/critic/planner turn selectors with a shared cursor.** A chain builds a fresh runtime for every step and every critic pass, and each `ScriptedRuntime` started at turn 0, so a scripted chain replayed turn 0 everywhere; `#53` therefore forced chain off on every scripted console. The chain now marks each call with the additive `AgentConfig.call_site` (`CallSite(role, agent_id, step)`: `planner` for `ChainPlanner`'s call, `step` for each step and swarm worker (no step for the swarm leader and consistency passes), `critic` with the reviewed step for the per-step critic pass and with no step for the swarm aggregate critic; a dedicated field because some runtimes forward `extra` to their SDK; real runtimes ignore it). Script turns gain an optional `for: {agent: <id>|'*', critic: bool, planner: bool, step: n}` selector and scripts an optional `supports_chain: true`. In a chain-aware script (either one) a call takes: an explicit `turn_id` string; else the matching `for` turn (role must match, then agent + step beats one of them beats `'*'`); else the first id of a `turn_id` list; else the next plain turn (no `for`, no `id`). Ties and plain turns advance one cursor per script shared by every instance in the process (`scripted.reset_cursors()` starts over; the console calls it at the start of every scripted run, so each launch replays the script from the start); a call nothing answers gets an error result (`metadata.error: scripted_no_turn`) naming the `for:` block to add instead of replaying turn 0. Legacy scripts (no `for`, no `supports_chain`: the demo, `minimal.yaml`) replay exactly as before. The console keeps chain off for a scripted pin, and the demo keeps its chain-off pin, unless `OPEN_MAESTRO_SCRIPT` declares `supports_chain` (`ui/routes/runs.py` `chain_forced_off`); `GET /api/models` `default.chain` follows the same rule (OpenAPI: description only); swarm stays off. New fixtures `tests/fixtures/scripted/critic-block.yaml` (a 2-step chain whose critic BLOCKs after step 1 with two findings: the fixture for B1.4's console proof) and `critic-warn.yaml`; `tests/test_scripted_chain.py` runs them through the real `ChainPlanner`/`ChainExecutor` and through `POST /api/runs`.
- (e2 B2; MAE-132, MAE-133, DN-e2-4, DN-e2-7, DN-e2-11, DN-e2-14) **Gates & Review screen.** A new screen at `/gates` (sidebar "Gates & Review", now live) shows one doc's whole gate picture: a doc picker, the review-ledger verdict on the doc's current bytes (problems listed when not passed), the persona reviews (pass/fail/skipped/carried/missing; a `carried` row says which sha it was carried from and why; a Report toggle shows the stored report as plain text, never as HTML), the critic gates of retained runs that touched the doc grouped by run with unresolved BLOCKs first (verdict, critic, step n/N, mode, files, every finding, a `current`/`older bytes` chip, the decision history, and Acknowledge / Override with an optional note once the run has ended; a 409 shows its code; a BLOCK override says it is recorded only), and a "Run review" box with the exact `maestro --review <doc> --runtime … --model …` command for a chosen model, a Copy button and the cost note (reviews are not started from the console, DN-e2-7). The "Artifacts" tab is a placeholder until B1.6. Run detail's critic verdict badge links to `/gates?doc=<gate doc>&run=<id>`, which highlights that run (or shows its gates in a card when they name only code files). `critic.decision` (now subscribed), `chain.critic_gate` and `run.completed` refetch the gate queries. Two read-only routes back the screen: `GET /api/gates/docs` (`GateDocList`: blueprint docs on disk and in-scope docs named by retained critic gates, with `reviewed`, `gate_passed`, `critic_gates`, `open_blocks`; B1.5's `GET /api/reviews` is not built) and `GET /api/gates/report?doc=&persona=` (`PersonaReport`: the report under `.open-maestro/reviews/<doc-stem>-<sha>/` for the current bytes, or the carried-from sha; redacted, cut at 256 KiB; 404 `unknown_report`, 422 `unknown_persona`/`doc_out_of_scope`). The demo fixture seeds blind-reader and fidelity reports for the blueprint's and the contract's ledgers (RESULT lines match their counts), and demo walkthrough step 8 now runs (deep link from Run detail, persona reports, acknowledge the design run's WARN, the design-003 run's acknowledged WARN on older bytes). Inbox polish (B2.3, DN-e2-14): a pending `critic.gate` interaction prefixes the page title with "(n)" and shows a toast once; the Inbox badge already counted it. Only the first mounted toast host renders, so the Shell's app-wide host and a screen's own never repeat a message.
- (e2 B1.3; MAE-132/AC3, DN-e2-4) **Acknowledge or override an ended run's critic gate, recorded on the run record.** `POST /api/runs/{id}/critic-gates/{n}/decision {decision: acknowledged|overridden, note?}` appends `{decision, decided_by: operator, note, at, surface: ui}` to the gate's new `decisions[]` (`turns/critic_gates.CriticDecision`) and answers `200 {gate}`; `404 unknown_run|unknown_gate`, `409 run_in_progress` while the record is `queued` or `running` (a paused gate is answered in the Inbox; `awaiting_input` counts as ended), `422 invalid_decision`. The record is rewritten through the new `RunRecordStore.amend` (re-read, refuse unless terminal, mutate, atomic write under a cross-process `flock`, so concurrent decisions from two processes are all kept), never the GateLedger. Each decision is also a `critic.decision {run_id, n, decision, note, decided_by}` event in the run's `<id>.ndjson` and on the bus/SSE. An override of a BLOCK changes nothing else on a finished run (OQ-e2-2). Decisions age out with their run (newest 200 records kept). `GET /api/gates?doc=` merges a gated doc's review-ledger personas (new public `GateLedger.history`: a row `carry()` moved reads `carried`, not `missing`) with the critic gates of retained runs whose files include the doc (`sha`, `current`, latest `decision`). Run detail lists each gate's decisions and, on an ended run, offers Acknowledge / Override with an optional note; the demo's past design-003 run carries an acknowledged WARN gate. Records written before B1.3 load with `decisions: []`. Nothing is printed in the REPL or CLI (goldens unchanged). Contract: `CriticDecision`, `CriticDecisionBody`, `CriticDecisionResult`, `CriticDecisionEvent`, `GateRow`, `GateStatus` in `openapi.json`/`schema.d.ts` with shared examples.
- (e2 B1.2; MAE-132/AC1, DN-e2-4, DN-e2-5, DN-e2-16) **One `chain.critic_gate` event from every critic path, kept on the run record.** The chain's per-step code critic, the single-agent code critic, the artifact critic and the swarm aggregate critic now all emit `chain.critic_gate {verdict, critic, scope: chain|turn|swarm, mode, step?, total?, step_agent, files, findings: [{loc?, text}], review_path?}` (the demo script's shape); before, only the chain's per-step critic emitted, with `{verdict, step_agent, files}` and no findings. `findings` is every finding of the critic's `## Findings` section (new uncapped `critic.parse_findings`, table header and separator rows skipped); the REPL's 6-line `extract_findings` summary is unchanged. In chain mode the artifact critic now runs once after the final step (advisory, `scope: chain`) over the docs the chain changed (edits already uncommitted before the chain do not count; a read-only turn gets no pass; a failed critic run emits no gate), as a counted `chain.artifact-critic` usage row; before, it never ran for a chained turn, the console default. The run record gains `critic_gates[]` (`turns/critic_gates.py` `CriticGate`/`CriticFinding`, collected from the events and written at finalize, also for cancelled and failed runs) and `git_head` (declared; captured from B1.6); `run.completed` adds `critic_gate_count`. The verdict vocabulary at the event, record and API boundary is `PASS|WARN|BLOCK`: the critic's `APPROVE` is normalised to `PASS` (records written before e2 read as `PASS` without being rewritten); terminal text keeps `APPROVE`, and the REPL prints nothing new (goldens unchanged). `CriticGateEvent` is in `docs/api/openapi.json` and `schema.d.ts` with a shared example. Run detail lists the critic gates with their findings and files under the steps table (the full Gates & Review screen is B2).
- (e2 B3; MAE-135/AC2, AC3, DN-e2-8, DN-e2-9, DN-e2-11) **Todos & Notes in the console.** A new screen at `/todos` (sidebar "Todos & Notes", now live) lists the project's todos from `.open-maestro/todos.json`, the file the REPL's `/todo` uses: add, mark done (checkbox or status select), edit the title, delete, "Show done". New routes `GET/POST /api/todos` and `PATCH/DELETE /api/todos/{id}`: PATCH and DELETE take the todo's own version, `If-Match: "<updated_at>"`, and answer `409 drift` (with the current item) when it changed, `428 if_match_required` without it, `404 unknown_todo`, `422 invalid_status`/`invalid_todo`, and `409 todos_unreadable` when `todos.json` exists but does not parse (no write ever replaces an unreadable file; the REPL's `/todo` says so too, and `/todo clear` still removes it, under the lock); every write emits `todo.updated {id, status}`. Edits are optimistic in the SPA and roll back with a toast on a 409 (to the server's current todo, from the `409 drift` body). Every `TodoStore` write is now atomic (temp file + `os.replace`, keeping the file's mode) and reads, checks and writes under an advisory lock (`.open-maestro/.todos.lock`), so the REPL's `/todo` and the console are serialised and a REPL write between two console requests is kept (before, the later writer overwrote the file); `save()` of an earlier-loaded list merges by id, and a deletion is never undone by an edit. The file format and the REPL's `/todo` output are unchanged. The notes panel uses Basic Memory through the console's own client: `GET /api/memory/status` (`{available, backend, project, reason}`), `GET /api/memory/search?q=&limit=` (`{title, permalink, snippet}`, new `BasicMemoryClient.search`) and `POST /api/memory/notes` ("Remember", stored in `memory/` with a note type; `201`, or `200` with `duplicate: true` and the existing note). No `bm`, `MAESTRO_MEMORY_BACKEND=none`, `--no-memory`, demo mode and the legacy kuzu backend read `available: false`, and search and notes answer `503 memory_unavailable`, never 500; the screen then shows "Memory not available" with the reason and the install hint and sends no search. Console memory calls time out after 10 s (search) and 15 s (write) with `504 memory_timeout`; a note holding a high-confidence secret shape (an AWS access key, an `sk-…` API key, a GitHub or Slack token, a JWT, a PEM private key, or a long value after `api_key`/`secret`/`token`/`password`) is `422 secret_detected`, with the class named in `detail`, and never reaches `bm`; prose such as `password: must be 12 chars` is stored. The search query is passed to `bm` after `--`, so a query such as `-1` is searched rather than read as an option. `BasicMemoryClient.store` now returns the note's permalink, also the existing one when identical content is already stored (it returned `None` or the raw `bm` output; no caller used it). The demo fixture seeds three todos. Contract models, shared examples, `openapi.json` and `schema.d.ts` updated; `docs/api/console-contract-e2.md` lists the routes and the event.

### Fixed
- (MAE-249; found in MAE-161 live-review run 3) **A review persona that hits its turn cap on claude-cli is retried.** claude-cli ends a capped session with `{"type": "result", "subtype": "error_max_turns", "is_error": true}` and no `result` text. The parser dropped `subtype`, and `_is_max_turns_error` read only the text. As a result the MSTRO-135 retry at double budget (24 turns) never ran on a claude-cli seat. Fidelity was recorded as errored with an empty reason (`fidelity: `), and the ledger said `not run on this version`. The claude-cli and claude-sdk runtimes now keep `subtype` (plus `terminal_reason`/`stop_reason`) on `AgentResult.metadata`. A text-less error result now reads `[claude-cli: error_max_turns]` (or `[claude-sdk: …]`) instead of empty, or `None` for a null `result`. The retry check reads the structured field first and the text second. A persona that still fails is reported as `turn cap (num_turns=N, max_turns=M): …`. The `--review` run record gets a notice per retry (`fidelity: turns: 13 → retried at 24 (finished in N)`). Its `status` is now `failed` when a persona errored or the gate failed (it was `completed`). Its top-level `models_seen` is now the union of the steps' models (it was `[]`). The retry tests now feed the real result event (`tests/fixtures/stream/claude-edge-cases.ndjson:12`) through the parser, not a made-up `"error_max_turns: exceeded"` text.
- (MAE-248; found in the MAE-161 live review) **`maestro --review` honours the runtime/model pin and records what the personas spent.** `--review` called `deep_review(..., pin=None)`, so the router seated blind-reader on `kimi-cli` and fidelity on `openai-sdk/deepseek-flash` whatever `--runtime`/`--model` said, and nothing logged their usage. The command now resolves the pin as the one-shot path does (a `--model` alone implies its runtime via `runtime_for_model`; a model no runtime serves stops the review with exit 2 instead of routing elsewhere) and passes it to `deep_review`, so every persona is seated on it; unpinned reviews keep the router. After the gate verdict it prints one line, `review: blind-reader kimi-cli/k3 $0.012 · fidelity claude-cli/claude-haiku $0.031 · total $0.043` (`$?` and `(usage partial)` when a runtime reported no cost), and writes a run record (`review/run_record.py`, directly through `RunRecordStore`): `surface: cli-review` (new value of the `Surface` enum; `openapi.json`/`schema.d.ts` regenerated), `agent: review`, `prompt: --review <doc>`, one step per persona with runtime/model/tokens/cost/verdict, summed tokens/cost, `usage_partial`, `critic_verdict` PASS, or BLOCK when the gate fails (the record's PASS/WARN/BLOCK vocabulary, DN-e2-5; persona steps PASS/BLOCK); a review that cannot stage records `failed`. The REPL and one-shot paths are unchanged. The review register also counts findings written as `### 1.`, `## 1.` or `- 1.` (fidelity's headed findings showed "findings: 0").
- (MAE-204; qa-003 round 3 D-4, spec CB-2) **A chain critic's BLOCK reaches the run record.** The review step of a chained run wrote "VERDICT: BLOCK" without the `## Verdict:` heading, so `parse_verdict` found nothing and the run recorded `critic_verdict: null` ("Critic verdict none"). `parse_verdict` now also reads a line that starts with `Verdict:` (bold, quoted or dash-separated forms too; prose such as "the verdict is BLOCK if..." does not match), so the critic step's row carries `BLOCK` and the chain's worst verdict reaches the record; the record's `critic_verdict` is the worst of the run's gates and that result verdict, so a planner-chosen critic step (which emits no gate, spec §1) is never outranked by a milder gate. The Dashboard's idle "Last:" line flags a last run whose critic said WARN or BLOCK.
- (e2 B1.2 review follow-ups) **Behaviour change: a record's `critic_verdict` can now be BLOCK or WARN where it was PASS or empty before.** It is the worst of every gate, so an artifact critic's BLOCK/WARN, which older records kept only in the result's `artifact_critic_verdict` metadata, now surfaces as the run's `critic_verdict` (older records are not rewritten). The chain artifact critic also reviews docs the chain created but left untracked (agents do not stage; `git ls-files --others --exclude-standard`), minus untracked docs that existed before the chain; the source-code gate still sees only `git diff`. `parse_findings` keeps findings under `### P0`/`### P1` sub-headings (a section ends only at a heading of the same or a higher level) and parses tables without leading pipes; `parse_verdict` accepts `- **Verdict:** BLOCK`, `1. Verdict: BLOCK` and `Final verdict: BLOCK` and ignores a template echo such as `Verdict: APPROVE | WARN | BLOCK`. A failed single-agent critic run no longer records `critic_verdict: WARN`; the chain artifact gate's `step_agent` is the chain's last step; the chain and the record share one verdict rank (`critic_gates.verdict_rank`).

### Security
- (v4.2.0 security scan V2-01..V2-04, MAE-266, MAE-267, MAE-262; report `docs/security/scan-report-v4.2.0-2026-12-03.md`) **The artifact diff's git runs no command a repository configures, reaches no network and recurses into no submodule.** Before this fix, opening Gates & Review → Artifacts could run a command named in the project's `.git/config`. It ran either through a lazy fetch from a promisor remote (`remote.<r>.uploadpack`, also `core.sshCommand` and credential helpers) or through a submodule's own filter driver. `milestones/safe_git.py` now sets `GIT_NO_LAZY_FETCH=1`, an empty `GIT_ALLOW_PROTOCOL`, `-c protocol.allow=never`, `-c diff.ignoreSubmodules=all`, and `--ignore-submodules=all` on every diff. The empty `GIT_ALLOW_PROTOCOL` is needed because a repository's own `protocol.file.allow=always` (or `protocol.ext.allow=always` behind a `url.<base>.insteadOf` rewrite) beats `-c protocol.allow=never`, and `GIT_NO_LAZY_FETCH` exists only in git 2.44 and later. The flag is needed because a `.gitmodules` `ignore = none` overrides the config value. A removed gitlink is no longer listed as a deleted artifact. `.git/index` is copied only if it is a regular file (opened with `O_NOFOLLOW`) of at most 256 MiB. A symlinked, special, unreadable or oversized index answers `git: false` with a notice instead of a diff; a directory or mode-000 index no longer answers 500, and a directory index no longer leaks a file descriptor per view. More credential files are listed `excluded` and never read: `.pgpass`, `.htpasswd`, `.git-credentials`, `id_dsa*`, `id_ecdsa*`, `*.ppk`, `*.jks`, `*.keystore`, `kubeconfig`, `*.kubeconfig`, `.dockercfg`, `*.tfstate*`, `*.tfvars`, and `config.json` under a `.docker/` directory. The redactor also masks kubeconfig `client-key-data` and docker `"auth"` values. `GET /api/reviews/{review_id}/{persona}` limits `persona` to 64 characters (422). Its 404 now echoes an over-long review id cut to 100 characters plus "…". The OpenAPI document gains `maxLength: 64` on `persona`; response shapes are unchanged.

## [4.1.0] - 2026-12-02

**Demo-prep (e1.3) and e2 B1.0/B1.1: Maestro agents run without the operator's Claude Code settings, chain steps that write get a writer, agents cannot write Maestro's state files, and the console has a committed API contract.**
### Added
- (e2 B1.0; DN-e2-10) **A committed console API contract.** Every `/api` route now declares a pydantic `response_model` (`src/open_maestro/ui/contract.py`, which re-exports the domain models it reuses: `RunRecord`, `MilestonePlan` and friends), so the FastAPI OpenAPI document is the contract. `scripts/dump_openapi.py` writes it to `docs/api/openapi.json` (sorted keys, `info.version` pinned to `"0"` so release bumps are not drift) and `npm run gen:api` generates `ui/src/api/schema.d.ts`; both are committed, and the CI `ui` job regenerates them and fails on `git diff`. The SPA's `types.ts`/`runTypes.ts` now alias the generated schema (a deliberately tolerated missing field is marked with `Optional<>`), and compile-time guards fail the typecheck if the server's status enums or canonical responses stop fitting the SPA. Shared examples in `tests/fixtures/api/*.json` are validated by `tests/test_api_contract_e2.py` (pydantic, plus live responses of a scripted console) and by `ui/src/api/contract.test.ts` (against `openapi.json`, then through `normalize.ts`). Response bodies are unchanged for all existing responses (captured before and after, plus playbook inputs with a date, list or mapping `default` or a numeric `question`, and run-log lines without `event`/`run_id`, which a first draft of the models turned into 500s). Error envelopes are documented: every operation lists `ApiError` for `4XX`/`5XX`; a route with input lists its 422 as `InvalidRequest` instead of FastAPI's default, or `InvalidRequest | ApiError` on the six routes that also refuse a value with their own code; routes without input list no 422. The pydantic floor is now `>=2.10` (`JsonValue`). How to regenerate, the drift rule and the versioning policy (additive fields fine; renames need a plan DN): `docs/api/console-contract-e2.md`.
- (MAE-238; e1.3) **A seed script and a rehearsal script for the live demo.** `scripts/seed_demo_project.sh <path>` creates the Acme Claims Portal sample project (brief, `git init`, `--discover-milestones`, then drives a pinned `claude-cli`/Haiku console through Launch intake-001, Mark complete "Intake & Discovery" and Execution Planning in progress, and checks every run record stayed on the pin); `docs/demo/live-rehearsal-script.md` is the pre-flight checklist and the Part A/B walk-through, with the rehearsal 1 and 2 results (§7, §8).

### Fixed
- (MAE-243; qa-003 round 3 D-33) **The review gate reads a RESULT line through markdown formatting.** A persona that ended with `**RESULT blockers=0 contradictions=0 …**` was rejected with "report has no 'RESULT k=v ...' line", because the gate matched only a bare `RESULT` at the start of a line. `gate.parse_result` now delegates to `review/result_line.py`: on each line it drops `*` and backticks, strips leading `>`/`-`/`+`/`#`/`1.` markers, surrounding quotes and `_`, and trailing `. , ; : !`, accepts `RESULT` in any case with an optional `:` (`Result:`), and reads `key=<int>` pairs separated by spaces or commas (`n/10` keeps `n`); the last such line wins. A line counts only if it has at least one pair (or starts with a bare uppercase `RESULT `, as before), so prose like "Result: looks good." is not taken for a verdict, and a report without one still fails with the same message. Ledger record shape and ids are unchanged (fixture `tests/fixtures/gates/`). The blind-reader, fidelity and quote-context prompts now also ask for the RESULT line as plain text, with no bold, backticks, quotes, bullet or heading marker.
- (MAE-158; e2 B1.1, DN-e2-12) **Review personas cannot read Maestro's review state.** A live `maestro --review` fidelity audit opened `.open-maestro/gates/<sha>.json` and earlier reports under `.open-maestro/reviews/` and reported them as contradictions in the document under review. Every persona now runs with its cwd in a **staged copy of the project** (`review/staging.py`): a temp directory holding `git ls-files --cached --others --exclude-standard` (so `.gitignore` holds; a plain walk outside git) minus `.open-maestro/`, `.git/`, `node_modules/`, `.venv/`, `dist/`, `__pycache__/` and `*.pyc`, minus symlinks that resolve into those or out of the project, plus the reviewed doc and its companion docs even when ignored. The copy is capped at 200 MB / 20 000 files (`maestro --review` then prints "Review not run: project too large to stage for review" and exits 2) and removed when the review ends, also on error; `DeepReviewResult.staged_root` records where it was. Prompts point at the staged doc and companions (a caller's paths into the project are rewritten), and staged paths in a persona's report are mapped back to the project; the ledger and `.open-maestro/reviews/` keep the original doc. Personas also lost the shell, and their Claude seats are sealed (`AgentConfig.sealed_tools`): `--tools Read,Grep,Glob` (a live probe showed `--allowedTools` alone still let `ToolSearch`/`TaskCreate` run under `dontAsk`), `--allowedTools Read,Grep,Glob`, `Bash` disallowed (the read-only `Bash(grep:*)`/`find`/`rg`/`cat` allowlist is gone for them), `--strict-mcp-config --setting-sources= --disable-slash-commands` and no `--add-dir` (no settings, no CLAUDE.md, not even the project's that MAE-241 loads for other steps, and no MCP servers: the same isolation as the MAE-233 chain planner) and `--restricted`, which confines `Read`/`Grep`/`Glob` to the staged root (the probe's `Grep` on `/` and on the project's parent was otherwise allowed); claude-sdk seats get the same options. In-process tools on `openai-sdk` now resolve relative paths and run the shell from the step's `cwd` instead of Maestro's. Defense in depth for the original project, which is no longer reachable from the staged root by relative path or recursive search: Claude seats deny `Read`/`Grep`/`Glob` on the state directories (relative, `**/` and absolute `//<project>/.open-maestro/**` rules); other runtimes run with a tool guard (`review/persona_guard.py`) that refuses a path naming or resolving into the state (`..`, symlinks, globs expanded before matching, a wildcard in a path's first directory segment such as `.open-m*/gates/x.json`), and any recursive search (`grep -r/-R`, `find`, `rg`, `ls -R`, `tree`, a directory `Grep`, a `**` or first-segment-wildcard `Glob`) rooted at or above the project root. kimi-cli without ACP cannot run a tool guard: it now records a `notice` ("tool guard not enforceable on kimi-cli") in the run instead of a debug log line; its personas are confined by the staged root alone. This unblocks the live review PASS that is MAE-161's evidence.
- (MAE-207; qa-003 D-8) **The header trust note follows the console's runtime.** It said "Runs locally with your credentials. Nothing leaves this machine." on `claude-cli` and `kimi-cli` consoles. `GET /api/project` now carries `data_handling: {runtime_kind: local|paid, providers}` (`ui/data_handling.py`, no network probe): demo, `scripted`, and `openai-sdk` on localhost or the Ollama fallback keep the local sentence; a paid runtime reads "Prompts and files you select are sent to <provider> under your own credentials." (Anthropic, Moonshot AI, OpenAI or the endpoint's host; an unpinned console lists every paid runtime the router could pick). Until `/api/project` loads, the note makes no locality claim.
- (MAE-209; qa-003 D-10) **Redaction no longer eats words after "Basic" or "Bearer".** `_BEARER_RE` matched any 8+ character run, so "Visual Basic Engineer" was logged as "Visual Basic [REDACTED]". The token must now contain a digit or a base64 `+/=`, or be 20+ characters; `Authorization: Basic dXNlcjpwYXNzd29yZA==` and JWT bearers are still redacted, and every bundled agent's display name is a test negative.
- (MAE-212; qa-003 F-1) **Console turns no longer ask "Which repository should I analyze?".** The console serves one project, so `ui` and `headless` turns answer the repo clarification with the project root and raise no `repo.clarify` interaction; the REPL and one-shot CLI still ask (goldens unchanged). The interaction card printed its question twice in the page text (a visually hidden `<legend>` copy): the question now names the control group, the raw `kind`/`key` chips became a muted footer, and the store keeps one card per interaction id.
- (MAE-233, MAE-208; qa-003 D-24, D-9) **The chain planner cannot fail on a tool call, and a failed plan is recorded.** The planner call is tool-less (`AgentConfig.no_tools`): on `claude-cli` it runs with `--tools "" --strict-mcp-config --setting-sources= --disable-slash-commands`, so the operator's `~/.claude` settings, CLAUDE.md, MCP servers and skills are not loaded; `claude-sdk` gets `tools=[]`, strict MCP and no setting sources; `openai-sdk` sends no tool schemas. Its prompt now ends "Respond with the JSON plan only." If the plan is still unusable, the run records the notice "chain planner failed: <reason>; using default sequence". The default sequence's engineer is chosen by `orchestrator/engineer_pick.py`: a language engineer (`python-engineer`, `visual-basic-engineer`, ...) only for a language the project's files or the task name, ranked by `AgentRegistry.select`, else the generic `engineer`, so a Python project no longer gets `visual-basic-engineer`.
- (MAE-236; qa-003 D-27) **The Runs list marks partial usage.** Rows with `usage_partial` show "≥" before tokens and cost, with a tooltip naming the reason (cancelled or failed run, unknown subagent usage, cost baseline unknown), as Run detail already did.
- (MAE-234; qa-003 round 4 D-25) **Agents cannot write Maestro's state files under `.open-maestro/`, and a plan changed outside Maestro is detected.** design-001's writer subagent `Edit`ed `.open-maestro/milestones.yaml` and appended seven blockers with no `description` or `epic_id`, past the store's validation and backup. (a) Every claude-cli and claude-sdk call, writers included, now carries `Edit` deny rules for a named list of Maestro's state files under `.open-maestro/`: `milestones.yaml`, `milestones.yaml.*` (backup, hash, external copies), `milestones.state.json`, `runs/**`, `gates/**`, `sessions/**`, `reviews/**`, `dashboards/**`, `agents/**`, `run.lock`, `prompt_history.yaml`, `prompt_inputs.yaml`, `config.yaml`, `playbook.yaml`, `capabilities.yaml`, `models.yaml`, `mcp.json`, `mcp.yaml`, `dashboard_publish_history.yaml`, `resume-log.md`, `.gitignore` and `todos.json` (Claude Code checks every built-in file-editing tool, output redirections and `tee`/`sed` targets against `Edit` rules), the same paths as `Write`/`MultiEdit`/`NotebookEdit` rules, and `Bash(*.open-maestro*)` (any shell command naming the directory, reads through `cat`/`ls`/`grep` included: shell reads of `.open-maestro/` are denied and agents read it with the `Read`/`Grep`/`Glob` tools; an allow rule cannot carve them back out because Claude Code evaluates deny before allow). Claude Code subagents run with the parent's permission rules, so a writer's subagents get them too. `.open-maestro/awaiting-input.yaml` is not on the list, so the bundle-execution kickoff can still write it with the `Write` tool and light the REPL ask and the console Inbox (the skill and the kickoff prompts now name the `Write` tool; a shell redirect into it is refused by the `Bash` rule). Agents can also create other new files under `.open-maestro/`, which Maestro does not read; no deny rule can say "existing files only", and (b) covers the plan. Live probe (claude 2.1.292, Haiku, with the earlier directory-wide rule): the deny rules hold under `--permission-mode bypassPermissions` (Maestro's `yolo`) as well: a `Write` to `.open-maestro/x.yaml` and a `git commit` were both refused. The in-process tool guard (`security.policy.evaluate`) applies the same list to file tools (path normalised, case-insensitive) and refuses shell commands naming the directory, anchored to what each simple command runs (`security.shell_match`), so a grep pattern, a commit message, `echo` text or a heredoc body that only mentions the directory is not refused (a heredoc fed to an interpreter still is). These rules deny the common invocation forms; they are not a security boundary (see the Claude Code permissions docs): a script that opens the file itself is not caught, which (b) covers. (b) `MilestoneStore` records the sha256 of every plan it writes in `milestones.yaml.sha256`. A load that finds other content serves a plan that still validates with a `plan_externally_modified` warning (`GET /api/milestones` `warnings`, the REPL's `/milestones` and `/status`, the console banner with its own wording). A Maestro save does not launder the edit: it first keeps the file as `milestones.yaml.external-<time>`, then saves (chains are not blocked), and the warning stays (recorded in `.open-maestro/milestones.state.json`) until the operator chooses **Keep current plan** (new `POST /api/milestones/acknowledge-external`; the copy stays) or **Restore last good plan** (`POST /api/milestones/restore`, which now also reverts such an edit). The backup is not refreshed from an external edit, on load or on a save while the warning is pending, so Restore means the plan from before the change. The plan hash is written before the plan, and put back if the plan write fails. A file that does not validate keeps the `plan_unreadable` path. `Blocker.description` and `Blocker.epic_id` were already required, so the round-4 shape was already invalid. (c) Writer steps are told: "Never edit Maestro's state files under .open-maestro/ (the plan, runs, sessions, config); use the milestone commands/tools. Only .open-maestro/awaiting-input.yaml may be written, with the Write tool." (d) The skills and playbook prompts that told agents to edit the plan (`blueprint-contract`, `risk-register`, `milestones-authoring`, `decision-register`, the design-001/design-005/intake-003 prompts) now say: use the maestro MCP tools when wired (`--mcp-init`), else list proposed blockers and notes in a `## Milestone updates` section at the end of the output for the operator to apply; never edit `.open-maestro/`. New MCP tool `add_milestone_note(epic_id, milestone_id, text)` records a dated note through the store. A lint test keeps such instructions out of `skills/`, `agents/` and the playbooks.
- (MAE-235; qa-003 round 4 D-26) **Agents do not commit unasked.** intake-001's writer subagent ran `git add && git commit` in the client repository. Every claude-cli and claude-sdk call now denies `git commit`/`push` (also as `git -C <dir> commit`, `/usr/bin/git push` and `command git ...`), `git merge`/`rebase`/`cherry-pick`/`tag`, `git reset --hard`, `git checkout -- <path>`, `gh pr` and `gh api` (also in the in-process tool guard, which looks at the program each simple command runs, so `grep -r "git push" docs/` and `git log --grep commit` still run there; Claude Code's Bash rules match text and refuse those) unless the agent declares `allow_git_write: true` in its frontmatter (`version-control`, `ops` and `vercel-ops` do). Live probe (claude 2.1.292, Haiku): `git commit --allow-empty` and `git -C . commit --allow-empty` were both refused and `git log` was unchanged. These rules deny the common invocation forms; they are not a security boundary (see the Claude Code permissions docs): an alias or a script that runs git is not matched. A per-prompt opt-in is not wired yet.
- (MAE-241; rehearsal-1 D-31) **Maestro agents run without the operator's Claude Code settings.** `~/.claude/settings.json` (output style, hooks, status line, `permissions.allow`) reached every spawned agent; with `outputStyle: claude_mpm` the design-001 writer refused to write ("operating in PM mode"). Every `claude-cli` argv (run, resume, fork, writer, read-only, critic, persona) now carries `--setting-sources=` and claude-sdk passes `setting_sources=[]`. The project's `CLAUDE.md` still loads (`--add-dir <project>` with `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`); the operator's `~/.claude/CLAUDE.md` does not. A project can opt into its own settings with `settings_sources: [project]` (or `local`) in `.open-maestro/config.yaml`; `user` is ignored. MCP servers from `~/.claude.json` and the project's `.mcp.json` do not load either, unless `settings_sources: [project]` (for `.mcp.json`) or an `--mcp-config` supplies them; claude.ai connectors are unaffected. The chain planner loads nothing.
- (MAE-239; rehearsal-1 D-29) **A chain step that writes gets a writer, and a chain that wrote nothing says so.** The planner gave intake-001's write to read-only `research`; its writes were denied and the run completed silently. A read-only step whose purpose asks to write the prompt's own artifact (naming another path, or a write word alone, is not enough), or the last step when the prompt asks for one and no step can write, is reassigned to the project's engineer with a warning notice ("step N: research is read-only; reassigned to engineer for the write"), at plan time and again in the executor. A completed chain or swarm whose "Write the output to <target>." does not exist gets `artifact_warning` and the notice "expected artifact <target> not written"; a single-agent no-write handoff gets the same notice. A target outside the project (absolute, `~`, `..`) or a list of paths is not checked.
- (MAE-240; rehearsal-1 D-30) **The console auto-answers the repository question for docs-only projects too.** A code-needing playbook prompt (intake-001) in a project with no source still asked "Which repository should I analyze?" on `ui`/`headless`. The project root is now taken, with the "repository question auto-answered: using project root" notice, unless the prompt names a remote URL or two explicit paths. The REPL still asks.
- (MAE-244; rehearsal-1 D-34) **Run detail's Calls / Chain steps table is no longer clipped at 1280 px.** The table takes its own full-width row in the run record, inside an `overflow-x: auto` container, so Tokens and Cost are visible or reachable by scrolling.

### Changed
- (e2 B1.0) The pydantic floor is now `>=2.10` (`JsonValue`), needed by the API contract models.

### Breaking/behaviour
- Maestro-spawned `claude` processes no longer load the operator's Claude Code settings (output style, hooks, `permissions.allow`, user MCP servers); opt in per project with `settings_sources: [project]` in `.open-maestro/config.yaml` (MAE-241).
- The header trust note follows the console's runtime (MAE-207); every `/api` route now declares a `response_model` and error envelopes are documented (e2 B1.0), with response bodies unchanged.

### Security
- MAE-234, MAE-235: agents cannot write Maestro's state files under `.open-maestro/` and do not commit unasked. MAE-241: operator settings isolation (no hooks, `permissions.allow` or user MCP servers reach spawned agents).
- Release scan: pip-audit (locked dependency set, all extras, `uv export` + `uvx pip-audit`): 0 known vulnerabilities; `npm audit --omit=dev` (ui): 0 vulnerabilities.

### Verification
- Rehearsal 2 (docs/demo/live-rehearsal-script.md §8): live Part B on claude-cli/Haiku 4.5 with Chain on — plan-001 $0.2000 recorded = $0.2000 in session logs; Execution Planning completed live (15%→20%); re-seed reproducible; 0 Opus/Sonnet/Kimi tokens; $0.59 total.

### Known issues
- (MAE-245) The Run detail steps table clips at exactly 1280 px; use a window of at least 1440 px for demos.
- (MAE-246) Benign `find`/`ls` denials are visible in the live log.
- (MAE-247) Planner row order.
- (MAE-242) Design Blueprint cannot be completed from the console when its documents are missing.
- Carried: (MAE-166, High, Security; user action) dashboard key rotation; MAE-215; MAE-230; MAE-231; MAE-204 (in progress, B1.2).

## [4.0.2] - 2026-12-02

**e1.2 console hardening (patch): read-only steps cannot write by any tool, run records tell the truth about resumed-session and handoff cost, and a bad plan write no longer takes the console down.**

### Fixed
- (MAE-226; qa-003 round 3 D-20) **A resumed `claude-cli` call reports its own cost, not the session's.** On `--resume`, Claude Code's `result` event carries `total_cost_usd` and `modelUsage` for the whole session so far (only `usage` tokens are per call): round 3's research calls reported $0.2487, $0.4388 and $0.8580 for turns that cost $0.0975, $0.3240 and $0.4543. The runtime now keeps each claude session's last cumulative figures in `~/.open-maestro/claude-session-costs.json` (`runtime/session_cost.py`) and reports the difference; `models_seen` and `off_pin_models` come from the difference too, so an earlier call's off-pin spend is not blamed on a resume. A resume with no known baseline records `cost: null`, `usage_partial: true` and the notice "cost baseline unknown for resumed session <id>; its cost is not counted", never the session total. A total below the baseline (beyond float noise) is read as a restarted counter and kept as reported; tokens are not used for this test, since a result's per-call `usage` is unreliable (run `01M8R3QF7EHT`: usage 10/773 against modelUsage 125/17053). A resumed call that times out or is cancelled drops its session's baseline, so the next resume is flagged instead of being charged for both calls; a cancelled fork keeps its parent's baseline. Known limits: a fork's cost assumes Claude Code carries the parent's cumulative counter into the fork (unverified), and spend on a session outside Maestro (a manual `claude --resume <id>`) is counted in the next Maestro call's delta. `claude-sdk` resumes and forks get the same treatment (the SDK drives the same CLI). Fresh sessions are unchanged.
- (MAE-225; qa-003 round 3 D-19) **A read-only to writer handoff records both calls, and a question that names a file no longer starts a second agent.** `_run_with_handoff` kept only the writer's result, hiding 44% of round 3's spend. The analysis call is now a `steps` row with `handoff: true` (Run detail: "research (handoff)"), the writer the next row, and the record's tokens and cost are their sum (review persona rows follow; the worst critic verdict still wins). Against the session logs of round 3's plan-001 run the record is now $0.7277 for $0.7276 spent; the playbook's $0.6566 estimate priced each streamed subagent message by its first line (placeholder output counts), which also explains D-20's "$0.07 writer excess". The handoff trigger now needs a write verb used as an instruction and a file path in the same sentence of the current task (playbook prompts end "Write the output to <artifact_target>."), instead of any write word or ".md" anywhere; `make`, `edit`, `update`, `modify`, `fix` and `add … to` also count when they name a path (`~/notes.md` included) or a known artifact (changelog, README, notes, traceability matrix), so impl-004 and "Update the changelog" hand off while "Show me how to update src/a.py" and "Make sure docs/x.md …" do not. As a safety net, a pinned read-only agent (a playbook `agent_hint`) still hands off when the older write-keyword test fires on the current task (a bare file name does not count). `AgentRegistry.select` keeps the loose routing hint. The context budget still counts only the writer's session, and the scripted runtime's repeat call (no replay) reports zero usage, so the demo counts its turn once.
- (MAE-227; qa-003 round 3 D-21) **"Chain on" is honoured when the console has a session.** The PM chains only on a fresh session, and the console resumed its session on every Launch after the first, so plan-001 and design-001 ran as one agent under "Chain on". A console turn with chain on now starts fresh with the conversation as context (its steps run in fresh sessions anyway); the transcript is capped at the last 6 exchanges (`TurnSettings.chain_transcript_turns`), each message cut to the same 4,000-character excerpt the execution follow-up handoff uses. The REPL and the one-shot CLI keep native resume, as does a console session with no transcript to carry; the run record then gets the notice "chain skipped: resuming session <id>; reset the session to chain" (record only; terminal output unchanged). Direct-action detection and keyword agent selection read only the current task, not the injected transcript. Run records gain `chained`; Run detail labels the table "Chain steps" for chained runs and "Calls" otherwise (an older record without `chained` reads as a chain when it has several steps, none a handoff call or review persona row).
- (MAE-228; qa-003 D-22) **A read-only step cannot write project files by any tool, and a bad plan write no longer takes the console down.** design-001's read-only `research` call had `--disallowedTools Agent,Edit,Task,Write` but `--allowedTools Bash,...`, wrote four files through Bash heredocs (one of them an invalid `.open-maestro/milestones.yaml`), and `GET /api/milestones` then answered 500 `plan_unreadable` while Dashboard, Milestones and Launch stayed on "Loading…". (a) A read-only step (a read-only turn, every step of its chain or swarm included; the chain planner, swarm planner and LLM router calls; or a read-only agent: a read-only role such as `research`, code-critic and reviewers, or a declared tool list with no mutating tool) now runs with `permission_mode: read-only` whatever mode the turn asked for (`security.policy.step_permission_mode`, applied in `ProjectManager` and chain steps, fresh and resumed calls alike). The QA family (`qa`, `api-qa`, `web-qa`, `real-user`) is exempt: it keeps bare `Bash` for test runs (pytest, `npm test`, curl, Playwright MCP) and its own Write/Edit rules, and still may not delegate (`Agent`, `Task`). Agents that block Write/Edit but write through Bash or MCP by design (`ops`, `clerk-ops`, `imagemagick`, `ticketing`, `security`) keep their mode. claude-cli and claude-sdk enforce it in the permission layer with an allowlist and deny rules, not plan mode (which only made the model decline a write, with an empty `permission_denials`, and refuse even `ls`): `--permission-mode dontAsk` (anything not pre-approved is denied); no `Bash` rule from the caller in `--allowedTools`, scoped read-only `Bash(git log/diff/show/status/blame:*)`, `Bash(ls|find|grep|rg|cat|head|tail|wc|tree|file:*)` instead, no MCP server wildcard (the vetted read-only MCP tools are kept); and `--disallowedTools` with `Agent`, `Task`, `Edit`, `Write`, `NotebookEdit`, `MultiEdit` plus deny rules `Bash(python*:*)`, `Bash(node*:*)`, `Bash(sed -i*)`, `Bash(tee*)`, `Bash(git *--output*)` and `tree -o`. The user's and the project's `permissions.allow` rules still load; the deny rules win over them. Output redirection and `tee` targets are checked by Claude Code as `Edit`, which is denied. A live Haiku probe ran `ls`, `Read` and `git log` and had `echo x > pm_probe.txt` land in `permission_denials` with no file written. openai-sdk gives a read-only step no mutating tool and only the vetted read-only MCP tools. kimi-cli and kimi-acp have no read-only mode: the run records the notice "read-only not enforceable on <runtime>" (kimi-acp also refuses every tool permission request). A refused write shows up in the record's `permission_denials`. (b) `MilestoneStore.save` validates the plan (round-trips it through the loader) before writing and raises `InvalidPlanError` without touching the file; writes are atomic (temp file + `os.replace`) and every saved plan is copied to `milestones.yaml.bak` (a clean load only creates a missing one). When the file cannot be read, `load()` returns the backup's plan with a `plan_unreadable: <detail>` warning; when it is missing, `load()` restores it from a readable backup (`plan_restored` warning) instead of writing the default template over the last good plan; `GET /api/milestones` answers 200 with that plan and `warnings` (500 only without a readable backup), `/api/prompts` loads too, and new `POST /api/milestones/restore` puts the backup back (the bad file is kept as `milestones.yaml.unreadable-<time>`). Edits (board, REPL, MCP) and automatic updates (the after-turn milestone advance) refuse while the plan is unreadable (console: 409 `plan_unreadable`; REPL commands: a message naming the cause and the restore path; MCP tools: a `plan_unreadable: <detail>` reply) instead of silently replacing it with an edit of the backup. The REPL's `/milestones` and `/status` print the load warnings when there are any. Every console page shows the warning with a **Restore last good plan** button. The SPA no longer retries a server answer (any status but 502/503/504): retrying a deterministic 500 with backoff is what kept the pages on "Loading…"; a 500 now renders its error and detail at once.
- (MAE-229; qa-003 D-23) **Deep-review personas run read-only and report their models.** `review.blind-reader`, `review.fidelity` and the other personas ran with only `--max-turns 12`. Every persona call (including the 2x-budget retry, calibration seats, review panel seats and the resolution pack) now blocks `Agent`, `Task`, `Edit`, `Write`, `MultiEdit` and `NotebookEdit` and runs read-only (on Claude: `dontAsk` with no bare `Bash` allowed, as in MAE-228), and its `review.<persona>` step row carries the runtime's `models_seen` / `off_pin_models` instead of `[]`.
- (MAE-224) **claude-sdk passes the full model id.** `ModelResolver` had no claude-sdk ids, so `claude-haiku` reached `--model` and `CLAUDE_CODE_SUBAGENT_MODEL` as the bare alias. `config/default_models.yaml` declares `providers.claude-sdk.model_ids_from: claude-cli` and the resolver honours it, so both runtimes resolve an alias to the same id (`claude-haiku-4-5-20251001`); the `_report_model` workaround is gone and the off-pin check compares against that id.

### Security
- deps: pyjwt 2.13.0→2.15.1 (14 advisories), mcp 1.29.0→1.30.0 (5; stays `<2`, the 2.x line removed FastMCP), certifi 2026.7.22→2026.11.20 (2), httpx2 2.10.0→2.12.0 (3, transitive via openai, now 3.0.0→3.61.0); remaining: 0 (pip-audit, locked set, all extras). httpx2 is capped `<2.13` in `[tool.uv] constraint-dependencies` because httpx2 2.17 rejects the `httpx.Timeout` the OpenAI client path passes (3 `tests/test_openai_sdk_*` failures); lift the cap when that code migrates to `httpx2.Timeout`. Release scan: pip-audit (locked dependency set, all extras, `uv export` + `uvx pip-audit`): 0 known vulnerabilities; `npm audit --omit=dev` (ui): 0 vulnerabilities.

### Verification
- qa-003 round 4 on claude-cli/Haiku 4.5 (docs/qa/e1-console-mvp-uat-playbook.md §9): handoff run recorded $0.4216 vs $0.4216 in session logs (0.0%); read-only write attempts denied by the permission layer (incl. the round-3 heredoc); console stayed usable after a writer corrupted milestones.yaml (Restore worked); 17/17 processes pinned, $2.03 spend, 0 Opus/Sonnet/Kimi tokens.

### Known issues
- (MAE-233) The chain planner hits `--max-turns 1` and silently falls back.
- (MAE-234) Writer agents can edit `.open-maestro/milestones.yaml` directly, bypassing plan validation.
- (MAE-235, MAE-236, MAE-237; Low) Found in qa-003 round 4; see docs/qa/e1-console-mvp-uat-playbook.md §9.
- Carried: (MAE-166, High, Security; user action) dashboard key rotation; MAE-215; MAE-230; MAE-231.

## [4.0.1] - 2026-12-01

**e1.1 console hardening (patch): a pinned runtime now holds for chain steps, critics, swarm workers and Claude Code subagents; the console recovers from unresumable sessions; run records tell the truth about models and cost.**

### Fixed
- (MAE-217; qa-003 D-13) **A pinned `claude-cli` turn keeps Claude Code subagents on the pin, read-only steps cannot delegate, and the record names every model the turn spent on.** `--model` sets only the main loop's model: on a Haiku-pinned run the operator's `~/.claude/agents` started through the `Agent` tool on Opus 5.5 and Sonnet 5.5 (51% of the spend) while every record row said `claude-haiku`, and a research step's subagent wrote the file the step's own Write was denied for. Now: (a) inside a pinned turn (`ProjectManager.handle(pin_runtime=True)` sets a turn-scoped flag, `runtime.base.pinned_turn`) the claude-cli child gets `CLAUDE_CODE_SUBAGENT_MODEL=<the --model id>` and `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`, which make Claude Code ignore an agent file's `model:` and the Agent tool's `model` argument (verified in claude 2.1.292 and live), plus, when the pin is Haiku-class, `ANTHROPIC_SMALL_FAST_MODEL=<the same id>` for Claude Code's own background model (Haiku by default, so a larger pin leaves it alone). Guarded calls that claude-cli hands to the Agent SDK (`ANTHROPIC_API_KEY` set) get the same env. A pinned claude-cli turn logs one warning per process when `claude --version` is older than 2.1.0. (b) A read-only role (`research`, `qa` such as code-critic, reviewers), an agent whose declared tools include no mutating tool, an agent that blocks file edits and has no file-edit tool left (`security`, `clerk-ops` keep Bash but block Write/Edit), a `read_only` prompt, and the chain/swarm planner calls get `--disallowedTools Agent,Task`: both the subagent tool and its legacy name are blocked (`security.policy.SUBAGENT_TOOLS`; on the Agent SDK path `disallowed_tools` carries both). (c) The runtime reads the stream's result `modelUsage` (per-model tokens and `costUSD`, subagents included; `total_cost_usd` already included their spend), assistant messages' `model` and subagent results' `resolvedModel`, and the record gains `models_seen` (also per step) and `subagent_models` (`unknown`, with `usage_partial`, when a subagent ran but no model was reported). Spend on any model other than the one passed with `--model` adds a notice naming each model and its cost, and sets `runtime_mismatch` on a pinned turn. `claude-sdk` results now carry `cost_usd`, tokens and the same model report, read from the SDK's `ResultMessage` (`total_cost_usd`, `usage`, `model_usage`); when an SDK result has no `model_usage` and a subagent was started, the record is flagged `subagent_models: unknown` with `usage_partial`. A cancelled or timed-out claude-cli call also reports the models its partial stream named (`models_seen`, `off_pin_models` on `runtime.interrupted`), and that event is still delivered if the run is cancelled a second time. Run detail shows a "Models seen" row.
- (MAE-218; qa-003 D-14) **`plan-001` can write the execution plan.** It was the last `read_only: true` prompt with an `artifact_target` (`docs/execution-plan-{date}.md`, Execution Planning's only required artifact): the rendered prompt ended "Write the output to docs/…" while every mutating tool was blocked, so the run spent about $1.46, handed off to a writer that was held read-only too, and wrote nothing. An audit of every prompt in the bundled `software-consulting.yaml`, `docs/playbooks/internal-engineering.yaml` and the demo fixture's `playbook.yaml` found no other read-only prompt that writes; `read_only` is dropped from `plan-001` in all three (nested repo clones stay protected by the clone guard). A playbook lint in `tests/test_playbook.py` fails when a read-only prompt's rendered text says to write, save or create a file under `docs/`, `src/` or `./`, or when a read-only prompt owns an `artifact_target`.
- (MAE-219; qa-003 D-15) **A cancelled run keeps the spend observed before the cancel.** A cancel raised through the turn and the record was finalized `tokens: null, cost: null, steps: []`; the cancelled plan-001 had spent about $1.46. Every `runtime.completed` event (single agent, chain steps, critic passes, swarm workers, and now the chain/swarm planner calls) carries its call's `model`, `input_tokens`, `output_tokens` and `cost`, and a claude-cli call killed mid-stream emits `runtime.interrupted` with the tokens its partial stream reported (cost unknown until claude's result event, which never comes); a timed-out call returns those tokens on its error result with `usage_partial`. A `cancelled` or `failed` run with no usage of its own now records one `steps[]` row per observed call (the killed one labelled `<agent> (interrupted)`), the summed tokens and known cost, and `usage_partial: true`, so Runs and Run detail show the observed spend as a lower bound ("≥") instead of "n/a" (tokens only when no call finished).
- (MAE-220; qa-003 D-16) **A console request that pins only a runtime is not paired with the console's model from another runtime.** `POST /api/runs {"runtime": "kimi-cli"}` on a `claude-cli`/`claude-haiku` console was accepted and recorded as `runtime: kimi-cli, model: claude-haiku`. When the pinned runtime differs from the console's and no model is given, the request now takes that runtime's best model for the prompt (`ModelResolver.select_for_task`), and the record names it; a same-runtime pin keeps the console's model, an explicit model always wins, and without a console model a runtime-only pin stays runtime-only (each step picks its model on that runtime). The Runs list gains a Runtime column beside Model.
- (MAE-203) **The console no longer dies after a chained run.** A chain or swarm result carried its last step's session id (owned by that step's runtime, often `kimi-cli`), and `TurnService` stored it as the pinned runtime's conversation session; every later turn then failed in 0.2 s with "runtime reported an error" (claude: "No conversation found") until the console was restarted from a terminal (UAT qa-003, D-3). A swarm result, or a chain whose steps did not all run on the turn's runtime, now leaves no resumable session id; their session records name the step's runtime and are never restored by the REPL. A chain whose every step ran on the turn's runtime (the norm since MAE-191 enforces the pin) keeps its last step's session as the console's session (`TurnService._resumable_chain`), so the next turn resumes natively inside that step's context, often the code-critic's (MAE-222, qa-003 D-18). When a resume fails because the runtime does not know the session (`claude-cli` and `claude-sdk` resume/fork now classify this; recovery is verified for `claude-cli`, best-effort for `claude-sdk`, which matches claude's message in an error result with no turns or in the CLI stderr it now captures on resume, since the SDK's `ProcessError` carries only the exit code; a session id starting with `-` is rejected before it reaches claude's argv), the turn retries once as a fresh session with the transcript and a `notice` says "session <id> could not be resumed; started a new session". New `POST /api/session/reset` (design §7.11; 409 while a run is active) and a **Reset session** action on a failed console run.
- (MAE-205) **Mark complete has no epic or dashboard side effects.** Every milestone save went through `MilestoneStore.update`, which generated `docs/intake/epics.md` from the synthesis's scope section, added work epics ("Constraints", "Not mentioned ≠ excluded") and wrote `dashboard.html` to the project root, so completing Intake from the console dropped overall progress from 10% to 3% (UAT qa-003, D-5). The console's milestone routes and console turns now save without auto-population (`commit(..., auto_populate=False)`); the REPL and MCP keep it. When epics are generated, names come only from an explicit "Epics"/"Workstreams" section ("Epics (in scope)" and "In-scope epics" included), never scope or constraints; inside it only sub-headings one level down count, and none named scope, constraints, risks, assumptions or open questions. The plan summary gains `completed_weight`/`total_weight` over the same milestones as `overall_completion`, and the Dashboard's "N of M weight done" uses them (it used the focus epic only, so it read "3%" beside "10 of 100 weight done").
- (MAE-202) **`intake-001`..`003` can write their artifact.** They were `read_only: true` while their prompt ends "Write the output to docs/intake/…", so every agent refused to write the Intake synthesis (UAT qa-003, D-2). The bundled, internal-engineering and demo playbooks drop `read_only` from them, as `design-002` did before; nested repo clones stay protected by the clone guard.
- (MAE-206) **Intake requires the synthesis.** The default plan template's Intake & Discovery now requires `docs/intake/synthesis*.md` as well as the `requirements/*` brief, so Mark complete is not offered (and `--discover-milestones` does not report Intake completed) before the synthesis exists (UAT qa-003, D-6). Existing plans keep their stored artifact list.
- (MAE-191; qa-003 D-1) **Chain steps, critic passes and swarm workers honour the pinned runtime/model.** `ChainExecutor._run_agent` chose a runtime per agent with `select_runtime_for_task`, so a console pinned to `claude-cli`/`claude-haiku` ran a 3-step Launch chain, and its critic, on `kimi-cli`. A turn with an explicit pin (`--runtime`/`--model`, the console's pins or a picked model, the REPL's `/model`) now passes `pin_runtime` to `ProjectManager.handle`, which hands a `RuntimePin` to `ChainExecutor`/`SwarmExecutor`: every step runs on the pinned runtime, with the pinned model, or the best model for the step on that runtime when only the runtime is pinned. The auto deep review a pinned single-agent turn triggers seats its personas the same way (`deep_review(..., pin=...)`). The console's `POST /api/runs` also accepts bare model aliases (`haiku`, `sonnet`) as the REPL/CLI do. Unpinned turns keep per-step cost selection and prefer-local escalation. **A pinned turn never changes provider:** when the pinned runtime is unavailable the step fails with `pinned runtime <x> unavailable` and the chain stops there (one `notice` per turn; `TurnService` still refuses the turn up front when it can tell); when the pinned model runs out of quota the fallback only considers other models on the pinned runtime (one `notice`), and with none left the turn fails with `pinned runtime '<x>' has no usable model: <reason>` as the record's `error`. A runtime/model selection error is now a failed step rather than an exception that aborted the chain after paid steps. `POST /api/runs` refuses an unknown `runtime`/`model` with 422 `unknown_pin`.
- (MAE-200; qa-003 D-1, D-7) **Run records list what each chain step ran on and spent.** `RunRecord` gains `steps: [{index, agent, runtime, model, tokens, cost, verdict, is_error}]`, `runtime_mismatch`, `mixed_runtimes`, `model_swapped`, `usage_partial` and `notices` (additive: older records load with empty/false defaults). The top-level `runtime`/`model` are the steps' when they agree with the pin; otherwise the pinned (else the turn's) values stay and a pinned turn sets `runtime_mismatch` while an unpinned one whose steps used several runtimes sets the informational `mixed_runtimes`. After a quota fallback the record and outcome show the replacement model (and, unpinned, runtime) with `model_swapped: true`. Tokens and cost are summed over these counted calls: every chain step and the per-step critic pass it triggered; every swarm worker, plus a re-seated worker's failed attempt (its own `is_error` row); and the orchestration passes as extra rows with `agent` `planner` (chain/swarm planning), `swarm.leader`, `swarm.aggregate-critic` and `swarm.consistency`. A single-agent turn's auto deep review is counted too: one `review.<persona>` row per persona run, after a row for the turn's own agent. Not counted: router agent selection and single-agent turns' own critic/artifact-critic passes; whenever such a pass ran, the record sets `usage_partial: true`. A chain step whose critic pass reported no cost or tokens is marked `partial`. When any counted call reported no usage, `usage_partial: true` is set and Run detail shows the totals as `≥ $x`. The critic verdict (worst of the steps', the swarm's aggregate critic included) reaches `critic_verdict`. `chain.step_started` and `chain.step_completed` carry `runtime` and `model` (completed also `step_tokens`, `step_cost`, running `tokens`/`cost` and `verdict`); `swarm.worker_started`/`swarm.worker_completed` carry `runtime`/`model`; `run.completed` adds `runtime`, `model`, `runtime_mismatch`, `mixed_runtimes`, `model_swapped`, `usage_partial` and `step_count`. The live log reads `step 2/3 · code-critic · kimi-cli/kimi-for-coding`; Run detail shows a steps table, the mismatch (red) or mixed runtimes (informational), and a persistent banner for the run's warning notices.
- (MAE-201; qa-003 F-3, D-9) **Launch has a chain toggle; Ask's chain default follows the console** (partial: toggle + enforced pin; step preview deferred). The Launch confirm sheet shows the runtime/model every step is held to and a Chain on/off toggle: off for `read_only` prompts, otherwise the console's `--chain/--no-chain` (on when not given), remembered per prompt for the browser session. `POST /api/runs` `chain` is now optional and resolved at the request edge the same way (`TurnRequest.chain`'s default is unchanged); `GET /api/models` `default` gains `chain` (false on scripted and demo consoles). Scripted consoles still never chain (#53).

### Verification
- qa-003 rounds 2-3 on claude-cli/Haiku 4.5: pin held across 12 processes, 0 Opus/Sonnet/Kimi tokens, design-001 reached, $1.96 spend (docs/qa/e1-console-mvp-uat-playbook.md §7-§8).

### Security
- pip-audit (locked dependency set, all extras): 25 known advisories in 4 packages (pyjwt 14, mcp 5, httpx2 3, certifi 2); none fixed in this patch. `npm audit --omit=dev` (ui): 0 vulnerabilities.

### Known issues
- (MAE-225, High) Handoff runs record only the writer's spend; about 44% of a handoff run's cost is not shown.
- (MAE-228, High) A read-only step can still write files via Bash; an invalid `milestones.yaml` write leaves the console on a 500 until it is repaired from the terminal.
- (MAE-226, MAE-227, MAE-229; Medium/Low) Found in qa-003 round 3; see docs/qa/e1-console-mvp-uat-playbook.md §8.
- (MAE-166, High, Security) Dashboard key rotation, carried from 4.0.0.

## [4.0.0] - 2026-11-30

**The Operator Console MVP: `maestro --ui` serves a local React console (loopback single-use token auth, project registry, milestone board with gated actions, playbook launch, live SSE run log, Inbox for agent questions and mid-turn interactions, run records) and `maestro --ui --demo` runs the Acme Claims Portal demo on the scripted runtime with zero tokens. Phase 1 stories MAE-117–131, 162, 164, 167, 168, 122.**

### Added
- (MAE-131, complete; design §12, build plan C3/C4, DN-9) **Playwright e2e for the console and a CI wheel gate.**
  - **`ui/e2e/` (`npm run e2e`, `@playwright/test` 1.65.1, Chromium).** `global-setup.ts` builds nothing (it expects `npm run build`), starts `uv run maestro --ui --demo --no-browser --ui-port 0` with `OPEN_MAESTRO_SCRIPT_FAST=1`, reads the `Maestro console:` line from stderr and passes the URL and a session cookie to the tests through `MAESTRO_E2E_URL`/`MAESTRO_E2E_STORAGE`; `global-teardown.ts` sends SIGINT and asserts exit 0 and that the demo's temporary directory is gone. `MAESTRO_E2E_CMD` overrides the entry point.
  - **Specs.** `demo-walkthrough` (design §9 steps 01-07 and 10, one test per step: Projects → Dashboard 26% → board with 8 columns, 2 complete, 1 blocker → Launch design-001 with its remembered inputs prefilled, through the confirm sheet → Run detail streams 20+ lines and ends with a critic WARN → Inbox badge 2 → rule one, defer one → follow-up in the same session → Mark complete without Force → Dashboard 35%; steps 08-09 skipped as Phase 2), `smoke` (every v1 route, no console errors, `/api/health`), `auth` (fragment stripped, HttpOnly SameSite=Strict cookie, spent token → Session expired), `layout` (no page-level overflow at 400 px on six screens; dark theme persists), `no-egress` (every request goes to the console's origin) and `live-clock` (`@slow`, real script speed, elapsed clock ticks; `npm run e2e:slow`, skipped unless `E2E_SLOW=1`). The walkthrough and auth specs start their own console, so a CI retry starts from pristine demo state.
  - **Test ids.** `data-testid` on KPI cards (`kpi-<label>`), run metrics (`metric-<label>`), milestone columns (`milestone-column` with `data-status`), blockers, and Run detail's session and critic verdict.
  - **CI.** The `ui` job now also runs `uv sync --all-extras`, `npx playwright install --with-deps chromium` and `npm run e2e`, and uploads `playwright-report/` and `e2e/test-results/` on failure. A new `package` job (needs `ui`, no Node: it downloads the built SPA) runs `uv build`, `scripts/check_wheel.py` and `scripts/smoke_wheel.sh`. The `test` job is unchanged and stays Node-free.
  - **`scripts/check_wheel.py`** (stdlib): wheel ≤ 3 MiB, SPA ≤ 3 MiB uncompressed, `open_maestro/ui/static/index.html`, a JS bundle and the `open_maestro/ui/demo/` package present, no `node_modules`, source maps or literal `.open-maestro/` directory, Latin-only fonts. Tests: `tests/test_check_wheel.py`. Current wheel: 2.12 MiB; SPA 0.52 MiB.
  - **`scripts/smoke_wheel.sh`**: a bare install keeps `maestro --help`/`--version`/`--list-runtimes` working, `maestro --ui --no-browser` prints the `pip install 'open-maestro[ui]'` hint and exits 1, and FastAPI is absent; a `[ui]` install starts `maestro --ui --demo --no-browser --ui-port 0`, answers `GET /api/health` 200 within 10 s and exits 0 on SIGINT.
- (MAE-130, complete; DN-10, DN-11) **Demo mode: `maestro --ui --demo`.** `--demo` (only with `--ui`; otherwise an argparse error) serves a temporary copy of the packaged fixture `src/open_maestro/ui/demo/fixture-project/` instead of the current directory. The fixture is "Acme Claims Portal (demo)", built from the operator-console preview: epic "Claims intake modernisation" (epic id `default`); intake-discovery and execution-planning completed; design-blueprint in progress at 40% (overall 26%), with only `docs/blueprint*.md` missing from its required artifacts; blocker RR-2 on build-planning; and the preview's ten past run records (with `.md` results), prompt history and remembered inputs. It is 54,380 bytes in 38 files, and its state directory is stored as `dot-open-maestro/` (DN-10).
  - **Step 10 completes without Force.** The fixture ships passing deep-review ledgers (`dot-open-maestro/gates/<sha>.json`: blind-reader pass, fidelity pass, quote-context skipped with "no companion document") for the final bytes of the design blueprint's three gated docs: `docs/blueprint-claims-intake.md` as the `rulings` turn leaves it, `docs/intake-api-contract-v0.md` and `docs/template-spec.md`. The script output is fixed, so the hashes are stable; `tests/test_demo_mode.py` recomputes them from the script and the fixture. The `design-001` draft has no ledger, so marking the milestone complete before the rulings turn still fails the review gate.
  - **Remembered inputs.** The fixture ships `dot-open-maestro/playbook.yaml`: the bundled `software-consulting.yaml` with the same prompt ids, plus `inputs` on design-001 (`epic_name` "Epic name", `target_repo` "Target repository"), so the Launch form shows the answers from `prompt_inputs.yaml`. History rebasing leaves the playbook byte-identical.
  - **Dashboard "Next".** When no milestone is in progress, the current milestone falls back to the summary's next one; `resolveNext` now skips past it, so after design-blueprint completes the Dashboard reads "Build Planning · Next: Implementation" instead of naming Build Planning twice.
  - **`ui.demo.prepare_demo_project(args)`** copies the fixture to a `maestro-demo-*` temporary directory, renames the state directory to `.open-maestro/` and writes its self-ignoring `.gitignore`. It rebases every state timestamp so that the newest past run ended ten minutes ago, which keeps new runs listed first. It points `HOME`/`USERPROFILE` at a sandbox inside the temporary directory (the project registry, console record and sessions stay out of the real `~/.open-maestro`), sets `OPEN_MAESTRO_SCRIPT` and `MAESTRO_CRITIC_GATE=off`, changes into the project, and forces `--runtime scripted --skip-sync --no-memory --no-llm-route`. On exit (Ctrl+C) it restores the environment and deletes the directory.
  - **`ConsoleContext.demo`.** When it is set, `RunManager` pins every turn to the scripted runtime with chain and swarm off, whatever the request body says. `GET /api/project` returns `demo: true` and the fixture's name, which turns on the existing Demo banner.
  - **`src/open_maestro/ui/demo/script.yaml`.** Turns are selected by id (DN-11): `default` (turn 0, the fallback), `design-001` (the preview's design-001 tool log with its delays, about 16 s; writes `docs/blueprint-claims-intake.md`; a critic WARN with two findings; 41,210 input / 6,893 output tokens; $0.30; awaiting batch OQ-3/OQ-4), `rulings` (the follow-up: records D-7 and updates the blueprint) and `ask`. `OPEN_MAESTRO_SCRIPT_FAST=1` zeroes the delays.
  - **Scripted runtime.** An id-selected turn now has side effects (events, file writes, the awaiting-input marker) only on the first call of a runtime instance; later calls on that instance return the same result. This is because the PM's read-only to writer handoff (`research` → writer) calls the runtime twice in one turn, which replayed the whole design-001 log twice. This is the scripted-runtime half of MAE-199; the confirm-sheet half is still open.
  - **Projects picker.** Entries are named from the plan's `project_name` when it is set, else its `project_id`.
- (MAE-121 part 2, MAE-123…129, Slice B backend) **The console can run turns.** `maestro --ui` now builds the REPL's turn collaborators once at start-up (`open_maestro.ui.bootstrap.ConsoleContext`: tiered agents, source sync unless `--skip-sync`, memory unless `--no-memory`, session store, search, context budget, `TurnSettings`; `--runtime/--model/--agent` become per-run defaults; no agents → exit 1) without changing the REPL's own start-up. New endpoints (all behind the session cookie):
  - `GET /api/prompts?milestone=` → `{milestone: {id, name, epic_id}, prompts: [{id, title, agent_hint, read_only, after, after_satisfied, tags, artifact_target, text, inputs: [{key, label, default, remembered}], history: {last_run_at, status, cost, run_count} | null}]}` for the `/next` milestone (or `<milestone>` / `<epic>/<milestone>`); gated prompts are listed with `after_satisfied: false`. Read-only: `404 not_initialized` creates no plan; `404 unknown_milestone`.
  - `POST /api/runs {text?, prompt_id?, input_answers?, agent_id?, model?, runtime?, chain?, swarm?, dry_run?, read_only?, permission_mode?: "auto"}` → `202 {run_id}` (a ULID); `409 {error: "run_in_progress", run_id, holder: {pid, surface, started}}` while this console or another process (live `run.lock`) holds the run slot, checked before anything is saved; `404 not_initialized | unknown_prompt`; `422` for a body with neither `text` nor `prompt_id` or a `permission_mode` other than `auto`. Playbook prompts are rendered server-side; non-blank `input_answers` are remembered in `prompt_inputs.yaml` (merged with a concurrent REPL write, atomic) and blank ones fall back to the remembered answer.
  - `GET /api/runs?limit=` → `{runs: [RunRecord…]}` newest first (REPL, CLI and UI runs); `GET /api/runs/{id}` → RunRecord + `result_text`; `GET /api/runs/{id}/events` → `{events: [{seq, …}]}` from the redacted `<id>.ndjson`; `POST /api/runs/{id}/cancel` → `202 {run_id, status: "cancelling"}` / `409 not_running`; invalid or unknown ids → `404 unknown_run`.
  - `GET /api/events?since=` (SSE, `sse-starlette`): frames `id: <seq>`, `event: <name>`, `data: {seq, run_id, ts, event, …payload}` (a run-tagged frame also carries `run_seq`, its 1-based position in the run, equal to its `seq` in `GET /api/runs/{id}/events`, which is what Run detail de-duplicates the persisted and live copies on), redacted with `events.redact` and with tool inputs reduced to a 100-character `input_summary` (redacted before it is cut); a client that falls 1,000 frames behind is disconnected and resumes from its last id without a gap; a 2,000-frame ring buffer replays after `since` or `Last-Event-ID` (which wins) with no gap or duplicate, a `reset {oldest}` frame (then the whole buffer) when the client is older than the buffer or carries a seq from a previous console process, and a `: hb` comment every 15 s.
  - `GET /api/awaiting-input` → `{batch: {id, created, source, source_run_id, questions: [{id, register_id, prompt, recommendation, blocks, audience, options}]} | null}` (`id` is the marker's `created_at`, question ids `"1"`, `"2"`, …); `POST /api/awaiting-input {batch_id, answers: {qid: text | "DEFER"}}` → `202 {run_id}`: formats the rulings with `format_answers_message`, clears the marker (emitting `awaiting.cleared {batch_id}`) and runs the follow-up as the next turn of the same conversation (same backend session), queued behind its source run when that is still finishing; `404 no_batch`, `409 stale_batch | run_in_progress` (marker kept), `422 unknown_question`.
  - `GET /api/interactions` → `{pending: [{id, run_id, key, kind, message, choices?: [{value, label}], default, created}]}`; `POST /api/interactions/{id} {value}` → `204`, `404 unknown_interaction`, `409 already_resolved`, `422 invalid_value` (`null` = Esc).
  - `GET /api/models` → `{models: [{id, name, runtime, tier, cost_level, available}], default: {runtime, model}}` from the capability registry, `default` being the console's `--runtime`/`--model` pins. The Launch and Ask model selects start on that default and then send no model or runtime, so a browser launch honours the CLI pin (it previously sent the first catalogue model, e.g. a premium `claude-cli` run on a `--runtime scripted` console); `GET /api/agents` → `{agents: [{id, name, role}]}`.
  - `RunManager` (`ui/runs.py`): one turn at a time per console, run through `TurnService.run(surface="ui")` with one `ConversationState` per process; cancel is `task.cancel()` (record `cancelled`, lock released); depth-1 follow-up queue; shutdown cancels the active run and waits for its record. New bus events `run.started {run_id, prompt_id, agent, model, runtime, surface}` and `run.completed {run_id, status, tokens, cost, awaiting, critic_verdict, session_id, dry_run, error}` (emitted after the record is final; `status: "refused"` when another process won the lock race), both also in the run's `.ndjson`; a run that leaves questions is followed by `awaiting.updated {count, source_run_id}`. `WebIO` (`ui/webio.py`) answers `OperatorIO` mid-turn questions through `interaction.requested` / `interaction.resolved` events and the interactions API, times out after 30 minutes as Esc, postpones `rulings` to the Inbox, sends `notify` as a `notice {level, message}` event, and hides `gh` clone/org choices.
  - Supporting changes: `TurnService.run(req, state, *, run_id=None, on_started=None)` (REPL calls unchanged); `RunLock.holder()` reads a live holder without taking the lock; `milestones.commands.next_milestone_target` and `list_milestone_prompts` (the `/next` target logic, now shared, behaviour unchanged); `prompt_inputs.yaml` is written atomically; scripted-runtime turns may carry `id`, and `ScriptedRuntime(turn_id=...)` selects one (DN-11; the console picks `prompt_id`, else `rulings` for a follow-up, else `ask`, and falls back to sequential replay). REPL and CLI goldens unchanged.
- (MAE-121 pt 2, 123–129 UI) Launch, Ask, Run detail with live SSE log, Inbox, Runs screens (frontend; backend in Slice B). `useEventStream()` now opens one `EventSource('/api/events')` per app (browser reconnect with `Last-Event-ID`; runs, awaiting-input and interactions refetched after a reconnect), reduces frames into the Zustand store (active run, per-run log buffers capped at 2,000 lines and de-duplicated by `seq`, cumulative tokens/cost, pending interactions, Inbox count, last seq) and invalidates TanStack queries on `run.started`, `run.completed`, `milestone.*`, `interaction.*` and `awaiting.*`; it accepts both the flat `{seq, run_id, ts, event, …payload}` and the wrapped `{type, payload}` frame. Launch shows the milestone's playbook prompts (history, unmet `after` prerequisites) with an Inputs form prefilled from remembered answers and the LaunchConfirm sheet; a 409 names the lock holder inline. Ask posts free-form turns with agent, model, chain, swarm and dry-run. Run detail streams the LogStream (`role="log"`, polite live region, autoscroll only at the bottom, critic findings as sub-lines, reduced motion), ticks the metric strip and cancels. The Inbox rules or defers kickoff questions (`"DEFER"`), sends them as the next turn and opens the follow-up run, and answers mid-turn confirm/select/checkbox/text interactions (also shown on Run detail). Runs lists records newest first. The Dashboard live-run card, "Awaiting action" and a run-cost Usage card, the header lock pill (`Running <prompt_id> · mm:ss`) and the Inbox badge are live. `ui/mock/server.mjs` (Node built-ins only; `npm run dev:mock`, `npm run mock:static`) implements the Slice B contract with the preview's scripted design-001 run for development, tests and screenshots. Main bundle 113.3 KB gzip. The unused `Planned` placeholder screen is removed.
- (MAE-119, MAE-120 UI) Projects screen with open/spawn and pin; Initialize project from the console. `/projects` lists the registry (overall %, current milestone, last opened, path; the served project highlighted, missing paths greyed with "Path not found", live consoles tagged) with a pin star and **Open**: a `spawned` console opens in a new tab (token stays in the URL fragment, toast "Console started on port N"), an `existing` one opens token-less with a note, and 409/502/504 details show inline. The not-initialized screen's **Initialize project** now calls `POST /api/project/init`, refetches the plan and lands on the Dashboard. The header project name links to `/projects`.
- (MAE-122, DN-14) **Milestone status and blocker mutations in the console.**
  - **API.** `GET /api/milestones` now adds, for each milestone, a read-only `artifact_check: {required_missing, detected}` from the detector and `gate_advisory: [str]` (filled for in-progress milestones). It also adds a top-level `etag` (the plan file version, also sent as the `ETag` header).
  - **`PATCH /api/milestones/{epic}/{ms}` `{status, progress?, force?, note?, etag?}`** goes through `mutations.set_milestone_status` inside a drift-guarded `open_session`/`commit`. `completed` applies the REPL `/complete` gates: `409 artifact_check_failed` with `required_missing`, then `409 review_gate_failed` with `problems`; `force: true` skips both. An `etag` (in the body or as `If-Match`) older than the file, or a write that lands mid-request, gets `409 drift` and the file is left untouched. Other errors: `422 invalid_status`, `404 unknown_ref` or `not_initialized`. Reopening clears `completed_at`.
  - **Blocker endpoints.** `POST .../blockers {description, owner?}` returns `201 {blocker}`. The plan model has no owner field, so the owner is appended to the description as `(owner: X)`. `DELETE .../blockers/{id} {resolution?}` resolves the blocker via `resolve_blocker` and keeps its history; an already-resolved blocker gets `409 already_resolved`.
  - **Bus events.** Successful writes emit `milestone.updated {epic_id, milestone_id, status}`, `blocker.added` and `blocker.resolved`.
  - **Board actions.** Not-started milestones get **Start** and completed ones get **Reopen**. Open blockers get **Resolve**, and every column has an inline **Add blocker** form (description, owner). The current milestone shows the artifact-check box: **Mark complete** is disabled while required globs are missing and lists them as the reason. On a 409 the box shows the server's reason, plus **Force complete** for gate refusals. A drift reloads the board.
  - **Toasts.** A minimal `ds/Toast` confirms each write. Artifact ✓/✕ marks use the live check.
  - **Known gap.** Completing `intake-discovery` can still auto-create work epics through `MilestoneStore.update` (existing behaviour).
- (MAE-119, HTTP) **Projects picker API** (`open_maestro.ui.routes.projects`, `open_maestro.ui.consoles`). `GET /api/projects` returns `{projects: [...]}`: each registry entry (`id`, `name`, `path`, `last_opened`, `pinned`, `initialized`, `missing`, `summary`) plus `live: {port, pid}` when a console with a live pid serves that path in `~/.open-maestro/ui-servers.yaml` (entries with dead pids are pruned from the file, using `turns.lock.pid_alive`). `POST /api/projects/{id}/pin {"pinned"}` returns the updated entry. `POST /api/projects/{id}/open` returns `{url, mode, port, pid}`: `mode: "existing"` with `http://127.0.0.1:<port>/` when a live console serves the project, otherwise it spawns `maestro --ui --no-browser --ui-port 0` detached (`start_new_session`) with `cwd=<project>`, a fresh token in `OPEN_MAESTRO_UI_TOKEN` (never argv), and output in `~/.open-maestro/ui-logs/<id>.log` (mode 0600), waits up to 10 s for its `Maestro console:` line and returns that URL with its token (`mode: "spawned"`). Errors: `404 unknown_project`, `409 project_missing`, `502 spawn_failed` (child exited), `504 spawn_timeout` (child terminated); both spawn errors include a `log_tail` with the token redacted. Opens are serialised per process. OQ-e1-2 stays open: `ui-servers.yaml` stores no token, so an `existing` URL relies on the browser's session with that console; a fresh browser context needs that console's own launch URL, which is single-use, so once it is spent the remedy is to stop that console and open the project again. `maestro --ui` now registers its project at start-up when it is initialised.
- (MAE-120, HTTP) **`POST /api/project/init`** runs `initialize_project()` on the served project and returns `{initialized: true, already_initialized, project_id, epics, milestones, overall_completion, suggestions}` (`epics`/`milestones` are counts): `201` when it creates the 8-milestone plan and `.open-maestro/.gitignore`, `200` with `already_initialized: true` when a plan exists (nothing written); `409 project_missing`, `500 plan_unreadable`. `GET /api/milestones` answers 200 afterwards. `GET /api/project` gains `registry_id` (the project's registry id).
- (MAE-119) **Project registry** (`open_maestro.ui.registry`, pure Python): `ProjectRegistry` over `~/.open-maestro/projects.yaml` (`{projects: [{id, name, path, last_opened, pinned}]}`) with `list`/`upsert`/`remove`/`pin`, atomic writes, and a corrupt file backed up to `projects.yaml.bak` before starting fresh. `list()` adds `initialized`, `missing` and `summary` (overall %, current milestone) on read via `load(create_if_missing=False)` and never creates files or raises for a broken project. The REPL (after milestone discovery) and the one-shot CLI (before the run lock) register the working directory on a best-effort basis, only when `.open-maestro/milestones.yaml` exists; failures are logged at debug and REPL output is unchanged (golden test and goldens unmodified). The HTTP routes and the picker UI follow in a later PR.
- (MAE-120) **`initialize_project(path)`** (`open_maestro.ui.init`): creates the default 8-milestone plan exactly as `--discover-milestones` does, registers the project, and returns an `InitResult`; on an initialised project it writes nothing and returns `already_initialized=True`. The CLI handler moved into `milestones.discovery` (`discover_milestones`, `format_discovery_report`); `--discover-milestones` output is byte-identical.
- (MAE-117) **`maestro --ui` starts the local Operator Console server.** New flags `--ui`, `--ui-port` (default 0: any free port), `--ui-host` (`127.0.0.1` or `localhost` only; anything else is an argument error) and `--no-browser`; the last three without `--ui` are argument errors. The CLI binds the loopback socket itself, prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` to stderr, opens the browser unless `--no-browser`, and runs uvicorn on Maestro's own event loop (`Server.serve(sockets=[sock])`, like `--mcp-serve`). Each running console is listed in `~/.open-maestro/ui-servers.yaml` as `{pid, port, path, started}` (mode 0600, no token) and removed on exit; Ctrl+C or SIGTERM shuts down gracefully with exit 0. A token passed in `OPEN_MAESTRO_UI_TOKEN` is used instead of a fresh one (for consoles spawned by the future Projects picker) and removed from the environment. A busy `--ui-port` prints an error and exits 1. `--ui` combined with `--mcp-serve`, `--serve-dashboard`, `--serve-remote-dashboard` or `--interactive` is an argument error (exit 2) instead of silently running only one mode. API so far: `GET /api/health` (no auth) `{status, version}`; `GET /api/project` `{name, path, initialized, version, lock}` where `lock` is `null` or `{held, pid, surface, run_id, started}` read from `run.lock` without taking or reclaiming it; `GET /api/milestones` returns the plan with its `summary` via `MilestoneStore.load(create_if_missing=False)`, `404 {"error": "not_initialized", "code": "not_initialized", "path": ...}` on an uninitialised project (nothing is created), `500 plan_unreadable` on an old or corrupt plan. Errors use `{"error", "detail"}`. Unknown `/api/*` paths answer JSON 404, never the SPA.
- (MAE-118) **Loopback token auth for the console.** A `secrets.token_urlsafe(32)` token, generated at each launch, travels only in the URL fragment and is single-use (design §7.10): the first `POST /api/auth {"token"}` returns 204 with an `HttpOnly; SameSite=Strict; Path=/` cookie `om_session_<port>` holding a random session id (never the token) and spends the token; a wrong or already-used token gets `401 bad_token` with a "relaunch `maestro --ui`" hint, while existing sessions keep working (reloading the page keeps the session; a browser without the cookie needs a relaunch). Every `/api/*` request except `/api/auth` and `/api/health` needs the cookie (`401 unauthorized`); any request whose `Host` is not `127.0.0.1:<port>` or `localhost:<port>` gets `403 forbidden_host` (DNS rebinding); a POST/PUT/PATCH/DELETE with an `Origin` other than this console gets `403 forbidden_origin`. No CORS headers are sent. The guard is a pure ASGI middleware, so it will not buffer the SSE stream.
- (MAE-131, part 2) **`[ui]` extra and SPA packaging skeleton.** New extra `ui = ["fastapi>=0.115,<1", "uvicorn>=0.30,<1", "sse-starlette>=2.1,<3"]`, also added to `dev`; `uv.lock` regenerated (adds fastapi 0.165.0 and its `annotated-doc` and `opentelemetry-api` dependencies; `sse-starlette`, already present through `mcp`, resolves to 2.4.1 instead of 3.4.8 because of the `<3` pin). `open_maestro.cli` imports nothing from FastAPI or uvicorn; without the extra `maestro --ui` prints `Error: the console needs the optional 'ui' extra. Install it with: pip install 'open-maestro[ui]'` and exits 1. The built SPA directory `src/open_maestro/ui/static/` is ignored by version control and packaged through hatch `artifacts`, so `uv build` includes it in the sdist and wheel when it exists and succeeds without it (DN-3: no `.gitkeep` or placeholder is committed). With no build, `/` and every non-API path answer a Python-rendered fallback page with the build hint and the three API links; with a build, files are served from it with an `index.html` history fallback and no path can escape the directory.
- (MAE-121 part 1, MAE-131 part 2) Vite/React 19 console scaffold with Dashboard and Milestones board. New top-level `ui/` project (Node 24 LTS via `ui/.nvmrc`, npm with a committed `package-lock.json`; React 19, strict TypeScript, react-router, TanStack Query, Zustand). The design system is re-implemented in `ui/src/ds/` from `docs/prototypes/operator-console-preview.html` (tokens, light/dark theme, Sidebar/NavItem, PageHeader, KpiCard/KpiRow, StatusBadge, CodeChip, MonoText, CountBadge, DataTable, TrustNote, Button, DemoBanner, ThemeToggle). The Dashboard (KPI row, live-run empty state, "Awaiting action" with active blockers and the current milestone's missing required artifacts, milestone progress) and a read-only Milestones board are derived from `GET /api/milestones`; a `404 not_initialized` shows an Initialize screen (button disabled until `POST /api/project/init` ships), and any 401 shows "Session expired". The launch token in `#t=` is exchanged at `POST /api/auth` and removed from the URL. Other routes (`/projects`, `/launch`, `/ask`, `/runs`, `/runs/:id`, `/inbox`) are slice placeholders. `scripts/build_ui.sh` builds into `src/open_maestro/ui/static/`, which is git-ignored. A new CI `ui` job runs lint, typecheck, Vitest and the build and uploads the SPA; the Python `test` job is unchanged and Node-free.
- (MAE-162, precondition) `tests/test_cli_golden.py` and `tests/golden/cli/`: a golden characterization of the one-shot `maestro "<prompt>"` path, run in-process through the real `cli.main_async`: exit code, stdout, stderr (with the log lines), the prompt each backend call received, the runtime-selection call (the one-shot path's `medium` cost floor) and the files left in the project, for `--dry-run`, `--show-plan`, a fake-runtime run, run options, an error result, an unavailable runtime, `--resume`/`--fork` and the scripted runtime (with and without a script). It pins the current behaviour before MAE-162 changes the path; `GOLDEN_UPDATE=1` regenerates it (refused under `CI`). No behaviour change.

### Changed
- (MAE-164, DN-13) **Run records report the surface that started the turn.** `TurnRequest.surface` is now `repl|cli|ui|headless` (`open_maestro.turns.models.Surface`) and **defaults to `headless`** instead of `repl`, so a turn driven through `HeadlessIO` (a script, a test, a future API) is no longer recorded as a REPL turn. The REPL passes `surface="repl"` explicitly; its transcript and goldens are unchanged and the golden still asserts `surface: repl`. An unknown surface is rejected with `ValueError` by `TurnRequest`, by `RunRecord` (pydantic validation; its default is also `headless`) and by `RunLock.acquire`. Existing lock files are read as before.
- (DN-12) **Dry runs are marked on their run record.** `RunRecord` has a new `dry_run` field (default `false`), set when the turn is a dry run or a plan preview: per turn (`/dry`, `/plan`, `TurnRequest.dry_run`/`show_plan`) or for the process (`--dry-run`, `--show-plan`). Dry runs keep writing a record, as decided in DN-12; they still save no session or prompt history and make no model call. This applies to every `TurnService` turn, the REPL included (REPL output and goldens unchanged). The one-shot CLI still writes no run record: MAE-162 is open.
- (MAE-162, DN-12) **One-shot `maestro "<prompt>"` runs now write run records.** The one-shot path is *not* routed through `TurnService` (PM decision, option A): its stdout, stderr, exit codes, backend calls and session files are byte-identical, pinned by the `tests/golden/cli/` goldens. Inside the run lock it now binds the `run_id` context variable (the same id the lock holds) and wraps `pm.handle` in the same `RunRecorder` the REPL uses, so each run leaves `.open-maestro/runs/<ulid>.yaml` with `surface: cli` (`running` while it runs, then `completed`, `failed` with `error`, or `cancelled`; tokens, cost, critic verdict and session id from the `AgentResult`; `dry_run: true` for `--dry-run`/`--show-plan`) and `<ulid>.ndjson` with every bus event tagged with that run id (`.md` with the full result). A backend exception or cancellation still propagates as before; the record is finalized and the lock released first. `--resume`, `--fork` and `--monitor` are unchanged; `--stream` output now shows the run id: `--stream-format json` lines carry it instead of `"run_id": null`, and text lines that print a raw payload include a `run_id` key (the inevitable effect of tagging the run's events). New `turns.context.bound_run_id(rid)` context manager, used by both `TurnService.run` and the CLI.

### Fixed
- (Slice B integration QA, #53) **A large prompt no longer freezes the console.** `orchestrator.load`'s artifact-path regex was quadratic on long tokens (8 KB ≈ 74 ms, 1 MB ≈ 20 min) and runs on the console's event loop, so one big paste through `POST /api/runs` blocked every route, the SSE stream and Cancel. A token-boundary lookbehind makes it linear (1 MB ≈ 9 ms) and returns the same matches; the REPL benefits too.
- (Slice B integration QA, #53) On the `scripted` runtime, `POST /api/runs` forces `chain` and `swarm` off. The SPA's Launch omits `chain` (the API default is true), so a playbook launch on a `--runtime scripted` console handed the scripted turn to the chain planner and then ran each chain step on a cost-selected real runtime (`claude-cli`), ignoring the pin. Chain steps ignoring a pinned `--runtime` on other runtimes predates this change and is tracked separately.

### Security
- (MAE-168, scan S-05) `.open-maestro/` now ignores itself in version control: when `MilestoneStore` creates the default plan, and on `--discover-milestones` and `initialize_project`, Maestro writes `.open-maestro/.gitignore` containing just `*` (it ignores itself, so `git status` shows nothing under `.open-maestro/`), atomically and only if absent (an edited file is never overwritten). The client's root `.gitignore` is untouched. Teams that want to commit `milestones.yaml` add `!milestones.yaml` to that file (documented in `docs/DEPLOY.md`). Still open on MAE-168: the guard at the other `.open-maestro/` writers (run records, locks, sessions) and the `RunLock` `OverflowError` handling (L-01).
- (MAE-167, scan S-04) **Run records and the event log no longer store secrets.** A new shared redactor (`open_maestro.events.redact`: `redact`, `redact_text`, `redact_payload`) replaces credentials with `[REDACTED]`: values of secret-named keys (`api_key`/`apiKey`/`x-api-key`, `token`, `secret`, `password`, `authorization`, `cookie`/`set-cookie`, `credential(s)`, `private_key`; matched by word, so `tokens_used` is kept), `sk-…`, `ghp_…`/`github_pat_…`, `xox[baprs]-…`, `AKIA…`/`ASIA…`, `AIza…`, `Bearer`/`Basic` credentials, PEM private-key blocks, and `NAME=value` / `Name: value` assignments whose name ends in a credential word (env lines, HTTP headers; a 32+ character hex value is redacted only there). Strings over 4 KB are truncated with a `…[truncated N bytes]` suffix; only the kept head (plus a 1 KB margin, so a key straddling the cut is still redacted; the window widens if redactions shrink the head) is scanned, and every pattern runs in linear time, so a 1 MB tool dump redacts in well under a second (QA found the first cut backtracking for minutes on runs like `a.a.a…=`). Redaction is idempotent. It applies to every line of `.open-maestro/runs/<id>.ndjson`, to `<id>.md` (redacted, not truncated), and to `<id>.yaml` (`prompt` is redacted before its 2 KB cap; `result_excerpt` is cut from the redacted text; `error`, `artifact_warning` and permission-denial summaries are redacted), and to session records in `.open-maestro/sessions/` (`prompt_summary` and `last_output`, redacted, not truncated). **`--stream` output (json and text) is also redacted by default**, with the same rules, so a stream piped to a file or CI log matches the run log; `StreamingHandler(redact=False)` / `ndjson_line(..., redact=False)` opt out in code (no CLI flag). The in-memory `AgentResult` and the REPL's on-screen result are unchanged: result text printed to the terminal is not redacted (it is the operator's own screen). The MAE-125 SSE feed is to use the same redactor.
- (e1 scan, #55) Low findings fixed with tests (`tests/test_ui_hardening.py`): every console response sends `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, no referrer and a same-origin CSP (CS-04); request bodies over 64 KiB are refused with 413 before routing (CS-05); `GET /api/events?since=` rejects a non-numeric value with 422 (CS-06).
- **Open findings (not fixed in 4.0.0).** **MAE-166 (High, e0 S-01):** rotate the dashboard API key that sat in public git history; outside the console surface, still open. **MAE-179 (Medium, CS-01):** the console's session cookie is sent to every other loopback port. **MAE-180 (Medium, CS-02):** on Linux the one-time launch token is visible in the browser's command line. Scan reports: [`docs/security/scan-report-2026-11-30.md`](docs/security/scan-report-2026-11-30.md) (e0) and [`docs/security/scan-report-e1-2026-12-01.md`](docs/security/scan-report-e1-2026-12-01.md) (e1: no Critical or High in the console surface).

## [3.9.0] - 2026-11-30

**Phase 0 of the Operator Console: the REPL's per-turn logic is now a reusable `TurnService` with an `OperatorIO` protocol, run records, run-id-tagged events, a cross-surface run lock, a claude-cli stream→EventBus bridge, a scripted runtime, and a passable review gate — with the REPL transcript unchanged (golden-tested).**

### Added
- (MAE-110, precondition) `tests/test_interactive_golden.py`: a golden characterization of the REPL turn path (transcript and side effects), used to prove every Phase 0 refactor leaves REPL output unchanged.
- (MAE-113) **Per-turn run records.** Every `TurnService` turn (all REPL turns) writes `.open-maestro/runs/<run_id>.yaml`: status `running` when the turn opens, then `completed`/`failed`/`cancelled`/`awaiting_input` with `ended`, runtime, model, agent, session id, tokens, cost, critic verdict, permission denials, awaiting count, error and a 500-character result excerpt (schema: design doc Appendix B). The full result goes to `<run_id>.md` and every event of the turn to `<run_id>.ndjson`. Writes are atomic and never break a turn; records are pruned to the newest 200. `TurnRequest.surface` (`repl`|`ui`|`cli`, default `repl`) is recorded. REPL output is unchanged. The one-shot CLI path does not use `TurnService` yet and writes no record.
- (MAE-114) Events emitted during a turn carry the turn's `run_id`: `EventBus.emit` adds it from the `run_id` context variable when the payload has none, so chain, swarm and bridged claude-cli events are attributable without emitter changes. `--stream --stream-format json` records now always include `run_id` (`null` outside a turn).
- (MAE-116) **Cross-surface run lock.** Every `TurnService` turn (REPL, and the web console when it ships) and one-shot `maestro "<prompt>"` take `.open-maestro/run.lock` (JSON `{pid, surface, run_id, started}`, created atomically and exclusively; `open_maestro.turns.lock.RunLock`) and release it when the turn ends, including on error and cancellation. While another live process holds it, a turn is refused at once, never queued: `TurnService.run` notifies a warning (`Another Maestro run is active in this project (pid N, surface X, started T). Wait for it or remove .open-maestro/run.lock if it is stale.`) and returns `TurnOutcome(executed=False, error=...)` with no run record; the REPL prints it and keeps its loop; the one-shot CLI prints it to stderr and exits 2. A lock whose pid is dead or whose content is unparsable is reclaimed with a logged warning. Release removes the file only if it still names this run. REPL output on the uncontended path is unchanged (golden test and goldens unmodified). The one-shot CLI now creates `.open-maestro/` in the working directory if it is missing (to hold the lock).
- (MAE-112) claude-cli and kimi-cli stream-json tool activity is now published on the EventBus (`tool.call`, `tool.result`, new `runtime.text`, `runtime.permission_denied`); visible via `--stream --stream-format json`. Bridged payloads carry `source: "cli-stream"`; the REPL progress handler skips those `tool.*` events, so REPL output is unchanged.
- (MAE-130, Phase 0 part) `scripted` runtime replays a YAML event script with no network; powers demo mode and headless tests. `runtime/scripted.py` is configured by `OPEN_MAESTRO_SCRIPT` (`OPEN_MAESTRO_SCRIPT_FAST=1` zeroes delays) and is selected only with `--runtime scripted`/`OPEN_MAESTRO_RUNTIME=scripted`; it has no capability-registry entry, so cost-based selection and auto-detect never choose it. Each turn publishes `tool.call`/`tool.result`/`runtime.text`/`chain.critic_gate` events on the EventBus, writes files under the project root, can leave an awaiting-input batch, and returns a canned result (tokens, cost, `critic_verdict`). Example script: `tests/fixtures/scripted/minimal.yaml`. New `awaiting_input.write()` writes the marker in the schema `load()` reads.
- (MAE-139) `mutations.add_epic` and MCP `add_epic` tool create work epics with the 8 lifecycle milestones. Ids must match `^[a-z0-9_-]+$` and be unique, `order` defaults to max+1 and must not collide, `intake-discovery`/`execution-planning` start `skipped` unless `skip_intake=False`, and writes are drift-guarded. The epic is scaffolded by `auto_populate.build_work_epic`, now shared with intake auto-population. The REPL accepts `/add-epic <id> <name> [--order N]` (not yet listed in `/help`; that changes the golden transcript).
- (MAE-145) `tests/test_interactive_golden.py` refuses `GOLDEN_UPDATE` when `CI` is set: the test fails with `GOLDEN_UPDATE is not allowed under CI` before anything is written. `GOLDEN_UPDATE=1` alone still regenerates.
- (MAE-143, MAE-145) `.github/workflows/ci.yml`: on push to `main` and on pull requests, Python 3.11 and 3.12 on ubuntu-latest run `uv sync --all-extras`, `ruff check .`, `ruff format --check .` and `pytest -q` with `CI=1`. No secrets, no model calls.

### Changed
- (MAE-110) **REPL turns now run through a reusable `TurnService`.** The per-turn body of `run_interactive()` moved to `open_maestro.turns`: `TurnService.run(TurnRequest, ConversationState) -> TurnOutcome` runs playbook inputs, agent hint, repo clarification, runtime selection and escalation, resume/handoff, `ProjectManager.handle`, prompt history, milestone advance, awaiting-input detection and turn memory without a terminal. It returns the awaiting-input batch instead of asking it, and sets a `run_id` context variable for the duration of the turn. Operator prompts go through an `io` seam (`HeadlessPrompts`, or `interactive.TerminalPrompts` in the REPL) that MAE-111 will replace with `OperatorIO`. `TurnRequest.permission_mode` overrides `--permission-mode` for a single turn. REPL output and side effects are unchanged (the golden test passes unmodified), with one fix: approving a local-to-frontier escalation now runs the frontier model. Before, the turn raised `UnboundLocalError`, or reused the previous turn's runtime.
- (MAE-111) **Every blocking prompt in a turn goes through the `OperatorIO` protocol** (`open_maestro.turns.io`): `confirm`, `select`, `checkbox`, `text`, `rulings` and `notify`, each interaction with a stable key (`escalation.confirm`, `repo.clarify`, `repo.clarify.path`, `playbook.input:<prompt_id>:<name>`, `awaiting.rulings`, ...). Returning `None` or raising `OperatorCancelled` means Esc: it cancels the turn (`TurnOutcome.cancelled`, no session saved), except at `repo.clarify*` (skip the clarification, as before) and `awaiting.rulings` (postpone). The playbook-input loop, the repo-clarification dialogue (now `turns/repo_clarify.py`) and the awaiting-input handshake moved into the turn package, written against these primitives, so a front end implements only the primitives. The REPL uses `turns.terminal_io.TerminalIO`, which renders each primitive with the same questionary/line prompts as before; progress, Esc Esc and result printing moved to `interactive.TerminalRenderer` (`TurnService(renderer=...)`). `HeadlessIO(answers={key: value})` replaces `HeadlessPrompts`: unseeded it declines escalation and answers `None`, so a headless playbook turn whose inputs are neither pre-supplied nor seeded is cancelled instead of sending the raw `{name}` placeholders. `TUICancelled` is now an `OperatorCancelled`. Esc at the escalation confirm now yields a cancelled outcome rather than an error outcome (same "Escalation cancelled." line). REPL output is unchanged (golden test and goldens unmodified).
- (MAE-115) `MilestoneStore.load(create_if_missing=False)` raises `MilestoneNotInitialized` instead of writing a default plan; MCP read tools no longer initialise a project on read. `get_state`/`list_blockers` now reply `not_initialized: No milestone plan at <path>. ...` instead of a tool error, and the local `--serve-dashboard` server answers 404 "Milestone plan not initialized" instead of creating `.open-maestro/milestones.yaml` on the first GET. `load()` with default arguments is unchanged.
- (MAE-149) All six milestone MCP tools now answer a missing plan the same way: a normal text reply starting `not_initialized: No milestone plan at <path>. ...`. `add_blocker`, `resolve_blocker`, `set_milestone_status` and `add_epic` previously raised `NoPlanError`, which clients saw as a tool error (`isError: true`), while `get_state`/`list_blockers` returned text. Write tools still create nothing on an uninitialised project. Docstrings document the behaviour.
- (MAE-142) `uv.lock` refreshed to match `pyproject.toml` 3.8.0 (only the editable `open-maestro` entry changes), so `uv run`/`uv sync` no longer dirty the tree.
- (MAE-143) ruff lint + format baseline: `ruff check .` and `ruff format --check .` pass with zero errors (157 lint errors and 92 unformatted `.py` files before). Safe auto-fixes and formatting only, plus a few hand fixes that change no behaviour: undefined names in annotations (`Any`, `ClaudeSDKRuntime`, `KimiACPRuntime`) now imported (the last two under `TYPE_CHECKING`); a backslash-in-f-string in `milestones/dashboard.py` (a `SyntaxError` on Python 3.11) rewritten as plain concatenation with identical output; dead test locals removed. Markdown is excluded from `ruff format`, since agent/skill prompt bodies are content. Remaining `noqa`/per-file ignores are justified inline.
- (MAE-138) Tests run isolated: an autouse fixture chdirs each test to `tmp_path`, points `HOME` at a per-test temp home and clears `MAESTRO_PROJECT_ROOT`, so the suite no longer writes sessions, sources or dashboards into the real working directory or `~/.open-maestro`. `dashboard_server.server` no longer creates `.open-maestro/dashboards` at import time, and the generated `/dashboard.html` is gitignored.

### Fixed
- (MAE-111) A cancellation inside the agent run that was not Esc Esc (a stray `CancelledError` in `pm.handle`) now prints a single `Cancelled.` line; the REPL used to return to the prompt silently. Esc Esc still prints only "Cancelled by user.".
- (MAE-111) Playbook template lookup (`agent_hint`, `inputs`), stored playbook answers (`prompt_inputs.yaml`), the awaiting-input marker clear and the repo-clarification paths (source probe, relative paths in the prompt, typed paths) use `TurnService.project_root` instead of `Path.cwd()`. The REPL passes `Path.cwd()`, so its behaviour is identical; a server whose cwd is not the project now reads and writes the right project.
- (MAE-131, Phase 0 part) declare `prompt_toolkit` as a core dependency and `mcp` as the `[mcp]` extra; `--mcp-serve` reports a clear install hint when `mcp` is absent.
- (MAE-140) `maestro --review <doc>` can now report `Gate: PASS`. Before, the gate checked the `review` profile, which also requires `noise` and `panel`, but `--review` never runs them, so it always failed with `noise/panel: not run`. A new `deep-review` gate profile (blind-reader, fidelity, quote-context) is exactly what `deep_review` runs. `--review`, the auto deep review and `/complete` (`milestone_review_problems`, `blueprint_gate`) all check it, so a CLI pass also clears the milestone gate. The full `review` profile is unchanged for callers that run noise and panel themselves. quote-context needs a companion blueprint to compare against. When no `docs/blueprint*.md` other than the doc exists, it is now recorded in the ledger as `skipped: no companion document` (new `GateLedger.record_skip`, allowed only for quote-context, and kept by `carry`) instead of being run against the doc itself, which produced an INPUT-1 blocker. Companion PRDs also exclude the doc; with no PRD the input is `(none available)`. `--help` documents this behaviour, and the pass line now names the profile and lists skipped personas.
- (MAE-141) map Maestro permission modes to Claude CLI values; non-`auto` modes previously passed through unchanged. `claude` rejected `allow`, `yolo` and `read-only` outright. The claude-cli and claude-sdk runtimes now send `allow`→`acceptEdits`, `auto`→`auto`, `yolo`→`bypassPermissions`, `read-only`→`plan` via `runtime/permissions.py:to_claude_cli_mode`, and an unknown mode raises `ValueError` naming the valid set. Maestro's public vocabulary and the in-process `PermissionPolicy` are unchanged.
- (MAE-146) read-only turns (playbook `read_only: true` or `--permission-mode read-only`) now append a notice to every agent's system prompt: file writes and shell commands are blocked for the turn (permission mode `plan` plus `--disallowedTools Edit,Write`), and the agent should report findings in its response. The notice overrides any instruction to write artifacts, and the single-agent path no longer appends the sole-agent "write every artifact the task asks for" directive on these turns. Prompts for other turns are byte-identical, checked against a captured baseline. A read-only playbook turn with a read-only agent still hands off to a writer. That handoff is pinned by the interactive golden, and the writer gets the notice too.
- (MAE-148) The review gate no longer creates a milestone plan. `review/blueprint.py:blueprint_milestone_in_progress` called `MilestoneStore.load()` with its default, which wrote `.open-maestro/milestones.yaml` into an uninitialised project. The fresh default plan has no in-progress design milestone, so the auto deep review was also suppressed instead of "reviewing anyway" as the code comment intends. It now calls `load(create_if_missing=False)` and treats `MilestoneNotInitialized` as "no plan yet, review anyway". Existing plans are read and left unchanged.
- (MAE-151) agent and skill sources without an explicit `ref` now follow the remote default branch. Before, `GitSource.ref` defaulted to `main`, so a source repo whose default branch is `master` failed to clone. At clone time the branch is resolved with `git ls-remote --symref <url> HEAD`, falling back to `main` when the remote does not answer. It is recorded in the checkout's git config (`open-maestro.resolvedRef`), and update-check and update use that branch even when the registry is not saved. An explicit `ref` is used unchanged. `GitSource.ref` is now `str | None`, and `sources.yaml` writes `ref` only when one is set. Existing entries that already say `ref: main` keep tracking `main`.
- (MAE-152) CI: tests no longer depend on git's default-branch name, a running local Ollama server (which stood in for an OPENAI_API_KEY), or filesystem listing order for tied timestamps. `tests/test_sources.py` pins its fixture repo to `main` with `git symbolic-ref` instead of relying on `init.defaultBranch`; `test_ollama_model_still_uses_local_client` stubs the Ollama probe before constructing the runtime, because autodetection runs in `__init__`; `test_list_recent_orders_by_updated_at` uses distinct fixed timestamps. Test-only change; CI had been red since it was added.
- (S-02, High, CWE-22) Run-record pruning could delete files outside `.open-maestro/runs/`: `prune()` built sibling paths from the `id` inside each YAML, so a cloned repo shipping crafted records could delete any `*.yaml`/`*.ndjson`/`*.md` the user can write. Siblings now come from the globbed path, and `RunRecordStore.path()` rejects ids that are not a single file name. See `docs/security/scan-report-2026-11-30.md`.
- (S-03, Medium, CWE-88) Source sync passed `url`/`ref` to `git ls-remote`/`clone`/`fetch`/`config` as positional arguments, so a value like `--upload-pack=<cmd>` ran `<cmd>`. A `--` now precedes every untrusted positional. See `docs/security/scan-report-2026-11-30.md`.
- (S-08, Low) The dashboard receiver compares the API key with `hmac.compare_digest` (constant time; a non-ASCII header gets a clean 401). See `docs/security/scan-report-2026-11-30.md`.

### Security
- Known open: MAE-166 dashboard API key rotation (High) — see security report (`docs/security/scan-report-2026-11-30.md`, S-01). Also open from the same report: MAE-167..170 (Medium).

## [3.8.0] - 2026-11-16

### Changed
- **Project memory backend is now Basic Memory; kuzu-memory becomes a legacy fallback.** kuzu-memory is discontinued (its Kùzu database engine was archived in Oct 2025), and its binary graph DBs locked accumulated decisions inside a dead format. Maestro now speaks to [Basic Memory](https://github.com/basicmachines-co/basic-memory) (`bm` CLI): memories live as plain Markdown notes in `<project>/memory/` with a local SQLite index — human-readable, git-committable, and impossible to strand in a discontinued format.
  - **Same surface, new backend**: `memory/basic_memory_client.py` implements `recall`/`enhance`/`store`/`ensure_initialized` over the `bm` CLI (JSON output, hybrid semantic search, content-hash idempotency on store). `create_memory_client()` in `open_maestro.memory` picks the backend: `MAESTRO_MEMORY_BACKEND` (`basic-memory`|`kuzu`|`none`) overrides; otherwise `bm` when installed, falling back to `kuzu-memory`; none installed → memory disabled. All call sites (REPL, orchestrator, MCP server, CLI) go through the factory and a backend-agnostic `MemoryClient` protocol, so future swaps touch one module.
  - **Notes for operators**: first recall per project downloads the local FastEmbed embedding model (~a few seconds once, cached); recall latency is ~2–4 s per turn (CLI startup) vs kuzu's milliseconds — acceptable at once-per-turn frequency, and the HTTP transport is the documented upgrade path if it ever matters. Registering a project creates `memory/` in the project root — add it to `.gitignore` if memory must stay local.

### Added
- `tests/test_basic_memory.py` (23 tests) — CLI argument shapes, JSON parsing, hash idempotency, project registration, backend auto-detection. The migration path for existing `.kuzu-memory` databases ships as `scripts/migrate_kuzu_memory.py` (see the repo).

## [3.7.7] - 2026-11-13


### Fixed
- **The delivery-routing config can no longer be silently omitted at smoke-test time.** The branch-delivery skill (3.7.0) designated `build-004` as the discovery pass that authors `docs/delivery-routing.md`, but the obligation lived in a "Relationship to other skills" paragraph — background, not checklist — and the smoke doc template had no section for it. IntelInvoiceCoding ran build-004 after 3.7.0 shipped and reasonably produced no routing config: the smoke verified reachability but never probed the code→env path, so implementation started with delivery onboarding (G6) unplanned. Two closes in the dev-env-smoke-test skill:
  - The smoke doc contract gains a **Deploy path** section: when the environment builds from git, author and cite `docs/delivery-routing.md` per the branch-delivery template and record the one-time path verification; when it is not git-backed, record that as a one-line verdict — "no routing config" is a verdict, not a default.
  - The checklist gains the matching gate: deploy path settled (routing config authored, or "not git-backed" recorded explicitly).

## [3.7.6] - 2026-11-13

### Fixed
- **Agent questions now surface as an interactive ask instead of a wall of text.** The 3.7.4/3.7.5 kickoff flow told the agent to end its turn with its questions, but the REPL then dumped the entire agent output and dropped to a bare `> ` prompt — nothing detected that the turn ended awaiting the lead, so the questions (19 at the IIC B-01 kickoff) sat buried at the bottom of the scrollback. New awaiting-input handshake:
  - **Marker file**: when a turn ends with questions, the agent (per the bundle-execution skill step 0 and the impl-000 prompt) also writes `.open-maestro/awaiting-input.yaml` as its last act — id, audience (`lead`/`client/M3`), question, recommendation, what it blocks, optional options. The human-readable list stays in the response.
  - **REPL hook**: after each turn maestro looks for a fresh marker (older markers from killed sessions are ignored) and shows `[maestro] AGENT AWAITING INPUT` with a compact recap, then collects rulings three ways — **one-by-one** (recommendation and options shown per question), **bulk paste** (`Q1: store GUID; 2: defer` — multiple questions at once), or **decline all**. A confirmation summary precedes sending; skip keeps the marker for later.
  - **Answers return through the same session**: the rulings go back as the next turn's message (each ruling restates its question; client/M3 rulings carry the `[INTERNAL — not M3-ratified]` reminder; declined questions instruct the agent to file Open rows + outbox). Synthesized ruling turns skip the repo-path clarification, and the marker is cleared only once rulings are sent.

## [3.7.5] - 2026-11-12

### Changed
- **ALL kickoff questions come to the project lead interactively — client/M3 ones included, tagged.** 3.7.4 let the agent file questions it judged "genuinely external" straight to Open register rows + outbox without stopping for the lead. That mismatches how Merven projects actually decide: the lead routinely rules provisionally on client questions (recommendation accepted as `Decided` with a not-yet-ratified marker, ratification arriving later — the standing PMS2DR pattern). Now: every kickoff question is asked directly in the agent's response, each tagged `[lead]` or `[client/M3]` with a recommendation and what it blocks; the lead rules now (provisional rulings carry the `[INTERNAL — not M3-ratified]` marker) or declines, and only declined questions become Open rows + an outbox message. decision-register skill documents the provisional-ruling lifecycle (external confirmation flips the marker without reopening the row).

## [3.7.4] - 2026-11-12

### Changed
- **Bundle kickoff questions are now asked synchronously, not filed as async documents.** Found live in IntelInvoiceCoding: the B-01 kickoff followed the old impl-000 instruction ("record each question as a decision-register row, status Open") and opened **18 Open rows (OQ-37..OQ-54)** with recommendations in a kickoff note — questions the project lead could have answered in seconds sat queued in a CSV while the build pass started around them. The instruction conflated two different audiences:
  - **Questions the project lead can answer** (contract ambiguities, permission/scope calls, UX copy, audit expectations — anything internal) are now **asked directly in the agent's response**: numbered, each with a concrete recommendation and exactly what it blocks; the agent ends its turn and waits — the lead answers in the next message, the session resumes natively, and the ruling is recorded as a `Decided` register row only after it arrives. Work a question blocks must not start until the answer lands.
  - **Questions that genuinely need an external party** (client/M3) still become Open register rows (owner named) plus an outbox message — those are async by nature.
  - Three surfaces updated: **impl-000 prompt** (sync-first questioning, no Open-row dumping), **bundle-execution skill step 0** (same split, checklist updated), **decision-register skill** ("An Open row is not a substitute for asking — ask directly when the person who can answer is in the room").

## [3.7.3] - 2026-11-11

### Fixed
- **build-005 bundled only the first product epic it found.** Found live in IntelInvoiceCoding: the prompt said "Batch **the** {epic_name} build plan", and the project carries four product epics (E1 Suggestion Experience, E2 DNA Integration Seam, E3 Customer Enablement, E4 Quality Safety Net) inside one maestro epic — the agent batched only E1's 7 stories and even named the file `build-plan-bundles-all-epics-…` for it. PMS2DR never surfaced this because one maestro epic equaled one track. Three closes:
  - **build-005 prompt now requires total-coverage scoping**: enumerate every build plan and product epic in scope first; every story of every epic lands in exactly one bundle; a bundle that spans epics names each it serves (the IIC rerun proved the right shape: 10 bundles across 19 stories, with B-06 serving E1+E2 and B-09 serving all four).
  - **bundle-execution skill**: "the whole remaining plan" is defined as every build-plan doc and product epic in scope — enumerate before grouping; bundles group by repo/stack/touch-point, not by epic.
  - **Single-doc discipline**: one bundle doc per project at the artifact target; reruns update in place (or mark superseded per the rescoping rule), never a near-identical sibling — and a filename must never claim a scope ("all-epics") the content doesn't cover.

## [3.7.2] - 2026-11-11

### Fixed
- **Pasted text was invisible at playbook input questions.** On the build-004 dev-env question, pasting a URL showed nothing until Enter — the answer was captured correctly (per `[Inputs captured]`), but the user couldn't see what they were submitting. Cause: the questions inherited the main REPL's prompt_toolkit TUI, whose paste rendering can wedge in the gap between back-to-back prompt sessions (raw-mode echo off, repaint lost). Playbook input answers are single-line by design, so they now read via plain cooked-mode `input()` — the terminal's native echo shows paste immediately, and the TUI (with its multi-line editing and history) stays on the main REPL where it belongs.

## [3.7.1] - 2026-11-11

### Fixed
- **Playbook input questions can no longer park a session invisibly.** Second occurrence in IntelInvoiceCoding (2026-11-11): the build-004 dev-env question blocked the REPL for 15+ minutes — no delegation started, no spinner, nothing in scrollback to say the session was waiting (syscall-level diagnosis: both threads idle in `kevent`, blocked on stdin). Two closes:
  - **Answers are remembered per project.** Non-blank answers to a prompt's `inputs` questions persist to `.open-maestro/prompt_inputs.yaml` and are offered as bracketed defaults on later runs (`? Dev environment [...]: ` — Enter keeps the stored value, typing replaces it). A repeated smoke test no longer re-asks what it already knows; a stored default is cleared by editing the yaml or typing a new value. The file tolerates corruption (treated as empty) and is only rewritten when an answer actually changes.
  - **A loud banner precedes every blocking question** — `[maestro] INPUT NEEDED: N question(s) for '<prompt-id>'` — so a waiting session is obvious in terminal scrollback even when the prompt-toolkit widget doesn't paint.

## [3.7.0] - 2026-11-11

### Added
- **`branch-delivery` skill** (`skills/universal/process/`) — the standing-branch delivery machinery proven on PMS2DR (D-17, dev-smoke-test.md §3.4, and the B1–B10 bundle trail), generalized so the next project inherits it instead of rediscovering it. The ephemeral env is per-project; this is the invariant mechanics:
  - **Standing-branch model** — one integration branch, same name in every impacted repo; branch naming as CI control (enumerate push/PR branch triggers before naming — PMS2DR's `merven/` prefix exists because `team-*/feature-*` triggered an unintended team-release deploy); story branches local-only, `--no-ff` merge per story after tests + prod build + review; one standing DRAFT PR per deploy repo with labels set at creation and the org's body tokens.
  - **Push → deploy → verify loop** — relay-branch SHA check (`git ls-remote` before/after every push), including the silent failure it catches: PR builds run on the merge ref, so a conflicted PR relays nothing and the env keeps serving the last good build with no visible error; weekly + on-conflict main-merge rhythm; per-repo manual-dispatch fallback awareness.
  - **Environment pointer mechanics** — GitOps values key per service, per-env; `sha` over `branch` precedence; chart-version-dependent key names (never copied from older env branches); relay keyed on the last branch segment only.
  - **Repo onboarding checklist** — the entry gate a bundle runs when it pulls a repo into delivery for the first time (push rights, trigger enumeration, standing PR, relay confirmation, values key, gate baseline, fallback availability).
  - **Final-merge protocol** — coordinated order, flag off, tag the integration head first (squash rulesets erase per-story history), never merge to `main` without explicit user approval, cleanup of orphaned relay branches.
  - **Evidence conventions** — merge SHA with tree-equality to the story head, push range, build/PR numbers, relay SHA before→after, served-artifact byte comparison.
  - **`docs/delivery-routing.md` config template** — the per-project parameters (branch name, relay pattern, values repo/env keys, labels/tokens, CI mechanism and fallback per repo) as structured config, seeded by the smoke-test deploy-path discovery.
- **Wiring**: `bundle-execution` merge discipline and the per-bundle env-check defer to the skill (relay-moved proof blocks the env-check; new-repo onboarding gates the bundle); `dev-env-smoke-test` now writes the deploy path as delivery-routing config.

## [3.6.0] - 2026-11-11

### Added
- **`dev-env-smoke-test` skill** (`skills/universal/process/`) — the build-004 smoke test was prompt-only improvisation: no procedure, no liveness bounds, and a blocking follow-up question that parked sessions read as a hang (found live in IntelInvoiceCoding, 2026-11-11: the session sat 15+ minutes at the `dev_env` input with zero delegation started). The skill supplies what the prompt could not:
  - **Target-selection rules** — remote shared dev / ephemeral per-branch URLs are preferred over local (real DB, auth broker, service networking); blank answer = a bounded discovery pass over chart values, CI/deploy configs, and `.open-maestro` history, then stop-and-report — never invent a URL.
  - **Liveness rules (the anti-hang contract)** — never leave a foreground server running; one boot attempt plus one articulated retry per service, then record BLOCKED and move on; a missing dependency (no DB, no auth broker, VPN-only endpoint) is BLOCKED with evidence and an owner-level fix, not a failed smoke test; every network check carries a 30 s timeout and records the exact command and output.
  - **The smoke doc contract** — `docs/dev-smoke-test.md` with a three-value verdict vocabulary (`PASS` / `PASS WITH WORKAROUNDS` / `BLOCKED`), a per-service table (how reached / startup steps / env var names only / health check + result / failures), a blocked-items table with owners, and stable section numbers downstream artifacts cite.
  - **build-004 prompt now delegates to the skill** for target selection, liveness rules, and the required doc sections.
- **Model registry refresh for claude-cli** (ground truth: local claude-cli 2.1.292 model list):
  - **`claude-sonnet` now resolves to `claude-sonnet-5-5`** — the vendor-retired Sonnet 4.6 was still the `smart`/`default` seat and the adversarial panel's steel-man seat.
  - **`claude-opus` shorthand now resolves to Opus 5.5.** Previously the natural `--model claude-opus` hit the legacy registry key and routed to April's Opus 4.7 while `opus` got 5.5; the legacy entry is renamed `claude-opus-4-7` (explicit pins keep working, including runtime inference).
  - **`claude-fable-5-1` registered opt-in** — the vendor's tier above Opus 5.5, no alias, so capability routing keeps Opus 5.5 (cheaper; matches Fable on most tasks per the vendor's positioning) as the default reasoning seat; request Fable explicitly via `--model claude-fable-5-1`.
  - **Fallback alias table in `config/models.py` refreshed** — `fast` no longer falls back to the 2024-era `claude-3-5-haiku-20241022` (reachable whenever capability scoring rejected all registry matches); `default`/`smart`/`sonnet` → `claude-sonnet-5-5`.

### Fixed
- **traceability-matrix skill maintenance protocol pointed at the wrong prompt** — it assigned matrix row updates to `build-004` (the dev-environment smoke test); the updating prompt is `impl-004` (three references corrected). Root cause of matrices that are "MET at milestone close and never touched again": the skill's own maintenance contract sent maintainers to the wrong prompt.
- **DEPLOY.md model line updated** (sonnet-5-5 default seat, fable-5-1 opt-in).

## [3.5.2] - 2026-11-05

### Fixed
- **The design-006 hard gate — client approval briefs can no longer precede (or contradict) the design sign-off.** Found live in IntelInvoiceCoding: the client approval brief was assembled *before* the sign-off ran and asked the client VP to ratify a design that the later sign-off returned **"Changes Required — Design freeze BLOCKED"** against (7 P0 findings, including an unmet milestone exit criterion the brief never mentioned). The brief's "all resolved" claim came from a terminal-clean register sweep — the exact blind spot the sign-off exists to cover. Four closes:
  - **`client-design-approval` skill gains a "Preconditions (hard gate)" section** — the brief is assembled only after a passing sign-off (`Signed off` / `Signed off with conditions`); otherwise stop and report, exactly like impl-000's entry gate. A terminal-clean CSV is necessary but never sufficient readiness evidence; asking the client to approve while internal findings are open is the named failure.
  - **design-006 prompt states the hard gate first** (read design-signoff.md; wrong/absent verdict → STOP and report) and the playbook row gains `after: design-005` so `/next` won't offer it before sign-off has run.
  - **blueprint-contract's design-signoff section fixes the verdict boundary** — the sign-off verdict is exactly `Signed off` / `Signed off with conditions` / `Rejected`; a blocked sign-off is `Rejected` with the required changes as its conditions list and a re-run trigger, and the client-approval vocabulary (`Approved` / `Approved with conditions` / `Changes required`) belongs to the design-006 signature block, never to this verdict.
  - **Drifts-to-reject gains "register-clean claims"** — "freeze gate green" derived from a CSV sweep is a named rejection.

## [3.5.1] - 2026-11-05

### Changed
- **client-design-approval skill rewritten to the revised reference shape** — the ActivityMonitor v4.6 brief's 2026-11-05 revision is now the normative template. The document is exactly **six numbered sections plus a reference appendix, in order**: §1 the ask (scope boundaries, specific review tasks, explicit-call list), §2 architecture in brief (legend + rendered-diagram pointer + behavioral sentences), §3 major decisions (three-column table), §4 repos impacted (Current state + nothing-merged line), §5 security and data (never omitted; every open concern ends in an explicit confirm-ask), §6 approval (boundary statement, conditions, four-field signature table with the three decision checkboxes and the scope line), then glossary + dated sources. The previous nine-section skeleton, an inference from the PDF export, is superseded.
- **Normativity rules added** after the first ad-hoc production (IntelInvoiceCoding's brief, built outside design-006, drifted into ratification-memo genre): sections are never omitted — `N/A — <reason>` in place; the three-value status vocabulary is mandatory per row with RAG permitted only as an optional rollup, never a replacement; a **common drifts to reject** block names the failure modes (memo genre, traffic-light substitution, tables-for-architecture, register dump as narrative, omitting §5, approval language beyond the scope line).
- **Two patterns from the revision encoded**: freshness attributions — any external input received after the doc's base date carries an inline `(Name (party), YYYY-MM-DD)` at the point it appears — and open items naming their register ID in the status cell (`Open, depends on M3 (DNA-D12)`).
- **design-006 prompt now enumerates the six sections by name** so the shape survives routing to any agent, not just the hinted one.

## [3.5.0] - 2026-11-04

### Added
- **Client design approval — the readable face of the freeze, now a first-class maestro artifact** (`docs/client-design-approval.md`, maestro `design-006`, gated after design-005). Generalized from the approval brief Merven assembled by hand for ActivityMonitor's blueprint v4.6 — the document an M3 architect actually reads and signs instead of the artifact stack (blueprint, sign-off evidence, feedback CSV). New `client-design-approval` skill (`skills/universal/process/`) carries the shape distilled from that real brief:
  - **The ask, instrumented** — named approver (role + person), `DRAFT, NOT APPROVED` banner, stated scope boundaries (approving the design does not approve deployment sequencing or merge PRs; companion review docs named), and a **signature block as the instrument**: Approved / Approved with conditions / Changes required, Name / Role / Date.
  - **Explicit-call list** — every decision that changed since the client last agreed (e.g. a poll interval moved 1 min → 5 min without telling M3) or was made without client input, narrated before the decision table. A client discovering a silent change in a table row instead of this list is a trust defect.
  - **Three-value decision status vocabulary with provenance** — `Agreed with M3` / `Merven proposal, needs M3 sign-off` / `Open, depends on M3 or DnA`, with date and how agreed in-cell; asks are self-locating.
  - **Sections**: inline architecture diagram with legend; major-decisions table (citing blueprint `§`); repos-impacted table with a **Current state** column (live draft-PR/env-check status) plus the "nothing is merged; this review can change the draft PRs" timing line; security-and-data prose where each open concern ends in an explicit confirm-ask; conditions of approval (sourced from the design-signoff conditions table); glossary + sources footer.
  - **Synthesized, never authoritative** — everything cites `§`/register IDs, no new decisions; version mirrors the contract under approval (may postdate the freeze via `CR-nn`) and regenerates on every contract bump; the returned record becomes register row `APPROVAL-1` and per-decision answers flow into the existing rows' Client answer columns per the decision-register skill.
- **Playbook prompt `design-006`** "Assemble the client design approval" (order 6, `default_track_only`, artifact_target `docs/client-design-approval.md`); the design-milestone default-track prompt list test updated to match.
- **Cross-references**: blueprint-contract's design-signoff section feeds its conditions table to the approval doc (only sign-off says "frozen", the approval doc says "approved"); decision-register gains the `APPROVAL-1` record rule and signed-copy archive convention.

## [3.4.0] - 2026-11-04

### Added
- **Visual-fidelity gates for UI work, ported from a live post-mortem.** A dashboard shipped that looked nothing like the approved prototype after passing every code-level gate (76 tests, two reviews, a fix pass) — no plan row, prompt, or reviewer ever named the prototype, "done" was defined at code level, and the PM's fix prompts improvised visual decisions (ActivityMonitor B-07/B-08, `docs/reviews/dashboard-visual-gap-2026-11-04.md`). Four changes close the seams:
  - **`bundle-execution` skill** — UI bundle plan rows must open with a filled **VISUAL TARGET** block (prototype path, rendered reference, prototype > template-spec > blueprint precedence for visuals, rulings list); entry gate requires mock data covering every field the prototype shows; step 1 done-criteria gains a **render gate** (local render at a fixed 1600×1200 viewport, side-by-side screenshots committed under `docs/reviews/screens/<bundle>/`, populated/empty/error states — a UI task without screenshots is not done, capture delegable to `web-qa`); step 3 fix prompts must cite the prototype region or ruling for any change to what the user sees (else a CR — no improvising visuals in fix passes); step 4 env-check gains a real-environment screenshot item with per-difference data-vs-build classification, where build differences block.
  - **`ux-template-spec` skill** — new *Prototype reconciliation* section (when a prototype exists, every spec-text-vs-prototype divergence is enumerated with a ruling or a CR before the spec is done — unlisted divergences are spec defects, the root of the 3-vs-4-tiles and Watch-Coverage-model misses) and new *Verify prescriptions against the codebase* section (every prescribed design token/palette/component greps to a definition with evidence — the spec prescribed 14 `--cs-*` tokens that exist nowhere in the codebase; prototypes' names are mapped to real equivalents, never transcribed unverified). Header must name the prototype and its rendered reference screenshots so downstream artifacts can cite them.
  - **`code-review-standards` skill** — new *Visual & Design-System Review* section that activates on screen-touching diffs: screenshot gate (no side-by-side renders → HIGH "visual claims unverifiable"), per-region PASS/FAIL/ACCEPTED-DEVIATION visual fidelity before reading code, design-system checks (undefined CSS custom properties fail even with fallbacks; shared components over native with precedent `file:line`; silent native substitution is a finding), and backend-availability flags that gate both the call and entry points, defaulting false, with the reviewer listing every endpoint × owning bundle × deployed status.
  - **`impl-000` kickoff prompt** — for screen bundles, lists every template-spec-text-vs-prototype divergence; each needs a ruling or a CR before coding, and the entry-gate check names the visual-target block and mock coverage for UI bundles.

## [3.3.0] - 2026-10-31

### Added
- **Bundle execution — batching implementation is now a first-class maestro process**, generalized from a measured 38-story project (~43 agent rounds instead of 150–230 per-story; ~10 env checks instead of ~38). New `bundle-execution` skill (`skills/universal/process/`) carries the contract: group stories by repo/stack/touch-point into bundles of ≤ ~1,500 production lines (two parallel reviewers only above that or on mixed stacks), the 5-step lean process (kickoff questions before coding → one stacked-branch build pass → one independent review → one fix-and-merge pass with re-review only on BLOCK/HIGH → one env checklist per bundle), the bundle-plan doc template, and the rescoping rule (revise the bundle doc — rework bundles, primes, pauses — never rewrite story rows). Bundle state stays out of `milestones.yaml`; the yaml remains the slow decision layer.
- **Playbook prompts:** `build-005` "Batch the build plan into bundles" (authors `docs/build-plan-bundles-{date}.md` per the skill) and `impl-000` "Bundle kickoff — questions before coding" (sorts before every build prompt; records foreseeable product questions as decision-register rows and verifies the bundle's entry gate before code). `impl-004` now works bundle-by-bundle when a bundle plan exists.

## [3.2.0] - 2026-10-25

### Added
- **maestro MCP server — out-of-band milestone progress, enforced in code.** Any MCP-capable agent (Claude Code, Kimi, …) can now record project progress through tools instead of hand-editing `milestones.yaml`: `get_state` (compact summary — per-epic statuses, current/next milestones, active blockers; cheaper than reading the yaml), `list_blockers(active_only)`, `add_blocker`, `resolve_blocker` (dated one-line resolution appended; drops off the dashboard), and `set_milestone_status` (optional dated notes line). Serve with `maestro --mcp-serve` (stdio).
- **Mutations are drift-guarded and memory-paired.** Every write goes through the new `open_maestro.milestones.mutations` service: the plan file's mtime is snapshotted at load and a save is refused if the file changed on disk in between (another maestro session or editor wrote first — re-open and retry), and the summary recompute (two-list invariant) runs on every save. Each successful mutation also stores a dated memory via the kuzu-memory CLI, so state and narrative advance together; memory failures never fail the mutation.
- **`maestro --mcp-init`** merges the maestro stdio server into a project's `.mcp.json` (the project-level config read by both Claude Code and Kimi) without touching existing server entries; prints the folder-trust reminder for Kimi.

### Changed
- **milestones-authoring skill: state-delta contract + MCP-first authoring.** New "State deltas, not narrative" section — the yaml is the decision layer (dated one-line deltas with doc pointers; narrative lives in the register CSV, `design-decisions.md`, or memory); the dashboard renders only that layer. Gate-vs-milestone rule (3.0.5) extended by a checklist item: mutations go through the MCP tools when wired, hand edits are the fallback.

## [3.1.0] - 2026-10-24

### Added
- **Optional `progress` field on milestones (0–100).** An `in_progress` or `blocked` milestone now reports its real progress instead of a flat 50%; `completed` is always 100 and `not_started`/`skipped` always 0 regardless of a stale `progress` value. Plans without the field keep the old 50% behaviour, so existing `milestones.yaml` files load unchanged.

### Changed
- **Epic completion is weighted by milestone weight**, using the same `weighted_completion()` rule as the overall rollup (non-skipped milestones, floored once; plain mean when every weight is 0). Previously the epic % was an unweighted mean, so two completed low-weight planning slots could read 100%, and epic and overall percentages disagreed. Overall completion also no longer floors per milestone before summing.
- **`client_ready` is honest.** It is true only when every non-skipped milestone is completed (and false for an empty plan); it was previously `overall >= 0`, i.e. always true.

### Fixed
- **Epic status reads "Complete" when all non-skipped milestones are completed**, so an epic can no longer show "Planning" next to a 100% bar.
- **Test suite no longer leaks review files into the repo.** `TestArtifactCriticGate` ran the artifact-critic gate from the real working directory, so every run wrote a `docs/reviews/artifact-critic-<timestamp>.md` fixture file into the checkout (several were committed with earlier releases). The class now runs each test in `tmp_path`; a full run leaves `git status` clean.

## [3.0.5] - 2026-10-24

### Changed
- **milestones-authoring skill: gate-vs-milestone steering rule.** A sign-off gate, conformance check, or external dependency with no artifacts, no completion weight, and no build work of its own is recorded as a **blocker on the milestone it gates**, not as a custom milestone — a weight-0 milestone renders as an extra phase after the standard 8 and dilutes the phase list (the dashboard has no separate gate section). Custom milestones are reserved for trackable work with real deliverables and exit criteria. New decision rule at the top of "Adding a custom milestone" plus a checklist item. Found via ActivityMonitor, where three v4.1 gates (design-freeze, dna-contract conformance, TZ-ENTITY-1 dependency) had been appended as weight-0 milestones 9–11 on the default epic.

### Fixed
- **Dashboard exports never silently omit the Active Blockers section.** Both the HTML and Markdown exporters used to drop the entire section (heading included) when `active_blockers` was empty — a dashboard that omits blockers reads as "not tracked", the one thing it must never say. Empty lists now render an explicit "No active blockers recorded." zero-state (new `.blocker-none` style, `--muted-fg` token). Found via IntelInvoiceCoding's dashboard, which showed no blocker section at all despite the project tracking them; note the published-JSON path always carried the list, so this only affected HTML/Markdown exports. New regression test `test_zero_blockers_render_explicit_section`.

## [3.0.4] - 2026-10-23

### Changed
- **GLM retired; DeepSeek V4.1 Flash takes its place everywhere.** The `glm-5-3-flash` registry entry (z.ai, ZAI_API_KEY) is removed and `deepseek-flash` inherits its `fast` alias — `resolve("fast", "openai-sdk")` now returns `deepseek-flash`. The adversarial panel's skeptic seat passes from GLM to GPT-4o mini (DeepSeek was already seated as causal-auditor), keeping four voices; fast-tier seats still never chair. GLM references across quota/availability/load-selection comments, DEPLOY.md, and 9 test files are re-pointed to DeepSeek or GPT-4o mini (739 tests green). Two historical notes intentionally keep the GLM mention as history (panel docstring, quota exclusion test).

## [3.0.3] - 2026-10-23

### Changed
- **decision-register skill: cell-discipline rule with word budgets** — `Decision / answer` ≤50 words (verdict + ≤3 compact `file:line` citations), `Context / notes` ≤25 (provenance/state only). Over-budget analysis moves to **`docs/design-decisions.md`, the default detail home** — one dated section per register ID (OQ-n/RR-n/DT rows as well as D-n ADRs), with the CSV cell carrying only `full analysis: docs/design-decisions.md#<id>`; blueprint sections, change reports, and intake docs remain alternate homes under the same pointer convention. Embedded "RESIDUAL" follow-ups must split into their own OQ-n/RR-n rows. The validation snippet gained a length audit that flags over-budget cells; the checklist carries both budgets. First live run against PMS2DR's v1.0 register flagged 115/225 prose cells — confirming the drift this rule exists to stop.

## [3.0.2] - 2026-10-23

### Added
- **Playbook prompts can declare follow-up inputs** (`inputs:` list of `name`/`question` on a prompt template). The interactive REPL asks each question when the prompt is selected or dequeued from `/next`, substitutes the answers into `{name}` tokens in the prompt text (`apply_input_answers`), and echoes a `[Inputs captured]` line. A blank answer with no `default` becomes a discover-from-repo marker so no raw token reaches the agent. First user: **build-004** asks for the dev environment (local path or preview/deployment URL) up front instead of relying on repo discovery.

### Changed
- **build-004 "Smoke-test dev environments" now targets the ephemeral per-branch/preview environment by default** instead of assuming local full-stack startup. Local remains a fallback only when every dependency (database, auth broker, cross-service endpoints) is reproducible locally; otherwise services are smoked on the preview deployment with a one-line note on why local was skipped. The prompt also now requires env-var names only (never values) and per-service health checks proving dependency reachability.

## [3.0.1] - 2026-10-22

### Fixed
- **`agent_hint: researcher` → `research` in the bundled software-consulting playbook** — the registry agent is `research`, so all 9 researcher-hinted prompts (intake-001/002/003, plan-001/002, design-001, and others) missed the registry and silently fell back to LLM routing instead of honoring the hint. New regression test asserts every bundled-playbook `agent_hint` resolves against the bundled agent registry.

## [3.0.0] - 2026-10-22

### Added
- **New registry entry: `claude-opus-5-5`** (`default_capabilities.yaml`) — Anthropic's Claude 5.5-family flagship (released 2026-09-22), registered as the `reasoning` alias for `claude-cli` with premium tier, deep reasoning, and list pricing ($4/$20 per M; `relative_cost` 6.4 vs Opus 4.7's 8.0). Verified accepted by claude-cli 2.1.292. Context/output figures are carried over from the Opus 4.7 entry pending vendor confirmation, consistent with the registry's approximate-capabilities policy.
- **Three new milestone-prompt skills** (first batch of the prompt-to-skill formalization pass):
  - `risk-register` (`skills/universal/process/risk-register/`) — canonical shape for `docs/intake/risk-register.md` (intake-003): one register table, anchored High/Medium/Low likelihood × impact, stable `RR-n` IDs shared with the blueprint-contract open-items register, and the rule that design-blocking risks must be mirrored into `milestones.yaml` under the decision-register skill's two-list invariant.
  - `epic-breakdown` (`skills/universal/process/epic-breakdown/`) — canonical shape for `docs/intake/epics.md` (intake-004): 3–6 outcome-aligned epics with `CE-n` IDs, full-stack service-coverage tables, gates carried as internal conditions cited by register ID, the four rejected split anti-patterns (per-layer, per-team, dependency-driven, gate-as-epic), and a no-re-baselining rule.
  - `execution-plan` (`skills/universal/process/execution-plan/`) — canonical method for `docs/execution-plan-{date}.md` (plan-001): two-phase verification (re-verify the intake's load-bearing claims, then confirm/correct the PRD's architectural assumptions across data sources, auth, events, deployment topology), per-assumption verdicts with re-read `file:line` evidence, a repo/service impact map driven by `CE-n`, ADR-form decision proposals handed to plan-002 as `D-n`, and a strict GO / GO WITH CONDITIONS / NO-GO verdict cited by register ID.
- **Five new milestone-prompt skills** (second batch, completing the new-skill shortlist):
  - `intake-synthesis` (`skills/universal/process/intake-synthesis/`) — canonical seven-section shape for `docs/intake/synthesis-{date}.md` (intake-001): superseded-decisions quoted verbatim, blocking questions ranked by blocking severity with an uncapped tail, question-vs-risk separation, and a rule that intake does not mint register IDs (design-001 assigns the `OQ-n`/`RR-n`/`DT-n`).
  - `reuse-assessment` (`skills/universal/architecture/reuse-assessment/`) — six-category search pattern (entry points, services, UI components, events, integration patterns, auth models) for `docs/intake/reuse-assessment.md` (intake-002), anchored Low/Medium/High LOE ratings, a five-axis contract-mismatch taxonomy, and an honesty rule ("nothing reusable" is a valid result). Claims are written checkably because plan-001 re-verifies them.
  - `ux-template-spec` (`skills/universal/web/ux-template-spec/`) — per-screen state blocks (default/loading/empty/error/validation), numbered screens (`S-n`) referenced by stories, validation messages with exact copy, flow branches as first-class paths, and column-level file/template formats for `docs/template-spec.md` (design-003).
  - `bdd-story-authoring` (`skills/universal/process/bdd-story-authoring/`) — story schema with stable per-epic IDs (`CE-n-Sm`), single-behavior Given/When/Then rules with negative and edge paths, and a bidirectional coverage audit (every FR, measurable target, and open question mapped or dispositioned with citation) for `docs/jira-stories.csv` (design-004).
  - `traceability-matrix` (`skills/universal/quality/traceability-matrix/`) — one-row-per-requirement join table for `docs/traceability-matrix.md` (build-002): story/impl/test links, a strict three-value status vocabulary, a phase-boundary maintenance protocol (build-004 updates, qa-001 reads, qa-004 reports), and bidirectional orphan checks.
- **Two skill extensions (formalize-in-place rather than new skills):**
  - `decision-register` gains an **ADR format section** (plan-002) — Nygard-style entries adapted to this project's registers: `D-n` IDs, home in `docs/design-decisions.md`, status lifecycle (`Proposed` → `Ratified` at design-005, `Superseded by D-m` with pointer), a three-gate when-to-write rule, and CSV status-vocabulary alignment. Ported from the user-level `mpm-adr` convention.
  - `security-scanning` gains a **milestone scan gate section** (impl-005) — the exact tool commands (gitleaks / semgrep / npm-audit-or-pip-audit / syft SBOM), the skip-not-fail policy for missing tools, git-tracked-secret rotation rule, severity-grouped report shape at `docs/security/scan-report-{date}.md`, and a GO / GO WITH CONDITIONS / NO-GO verdict for QA handoff.
- **New skill: `milestones-authoring`** (`skills/universal/process/milestones-authoring/`) — the missing governance for `.open-maestro/milestones.yaml` edits made outside a maestro session (maestro has no custom-milestone command, so direct YAML editing is the only path). Covers the schema cheat-sheet, the ACTIVE-only two-list invariant, the `resolved_at` resolution convention (resolved blockers stay as per-milestone history, never in the summary), custom-milestone rules (stable id, next-free `order`, `weight: 0` for gates, mandatory provenance in notes), atomic-edit discipline, a validation snippet (verified against a live 43-milestone project), and dashboard regen with publish-only-after-confirmation. Tool-agnostic: applies to maestro sessions, Claude Code sessions, and hand edits alike.

### Changed
- **`reasoning`/`opus` aliases for claude-cli now resolve to `claude-opus-5-5`** (fallback table in `config/models.py` and the registry alias both updated). Capability-aware routing therefore sends premium Claude work to the current flagship instead of April's Opus 4.7.
- **`claude-opus` (Opus 4.7) keeps its registry entry but loses the `reasoning` alias.** It remains addressable by explicit id (`--model claude-opus-4-7`) so existing pinned invocations keep working.
- **Playbook prompts `intake-003`, `intake-004`, and `plan-001` now reference their skills** (`software-consulting.yaml`), following the design-001 → blueprint-contract precedent: prompts keep their task requirements and defer format/ID discipline to the skill, so future convention changes edit one place. `research` agent preloads `risk-register` + `execution-plan`; `product-owner` preloads `epic-breakdown`.
- **Playbook prompts `intake-001`, `intake-002`, `design-003`, `design-004`, `build-002`, `plan-002`, and `impl-005` now reference their skills** (same precedent): intake-synthesis, reuse-assessment, ux-template-spec, bdd-story-authoring, traceability-matrix, decision-register (ADR section), and security-scanning (scan-gate section) respectively. Agent preloads: `research` gains `intake-synthesis`, `reuse-assessment`, `ux-template-spec`, `decision-register`, and `blueprint-contract`; `documentation` gains `bdd-story-authoring` + `traceability-matrix`; `security` gains `security-scanning`. The `research` → `blueprint-contract` preload also fixes a pre-existing dangling reference: design-001's researcher was told to "follow the blueprint-contract skill" with the skill never loaded into its prompt.
- **`design-006` retired; `design-005` absorbs the merge (Option A of the design-milestone review).** The manual "Adversarially verify all drafted design artifacts" step duplicated machinery that now runs automatically and more rigorously — the artifact-critic gate (citation/authority/net-new re-checks on every significant artifact change, MSTRO-106) and the deep-review gate (fresh-agent personas + ledger, enforced at `/complete`, MSTRO-115..123) — while being a weaker single-agent copy subject to anchoring bias. Merged `design-005` keeps only what those per-artifact gates cannot see: the cross-artifact consistency pass (joined on the `CE-n-Sm` / `S-n` / `DT-OQ-RR-n` / `D-n` ID namespaces), auth-claim tracing against real policy code, and the readiness/sign-off verdict. Sign-off conventions (checklist shape, freeze language — only design-005 may say "frozen" — and the mandatory decision-trail update) fold into the `blueprint-contract` skill as its design-signoff section. `blueprint-contract` and `risk-register` text updated to match; test expectation for the design-milestone prompt list updated.
- **Decision-register Status column is now a strict enum** (`decision-register` skill; `blueprint-contract` cross-reference updated to match): the Status cell carries exactly one of `Open` / `Decided` / `Resolved` / `Ratified` / `Accepted` / `Closed` / `Superseded` / `Withdrawn` / `Absorbed` / `Info`, with per-status definitions, a post-edit validation snippet, and a checklist item. Dates belong in `Date decided`, decider + internal-vs-client ratification in `Decided by`, follow-up/gate impact in `Context`. Motivated by a live register that drifted to 40 distinct free-text statuses across 71 rows — the vocabulary existed but had no enforcement.
- **`decision-register` two-list invariant clarified to ACTIVE blockers only.** The skill previously said the flattened per-milestone blocker set must equal `summary.active_blockers` without mentioning `resolved_at` — which would flag (or worse, "fix") projects that keep resolved blocker entries as per-milestone history, maestro's actual convention (`models.py` recomputes the summary from entries with `resolved_at` null). The invariant text, validation rule, and checklist now say active-only, and the resolution convention (set `resolved_at`, never delete) is documented.
- **Playbook `agent_hint` is now honored for selected prompts** (`interactive.py`): running a suggested playbook prompt uses its author-assigned agent directly instead of spending an LLM routing call that can drift — observed in the wild: the router (haiku) invented a nonexistent `Plan` agent for "Create phased implementation plan" (hint: `researcher`) and the keyword fallback landed on `data-engineer`. A hint naming an unknown agent still falls through to routing. `load_playbook` is now exported from `open_maestro.milestones`.
- **LLM router retries once with constrained ids** (`router.py`): an out-of-list `agent_id` (the model invents plausible names like `Plan`/`Architect`) triggers one retry with the valid ids restated as a closed choice before keyword fallback; existing fallback and hard-error behavior preserved. Two regression tests added.
- **Agent skill-preload diet across the whole fleet.** The prompt-too-large failure above (~212k tokens vs a 200k limit, ~135k of it one agent's preloaded skills) traced to systemic bloat: 24 agents declared skills that no longer exist in the bundle (silent no-ops), and several agents preloaded 20–48 skills (python-engineer 42 ≈ 171k tokens, typescript-engineer 48 ≈ 172k, data-engineer 32 ≈ 135k). Every agent file was trimmed to a role-essential set (max 13 fleet-wide, down from 48; data-engineer 32 → 7 ≈ 25k tokens); dead references removed; the seven milestone-process skills wired to `research`/`product-owner`/`documentation`/`security` by the prompt-to-skill pass were preserved; `mermaid-diagrams` re-wired under its real id after a filename-vs-id audit miss. Backup of the pre-diet agents dir at `/tmp/agents-backup-20261022.tgz`.

## [2.5.3] - 2026-10-16

### Fixed
- **Turns dying mid-run on kimi-cli's non-object JSON lines.** kimi-cli occasionally emits stream-json lines that parse as JSON but aren't message objects (bare numbers, arrays, strings). The Kimi stream printer called `msg.get("role")` without the `isinstance(msg, dict)` guard its Claude counterpart already had, so one such line raised `AttributeError: 'int' object has no attribute 'get'` inside `pump_stream`, which tore down the whole turn — after the delegated agent's answer had already streamed, with the subprocess killed by the error path and the prompt left unrecorded. Three-layer hardening: (1) the Kimi printer now falls back to raw printing for non-object JSON lines, matching Claude behavior; (2) `KimiCLIRuntime._parse_output` applies the same plain-text fallback, closing the long-standing crash documented by the strict-xfail test (marker removed); (3) `pump_stream` now contains printer exceptions per line — presentational parsing can never again abort a turn or orphan the subprocess.

## [2.5.2] - 2026-10-15

### Fixed
- **Design-006 adversarial step permanently hidden in organically-evolving projects.** The final "Adversarially verify all drafted design artifacts" step was gated on `after: design-005` (design review and sign-off), which projects like ActivityMonitor never run — their real adversarial passes happened ad hoc, satisfying neither the prompt-history check nor the `docs/design-signoff.md` artifact fallback. The step could never appear in `/next`. `after:` now accepts a list with **ANY semantics**: the gated prompt ungates once at least one listed prerequisite has effectively run (single-string `after` behavior is unchanged). design-006 now gates on `[design-001, design-002, design-003, design-004]` — it appears as soon as any artifact-producing design step has run, matching the prompt's own "whichever of them exist" wording. Still user-invoked only: nothing auto-runs.

### Changed
- **Artifact-critic passes now persist their full review to disk.** The auto artifact-critic gate (fires when a `docs/*.md` file changes by >50 lines in a turn) previously left no durable output — findings were appended to the turn text and a one-word verdict to session metadata, despite the critic agent being write-blocked by design. Each pass now writes `docs/reviews/artifact-critic-<YYYYMMDD-HHMMSS>.md` (verdict, agent, artifacts, trigger excerpt, complete critic output), the turn output points to the file (`artifact_critic_review_path` in session metadata), and a write failure degrades to a log line — the gate never crashes a turn over its own audit trail.

## [2.5.1] - 2026-10-14

### Changed
- **`blueprint-contract` skill:** the "mirror into milestones.yaml" final step becomes "propagate the decision trail" with three mandatory targets — `milestones.yaml` (both blocker lists), `docs/design-decisions.md` (dated Revision Log entry, created if absent, plus Freeze Gate Summary rows updated for every ID the contract opens/closes), and `docs/decision-register-vX.Y.csv` (created/extended per the decision-register skill). Definition-of-done checklist updated to match.
- **Playbook `design-001` prompt:** closing requirements now point at both skills by name (house precedent: design-002 → mermaid-diagrams) so the design-decisions.md revision log, freeze-gate rows, and decision-register CSV are maintained on every contract draft — closing the gap where a drafted contract left the decision trail stale.

## [2.5.0] - 2026-10-14

### Added
- **New skill: `blueprint-contract`** (`skills/universal/process/blueprint-contract/`) — canonical protocol for creating `docs/blueprint-design-and-data-contract.md` (maestro `design-001`). Encodes: draft-not-frozen framing (freezing is claimed by design-005/006, never the drafting step), the document header convention (version/date/status/supersedes/changelog), the canonical 9-section contract skeleton, citation discipline ([existing]/[net-new] anchors, mechanism-mismatch flags), the UI-value authority ladder (ratified client decision > prototype/UI code > PRD > inference), stable open-item register IDs (DT/OQ/RR) shared across all milestone artifacts, and the mandatory final step of mirroring blocking open items back into `.open-maestro/milestones.yaml`.

### Changed
- **Playbook `design-001` prompt** (`software-consulting.yaml`): "Draft a frozen data and API contract" → "Draft the data and API contract" — the document is labeled draft and frozen only by design-005 sign-off, eliminating the premature "frozen / ready for sign-off" language in drafting-step output. The UI-authority rule gains a "ratified client/stakeholder decision" tier above prototype/PRD. New closing requirements: stable register IDs (DT/OQ-n/RR-n) for every open question, and mirroring every blocking open item into `.open-maestro/milestones.yaml` before finishing.

## [2.4.1] - 2026-10-11

### Fixed
- **fix(diagrams): diagram linter no longer false-positives on gated real
  components with dotted dependency edges; add advisory for inline
  resolved/closed decision prose (disposition verbs + vX.Y stamps) in
  node/edge labels; tighten mermaid skill to forbid inline closed-decision
  prose (fixes #6).**
  - **Bug 1 — false positive fixed.** The `open-decision-attachment-edge`
    advisory (`review.diagram_lint`) now fires only for *standalone*
    open-decision/question bubbles reached by a dotted edge. A real
    architecture component that merely carries a correct inline `OPEN (R-nn)`
    tag alongside substantive component text (e.g. an export API or ingestion
    job on a legitimate dotted dependency edge) is exempt — the linter no
    longer penalizes the exact pattern the skill prescribes. The standalone vs.
    real-component call is positional: component identity must appear *before*
    the inline open marker.
  - **Bug 2 — new advisory.** A new `resolved-decision-prose-in-label`
    advisory scans both node and edge labels for resolved/closed decision
    prose — a disposition verb (RATIFIED/DECIDED/RESOLVED/CLOSED/DESCOPED/
    SUPERSEDED/DEMOTED/DROPPED/EXCLUDED/REJECTED/ACCEPTED/VERIFIED/RESEARCHED/
    DEPRECATED/REVISED) adjacent to a decision ID, or a `vX.Y` (incl. the
    `vX Y` edge-label spelling) decision stamp — and advises moving the ID +
    disposition to the Closed / decision-register tables. A bare inline
    `OPEN (id)` gate tag and UI state-chip nouns (a "Resolved" app state with
    no decision ID / stamp) are intentionally not flagged. Still advisory-only,
    still honoring `MAESTRO_DIAGRAM_LINT=off` and `docs/diagrams/*.md` scoping;
    still no node-count / label-length / header budgets.
  - **Skill.** `skills/universal/diagrams/mermaid/SKILL.md` gains a concrete
    negative example (ID + disposition in a label is wrong; node keeps only
    live text + optional inline `OPEN (id)`), a checklist line forbidding
    disposition verbs / `vX.Y` stamps in labels, and softened framing so
    closures are recorded in the tables, never carried inside node labels.

## [2.4.0] - 2026-10-11

### Changed
- **feat(diagrams): keep decisions out of mermaid graphs** — parked/resolved
  decisions in tables only, open gates as inline tags; cross-link
  decision-register skill; add advisory diagram linter for in-graph parked
  nodes and dotted open-decision attachments (fixes #4).
  - **Skill / playbook.** The user-journey blueprint diagram standard
    (`skills/universal/diagrams/mermaid/SKILL.md`) no longer bakes a PARKED
    subgraph with `:::parked` nodes into the copy-paste skeleton or checklist:
    parked/out-of-scope **and** resolved/closed decisions live in the
    companion parked/node-reference tables (and the decision-register CSV)
    only — never as graph nodes or edges. Open decisions are now inline
    `:::open` tags on the component they gate, not standalone amber nodes
    wired in with dotted attachment edges. The `design-002` playbook task
    (`milestones/playbooks/software-consulting.yaml`) is rewritten to match
    (no dashed-red parked lane). The `decision-register` skill gains a
    "Relationship to the diagram standard" cross-link: decisions belong in
    tables; the diagram only references decision IDs.
  - **Advisory diagram linter** (`review.diagram_lint`). A non-blocking
    Mermaid linter for `docs/diagrams/*.md` artifacts flags exactly two
    anti-patterns — (a) in-graph parked (`:::parked`) nodes, and (b)
    standalone open-decision nodes attached by dotted edges — and advises
    moving them to the companion tables. It mirrors the existing
    advise-don't-block gate pattern (`review.blueprint.gate_advisory`) with an
    env kill-switch (`MAESTRO_DIAGRAM_LINT=off`), and is surfaced through the
    in-progress-milestone advisory (`milestones.commands.gate_advisory`). It
    deliberately does **not** check node counts, label length, or header size
    (out of scope per #4).

## [2.3.0] - 2026-10-11

### Changed
- **Swarm reliability — fail loud when a worker can't write its declared
  artifact; ensure artifact-owning workers are writable; skip swarm fan-out
  for single-deliverable requests; post-run artifact reconciliation summary**
  (`orchestrator.swarm`, fixes #2). Interactive mode defaults chain+swarm ON,
  which let a single-file request fan out into a multi-worker swarm whose
  read-only-seeded workers silently failed to write their declared artifacts
  — burning tokens/cost while producing only a fraction of the planned files
  and still reporting success-ish output. The swarm path now:
  - **Fails loud, not silent.** A worker that declares an output artifact but
    leaves no file on disk after running is marked FAILED (not success), so
    re-seating and the degraded-run signalling treat it as a real failure and
    the run summary reflects it.
  - **Grants write to artifact owners before fan-out.** When a turn is seeded
    read-only (clone-guard / pre-implementation phase), workers that own an
    output `target_file` get the `Write`/`Edit` tools back — a worker
    responsible for producing a file can always write it, while fragment-less
    analysis workers stay read-only.
  - **Skips fan-out for single-deliverable requests.** When the decomposition
    collapses to a single output file — the task names one explicit output
    and the prompt itself names no other distinct target, or at most one
    worker declares a write target — the swarm is declined and the request
    routes to a single agent instead of fanning out. Genuine multi-target
    swarms ("update docs/a.md, docs/b.md, docs/c.md", "audit repos A/B/C")
    are unaffected. (Supersedes the MSTRO-126 fan-out-then-merge behavior for
    the pure single-output case.)
  - **Reconciles produced vs planned artifacts.** The run summary and
    metadata now list which planned output files were and were not written
    (`swarm_artifacts_planned` / `_produced` / `_missing`), so a partial run
    can never masquerade as complete.
- **Docs: single-deliverable invocation** (`docs/DEPLOY.md`). Documented the
  recommended efficient pattern for one-file tasks:
  `maestro --no-chain --no-swarm --agent <id> "...one file; do not split
  it..."`.

## [2.2.1] - 2026-10-10

### Fixed
- **Dashboard status classes consistency** (`milestone.status_class()`).
  Consolidated duplicate status-class logic and ensured consistent CSS
  class names for milestone status colors across the dashboard renderer.
- **Dashboard design tokens export** (`design_tokens()`). The dashboard
  JSON now exports shared design tokens (`_STATUS_COLOR_MAP`, color
  definitions) so remote renderers (Lovable, etc.) can inherit the
  canonical color scheme without duplication. Enables cross-platform
  dashboard consistency for the merged remote dashboard work.

## [2.2.0] - 2026-10-08

### Added
- **Mermaid diagram skill** (`mermaid-diagrams`, bundled). Agents asked to
  diagram a blueprint/design doc carry a codified procedure: narrowest
  diagram type per content, syntax-pitfall rules, validate-by-rendering
  before saving, and both output formats (`.md` with a fenced mermaid block
  plus a rendered `.png` via mermaid-cli or the Kroki fallback). Wired into
  the engineer, data-engineer, and documentation agents.
- **Playbook: Design Blueprint milestones draft a diagram, then verify**
  (`software-consulting.yaml`). New `design-002` (order 2, after the contract
  draft) produces the numbered, repo-tagged, open-question-highlighted
  blueprint diagram; the original adversarial-verification prompt returns as
  `design-006` (order 6), generalized to cross-check every milestone artifact
  (contract, diagram, UX spec, Jira stories) with a consistency pass.
- **Read-only MCP vetting for auditor seats** (`mcp.policy`). Agent-declared
  tool allowlists (e.g. the code-critic's Read/Grep/Bash) previously locked
  review seats out of semantic search entirely — 72 agent protocols reference
  the `mcp__mcp-vector-search__*` tools, and restricted seats reported them
  as "not exposed in this runtime". `_execute_agent` now unions a vetted
  read-only tool set (search/analyze/kg-query, 19 tools) into active
  allowlists when an MCP config is loaded; mutating tools (`index_project`,
  `save_report`, `review_*`, `kg_build`, …) stay excluded.
- **Persona turn-cap retry** (`deep_review`). A seat cut off by
  `error_max_turns` retries once on the same seat at 2x
  `PERSONA_MAX_TURNS` (24) instead of landing in "Errored personas" with no
  report. Bounded: one retry, production seats only.
- **Model pins imply their runtime** (`runtime_for_model`). `/model opus`
  and `--model opus` now resolve the pinned model's runtime through the
  registry (id → alias → identifier → fallback-alias table) and seat the
  turn there; previously the router picked any runtime and the alias
  resolved against the wrong backend or not at all. Vendor shorthand
  (`opus`, `sonnet`, `haiku`) added to the fallback alias table.
- **`OPEN_MAESTRO_RUNTIME` honored by the model router**. The env var
  previously only pinned `create_runtime(None)`; every router call site
  passed `runtime_type=None`, so model selection ignored it. Now it narrows
  candidates exactly like the runtime pin, with a clear error for unknown
  values.

### Fixed
- **Fidelity persona burned its turn budget on serial exploration**
  (follow-up to MSTRO-135/136, seen live as session `40f5aa61` dying at
  `maxTurns: 12` with no report). The fidelity prompt now instructs a
  budget-aware audit: extract citations first, batch independent reads in
  parallel turns, verify line-specific claims with grep/sed instead of
  whole-file reads, cap evidence-gathering at half the budget (stragglers
  become "unverified citation" nits), and always end with the RESULT line —
  a partial verdict beats a report cut off before it.
- **Documentation agent hard-depended on vector-search tools** that most
  runtimes don't expose. The protocol now gates on the tools actually
  appearing in the seat's tool list (the runtime name alone does not
  determine it) and promotes grep-based discovery to a mandatory first-class
  fallback.
- **MCP config-loading tests saw the developer machine's real
  `~/.open-maestro/mcp.json`**; `TestMCPConfigLoading` isolates `HOME` now.
- **Test-suite hermeticity and stale expectations.** `test_runtime.py`
  availability/selection tests now clear provider-specific endpoint keys
  (`ZAI_API_KEY`/`DEEPSEEK_API_KEY`/`DASHSCOPE_API_KEY`) and neutralize local
  Ollama auto-detection so they no longer leak the developer environment;
  `test_openai_sdk_tools.py` doubles emit streaming delta chunks to match the
  runtime's `stream=True` loop; `_client_for_model` now honors an
  already-configured client before the endpointless-cloud-model guard;
  milestone, interactive, pm critic-gate, and events-heartbeat tests were
  updated to the intended current behavior (expanded default plan,
  3-tuple `_resolve_suggested_prompt`, artifact-critic gate, in-place spinner
  elapsed-time refresh).

## [2.1.11] - 2026-10-06

### Added
- **`maestro --review` persists full persona reports to disk**
  (MSTRO-138). Previously only RESULT counts reached the gate ledger
  (`.open-maestro/gates/<sha>.json`) and the register was printed to
  stdout — the quoted findings (blocking confusions, citation mismatches)
  lived only in terminal scrollback, so a later `--interactive` turn could
  not act on them. Each persona report is now written to
  `.open-maestro/reviews/<doc-stem>-<sha>/<persona>.md`, and the register
  prints a `report:` path per persona. Example follow-up inside
  `--interactive`: "resolve the blocking blind-reader findings in
  `.open-maestro/reviews/.../blind-reader.md`". Write is best-effort: a
  filesystem failure logs a warning and never fails the review.

### Fixed
- **`maestro --version` reported a stale 2.1.3**. `__init__.py` carried a
  hardcoded `__version__` that was never bumped alongside pyproject.toml
  (nine releases out of date). `__version__` is now derived from the
  installed package metadata — pyproject.toml is the single source of
  truth — and the editable-install metadata was refreshed, so
  `--version` reports 2.1.11.

## [2.1.10] - 2026-10-06

### Fixed
- **Review personas never seated on low-cost reasoning models**
  (MSTRO-137). `maestro --review` kept falling back to claude-cli seats
  (errored personas returned Claude Code stream-json envelopes) even
  though `deepseek-flash` was configured, keyed, and `reasoning: deep`.
  Root cause: `_seat_persona_runtime` called `select_runtime_for_task`
  with the router's default `min_cost_level=MEDIUM`, and the registry
  marks deepseek `cost_level: low` — so it was filtered out before
  reasoning matching and the third persona degraded to a LIGHT claude
  seat. Personas are auditors, not production workloads; seating now
  passes `min_cost_level=CostLevel.LOW` so the designed rotation
  (k3 → claude-opus → deepseek-flash) actually happens. Verified live:
  with the key exported, the DEEP seat now returns
  `openai-sdk deepseek-flash` instead of raising "no available runtime".

## [2.1.9] - 2026-10-06

### Fixed
- **Persona turn budget still too tight for multi-file citation auditors**
  (MSTRO-136). The 2.1.8 bump to 4 turns wasn't enough: `quote-context`
  errored again with `error_max_turns` at `num_turns: 5` on the 56KB
  IntelInvoiceCoding contract. The persona prompts are file-pointer
  prompts, and the citation personas are multi-file auditors by design
  (fidelity's prompt instructs it to open 12+ cited repo files). Budget
  raised to `PERSONA_MAX_TURNS = 12` — covers read + citation
  verification + answer with headroom while still bounding a stuck agent.
- **Registry correction: `deepseek-flash` `tool_use: false` → `true`**.
  The 2.1.6 entry assumed V3-era "no tools on this endpoint". The
  openai-sdk runtime offers tools regardless of the registry flag (the
  flag only gates routing), and the live calibration run executed read
  tools through the DeepSeek endpoint and caught all six planted
  sentinels — impossible without real file reads. V4.1 handles function
  calling.

## [2.1.8] - 2026-10-06

### Fixed
- **Seated review personas died with `error_max_turns` on CLI seats**
  (MSTRO-135). `maestro --review` on the IntelInvoiceCoding blueprint:
  blind-reader (kimi-cli) completed, but fidelity (claude-cli) and
  quote-context errored with `stop_reason: tool_use` at `num_turns: 2`.
  Personas ran with `max_turns=1`, but the persona prompts point at the
  artifact on disk and CLI-seated agents spend a turn reading the file
  before answering — one turn cut them mid-tool-use. The DeepSeek
  calibration was immune only because that endpoint exposes no tools,
  which masked the bug until a CLI seat tried to read. New
  `PERSONA_MAX_TURNS = 4` applied to the seated paths of `deep_review`
  and `calibrate_persona`; caller-supplied factories keep `max_turns=1`
  verbatim. Regression test added.

## [2.1.7] - 2026-10-06

### Fixed
- **Calibration harness seated on the unconfigured SDK default**
  (MSTRO-134). `calibrate_persona` used `create_runtime(None)` with an
  empty `AgentConfig` when no factory was passed — the same bug class
  MSTRO-132 fixed in `deep_review` — so persona calibration silently
  targeted gpt-4o (no endpoint on most machines) and measured nothing.
  The default path now seats via `_seat_persona_runtime` (capability
  router, configured models, quota-aware); explicit `runtime_factory`
  (tests, targeted model runs like the DeepSeek seat calibration) is
  honored verbatim. Regression test added.

## [2.1.6] - 2026-10-06

### Added
- **DeepSeek V4.1 Flash joins the adversarial panel** (MSTRO-133). First
  vendor added past the original MSTRO-115 no-new-signup constraint, from
  the council seat evaluation: cheapest reasoning-capable seat available
  (~$0.004–0.01 per panel voice), a non-US-lab training corpus for real
  diversity, and the natural successor to the dead GLM balance as the
  panel's cheap voice. New `deepseek-flash` registry entry (openai-sdk,
  `https://api.deepseek.com/v1`, `DEEPSEEK_API_KEY`, reasoning deep,
  `tool_use: false` — the endpoint exposes no tools, so the router only
  seats no-tool work there; OpenRouter alternative documented in the
  entry). Fourth panel seat takes the previously unassigned
  `causal-auditor` lens. `CHAIRMAN_PREFERENCE` unchanged — DeepSeek
  becomes chairman-eligible only after a calibration run proves ranking
  stability, the same bar GLM failed. GLM seat retained (swap decision
  deferred until the ZAI balance decision).

## [2.1.5] - 2026-10-06

### Fixed
- **Deep-review personas seated on the unconfigured SDK default**
  (MSTRO-132). `maestro --review <doc>` and the v2.1.0 auto deep-review
  created persona runtimes via `create_runtime(None)` with an empty
  `AgentConfig`; auto-detect lands on openai-sdk, whose SDK default is
  gpt-4o — a model with no configured endpoint on most machines. Every
  persona errored and the gate FAILed spuriously ("not run on this
  version" for all five ledger profiles). Now `_seat_persona_runtime`
  seats each persona through the capability router
  (`select_runtime_for_task`) on configured models only, preferring a
  DEEP-reasoning profile (hard bar — weak fast models are excluded) and
  degrading to LIGHT when no deep model is configured. Personas rotate
  across configured model families (models already used this pass are
  excluded, reusing when only one qualifies); session-quota-exhausted
  models are skipped, and a run that returns a `quota_exhausted` error
  marks the model on the session circuit and re-seats once on the next
  capable model. Caller-supplied `runtime_factory` (tests, calibration)
  is honored verbatim. 5 regression tests added.

## [2.1.4] - 2026-10-06

### Fixed
- **Review gates silently no-op outside git repos** (MSTRO-127). All
  change-detection behind the gates was git-based (`_detect_changes`,
  `_untracked_blueprint_files`, `_is_new_file`, `_version_marker_changed`),
  so in a project that is not a git repository the artifact-critic gate
  (9.6), the auto deep-review (2.1.0), and the `/complete` ledger checks
  never fired — e.g. `IntelInvoiceCoding` shipped its blueprint with zero
  adversarial review. Now: at turn start the pm captures an mtime/size/
  content snapshot of gate-relevant files (code + markdown; VCS, dependency,
  build dirs, and `.open-maestro` state excluded) — a cheap no-op inside a
  git repo — and outside one `_detect_changes` diffs against that baseline
  (difflib added-line counts) instead of `git diff`. Blueprint "new
  artifact" detection falls back to files absent from the snapshot, so
  pre-existing docs are treated as edits, not new artifacts. The first turn
  seeds the baseline and never reviews pre-existing files. 9 regression
  tests added.

## [2.1.3] - 2026-10-01

### Fixed
- **Swarm planner overrides explicit file-output instructions**
  (MSTRO-126). Session b3591e11: the task said "Write the output to
  `docs/blueprint-design-and-data-contract.md`" but the planner invented a
  `docs/_contract/` fragment layout, so the milestone's required artifact
  was never produced. New rule: the planner keeps full freedom to design
  its own layout (fragments, working folders) for everything else, but an
  explicit output designation is binding — `detect_explicit_output()`
  finds it in the current task text, and `_ensure_explicit_output()`
  appends a final **merge worker** (writer-role agent, target = the exact
  path) whenever no worker already targets it. Deterministic guarantee,
  not planner-LLM compliance; the planner system prompt carries the same
  rule so the merge worker is usually planned natively. Nested-git-repo
  and absolute/URL targets are excluded. 4 regression tests added.

## [2.1.2] - 2026-10-01

### Fixed
- **Swarm resilience** (MSTRO-125), from forensics on session b3591e11
  ($9.99, 2 of 5 workers alive, no usable deliverable, recorded as
  success):
  - **Failed worker slices are re-seated once.** After the fan-out, each
    worker that errored is re-run on a fresh seat; `_run_agent` marks
    quota-exhausted models as workers fail, so the retry lands on the
    next capable model instead of the dead one (the GLM-429 scenario).
    Previously a failed worker's slice silently evaporated and only the
    end-of-run consistency pass noticed.
  - **Partial failure is no longer silent.** The digest now leads with a
    "SWARM DEGRADED" / "CONSISTENCY CHECK DID NOT PASS" banner when any
    worker failed or the consistency pass reported inconsistency, and the
    result metadata records `swarm_degraded`, `swarm_failed_workers`, and
    `swarm_consistency` — so session records and dashboards show the run
    as degraded instead of complete.
  - **Quota signals propagate on partial failure.** Previously
    `quota_exhausted` metadata only surfaced when the entire swarm died;
    now any failing worker's quota signal reaches `pm.handle`'s fallback
    loop. (Worker seating already excluded quota-exhausted models via
    `chain._run_agent`; the gap was recovery, not seating.)
  3 regression tests added.

## [2.1.1] - 2026-10-01

### Fixed
- **Swarm worker anchored on a maestro-internal epic name and drafted a
  contract for the milestone-tracking tooling itself** (MSTRO-124).
  Session b3591e11 (`$9.99`, no usable deliverable): the DTO worker read
  "Project Process epic" (the `default` epic's name in
  `.open-maestro/milestones.yaml`) as the subject matter and produced
  Pydantic DTOs for the tracking machinery, while a sibling worker
  correctly scoped to the actual product — the consistency check caught
  the divergence. `format_prompt_context()` now opens the milestone block
  with a note that epic/milestone names are delivery-process labels
  (workflow stage), not the subject of the task.

## [2.1.0] - 2026-10-01

### Added
- **Auto-invoked deep review for milestone-significant blueprint changes**
  (MSTRO-123). `deep_review` (the 3-persona adversarial audit with
  `GateLedger` recording) previously only ran via explicit
  `maestro --review <doc>` or the `/complete` gate, making it easy to
  forget — the v3.0 blueprint passed the cheap per-turn artifact-critic
  pass while a manual review found 15 issues (13 accepted). The PM turn
  pipeline now runs it automatically (stage 9.7, after the artifact-critic
  tripwire) when a changed artifact matches the blueprint patterns and ANY
  trigger holds:
  - **new artifact** (`git ls-files` detects untracked files that
    `git diff` misses), or
  - **volume**: >= 150 changed lines (`MAESTRO_DEEP_REVIEW_MIN_LINES`), or
  - **version-marker change** (`vN.N` / `Version:` / `supersedes`) in the
    first 50 lines of the document.
  Suppressed when `MAESTRO_DEEP_REVIEW=off`, when no in-progress milestone
  owns blueprint artifacts, or when the ledger already holds a passing
  audit for the artifact's current bytes. The persona register summary is
  appended to the turn result and per-doc verdicts recorded in metadata;
  review failures degrade to a note and never fail the turn. The
  `/complete` ledger gate remains the enforcement point. 7 regression
  tests added.

## [2.0.2] - 2026-10-01

### Fixed
- **Panel chairman synthesis failed permanently on transient runtime errors**
  (`review.panel`, MSTRO-122). Observed live: claude-cli returned
  "API Error: Connection closed mid-response" as result text (without
  `is_error`), which `_run_seat` could not catch, so the panel ended with
  no aggregate verdict — a second degradation on top of any unreachable
  seat. The chairman stage now: (1) treats `API Error…`-prefixed result
  text as a failure, (2) retries each chairman candidate up to
  `CHAIRMAN_ATTEMPTS` (2) with linear backoff, and (3) falls back to the
  next preference-ordered seat (never GLM) before recording an error.
  Three regression tests added.

## [2.0.1] - 2026-09-29

### Fixed
- **Interactive prompt never reappearing after a long-running task**
  (`maestro --interactive`). The Esc-cancel keyboard listener was an
  `asyncio.to_thread` coroutine "cancelled" with `task.cancel()`, which
  does not stop the thread — it only noticed completion via a `task.done()`
  poll (up to 0.2 s late) and then restored termios with `TCSADRAIN`,
  blocking behind the large output drain a long task leaves pending. The
  restore-to-cooked-mode landed inside the *next* prompt_toolkit session's
  raw-mode setup, so the `> ` prompt never painted until the user pressed a
  key to force a repaint. Fixed with a deterministic `threading.Event`
  stop, a named daemon thread, a real `join` before returning to the prompt
  loop, and `TCSANOW` for the restore. Regression test added
  (`tests/test_interrupt_thread.py`).

## [2.0.0] - 2026-09-29

Major release: the adversarial review layer turns maestro from a
single-reviewer pipeline (critic gate) into a disciplined multi-reviewer
system with measured, machine-enforced quality gates.

### Added
- **Adversarial review package** (`open_maestro.review`, MSTRO-115..120).
  Evaluation of the existing critic gate vs. the skill-share review
  discipline vs. karpathy/llm-council concluded: adopt the skill-share
  core, keep the critic gate as the per-turn tripwire, skip llm-council as
  a dependency (only its anonymized cross-ranking was cherry-picked).
  - `review.personas` (MSTRO-116): the 7 fresh-agent audit prompts
    (blind-reader, fidelity, quote-context, noise, delta, reader-roles,
    comment-audit), model-agnostic with `$placeholder` substitution and a
    mandatory machine-parseable `RESULT k=v` line per persona.
  - `review.gate` (MSTRO-117): RESULT-line parser, numeric THRESHOLDS per
    persona, append-only audit ledger keyed to the artifact's sha256 (any
    edit stales every record), and the carry/delta mechanism — full
    re-audits never converge, so after a round the delta persona checks
    only changed lines and clean records carry to the fixed version.
  - `review.panel` (MSTRO-118): multi-model adversarial panel seated with
    the 3 existing model families (Kimi k3 / GLM-5.3-Flash / Claude), one
    attack lens per seat (Falsifier / Practitioner skeptic / Steel-Man).
    Claims are routed E/Q/W/J before the panel — only Judgment questions
    go to models; Executable/Queryable/Web claims are returned for tool
    verification. Cross-ranking is anonymized; reviewer scoring discards
    zero-finding voices (never counted as approval); errored/silent seats
    are recorded as unreachable — silence is not consent. The chairman is
    never GLM; GLM balance exhaustion degrades to the remaining voices.
  - `review.blueprint` (MSTRO-119): deep review of design artifacts
    (`docs/blueprint*`, `*contract*`, `*spec*`) with the admission bar
    (a finding enters the register only with a failure scenario or a
    security/tenant-isolation/audit/irreversibility marker) and the
    "resolve, don't list" resolution pack for round 2+. Wired into the
    milestone exit: `/complete` on a milestone owning blueprint artifacts
    refuses while the review gate is unpassed (`--force` overrides), and
    `/next` shows a non-blocking advisory. New CLI command:
    `maestro --review <doc.md>` runs the gating personas and exits
    non-zero unless every gate passes on the current bytes.
  - `review.calibrate` (MSTRO-120): calibration harness that plants 6
    sentinel-marked defect classes (count-framing, invented-detail,
    overstatement, contradiction, status-flip, wrong-section-ref) into a
    copy of a real artifact and scores per-persona recall deterministically.
    CLI: `python -m open_maestro.review.calibrate <doc> --persona fidelity`.
    A missed defect class requires a prompt change or a code check.

## [1.22.5] - 2026-09-29

### Fixed
- **Direct-action prompts bypass chain/swarm decomposition** (MSTRO-114).
  Tasks like "post these comments to Linear via `mcp__linear__save_comment`"
  were being scattered by the chain planner into recall/verification steps
  (memory-manager, research, product-owner) that never executed the action —
  four attempts produced zero `save_comment` calls. A new
  `is_direct_action()` classifier in `orchestrator/chain.py` detects prompts
  that name an explicit MCP tool, or combine an imperative mutation verb
  (post, create, update, file, close, push, ...) with an external system
  (Linear, Jira, Confluence, ...). Such prompts now go straight to the
  router-selected agent as a single-step run, bypassing both the swarm and
  chain planners; `ChainPlanner.plan()` keeps the same gate as
  defense-in-depth for other entry points, and the planner system prompt now
  forbids adding unrequested recall/verification steps to direct actions.

## [1.22.4] - 2026-09-29

### Fixed
- **Explicit turn-to-turn handoff for execution-style follow-ups**
  (MSTRO-113). Native session resume carries the prior conversation, but in
  a long resumed thread the model can lose anchoring: a follow-up like "ok,
  proceed with the recommended next steps" produced adjacent planning work
  instead of executing the stated recommendations. Each persisted session
  record now keeps the tail of the turn's final text (`last_output`, capped
  at 6k chars), and when a short follow-up matches execution intent
  ("proceed", "continue", "go ahead", "next steps", …) the previous turn's
  Recommendations/Next-steps section (or tail, capped at 4k chars) is
  injected into the prompt as `[Previous turn's output — act on this]`.
  The handoff excerpt is also restored on maestro restart alongside the
  session id, so it works across restarts, not just within one process.

## [1.22.3] - 2026-09-29

### Fixed
- **MCP tool names are no longer stripped from Claude CLI tool flags**
  (follow-up to the Linear posting incident). `_filter_claude_tool_names`
  dropped every name that is not a built-in Claude tool, so `mcp__*` entries
  could never reach `--allowedTools`/`--disallowedTools`. `mcp__`-prefixed
  names and per-server patterns (`mcp__linear__*`) now pass through, and
  when maestro itself passes MCP servers to the runtime, an agent-level
  allowlist is automatically widened with one `mcp__<server>__*` pattern per
  server so user-configured MCP servers are not silently locked out.  Note:
  Claude Code itself does not load MCP servers in `-p` print mode before
  v2.1.221 (anthropics/claude-code#38987), so MCP through the claude-cli
  runtime also requires a Claude Code upgrade; the kimi-cli runtime loads
  MCP in prompt mode today.

## [1.22.2] - 2026-09-29

### Fixed
- **Interactive sessions now survive maestro restarts** (MSTRO-111). The
  backend session id lived only in memory, so restarting `maestro
  --interactive` between turns silently dropped continuity — a follow-up
  like "proceed from the last session" started a fresh backend session with
  no transcript (a generated 39-comment Linear manifest was lost this way:
  the posting turn had no comments in context and no tools connected, and
  nothing reached Linear). On startup, interactive mode now restores the
  most recent *project-scoped* session record (`.open-maestro/sessions`)
  into state and prints a "Resuming session <id> (/reset to start fresh)"
  line; the first turn then natively resumes the backend session
  (`claude --resume` / `kimi -r`). The user-level session dir is
  deliberately excluded so a session from a different project is never
  resumed by mistake.

## [1.22.1] - 2026-09-29

### Fixed
- **Repo clarification no longer fires for document URLs or noun usages of
  action verbs** (MSTRO-110). A prompt comparing a local blueprint against
  an "adversarial review" and linking a Linear document previously triggered
  "Which repository should I analyze?" for two independent reasons: any URL
  (including Linear/Google Docs links) was treated as a git remote, and the
  action-verb matcher substring-matched "review" inside the noun phrase
  "adversarial review". Remote URL extraction now keeps only URLs that look
  like git remotes (`.git` suffix, known forge hosts, or `git@` scp-style),
  and the repo-analysis gate requires an action verb to co-occur with code
  context or an explicit path/URL — a bare verb no longer triggers the
  question. Verb matching also uses word boundaries so derived words like
  "reviewer" don't trip it.

## [1.22.0] - 2026-09-29

### Fixed
- **Swarm heuristic planner no longer writes into code repos from stale
  history tokens.** In interactive mode the prompt carries the full
  transcript ("Conversation so far: … Current task: …"), and the heuristic
  swarm planner's target extraction scanned all of it — a stale, hallucinated
  `DefaultRole_SystemAdministrator.js` token from an earlier turn became a
  write target during two doc-only tasks, and workers appended permission
  rows to `DefaultRole_*.json` inside a cloned repo. Target extraction now
  considers only the current task (`_current_task_text`), and heuristic write
  targets are validated: existing paths inside nested git repositories are
  rejected, and non-existent paths are only allowed under artifact dirs
  (`docs/`, `requirements/`, `prd/`, `tests/`, `scripts/`, `specs/`).
  (MSTRO-109)

### Added
- **Read-only guardrails for pre-dev phases.** Playbook prompts support
  `read_only: true` (tagged on intake-001/002/003, plan-001, design-002);
  the mutating-tool set (Write/Edit/Bash/…) is merged into `blocked_tools`,
  hard-enforced on openai-sdk/claude-sdk/ACP and system-prompt-enforced on
  kimi-cli. Independently, a clone guard snapshots nested git-repo clones
  under the project before each turn and auto-reverts tracked modifications
  (`git checkout -- .`) after the turn while the current milestone is a
  pre-implementation phase (intake through build-planning; active by default
  when no plan exists). Untracked files are never touched. Disable with
  `MAESTRO_CLONE_GUARD=off`. (MSTRO-109)

## [1.21.3] - 2026-09-27

### Fixed
- **Typed prompt text was bold but still white in interactive mode.** The
  session style set only `bold`; it now applies `bold ansiyellow` (or
  `MAESTRO_PROMPT_COLOR`) so typed input matches the amber `>` label. (MSTRO-108)

## [1.21.2] - 2026-09-27

### Fixed
- **Interactive mode crashed on startup with `AttributeError: 'str' object has
  no attribute 'invalidation_hash'`.** The 1.21.1 prompt styling passed
  `style="bold"` as a raw string to prompt_toolkit's `PromptSession`, which
  requires a `Style` instance; the first render crashed. Now wraps the style
  as `Style([("", "bold")])`. Verified in a real PTY: no traceback, and the
  `>` label renders as bold amber (`\x1b[0;33;1m`). (MSTRO-108)

## [1.21.1] - 2026-09-27

### Added
- **User prompts render bold and colored in interactive mode.** Typed input
  and queued `/next` prompt echoes now render as bold amber `> ...` (the same
  visual treatment kimi-cli gives user messages), making your prompts easy to
  spot when scrolling back through session history. The `─── Turn N ───`
  separator renders dim so prompts stand out further. Styling is applied via
  prompt_toolkit and is skipped when stdout is not a TTY or `NO_COLOR` is
  set; `MAESTRO_PROMPT_COLOR` overrides the color (e.g. `ansigreen`).
  (MSTRO-108)

## [1.21.0] - 2026-09-26

### Added
- **Dossier open-items are injected into every prompt.** Open/pending items
  from `docs/**dossier*.md` and `docs/**decision*.md` files (bullets or
  headings containing open/pending/TBD/unresolved/needs-decision, checked
  items excluded) are surfaced to the agent as an `## Open items from
  dossier` block, capped at ~2k chars. Previously a drafted contract could
  claim "none of the gates changes frozen structure" while the project's
  dossier had open items that do — the agent never saw them. (MSTRO-104)
- **Adversarial self-review prompt gated on its prerequisite.** New
  `design-002` — "Adversarially verify the drafted contract" — extracts every
  file:line citation from the produced contract, re-reads each against the
  repo, checks UI-facing values against the highest-authority source, exposes
  net-new elements presented as existing patterns, and outputs P0/P1/P2
  findings to `docs/adversarial-review.md`. Prompts support a new optional
  `after: <prompt-id>` field: the prompt only appears once its prerequisite
  has a run record in `.open-maestro/prompt_history.yaml` or its artifact
  exists on disk. Existing design-002/003/004 renumbered to 003/004/005.
  (MSTRO-105)
- **Artifact-critic gate for design documents.** After a run that creates or
  modifies a `docs/**.md` artifact larger than 50 changed lines, the
  code-critic agent adversarially verifies it (citation re-checks,
  highest-authority source check, net-new exposure) and returns
  `## Verdict: APPROVE/WARN/BLOCK`, mirroring the existing code-critic gate.
  Disable with `MAESTRO_ARTIFACT_CRITIC=off`; threshold override via
  `MAESTRO_ARTIFACT_MIN_LINES`. (MSTRO-106)

### Changed
- **design-001 now requires verified citations and honest anchors.** The
  "Draft data and API contract" prompt requires re-reading every cited
  file:line to confirm it proves its claim, recording the commit SHA of each
  repo checked, labeling each element `[existing]` or `[net-new]`, flagging
  mechanism mismatches (e.g., a MongoDB pattern cited for a SQL Server
  feature), and taking UI-facing values from the highest-authority source
  (prototype bundle beats PRD). Motivated by a human adversarial review that
  found 13 defects in a contract drafted without these checks. (MSTRO-103)
- `pyproject.toml` version aligned with the released version (was stale at
  1.15.5; built wheels misreported their version).

## [1.20.6] - 2026-09-25

### Fixed
- **Single-agent turns are guarded against read-only-worker role-play.** On a
  single-agent design turn, the model recalled prior swarm worker outputs
  ("read-only task, as assigned … handing off to the lead agent") and
  replayed that role: it analyzed, wrote nothing, and handed off to a lead
  that does not exist in a non-swarm run — the artifact was silently lost.
  Two guardrails now apply: (1) single-agent runs (interactive and CLI) get a
  sole-agent directive appended at the pm layer — "you are the only agent,
  there is no lead, write every artifact yourself" — while chain/swarm runs
  are unchanged; (2) interactive turns whose result matches a no-write
  handoff pattern but whose prompt's `artifact_target` file was never
  created print a warning naming the file and the recovery reply, instead of
  silently accepting the turn. (MSTRO-101)

## [1.20.5] - 2026-09-25

### Changed
- **Work epics scaffold with Intake & Discovery and Execution Planning
  skipped.** These are project-wide phases executed once on the default
  track, but every work epic used to get full copies that showed up as
  phantom in-progress milestones in `/previous`, diluted completion math, and
  had to be closed by hand on every project. New work epics scaffold both
  phases as `SKIPPED` with a note carrying the reactivation command
  (`/track <epic-id>/<milestone-id> in_progress`); `SKIPPED` is already
  excluded from `Epic.completion()` and from `/next`/`/previous` candidates.
  The slot remains in the schema so an epic with genuine epic-level work
  (e.g. the R-01 external-dependency pattern) can reactivate it as the
  parking spot for epic-specific gates. Default track and single-track
  projects are unaffected. Convention documented in
  `docs/milestone-guided-experience-design.md` §3.2. (MSTRO-100)

## [1.20.4] - 2026-09-25

### Added
- **`default_track_only` playbook prompt flag.** Prompts whose artifacts are
  project-wide can now be tagged `default_track_only: true` in a playbook;
  `get_prompts_for_milestone` omits them whenever a concrete non-default
  `epic_id` is requested. Since `/next`, `/previous`, `/prompts`, and
  interactive prompt selection all flow through that one function, flagged
  prompts no longer appear under work-epic tracks anywhere. `epic_id=None`
  (no track context) keeps every prompt.

### Fixed
- **Work-epic runs no longer clobber project-wide design artifacts.** The
  five prompts with fixed project-level artifact targets are now tagged in
  the software-consulting playbook (v1.4.0): plan-002 (`design-decisions.md`),
  design-001 (`blueprint-design-and-data-contract.md`), design-002
  (`template-spec.md`), design-003 (`jira-stories.csv`), and design-004
  (`design-signoff.md`). Previously, running e.g. design-blueprint under a
  work epic would overwrite the default track's ratified output with
  epic-scoped content. Per-epic design needs continue to be satisfied by
  reference (notes pointing at default-track artifacts). (MSTRO-99)

## [1.20.3] - 2026-09-23

### Added
- **intake-004: outcome-aligned epic breakdown prompt.** The software-consulting
  playbook now has an explicit Intake & Discovery prompt
  (`artifact_target: docs/intake/epics.md`) that instructs the agent to
  consolidate PRD scope bullets into 3-6 outcome-aligned epics (CE-1, CE-2,
  ...) rather than the old mechanical one-bullet-one-epic derivation, which
  produced component-sliced epics (E1-E8) with no outcome ownership and heavy
  cross-epic dependencies. The auto-generated fallback remains only for when
  the doc is missing. Playbook version bumped to 1.3.0.

### Fixed
- **Epic parser accepts consolidated `CE-n` numbering.** `_parse_epics` now
  recognizes `CE-1`/`CE1` prefixes (with or without dash, any case) in both
  headings and table rows, accepts h2-h6 headings, and builds work epic ids
  from the lowercase prefix (`ce1-data-foundation`), so revised
  consolidated-epic docs scaffold correctly. E-prefixed behavior unchanged.
  (MSTRO-98)

## [1.20.2] - 2026-09-22

### Fixed
- **Interactive turns no longer duplicate the conversation on native session
  resume.** When a turn resumes a backend session (e.g. `kimi -r <id>`), the
  model already holds the full conversation natively, but Maestro was also
  injecting the entire "Conversation so far" transcript as the new message —
  doubling a long session and degrading the model's anchoring on the most
  recent turns (symptom: a follow-up turn re-scanning files for context that
  was in its own prior output). Turns that natively resume a healthy
  same-runtime session now send a current-task-only prompt; the transcript
  remains the continuity mechanism for fresh sessions and when kimi resume is
  known-broken.
- **`state.session_runtime` records the actual post-fallback runtime.** It
  previously stored the turn's pre-fallback runtime, so after a quota-fallback
  swap (e.g. glm → kimi) the next turn's resume check compared against the
  wrong runtime and could resume a session the selected runtime never owned.
- **Debug visibility for prompt assembly.** Interactive turns log the
  assembled prompt size, injected history turns, and resume flag at debug
  level, so future continuity issues can be diagnosed from a debug log
  instead of guesswork.

## [1.20.1] - 2026-09-22

### Fixed
- **Quota fallback now works inside chain and swarm runs.** A quota failure
  in a chain step or swarm worker previously dead-ended the turn: the
  aggregated result rebuilt its metadata from scratch, dropping the
  `quota_exhausted` tag before `pm.handle` could react. Both `_synthesize`
  implementations now propagate the tag from a failing step/worker, so the
  pm-level retry loop (re-select the cheapest capable model with exhausted
  ones excluded, up to 3 fallbacks) engages for multi-agent runs too.
- **Chain/swarm workers remember quota failures mid-run.** `_run_agent`
  marks the session circuit as soon as a step fails on quota and excludes
  circuit-marked models from per-worker selection, so parallel workers that
  have not picked a model yet avoid the dead one instead of failing in
  sequence.
- **Deterministic `--allowedTools` for claude-cli.** The tool list was
  filtered through a `set`, so the CLI argument's tool order changed with
  hash randomization on every process. The filter now preserves the
  caller's order (and `test_allowed_tools_and_blocked_tools` is stable
  instead of failing ~3 runs in 4).

## [1.20.0] - 2026-09-20

### Added
- **Graceful degradation when a model's quota is exhausted.** When a
  provider error means "this credential/model is out of service" (HTTP
  401/403/402, or a balance/quota/credit message in the error body), the
  openai-sdk runtime tags the result with `quota_exhausted` metadata instead
  of dead-ending the turn. `pm.handle` then marks the model on a
  session-scoped circuit breaker, emits a `model.quota_exhausted` event
  (rendered in interactive mode as
  `⚠ '<model>' quota exhausted (<reason>) — falling back to '<fallback>'`),
  and re-runs the task with the next capable model — up to 3 fallbacks per
  turn. Selection layers (`CapabilityRegistry.match`,
  `ModelResolver.select_for_task`, `select_runtime_for_task`) accept an
  `exclude` set, and interactive per-turn selection also skips
  circuit-marked models, so subsequent turns don't pick the dead model
  again. Transient errors (stream read failures) and plain rate limits keep
  their existing retry behavior; context-overflow errors are unaffected.
- **Optional deterministic fallback chain.** Users who want a fixed
  secondary model can set `routing.fallback_order:` (a list of model ids or
  runtime identifiers) in `~/.open-maestro/capabilities.yaml`. When the
  failed model appears in the chain, the next available, capable entry is
  used; otherwise fallback stays fully automatic (cheapest capable model
  with exhausted ones excluded). If nothing can take the task, the result
  carries a warning explaining the exhausted quota and suggesting `/model`.

## [1.19.0] - 2026-09-20

### Added
- **Source-load routing: model/runtime selection now weighs the number of
  artifacts and sources a task touches, not just prompt keywords.** A task
  like "check the artifacts for consistency" carries no deep-reasoning
  keyword, so its profile stayed LIGHT and GLM-5.3-Flash won on cost — then
  died mid-stream 11 minutes in because the task actually spanned 5
  milestone artifacts, 5 repos, and 33 recalled memories. The new
  `orchestrator/load.py` measures artifact paths (prompt references ∪
  current-milestone artifacts from `milestones.yaml`), git repos under the
  project, and recalled memory count, and raises the task profile
  accordingly: MEDIUM (≥3 artifacts or ≥2 repos) bumps the context estimate
  to 64k; HIGH (≥6 artifacts, ≥3 artifacts + ≥2 repos, or ≥25 memories)
  bumps it to 128k and requires DEEP reasoning — the hard bar that excludes
  light-reasoning cheap models. Applied at both decision points: per-turn
  runtime selection in interactive mode, and inside `pm.handle` after
  memory recall (so one-shot runs and chain/swarm workers inherit it).
  A `source.load` event and a `/plan` profile line make the decision
  visible. Thresholds are user-editable via `routing.load_thresholds:` in
  `~/.open-maestro/capabilities.yaml`.

## [1.18.2] - 2026-09-20

### Fixed
- **The interactive "Thinking" spinner scrolled instead of redrawing in
  place.** `ProgressIndicator` padded every frame to a hardcoded 80 columns
  with spaces. On any terminal narrower than 80 columns each frame wrapped
  onto a second line, `\r` could no longer reach the frame's start, and
  every subsequent frame pushed a new line into the scrollback. Rendering
  now erases the line with ANSI `\x1b[2K` (no padding), caps the message at
  the actual terminal width, and truncates with an ellipsis otherwise.
  Verified under a 60-column PTY: 10 frames rendered, zero newlines.

## [1.18.1] - 2026-09-20

### Fixed
- **Interactive prompt now supports real multi-line editing, par with
  claude-cli/kimi-cli.** The TUI input was a single-line buffer with an
  unreliable Alt+Enter binding: Option+Enter did not insert newlines and
  arrow keys could not traverse multi-line drafts or recall history across
  sessions. The input is now a multi-line prompt_toolkit buffer:
  - **Enter submits; Ctrl+J or Option/Alt+Enter inserts a newline**
    (Option+Enter works in iTerm2, VS Code, and Ghostty, which send
    Esc+Enter; Terminal.app needs "Use Option as Meta key" enabled).
  - **Up/Down move the cursor within a multi-line draft** and fall back to
    history navigation at the first/last line.
  - **History persists across sessions** via prompt_toolkit FileHistory on
    `~/.open-maestro/interactive_history` — previously the TUI path used an
    in-memory history, so arrows only saw the current session.
  - **Ctrl+C cancels the current input.** The old lone-Escape cancel was
    removed: with an Escape-prefixed sequence registered it fired only
    after a multi-second timeout and swallowed the next typed character.
  - GNU readline history save is now skipped in TTY mode so it can no
    longer truncate the prompt_toolkit history file at exit.
  Verified end-to-end with PTY keystroke tests against the installed CLI.

## [1.18.0] - 2026-09-20

### Added
- **`/status` (alias `/where`) interactive command: a deterministic "where did
  we leave off" summary with no LLM call.** Previously the only way to answer
  that question was a natural-language prompt routed through agent selection,
  memory recall, and inference — observed costing ~290k tokens for a one-line
  answer. The command now renders directly from disk: milestone progress with
  current/next milestone and active blockers (from `milestones.yaml`), the
  last 5 sessions with prompt summary, agent, and model (from the session
  store), and the mission excerpt from `.open-maestro/resume-log.md` when a
  context-pressure handoff exists. Tracked as MSTRO-97.

## [1.17.6] - 2026-09-20

### Fixed
- **A critical context threshold discarded the user's answer.** When the
  cumulative session token count crossed the budget's critical threshold
  (default 90% of 200k), `pm.handle` replaced the turn's result text with the
  context-pressure resume log — a scaffold with literal "(Populate this
  section...)" instructions — so a simple question like "where did we leave
  off?" returned a meaningless template instead of the answer. The answer is
  now kept; the resume log (with the answer embedded under key findings) is
  written to `.open-maestro/resume-log.md`, and a short critical-budget
  warning is appended to the response.

## [1.17.5] - 2026-09-17

### Fixed
- **Chain mode was silently OFF in every interactive session, making the swarm
  unreachable.** The help text said "default: on", but interactive state was
  built with `getattr(args, "chain", True)` — and argparse's `store_true`
  default of `False` is a real attribute, so the `getattr` fallback never
  fired. With chain off, `pm.handle` never entered the decomposition block
  and `/plan` always showed the single-agent plan. `--chain` is now
  `--chain/--no-chain` with a tri-state default: interactive starts with
  chain on (unless `--no-chain`), one-shot behavior is unchanged (off unless
  `--chain`).

## [1.17.4] - 2026-09-17

### Fixed
- **`/plan <prompt>` on one line silently discarded the prompt.** The command
  parser treated `plan` as the command, armed the show-plan flag, and dropped
  the rest of the line — the user saw "Next response will show the execution
  plan." and then nothing, because their prompt no longer existed. The
  one-line forms `/plan <prompt>` and `/dry <prompt>` now arm the flag *and*
  plan/dry-run the remainder in the same turn. A bare `/plan` or `/dry` keeps
  its next-turn semantics.

## [1.17.3] - 2026-09-17

### Added
- **Live swarm observability in interactive mode.** A swarm was only
  distinguishable from a chain by the final `# Swarm result` header — the
  per-worker delegation lines deduped away when workers shared an agent.
  The executor now emits `swarm.started` and the interactive progress
  handler renders the full swarm lifecycle:
  `→ Swarm: 4 parallel workers (leader digest first; consistency pass after)`,
  `→ Worker 1/4 'documentation' started`, `→ Worker 1/4 'documentation' done`,
  and `→ Worker 2/4 'engineer' FAILED` for errored workers.

## [1.17.2] - 2026-09-17

### Fixed
- **Swarm folder expansion missed "/docs"-style paths.** Users naturally write
  "/docs" to mean "the docs folder in this project"; the heuristic checked it as
  an absolute filesystem path, didn't find it, and silently declined — leaving
  the prompt to the LLM planner coin flip. Leading-slash and "./" tokens that
  don't exist as absolute paths are now retried relative to the working
  directory, so prompts like "inspect the files in /docs or /docs/intake and
  update what needs updating" deterministically fan out.

## [1.17.1] - 2026-09-17

### Added
- **Swarm heuristic: folder expansion.** Prompts that name a directory (e.g.
  "inspect the files in docs/ and update whatever needs updating") now fan out
  to one worker per markdown artifact found inside it, instead of requiring an
  explicit file list. Explicit file paths and expanded folders combine and
  deduplicate (naming a folder and its subfolder does not duplicate workers);
  nonexistent directories are ignored. The existing ≥3-target and
  no-shared-write-target invariants still apply.

## [1.17.0] - 2026-09-17

### Added
- **Swarm mode: parallel multi-agent fan-out with per-worker cross-model routing**
  (Jira MSTRO-95). Inside chain mode, the new `SwarmPlanner` (`orchestrator/swarm.py`)
  detects tasks with 3+ independent targets (files to update, repos to analyze,
  angles to evaluate) and fans them out to parallel workers via `asyncio.gather`
  instead of running them sequentially. Each worker independently goes through the
  capability-aware runtime/model selection in `ChainExecutor._run_agent`, so workers
  in the same swarm can run on different vendors/models concurrently — unlike
  kimi-cli's same-model subagents or claude-mpm's Claude-only world.
  - **Three-phase shape**: optional leader step (cheap model) condenses the
    triggering evidence into a shared digest; parallel workers each get the digest
    plus their own target; optional consistency pass verifies cross-references
    among the produced artifacts (WARN-only).
  - **Write-conflict safety**: if two workers would write the same file, the swarm
    plan is rejected and the task falls back to the sequential chain.
  - **Error isolation**: one worker's failure is reported in the grouped synthesis
    without killing the other workers.
  - **No per-worker critic gate** (parallel diffs can't be attributed); one
    aggregate code-critic pass reviews the combined diff after the fan-out.
  - **Concurrency cap** via `MAESTRO_SWARM_MAX_WORKERS` (default 4).
  - **Triggers**: LLM planner first (with file-path heuristic fallback that catches
    "update these N docs" shapes offline); requires ≥3 workers.
  - New toggles: `/swarm` in interactive mode (default on) and `--swarm/--no-swarm`
    CLI flag; master switch remains `/chain` / `--chain`.

## [1.16.7] - 2026-09-17

### Fixed
- **"Prompt exceeds max length" (Z.ai code 1261) killed the turn.** GLM-5.3-flash
  publishes a 1M-token context, but plan tiers can cap the per-request prompt far
  below that; a moderately sized request died with
  `400 {'error': {'code': '1261', 'message': 'Prompt exceeds max length'}}`.
  The openai-sdk runtime now detects length-related 400s, compacts the
  conversation once (system messages kept, older messages replaced with
  placeholders, oversized kept contents head/tail-truncated, orphaned tool
  results dropped), and retries — instead of failing the turn.
- **Stream-retry exhaustion no longer returns an empty result.** If every
  stream attempt fails and the loop exits without an outcome, a clear
  `RuntimeError` is raised rather than silently producing blank output.

## [1.16.6] - 2026-09-17

### Added
- **Turn-budget nudge in the openai-sdk tool loop.** The model cannot see
  Maestro's turn counter, so on broad tasks (e.g. "evaluate this prototype and
  update the analysis documents") it kept exploring right up to the turn cap
  and died with "Reached the maximum number of tool turns without a final
  response" — 32 turns spent, no artifact produced. At ~75% of the cap a
  system message now tells the model to stop exploring and produce its final
  response/artifact with what it has.

## [1.16.5] - 2026-09-17

### Fixed
- **Empty retry warnings.** The stream-retry log line rendered the raw
  exception, and timeouts like `httpx.ReadTimeout` stringify to an empty
  string — producing `WARNING: OpenAI stream attempt 1/3 failed (); retrying`.
  It now falls back to the exception type name (e.g. `ReadTimeout`), matching
  the error-message fix in v1.16.1.

## [1.16.4] - 2026-09-17

### Fixed
- **Cloud models without a configured endpoint were wrongly selectable when
  an unrelated provider's key was set.** `_openai_sdk_cloud_available()`
  treats any model-specific endpoint key (e.g. `ZAI_API_KEY` for GLM) as
  "cloud available", so endpoint-less models like `qwen-max` were marked
  available; their requests then fell back to the autodetected Ollama client
  and died with `404 model 'qwen-max' not found` — retrying every turn.
  Model-level availability now requires generic `OPENAI_API_KEY` /
  non-local `OPENAI_BASE_URL` for endpoint-less cloud models.
- **Clear error instead of cryptic per-request 404.** The openai-sdk runtime
  now raises a configuration error up front when a non-local model has no
  endpoint and no generic credentials, rather than silently routing the
  request to Ollama.
- **Alibaba qwen entries now declare their DashScope endpoint**
  (`https://dashscope.aliyuncs.com/compatible-mode/v1`, key env
  `DASHSCOPE_API_KEY`), so they become selectable when a DashScope key is
  actually configured.

## [1.16.3] - 2026-09-17

### Changed
- **Spec-driven development hardening in the software-consulting playbook.**
  Six prompt changes closing gaps found while comparing intake syntheses:
  - `plan-001` now re-verifies the intake synthesis's load-bearing claims
    (reuse assets, contract assumptions) against the actual repos before
    building the execution plan, so wrong "verified" claims from intake get
    flagged instead of propagated.
  - `design-003` must verify coverage before finishing: every PRD FR, every
    Section 4 measurable target, and every open question needs a story or an
    explicit disposition — closes the omission hole where dropped
    requirements (e.g. a missed business target) silently propagated.
  - `build-002` traceability matrix now covers measurable targets and NFRs
    in addition to FRs.
  - `impl-001`/`impl-002`/`impl-003` must read the frozen spec artifacts
    (`docs/blueprint-design-and-data-contract.md`, `docs/template-spec.md`)
    before implementing, and must record contradictions in
    `docs/spec-deviations.md` instead of silently deviating — adds the
    spec-drift loop the implementation prompts lacked.

## [1.16.2] - 2026-09-17

### Fixed
- **Org URLs pasted into the single-repo clone prompt now redirect to the org
  flow.** Pasting `https://github.com/<org>` into "Clone remote repo..." (or
  having it extracted from prompt text) failed with gh's confusing
  "Could not resolve to a Repository" error. Single-segment github.com URLs
  are now detected as org pages and automatically switch to the org
  multi-select flow with the org prefilled, so the user picks real
  repositories from the list.

## [1.16.1] - 2026-09-17

### Fixed
- **openai-sdk turns killed mid-stream by the 600s read timeout.** The OpenAI
  client defaulted to a 600s per-operation read timeout, which fired while
  streaming providers (z.ai GLM, Ollama) were still generating after a long
  silent stretch — the whole turn died with `httpx.ReadTimeout` after ~10
  minutes of work. When no `timeout_seconds` is configured, clients now use an
  explicit `httpx.Timeout` with a 30-minute read window (connect still 10s).
- **Transient stream failures are retried.** Read timeouts, connection drops,
  and 5xx/429 responses during a streaming request are retried up to 3
  attempts (the request is re-issued, since a dead stream cannot be resumed),
  with backoff. Previously the first mid-stream hiccup ended the turn.
- **Empty API error messages.** `httpx.ReadTimeout` stringifies to an empty
  string, so turns died with a bare "OpenAI API error:" and no explanation.
  The error now falls back to the exception type name when the message is
  empty.

## [1.16.0] - 2026-09-17

### Added
- **Org-based multi-repo selection in the repo picker.** New "Select repos
  from a GitHub org..." option: enter an org name or URL, maestro lists the
  org's repos via `gh repo list`, and a checkbox TUI lets you pick the
  candidates (press `a` to toggle all). Selected repos are cloned into a
  folder of your choosing (default `<cwd>/<org-slug>/`, existing checkouts
  are reused) and the analysis prompt is clarified to that folder with the
  repo list, so impact analysis can identify which repos are actually
  relevant. Esc cancels from every step.

### Fixed
- **Private GitHub repos can now be cloned through the picker.** All clone
  paths (single-URL and org multi-select) route through a shared `_clone_repo`
  helper that uses `gh repo clone` when the gh CLI is available, supplying
  authentication that plain `git clone` cannot provide non-interactively
  (the machine had no git credential helper configured).

## [1.15.6] - 2026-09-17

### Fixed
- **Clone failures now surface git's own error.** The interactive repo picker's
  clone path swallowed `git clone` stderr and reported only the bare exit code
  ("returned non-zero exit status 128"), which hid the real cause. The
  `CalledProcessError` handler now prints git's stderr (e.g. GitHub's
  "repository not found") and adds a hint when the URL looks like an
  organization page rather than a repo.

## [1.15.5] - 2026-09-17

### Fixed
- **Playbook repo picker suppressed by the follow-up matcher.** The docs-only
  playbook gate (v1.15.4) kept the follow-up check as a safety net, but
  `_looks_like_follow_up` substring-matches question prefixes ("what is")
  that appear verbatim inside canned prompts ("Scope IN/OUT (what is
  explicitly included and excluded)"), classifying fresh playbook tasks as
  questions about past work and never showing the picker. Playbook prompts
  queued from `state.pending_prompts` are fresh tasks by construction, so
  the follow-up check is removed from that branch (it still applies to
  free-text input). Regression test uses the real canned prompt text.

## [1.15.4] - 2026-09-11

### Added
- **Repo picker for code-dependent playbook prompts in docs-only folders.**
  Playbook prompts stay scoped to the current project by default, but when a
  prompt's deliverable depends on source code (reuse assessment, codebase
  verification — detected via code-dependent keywords) and the current
  directory contains no source files, the repo picker now fires so the user
  can point the analysis at the real codebase (e.g. running intake prompts
  from a docs-only `M3RFP/*` folder instead of the codebase clone). The
  picker is evaluated before the generic repo-analysis classifier so canned
  prompts don't need action verbs to qualify; follow-up detection still
  applies. A cheap directory probe (extension match, dependency dirs skipped,
  depth-limited) decides whether the current folder "has code".
- **intake-001 playbook prompt now requires a "Superseded decisions" section**
  (anything the PRD marks resolved, rejected, or "must not be built"), after
  two independent model runs dropped all four resolved OQ decisions — the
  single most intake-relevant content in PRD §10.

## [1.15.3] - 2026-09-11

### Added
- **Per-step critic gate for chain execution.** Code-mutating chain steps now
  get the same adversarial review as single-agent turns. Before each mutating
  step the executor snapshots git HEAD plus a diff baseline; after the step it
  reviews only the delta that step produced, using the step purpose as the
  spec (preserving per-agent attribution). BLOCK verdicts are surfaced loudly
  and never auto-revert. The significance filter (`should_trigger`) still
  applies, so analysis/doc steps stay free, and the existing opt-out
  (`--no-critic-gate` / `MAESTRO_CRITIC_GATE=off`) disables the chain gate
  too. Refactored step execution into a shared `_run_agent()` used by both
  the step loop and the critic pass. Ref: MSTRO-90.

## [1.15.2] - 2026-09-11

### Added
- **Per-model pricing for cost estimates.** `Capabilities` now carries optional
  `price_input_per_million` / `price_output_per_million` fields, and the
  openai-sdk runtime computes `cost_usd` on `AgentResult` from the resolved
  model's registry prices (previously always `None` for that runtime). GLM
  5.3-Flash is priced at $0.15 / $0.50 per million input/output tokens. The
  reported `input_tokens` now uses the latest turn's prompt count instead of
  summing per-turn counts (which double-counted the conversation).

## [1.15.1] - 2026-09-11

### Fixed
- GLM-5.3-Flash endpoint URL corrected to Z.ai's documented OpenAI-compatible
  path `https://api.z.ai/api/paas/v4` (the previously shipped
  `https://api.z.ai/v1` returned 404, found during first live smoke test).

## [1.15.0] - 2026-09-11

### Added
- **GLM-5.3-Flash (Z.ai) as the cheap cloud workhorse.** New registry entry
  (`glm-5-3-flash`, `fast` alias) with a per-model endpoint override: the
  openai-sdk runtime talks to `https://api.z.ai/v1` using the `ZAI_API_KEY`
  env var, independent of the global `OPENAI_BASE_URL`/`OPENAI_API_KEY`.
  Set the key and routine implementation/review/synthesis tasks route to it;
  deep-reasoning prompts still route to premium tiers (K3/Opus). OpenRouter
  alternative documented in `default_capabilities.yaml`.
- Per-model `endpoint` support in the capability registry (user-editable via
  `~/.open-maestro/capabilities.yaml`): any model can declare its own
  OpenAI-compatible base URL and API-key env var.

### Changed
- Interactive and chain routing no longer apply a MEDIUM cost floor: capability
  scoring already enforces minimum reasoning/coding bars, so cheap capable
  models take routine tasks. Behavior change: `fast`-class models (GLM-5.3
  Flash, Haiku, gpt-4o-mini, kimi-for-coding, qwen-coder-plus) are now
  eligible for light/medium tasks they were previously excluded from.
  One-shot CLI runs keep the `--cost-preference` flags unchanged.

## [1.14.0] - 2026-09-11

### Added
- Supabase dashboard publisher for the Lovable-hosted merven.ai frontend:
  `maestro --publish-dashboard supabase` upserts the dashboard snapshot into the
  Supabase `maestro_dashboards` table via the REST API. On first publish a
  random per-project token (>=32 chars) is generated and persisted to
  `.open-maestro/config.yaml` (`dashboard.project_token`); later publishes
  reuse it. Credentials come from `MAESTRO_SUPABASE_URL` and
  `MAESTRO_SUPABASE_ANON_KEY`; the public render URL is
  `MAESTRO_DASHBOARD_PUBLIC_BASE` (default `https://merven.ai/dashboard`) plus
  the token. See `docs/dashboard-infra-setup.md`.

## [1.13.0] - 2026-09-11

### Added
- Orchestrator-enforced code-critic gate: after an implementation turn that
  changes >50 code lines or >1 source file, a `code-critic` review pass runs
  automatically and appends an APPROVE/WARN/BLOCK verdict with top findings to
  the result (metadata: `critic_verdict`). Disable with `--no-critic-gate` or
  `MAESTRO_CRITIC_GATE=off`. (MSTRO-83)

### Fixed
- Write-step handoff writer selection was task-blind: the first `engineer`-role
  agent in registry load order won regardless of the task. Writers are now
  ranked by task relevance via `registry.select()` scoring; engineer-first load
  order is only a fallback. (MSTRO-84)
- `playwright` skill added to the `qa` agent (qa-002 E2E prompt routes there).

## [1.12.0] - 2026-09-10

### Added
- Security scan gate: new `impl-005` "Run security scan gate" prompt at the end
  of the implementation milestone — gitleaks (secrets), semgrep (SAST),
  npm audit / pip-audit (SCA by manifest), syft CycloneDX SBOM. Missing tools
  are recorded as skips, never fail the gate. Implementation milestone exit
  criterion requires a scan report with no unaddressed critical/high findings.
  (MSTRO-79..82)
- Security-scanning skill references: `tooling-matrix.md` (per-ecosystem
  install/run/coverage/false-positives) and `supply-chain-and-sbom.md`
  (CycloneDX vs SPDX, delivery targets, accuracy rules); four dangling
  reference links pruned.
- `agents/security.md` now leads with gitleaks/semgrep as the primary scanning
  paths; the regex protocol is the documented fallback.

## [1.11.0] - 2026-09-08

### Added
- Multi-line prompt input in interactive mode (Ctrl+J / Alt+Enter) for pasting
  multi-line content.

### Changed
- Streamlined milestone playbook (playbook 1.1.0): removed duplicate `plan-003`
  (repo/service impact map already produced by plan-001); the
  "Write the output to {artifact_target}." line is now auto-appended by
  `PromptTemplate.render()` instead of repeated in 21 prompts; `impl-004` names
  the impl-001 501-stub handoff contract; `intake-001` keeps an uncapped
  overflow list for open questions beyond the top 5-8.

### Fixed
- No longer asks for a repo path on follow-up questions about prior analysis.
- Ollama tool calls emitted as content text are now executed.
- Architectural analysis prompts are classified as deep reasoning; tool-using
  deep-reasoning tasks route to the strongest local model.

## [1.10.3] - 2026-09-01

### Changed
- Added `local` alias to `ollama-qwen2-5-coder-32b` in the default capability
  registry. When `/local` or `--prefer-local` is active, standard-tier tasks now
  prefer the 32B model over smaller fast models like `qwen3:8b`.
- Expanded `docs/DEPLOY.md` guidance on local model selection:
  - `deepseek-coder-v2` is required for deep-reasoning / architectural tasks.
  - `qwen2.5-coder:32b` is recommended for standard coding and analysis.
  - `qwen3:8b` should be reserved for fast, cheap tasks only.

### Fixed
- Synchronized package metadata (`pyproject.toml`) and `docs/DEPLOY.md` version
  references with the runtime version (`1.10.3`).

## [1.9.5] - 2026-09-01

### Added
- Interactive permission-based escalation from local to frontier models.
  - New `/local` command in `maestro --interactive` toggles local preference.
  - When local preference is on and no capable local model exists, Maestro asks
    for approval before switching to the proposed frontier runtime/model
    (e.g. `kimi-cli/kimi-code/k3`).
  - New CLI flag `--ask-escalate` starts interactive mode with this behavior
    already enabled.

## [1.9.4] - 2026-09-01

### Changed
- Expanded `docs/DEPLOY.md` with a complete 5-step local-model setup guide:
  install/start Ollama, pull a model, install the `openai` package, point Maestro
  at the local endpoint, and run with `local-smart` / `local-reasoning` aliases.

## [1.9.3] - 2026-09-01

### Added
- Registered two higher-capability local/self-hosted models in the default
  capability registry:
  - `ollama-qwen2-5-coder-32b` (alias `local-smart`) — strong open-weights
    coding model comparable to Claude Sonnet 3.5 on many benchmarks.
  - `ollama-deepseek-coder-v2` (alias `local-reasoning`) — large MoE coding
    model for harder reasoning tasks.
  Both are consumed through the existing `openai-sdk` runtime via Ollama's
  OpenAI-compatible endpoint.

## [1.9.2] - 2026-09-01

### Fixed
- Hardened milestone loading against hand-edited or agent-written status values.
  - `MilestoneStore.load()` now normalizes common aliases before validation:
    `complete`/`done` → `completed`, `in-progress` → `in_progress`,
    `not-started` → `not_started`.
  - This fixes the crash when a milestone file contained `status: complete`
    instead of `status: completed`.

## [1.9.1] - 2026-08-31

### Changed
- Renamed the work-epic status label from **Not Started** to **Planning**.
  - Milestones 1–4 still map to this phase; only the display label changed.
  - The 3-step tracker now reads: Planning → In Progress → Complete.

## [1.9.0] - 2026-08-31

### Changed
- Work-epic status in the dashboard is now derived from the **highest active
  milestone order** instead of overall completion:
  - Milestones 1–4 (Intake through Build Planning) → **Not Started**
  - Milestones 5–7 (Implementation through Demo & Delivery) → **In Progress**
  - Milestone 8 (Retrospective & Findings) → **Complete**
- The Project Process track still displays all 8 lifecycle milestones; only the
  per-epic status tracker uses the 3-level rollup.

## [1.8.9] - 2026-08-31

### Added
- Auto-populate work epics when **Intake & Discovery** is marked complete.
  - Triggered automatically by `/complete`, `/track`, and after a playbook prompt
    advances a milestone.
  - Parses `docs/intake/epics.md` (table or heading style) to extract epic
    names and numbers.
  - Creates each work epic with the standard 8 lifecycle milestones, all
    `not_started`.
  - Writes a local `dashboard.html` immediately after the epics are created.

### Changed
- `MilestoneStore.update()` now runs the auto-population hook before recomputing
  the plan summary and saving.

## [1.8.8] - 2026-08-30

### Changed
- Dashboard layout simplified per client feedback:
  - Removed the separate "Project Process" global section.
  - The first epic (formerly "Default Track") is now rendered as **Project Process**
    and displays all 8 lifecycle milestones in two rows.
  - Work epics below Project Process display only a 3-step status tracker
    (Not Started → In Progress → Complete) without repeating the 8 milestones.
- HTML and Markdown exporters updated to consume the new `process_track` + `epics`
  data shape.

### Removed
- Deprecated dashboard helpers `_derive_global_milestones`,
  `_epic_process_milestones`, `_global_section`, `_status_sentence`, and
  `_PROCESS_MILESTONE_NAMES` are no longer used.

## [1.8.7] - 2026-08-29

### Changed
- Dashboard rendering now separates **project-wide process milestones** (orders 1,
  2, and 8: Intake & Discovery, Execution Planning, Retrospective & Findings)
  from **per-epic process milestones** (orders 3-7).
- Each epic displays a 3-step status tracker (Not Started → In Progress →
  Complete) derived from its process milestones.
- Dashboard exporters (HTML, JSON, Markdown) use milestone **order** instead of
  hardcoded IDs, making them resilient to legacy or renamed milestone schemas.

### Migrated
- `M3PMS2Daily/.open-maestro/milestones.yaml`: renamed legacy milestone IDs
  (`p1`, `p3`, `p4`, etc.) in non-default epics to the standard 8 process
  milestone IDs. A backup was saved before the change.

## [1.8.6] - 2026-08-29

### Fixed
- `kimi-cli` resume now uses the full `session_<uuid>` form Kimi expects.
- After the first Kimi resume failure in a process, Maestro stops trying to
  resume and silently starts fresh sessions. This removes the repeated warning
  spam while preserving the conversation history that Maestro already injects
  into each prompt.

## [1.8.5] - 2026-08-29

### Fixed
- `kimi-cli` runtime now falls back to a fresh session when resuming fails with
  "Session ... not found" instead of erroring out the turn. This makes
  long-running interactive sessions resilient to Kimi session expiration or
  stale session IDs.

## [1.8.4] - 2026-08-29

### Fixed
- `/next` now backfills prompt run history from existing artifact files. Prompts
  whose output files already exist (e.g. `docs/execution-plan-*.md`) show a
  `[Ran]` indicator even if they were executed before run-history recording was
  added or the record was lost.
- Recording failures for playbook prompt runs are now logged at warning level
  instead of silently swallowed at debug level.

## [1.8.3] - 2026-08-29

### Added
- Canned `/next` playbook prompts now auto-advance their milestone from
  `not_started` to `in_progress` when run, and print the milestone(s) updated.
- The interactive banner now shows the last dashboard publish timestamp and URL
  (read from `.open-maestro/dashboard_publish_history.yaml`).

## [1.8.2] - 2026-08-29

### Changed
- Removed the "Still working... (Ns elapsed)" heartbeat lines from the
  interactive progress UI. The spinner still indicates active work; the event is
  still available to `--monitor`.

## [1.8.1] - 2026-08-29

### Changed
- `maestro --export-dashboard` now prints a confirmation to stderr so users who
  redirect stdout to a file (e.g. `> dashboard.html`) see feedback in the
  terminal.

## [1.8.0] - 2026-08-29

### Added
- Standalone dashboard receiver (`maestro --serve-remote-dashboard`) that
  accepts published dashboard snapshots and serves HTML/JSON/Markdown without
  depending on the Merven project.
  - Snapshots are stored as JSON files in `--dashboard-data-dir` (default
    `.open-maestro/dashboards`), keyed by project token.
  - Supports the same publish payload and `Authorization: Bearer <key>` auth as
    the legacy Merven receiver.
  - View endpoints:
    - `GET /maestro/dashboard/<token>` — JSON
    - `GET /maestro/dashboard/<token>/html` — HTML
    - `GET /maestro/dashboard/<token>/md` — Markdown

## [1.7.0] - 2026-08-29

### Added
- Project todo list (`/todo` interactive commands).
  - `todos.json` stored under `.open-maestro/` in the project directory.
  - Commands: `/todo add`, `/todo list`, `/todo done`, `/todo block`,
    `/todo delete`, `/todo clear`.
  - Open todos are automatically injected into each agent's system prompt so
    specialists know what work is already in flight.

## [1.6.7] - 2026-08-29

### Fixed
- Cross-runtime session resume: interactive mode now tracks which runtime
  created the current session and only resumes when the selected runtime
  matches, preventing Kimi from trying to resume a Claude session.
- Claude CLI blocked-tool filtering now drops tool names the `claude` CLI does
  not recognize (e.g. `ApplyPatch`) and enforces them via system-prompt
  guardrails instead.
- Session IDs with a `session_` prefix are normalized to bare UUIDs before
  being passed to `claude --resume`.
- Repo-location clarification no longer triggers for project-management
  follow-ups about milestones, epics, backlogs, or sprints unless an explicit
  path or URL is provided.
- Playbook prompts queued by `/next` no longer trigger the repo-location
  clarification; they are already scoped to the current project.

## [1.6.5] - 2026-08-23

### Fixed
- Prompts selected via `/next` and `/select` are now queued for execution
  instead of being printed and ignored. The main loop executes queued prompts
  in subsequent turns.

## [1.6.4] - 2026-08-23

### Fixed
- Pressing Escape now cancels the `/next` and `/select` TUI flows at any step
  (prompt selection, action selection, or inline editing) and returns the user
  to the main interactive prompt.

## [1.6.3] - 2026-08-23

### Changed
- The `/next` prompt-selection TUI now displays the full expanded prompt body
  under each title, so users can see exactly what they are selecting.

## [1.6.2] - 2026-08-23

### Changed
- `/next` now opens the prompt-selection TUI automatically. Users no longer
  need to type `/select` after `/next`; they can pick prompts with the cursor,
  choose to edit each one, and queue multiple prompts for execution in one step.

## [1.6.1] - 2026-08-23

### Changed
- Suggested prompt lists now include a tip telling users they can type a number
  or run `/select` to open a cursor-driven menu.

## [1.6.0] - 2026-08-23

### Fixed
- `/select` and numeric prompt selection now use questionary's async
  ``application.run_async()`` API, fixing ``RuntimeError: asyncio.run() cannot
  be called from a running event loop`` inside ``maestro --interactive``.

## [1.5.9] - 2026-08-22

### Fixed
- Questionary TUI prompts now run on the main thread so arrow-key navigation
  and checkbox selection work reliably. Running them in an executor thread
  prevented prompt_toolkit from controlling the terminal correctly.

## [1.5.8] - 2026-08-22

### Changed
- Prompt selection now uses a TUI powered by ``questionary``. After `/next` or
  `/prompts`, type a number or run `/select` to open a cursor-driven menu.
  - Checkbox TUI lets you pick one or more prompts.
  - Each selected prompt can be executed as-is, edited inline, or skipped.
  - Multi-select via `/select` queues prompts and executes them in sequence.

## [1.5.7] - 2026-08-22

### Changed
- Prompt editing now uses the system's ``$EDITOR`` (or a fallback editor) for
  reliability. After selecting a prompt by number, the prompt opens in a temp
  file so it can be edited and saved before execution. If no editor is found,
  the original prompt executes as-is.

## [1.5.6] - 2026-08-22

### Fixed
- Selected prompts now correctly appear in the editable input line. The readline
  startup hook now calls ``redisplay()`` and collapses multi-line prompts into
  a single editable line.

## [1.5.5] - 2026-08-22

### Changed
- Selected prompts are now pre-filled into the input line using readline so the
  user can edit them before pressing Enter to execute, rather than running
  immediately.

## [1.5.4] - 2026-08-22

### Added
- Interactive prompt selection by number. After `/next` or `/prompts` displays
  suggested prompts, typing `1`, `2`, `3`, etc. selects and executes the
  corresponding prompt. The selected prompt is shown with its title before
  execution, and suggestions are cleared afterward to avoid misinterpreting
  later numeric input.

## [1.5.3] - 2026-08-22

### Fixed
- `/next` now shows the full rendered text of each suggested prompt instead of
  a truncated one-line preview, so users can see exactly what they are selecting.

## [1.5.2] - 2026-08-22

### Changed
- Subprocess output from Kimi CLI and Claude CLI runtimes is now rendered with
  Rich for better readability. Output lines are prefixed with colored labels
  (`[kimi]`, `[claude]`), Kimi stream-json lines are decoded into human-readable
  content/tool lines, and obvious Markdown lines are rendered inline.

## [1.5.1] - 2026-08-22

### Changed
- Kimi CLI and Claude CLI runtimes now stream subprocess stdout/stderr to the
  terminal in real time while a turn runs, so interactive mode shows the actual
  tool calls, file reads, and progress emitted by the underlying CLI instead of
  only a elapsed-time heartbeat.

## [1.5.0] - 2026-08-22

### Added
- Milestone prompt playbook derived from the completed M3BudgetUpload project.
  - Default `software-consulting` playbook ships with the wheel at
    `src/open_maestro/milestones/playbooks/software-consulting.yaml`.
  - Playbook contains reusable prompt templates for all 8 lifecycle milestones
    (Intake & Discovery through Retrospective & Findings).
  - `/next` now suggests the top 3 playbook prompts for the current/next
    milestone.
  - New `/prompts <milestone> [epic]` interactive command lists all prompts for
    a milestone so users can copy, edit, and execute them.
  - Project-level playbook overrides via `.open-maestro/playbook.yaml`.
  - Placeholder resolution for `{date}`, `{epic_id}`, `{epic_name}`, and
    `{artifact_target}`.

### Fixed
- `--monitor` no longer shows a blank cursor during long-running turns. CLI
  runtimes now emit `runtime.working` heartbeat events every 5 seconds, and the
  monitor renderer displays elapsed working time with interim updates.

## [1.4.2] - 2026-08-18

### Changed
- Multi-agent chain mode is now on by default in interactive mode. Use `/chain`
  to toggle it off.

## [1.4.1] - 2026-08-18

### Fixed
- Multi-line pasted text in `maestro --interactive` is now captured as a single
  prompt instead of being split into one prompt per line.

## [1.4.0] - 2026-08-18

### Added
- Multi-agent chain execution (`--chain` CLI flag, `/chain` interactive toggle).
  A single user request is decomposed into up to 5 sequential specialist-agent
  steps (e.g., research → engineer → QA) with per-step capability-aware model
  selection.
- LLM-driven chain planner with JSON output and fallback to predefined chains
  for common patterns (`implement`, `fix`, `analyze`).
- Per-step runtime/model arbitration inside a chain so each agent uses the
  cheapest capable model independently.
- Chain progress events (`chain.step_started`, `chain.step_completed`) displayed
  in the live monitor.

## [1.3.0] - 2026-08-17

### Added
- Live activity monitor (`--monitor`) showing current agent, runtime, model,
  task, context usage, and recent events during execution.
- Rich-based terminal UI for the monitor in both one-shot and interactive mode.

### Changed
- Added `rich>=13.0` as a core dependency.

## [1.2.4] - 2026-08-16

### Added
- Real tool interception for Kimi/Claude CLI runtimes via the Agent Client
  Protocol (ACP) and Claude Agent SDK.
- Capability-aware model router with cost/latency arbitration.
- `--prefer-local` flag to prefer local/self-hosted models.
- `--show-plan` and `--dry-run` flags for inspecting execution plans.
- Support for reasoning overrides from natural-language prompts and CLI flags.

### Fixed
- Local Ollama models are correctly discovered and used via the OpenAI SDK.
- Dashboard HTML renderer consumes the new epics-first milestone schema.

## [1.2.0] - 2026-08-13

### Added
- Milestone-guided project lifecycle with epics (workstreams/features) and
  standard lifecycle milestones inside each epic.
- Client-facing dashboard publisher (`--publish-dashboard`) for remote receivers
  such as Merven core.
- Local dashboard server (`--serve-dashboard`) with HTML, JSON, and Markdown
  exports.
- `--sync-milestones` to pull canonical epic/workstream structure from Merven.

### Changed
- Dashboard JSON schema changed from flat `milestones` to `epics[].milestones[]`.
  Old milestone files must be migrated.

## [1.1.0] - 2026-08-10

### Added
- Model capability registry (`capabilities.yaml`) for vendor-neutral model
  aliases and capability flags.
- Multi-runtime support: `kimi-cli`, `claude-cli`, `openai-sdk`, `kimi-acp`,
  `claude-sdk`.
- Agent sources and skill sources with Git-based sync.
- Pre-registered MIT-licensed skills repo as a default source.

## [1.0.0] - 2026-08-08

### Added
- Initial Open Maestro multi-agent orchestration layer.
- Vendor-agnostic agent routing across Claude, Kimi, and OpenAI-compatible
  models.
- Research, planning, documentation, and code-change agent workflows.
- Persistent project memory via kuzu-memory.
- Semantic code search via mcp-vector-search.
- Interactive mode (`--interactive`) with agent pinning and model overrides.
