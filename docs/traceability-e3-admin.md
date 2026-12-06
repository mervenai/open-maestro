# e3 Admin Traceability Matrix

- **Date:** 2026-12-06
- **Version:** 0.1.0 (aligned with build plan v0.1.0)
- **Status:** Draft; no slice started; every row `PLANNED`
- **Epic / story:** Phase 3 "Admin"; MAE-136 (epic-level) split into MAE-288..MAE-298; MAE-299 is a follow-up outside e3
- **Related:** `docs/build-plan-e3-admin.md` (slices S0–S6, DN-e3.n, OQ-e3-n, exit criteria X-n), `docs/findings/e3-admin-research-2026-12-06.md`, `docs/maestro-user-stories.csv`
- **Update ownership:** the implementing agent updates Files, Tests and Evidence as each PR merges; QA sets `MET` / `PARTIAL` / `NOT MET` in `docs/qa/e3-admin-qa-report.md`.

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-06 | First draft. |

## 1. How to read this matrix

One row per acceptance-criterion clause (`<story>/AC<n>`), condensed from the CSV rows filed with build plan v0.1.0. `pkg/` = `src/open_maestro/`. "QA observable" is the check QA quotes verbatim from the slice's artifact in the build plan §3. "(new)" marks a test file the slice creates. Evidence is a placeholder until the PR merges.

## 2. MAE-136 coverage

| MAE-136 clause | Covered by | Exit |
|---|---|---|
| AC1 "model availability, quota and latency are shown" | MAE-291 (S2) | X-3 |
| AC2 "a pinned model … the next run … uses the pinned model" | MAE-290 (S1); per-agent pins deferred to MAE-299 (DN-e3.4) | X-1 |
| AC3 "cost is broken down per milestone" | MAE-295, MAE-296 (S4) | X-6 |
| Roadmap "safe YAML editing" | MAE-292 (S2), MAE-289 (S0) | X-2 |
| Design §6 agents browser, sources, skills, MCP view | MAE-293, MAE-294 (S3) | X-4, X-5 |
| Design §7.3 hub-mode question | MAE-297 (S5) | X-7 |

## 3. Matrix

| Req ID | Acceptance criterion (CSV, condensed) | Slice | Files | Tests | QA observable | Status |
|---|---|---|---|---|---|---|
| MAE-288/AC1 | Admin in the sidebar opens `/admin/models`; five tabs reachable at `/admin/<tab>` and survive reload | S0 | `ui/src/App.tsx`, `ui/src/layout/Shell.tsx`, `ui/src/screens/admin/AdminLayout.tsx` (new), `Models.tsx` (new) | `AdminLayout.test.tsx` (new), `ui/e2e/layout.spec.ts` | Demo: sidebar Admin → `/admin/models`; typed `/admin/usage` opens Usage | PLANNED |
| MAE-288/AC2 | `ui/masking.py` drops env values, `api_key_env` → `{name, set}`, strips URL credentials, `--api-key` → `<redacted>` | S0 | `pkg/ui/masking.py` (new), reuses `pkg/events/redact.py` | `tests/test_ui_masking.py` (new) | pytest output in PR | PLANNED |
| MAE-288/AC3 | Demo copy has `capabilities.yaml` and `mcp.json`; walkthrough green | S0 | `pkg/ui/demo/fixture-project/dot-open-maestro/{capabilities.yaml,mcp.json}` (new) | `tests/test_demo_mode.py`, `ui/e2e/demo-walkthrough.spec.ts` | `ls <demo>/.open-maestro` lists both | PLANNED |
| MAE-289/AC1 | `grep` for `load_model_config\|from_file` in `src` prints nothing; not exported | S0 | `pkg/config/models.py`, `pkg/config/__init__.py` | full suite | `grep -rn 'load_model_config\|from_file' src` → empty | PLANNED |
| MAE-289/AC2 | A `models.yaml` triggers one "ignored, use capabilities.yaml" warning; nothing loaded | S0 | `pkg/config/models.py` or `pkg/ui/bootstrap.py` + `pkg/interactive.py` | `tests/test_models_yaml_ignored.py` (new) | console log line with a home `models.yaml` | PLANNED |
| MAE-289/AC3 | `default_models.yaml` comment and design §6 name `capabilities.yaml` | S0 | `pkg/config/default_models.yaml:2`, `docs/ui-operator-console-design-2026-11-26.md:122` | — | diff in PR | PLANNED |
| MAE-290/AC1 | PATCH default `claude-haiku` → 200, `console.yaml` written, next run's record `model: claude-haiku`, no restart | S1 | `pkg/ui/console_settings.py` (new), `pkg/ui/routes/settings.py` (new), `pkg/ui/bootstrap.py`, `pkg/ui/contract.py` | `tests/test_ui_console_settings.py` (new), `ui/e2e/admin-models.spec.ts` (new) | "After `PATCH /api/console/settings {\"default_model\":\"claude-haiku\"}` on the demo console, launch design-001; `.open-maestro/runs/<id>.yaml` shows `model: claude-haiku` and `.open-maestro/console.yaml` shows `default_model: claude-haiku`." | PLANNED |
| MAE-290/AC2 | Console without `--model` (incl. picker-spawned) uses `console.yaml`; `--model` wins, card says "set by --model" | S1 | `pkg/ui/bootstrap.py`, `DefaultModelCard.tsx` (new) | `tests/test_console_settings.py` (new), `DefaultModelCard.test.tsx` (new) | restart → `GET /api/console/settings` `source: "file"` | PLANNED |
| MAE-290/AC3 | Launch and Ask selects show the new default without reload | S1 | `ui/src/api/adminQueries.ts` (new; invalidates `runKeys.models`, project) | `DefaultModelCard.test.tsx` (new), `ui/e2e/admin-models.spec.ts` (new) | Launch card default after save, no reload | PLANNED |
| MAE-290/AC4 | 422 `unknown_pin`, 422 `model_not_on_runtime`, 409 `drift`, 409 `run_in_progress`; file unchanged on refusal; clear removes the key | S1 | `pkg/ui/routes/settings.py` (new) | `tests/test_ui_console_settings.py` (new) | curl transcripts in PR | PLANNED |
| MAE-290/AC5 | Card text "Pins every step: chain, critic and swarm. Clear it to let the router choose." | S1 | `DefaultModelCard.tsx` (new) | `DefaultModelCard.test.tsx` (new) | screenshot | PLANNED |
| MAE-291/AC1 | Each model: provider, runtimes, tier, cost level, prices, availability/reason, quota "this console since <start>", tok/s via identifiers or "not measured" | S2 | `pkg/ui/routes/admin_models.py` (new), `ModelsTable.tsx` (new) | `tests/test_ui_admin_models.py` (new; temp HOME `latency.yaml`), `ModelsTable.test.tsx` (new) | screenshot of Admin › Models on the demo | PLANNED |
| MAE-291/AC2 | Unmatched latency keys under "Other measurements" | S2 | `pkg/ui/routes/admin_models.py` (new) | `tests/test_ui_admin_models.py` (new) | — | PLANNED |
| MAE-291/AC3 | Clear quota empties this console's set, returns cleared keys, row reads "ok"; button says "this console only" | S2 | `pkg/ui/routes/admin_models.py` (new), `pkg/runtime/quota.py` (`clear` gains a caller) | `tests/test_ui_admin_models.py` (new), `tests/test_quota.py` | `curl -X POST $C/api/admin/quota/clear` → `{cleared: [...]}` | PLANNED |
| MAE-291/AC4 | Page fetches once, no polling | S2 | `ui/src/api/adminQueries.ts` | `ModelsTable.test.tsx` (new; one request) | — | PLANNED |
| MAE-292/AC1 | Edit tier/cost level/prices with etag → validated, `.bak`, atomic replace, visible in next `GET /api/models` | S2 | `pkg/config/capability_writer.py` (new), `pkg/ui/routes/admin_models.py` (new), `CapabilityEditSheet.tsx` (new) | `tests/test_capability_writer.py` (new), `ui/e2e/admin-models.spec.ts` (new) | "set claude-haiku cost level to `high` … `.open-maestro/capabilities.yaml` shows `cost_level: high` and `capabilities.yaml.bak` holds the old file" | PLANNED |
| MAE-292/AC2 | Invalid → 422 `invalid_capability`, file byte-identical; stale etag → 409 `drift` | S2 | `pkg/config/capability_writer.py` (new) | `tests/test_capability_writer.py` (new) | sha256 before/after in PR | PLANNED |
| MAE-292/AC3 | Comments in the file → warning before save | S2 | `CapabilityEditSheet.tsx` (new) | `CapabilityEditSheet.test.tsx` (new) | screenshot on the demo (fixture has a comment) | PLANNED |
| MAE-292/AC4 | Corrupted file → `GET /api/models` 200 `config_error`; banner; unpinned launch starts; pinned → 422 `config_error` | S2 | `pkg/ui/routes/catalog.py`, `pkg/ui/routes/runs.py` (`unknown_pin`), `ConfigErrorBanner.tsx` (new), `Launch.tsx`, `Ask.tsx` | `tests/test_ui_admin_models.py` (new), `Launch.test.tsx` | "write `models: [` … Launch shows the config-error banner and `GET /api/models` answers 200 with `config_error.file` ending `capabilities.yaml`" | PLANNED |
| MAE-292/AC5 | Identifiers, aliases, endpoints, new models and the home file never written | S2 | `pkg/config/capability_writer.py` (new) | `tests/test_capability_writer.py` (new; 422 on those fields, home file untouched) | — | PLANNED |
| MAE-293/AC1 | Agents: id, name, role, tier, skills, declared model + "Fallback only" note | S3 | `pkg/ui/routes/admin_registry.py` (new), `Agents.tsx` (new) | `tests/test_ui_admin_registry.py` (new), `Agents.test.tsx` (new) | screenshot | PLANNED |
| MAE-293/AC2 | Sources (URL credentials removed, last sync, head, stale) and skills (id, name, tags, origin) | S3 | `pkg/ui/routes/admin_registry.py` (new), skills accessor in `pkg/skills/registry.py` or `pkg/agents/loader.py`, `SourcesSkills.tsx` (new) | `tests/test_ui_admin_registry.py` (new), `SourcesSkills.test.tsx` (new) | screenshot | PLANNED |
| MAE-293/AC3 | MCP: file named, args masked, env keys with "value hidden", differs-from-running flag | S3 | `pkg/ui/routes/admin_registry.py` (new), `Mcp.tsx` (new) | `tests/test_ui_admin_registry.py` (new), `Mcp.test.tsx` (new), `ui/e2e/admin-registry.spec.ts` (new) | "Admin › MCP lists `demo-tracker` with env key `TRACKER_TOKEN` and 'value hidden'; `curl -s $C/api/admin/mcp \| grep -c demo-secret-not-real` prints 0" | PLANNED |
| MAE-293/AC4 | Dummy secret absent from every new admin GET | S3 | `pkg/ui/masking.py` | `tests/test_ui_admin_registry.py` (new) | as above | PLANNED |
| MAE-294/AC1 | Sync now → 202, off-loop, 60 s timeout; success updates `last_sync` and reloads agents in-process | S3 | `pkg/ui/source_sync.py` (new), `pkg/sources/sync.py`, `pkg/ui/bootstrap.py` (`reload_agents`) | `tests/test_ui_admin_sync.py` (new; local bare git source) | "Sync now ends `ok` and `curl -s $C/api/agents` lists that agent without a restart" | PLANNED |
| MAE-294/AC2 | 409 `run_in_progress`; 409 `sync_in_progress` | S3 | `pkg/ui/source_sync.py` (new) | `tests/test_ui_admin_sync.py` (new) | — | PLANNED |
| MAE-294/AC3 | Timeout kills git, state `timeout`, registry unchanged | S3 | `pkg/sources/sync.py`, `pkg/ui/source_sync.py` (new) | `tests/test_sources.py`, `tests/test_ui_admin_sync.py` (new; sleeping fake git) | — | PLANNED |
| MAE-294/AC4 | `sources.yaml` atomic; `admin.sources.synced` emitted | S3 | `pkg/sources/config.py`, `pkg/ui/contract.py` | `tests/test_sources.py`, `tests/test_api_contract_e2.py` | SSE capture in PR | PLANNED |
| MAE-295/AC1 | Follow-up (Run detail or Inbox answers) carries the source's `epic_id`/`milestone_id` | S4 | `pkg/turns/models.py`, `pkg/turns/records.py`, `pkg/ui/runs.py`, `pkg/ui/routes/awaiting.py` | `tests/test_ui_followup.py`, `tests/test_ui_awaiting.py` | "after a follow-up from a design-001 run, its record shows `milestone_id: design-blueprint`" | PLANNED |
| MAE-295/AC2 | New records carry `cost_basis` notional / estimated / reported / null | S4 | `pkg/turns/records.py`, `pkg/turns/service.py` | `tests/test_run_records.py` | record excerpt in PR; live: `cost_basis: notional` | PLANNED |
| MAE-295/AC3 | Older records load with `cost_basis` null; goldens unchanged; `GET /api/runs/{id}` has `cost_basis` | S4 | `pkg/turns/records.py`, `pkg/ui/contract.py` | `tests/test_run_records.py`, goldens, `contract.test.ts` | — | PLANNED |
| MAE-296/AC1 | `GET /api/usage?group_by=milestone`: sums, priced/unpriced, basis breakdown, Unattributed, coverage | S4 | `pkg/turns/usage_rollup.py` (new), `pkg/ui/routes/usage.py` (new) | `tests/test_usage_rollup.py` (new), `tests/test_ui_usage.py` (new) | "`curl -s '$C/api/usage?group_by=milestone'` lists `design-blueprint`, `execution-planning`, `intake-discovery` and `Unattributed`, and `coverage.runs` equals `ls .open-maestro/runs/*.yaml \| wc -l`" | PLANNED |
| MAE-296/AC2 | agent/model/runtime grouping; 422 `invalid_group_by` | S4 | `pkg/ui/routes/usage.py` (new) | `tests/test_ui_usage.py` (new) | — | PLANNED |
| MAE-296/AC3 | Admin › Usage: group-by select, coverage line, notional label | S4 | `Usage.tsx` (new), `ui/src/api/usageQueries.ts` (new) | `Usage.test.tsx` (new), `ui/e2e/admin-usage.spec.ts` (new) | screenshot | PLANNED |
| MAE-296/AC4 | Dashboard Usage reads `/api/usage`, shows per-milestone spend | S4 | `ui/src/screens/Dashboard.tsx` | `Dashboard.test.tsx` | screenshot | PLANNED |
| MAE-296/AC5 | Next call reflects a finished run (memo invalidated) | S4 | `pkg/turns/usage_rollup.py` (new) | `tests/test_usage_rollup.py` (new) | "the design-blueprint `runs` count rises by one" | PLANNED |
| MAE-297/AC1 | Investigation doc: cwd census, globals, ≥3 options with effort/risk, MAE-172/173, Recommendation go/no-go + D-5 wording | S5 | `docs/findings/hub-mode-investigation.md` (new) | — | "its last section is headed 'Recommendation' and states 'go' or 'no-go' with the D-5 wording to adopt" | PLANNED |
| MAE-297/AC2 | No source change; decision recorded as D-n | S5 | design doc §D | — | `git diff --stat` docs only | PLANNED |
| MAE-298/AC1 | Planted secrets absent from every new GET and `/api/models` | S6 | `tests/test_ui_admin_redaction.py` (new) | `tests/test_ui_admin_redaction.py` (new) | "`uv run pytest tests/test_ui_admin_redaction.py -q` passes" | PLANNED |
| MAE-298/AC2 | Each new mutation: foreign Origin 403, no cookie 401, >64 KB 413 | S6 | `pkg/ui/auth.py` (inherited) | `tests/test_ui_admin_redaction.py` (new; parametrised), `tests/test_ui_hardening.py` | pytest output | PLANNED |
| MAE-298/AC3 | Scan report: routes + auth, symlink/traversal, `.bak` mode, sync args, MAE-179 status | S6 | `docs/security/scan-report-e3-<date>.md` (new) | — | "the report lists every new route with its auth result" | PLANNED |

### 3.1 Exit criteria (build plan §1.1)

| Req ID | Criterion | Slice | Evidence (planned) | Status |
|---|---|---|---|---|
| X-1 | Default model changes without a restart | S1 | MAE-290/AC1 observable + restart check | PLANNED |
| X-2 | A bad config never breaks Launch or Ask | S2 | MAE-292/AC2, AC4 | PLANNED |
| X-3 | Availability, quota and latency shown | S2 | MAE-291/AC1, AC3 | PLANNED |
| X-4 | Registry views honest and secret-free | S3, S6 | MAE-293/AC3, MAE-298/AC1 | PLANNED |
| X-5 | Sync now bounded; agents reload | S3 | MAE-294/AC1, AC3 | PLANNED |
| X-6 | Per-milestone spend with coverage | S4 | MAE-295/AC1, MAE-296/AC1 | PLANNED |
| X-7 | Hub mode decided on paper | S5 | MAE-297/AC1 | PLANNED |
| X-8 | Goldens, contract drift, full Playwright, hardening green | all | CI per slice | PLANNED |

## 4. Gaps

| ID | Gap | Closed by |
|---|---|---|
| G-1 | MAE-136 AC2 says "pinned model"; per-agent pins do not bind today | DN-e3.4: console default (MAE-290) in e3; agent pins → MAE-299 |
| G-2 | MAE-136 AC3 cannot cover runs older than the newest 200 | DN-e3.6: coverage stated on every rollup; ledger deferred |
| G-3 | MAE-136 AC1 "quota" has no persisted state to show | DN-e3.5: per-console state, labelled |
| G-4 | MAE-179 still open while e3 adds config-writing routes | OQ-e3-3 |
| G-5 | MAE-290/AC1 on the demo depends on the scripted runtime keeping `req.model` in the record | S1 step 0 |
