# v4.4.0 (e3 Admin): security scan report (e3 S6)

- **Date:** 2026-12-07
- **Release candidate:** v4.4.0, e3 "Admin": S0 Admin shell, `ui/safe_write.py`, `ui/masking.py` (#123, MAE-288/289); S1 console default model (#124, MAE-290); S2 Models table and capability edits (#126, MAE-291/292); S3 agents, sources, skills, MCP views and Sync now (#125, MAE-293/294); S4 usage rollups and per-step `cost_basis` (#127, MAE-295/296); S5 hub-mode investigation (#122, docs only, MAE-297).
- **Scanned commit:** `main` at `4ce85b3` (`v4.3.0..main`: #121–#127). Fixes from this scan are on branch `feat/298-admin-security-pass` (§12). The scanners ran on that branch at `1ec55d1` (`main` plus the four fixes). None of the fixes adds a scanner hit, so the results in §7 also describe `main`. The critique of this branch (`docs/findings/e3-s6-critique-2026-12-07.md`) found five more issues; their fixes are on the same branch (§12), and bandit was re-run at its head (§7).
- **Story:** MAE-298 (e3 S6), build plan `docs/build-plan-e3-admin.md` §S6, DN-e3.10, OQ-e3-3, critique rows 9 and 10.
- **Environment:** macOS (Darwin 25.5.0), Python 3.12.13, uv, git 2.50.1 (Apple Git-155), Node 26 / npm 11. Scanners ran through `uv run --with bandit==1.9.4`, `uv run --no-project --with semgrep==1.188.0` and `uv run --with pip-audit` (ephemeral; the pip-audit version was not recorded) and were not added to `pyproject.toml` or `ui/package.json`. The probes were scratch scripts outside the repository on temporary projects and a temporary `HOME`; each one is now also a committed test (§12), which is how to re-run it.
- **Sources:** `docs/security/scan-report-v4.3.0-2026-12-06.md` (format, carried items), `docs/maestro-user-stories.csv` (MAE-179, MAE-298 and the carried rows), `docs/findings/e3-s{1,2,3,4}-critique-2026-12-06.md` (items left open), module docstrings of `ui/auth.py`, `ui/masking.py`, `ui/safe_write.py`, `sources/sync.py`, `ui/source_sync.py`.

**Verdict: GO once this PR is merged (#129, MAE-179, e3 S7; the scan PR #128 is already on `main`); MAE-166 remains a carried user action.** Until #129 is on `main` the tag waits. *Updated 2026-12-07 by e3 S7: MAE-179 landed in S7 (#129).* The e3 delta adds 11 routes and the first routes that write project configuration. All 11 sit behind the unchanged guard: 401 without the session cookie, 403 for a foreign `Host`, 403 for a foreign `Origin` on every mutation, 413 over 64 KiB or without a length (§4, 122 route-level tests). A mutation that carried the cookie but no `Origin` reached its route at scan time; that was the reach of **V4-13 (Medium, MAE-179)**. MAE-179 landed in S7 (#129): the cookie alone now answers 401 `session_mismatch`, and the pinned test is flipped. No planted secret reaches any e3 response, header, SSE frame (replayed or on the live stream) or log line once the fixes in §12 are in. The scan and its critique found **two Medium and seven Low** findings in the delta, all fixed on this branch. **V4-02 (Medium)**: a source name in `~/.open-maestro/sources.yaml` such as `team/../../../victim` made Sync now, `maestro --sync-sources` or a console start **remove `~/victim`** (reproduced). **V4-14 (Medium)**: the masking regex added by the V4-03 fix was quadratic; one agent file with an 80 KB `description` held `GET /api/admin/agents` for 4.7 s on the event loop. **V4-01 (Low)**: a corrupt `capabilities.yaml` had its offending value quoted back in `config_error.message`. **V4-03 (Low)**: masking kept a piece of a token that held a raw `#`, `?` or `/`, and an scp-style user holding `+`, `/` or `=`. **V4-04 (Low)**: a non-mapping `mcpServers` turned `GET /api/admin/mcp` into a 500 and stopped console start. **V4-06 (Low)**: `capabilities.yaml` was parsed at any size on every request. **V4-08 (Low)**: a source `subdir` could leave the checkout. **V4-15 (Low)**: the V4-03 fix redacted benign URLs whole. **V4-16 (Low)**: a mis-shaped `sources.yaml` was a 500 and a start-up crash, and V4-02's skip erased the skipped entries on the next save. **Release dependencies:** **MAE-179** (bind the session to its port, OQ-e3-3, MAE-298 AC) landed in S7 (#129), separately from this slice because it changes `POST /api/auth`, the SPA and the SSE handshake (§10). **MAE-166** (rotate the dashboard key in public history, e0 High) is still `Backlog` and needs the owner's action: the owner confirms the rotation or accepts the risk again in writing for v4.4.0. There are no dependency changes since v4.3.0. Runtime SCA is clean (pip-audit 0, `npm audit --omit=dev` 0). The dev-only `minimatch` Low from v4.3.0 is unchanged. Neither SAST tool reports anything new except one bandit false positive (B506 on a `SafeLoader`).

## 1. Scope

`git diff --stat v4.3.0..main -- src ui/src pyproject.toml uv.lock ui/package.json ui/package-lock.json` gives **112 files, +9,556/−610**. `ui/auth.py`, `ui/sse.py`, `events/redact.py` and `.github/` have **no diff** since v4.3.0. No dependency file changed (empty diff on `pyproject.toml`, `uv.lock`, `ui/package.json`, `ui/package-lock.json`).

| Area | Files reviewed by hand |
|---|---|
| S0 shared | `ui/masking.py` (new), `ui/safe_write.py` (new), `project_state.py` (`ensure_state_gitignore`), `mcp/config.py` (`resolve_mcp_config`), `ui/app.py` (four routers), `ui/bootstrap.py` (`ConsoleContext` fields), demo `dot-open-maestro/{capabilities.yaml,mcp.json}` |
| S1 settings | `ui/console_settings.py`, `ui/routes/settings.py` |
| S2 models | `ui/routes/admin_models.py`, `config/capability_writer.py`, `config/capability_files.py`, `config/capabilities.py` (`load_checked`), `runtime/availability.py`, `ui/routes/catalog.py`, `ui/routes/project.py`, `turns/service.py` (`config_error_notice`) |
| S3 registry and sync | `ui/routes/admin_registry.py`, `ui/source_sync.py`, `sources/sync.py`, `sources/config.py`, `agents/{definition,loader,registry}.py` (`origin`) |
| S4 usage | `ui/routes/usage.py`, `turns/usage_rollup.py`, `turns/records.py` (`load`, `cost_basis`), `ui/run_attribution.py`, `ui/followup_seed.py`, `runtime/claude_cli.py` (`claude_cost_basis`) |
| UI | `ui/src/screens/admin/**` (text nodes only; `grep innerHTML ui/src`: none), `ui/src/api/*Queries.ts` (same-origin `apiFetch`) |

### Route inventory (`docs/api/openapi.json`, `v4.3.0` → `main`)

| # | Method and path | Slice | Writes | Path ids |
|---|---|---|---|---|
| 1 | `GET /api/console/settings` | S1 | no | — |
| 2 | `PATCH /api/console/settings` | S1 | `.open-maestro/console.yaml` | — |
| 3 | `GET /api/admin/models` | S2 | no | — |
| 4 | `PATCH /api/admin/capabilities/{model_id}` | S2 | `.open-maestro/capabilities.yaml` | `model_id` |
| 5 | `POST /api/admin/quota/clear` | S2 | in-memory set | — |
| 6 | `GET /api/admin/agents` | S3 | no | — |
| 7 | `GET /api/admin/sources` | S3 | no | — |
| 8 | `GET /api/admin/skills` | S3 | no | — |
| 9 | `GET /api/admin/mcp` | S3 | no | — |
| 10 | `POST /api/admin/sources/{kind}/{name}/sync` | S3 | `~/.open-maestro/sources/<kind>-<name>`, `sources.yaml` | `kind`, `name` |
| 11 | `GET /api/usage` | S4 | no | — |

Changed, not new: `GET /api/models` and `GET /api/project` (additive `config_error`), `GET /api/runs/{id}` (additive `cost_basis`), SSE event `admin.sources.synced` (new). `tests/test_ui_admin_security.py::test_inventory_matches_the_app` pins this list against the app's router table (`app.routes`, descending into included routers, so a route hidden from OpenAPI and the bare prefixes count too), so a later route under `/api/admin`, `/api/console` or `/api/usage` fails the test until it has a row.

## 2. Method

| Layer | What ran | Result |
|---|---|---|
| SAST (Python) | `uv run --with bandit bandit -q -r src -ll` (bandit 1.9.4); also `-l` over the 47 delta `.py` files | 8 at `-ll` (7 as in v4.3.0 + 1 new false positive, §7) |
| SAST (Python + TS + secrets) | `uv run --no-project --with semgrep semgrep --metrics=off --config p/python --config p/typescript --config p/secrets src ui/src --json` (semgrep 1.188.0) | 5 results, 0 errors, 387 files: the same rules and lines as v4.3.0 |
| SCA (Python) | `uv export --frozen --all-extras --format requirements-txt --no-hashes`; `uv run --with pip-audit pip-audit -r reqs.txt --no-deps --disable-pip -f json` | 58 entries, 57 audited (the editable project skipped), **0 vulns** |
| SCA (npm) | `cd ui && npm audit --omit=dev --json`; `npm audit --json` | prod **0**; full tree 1 Low (dev only, unchanged) |
| Secrets in history | `git log -p v4.3.0..HEAD \| grep -nE 'AKIA[0-9A-Z]{16}\|sk_live_[0-9A-Za-z]{24}\|ghp_[0-9A-Za-z]{36}\|glpat-[0-9A-Za-z_-]{20}\|sk-ant-api[0-9]{2}-[0-9A-Za-z_-]{20,}\|xox[bp]-[0-9A-Za-z-]{10,}\|AIza[0-9A-Za-z_-]{35}\|-----BEGIN [A-Z ]*PRIVATE KEY'` at the branch head (29,103 lines) | 1 hit, a **test sentinel** (`AGENT_DESC_KEY = "sk-ant-api03-zqPLANT-agentdesc-96"`, `tests/test_ui_admin_redaction.py`); no real key. Sentinels built by concatenation (`"sk-ant-api03-" + "Q" * 40`) do not match a literal pattern |
| Route tests (new) | `tests/test_ui_admin_security.py` (122), `tests/test_ui_admin_redaction.py` (5: 3 full sweeps, the GET coverage pin, one live-SSE test), `tests/test_ui_masking_properties.py` (275) | all pass (§4, §5) |
| Probes | Scratch scripts: config-error echo (11 corrupt files), hostile path ids per route, source-name traversal with a real `~/victim`, YAML alias expansion on read and on a capability PATCH | §5 |
| Not run | gitleaks, detect-secrets (not installed); SBOM refresh (no dependency change); `semgrep p/github-actions` (CI unchanged) | — |

**Sentinel strategy (redaction sweep).** One fixture project plants **29 distinct sentinels**, one per place a credential can sit. The `zqPLANT-…` prefix matches no redaction pattern, so these sentinels test the structural masking rather than the shape-based redactor. The rest are `sk-ant-`/`sk-proj-` shapes. The places are:

- **`mcp.json`:** an env value, the value after `--api-key`, the value after `--auth` (the AC's literal password), `--auth=<value>`, a `command` with `--token <value>`, and an http server URL with userinfo, a query token, a token-shaped path segment and a fragment. Also an `Authorization: Bearer` header value and a non-dict server.
- **`capabilities.yaml`:** a key pasted into `api_key_env`, and a `base_url` with userinfo and a query key. Two corrupt variants quote a planted value and a planted token URL in the loader's error.
- **`~/.open-maestro/sources.yaml`:** an https URL with userinfo and `private_token=`, and an scp-style `user@host:repo`.
- **Other files and the environment:** an extra key in `console.yaml`, and `dashboard.project_token` in `config.yaml`. In the environment: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `MAESTRO_DASHBOARD_API_KEY`, `TRACKER_TOKEN` and `OPEN_MAESTRO_UI_TOKEN`.
- **Agents and records:** an agent `description` with a token URL and an `sk-ant-` key, and a run record with a secret in its prompt, error and excerpt (V4-11).

`git` is a fake on `PATH` that echoes **every argument** it receives (the URL included) into its error. The sweep collects the following, and asserts that none contains any sentinel and that no planted file appears verbatim in a body:

- the status line, every header and the body of every e3 GET, `/api/models` and `/api/project`;
- each refusal of each mutation: 428, 409 `drift`, 422 `unknown_pin`, `invalid_request`, `invalid_capability`, `field_not_editable` and `config_error`, and 404 `unknown_model` and `unknown_source`;
- two failing syncs (202, then `failed`);
- every SSE frame (serialised through `to_sse`), and, in a separate test, the live `GET /api/events` stream on a real socket while both syncs fail;
- the captured log.

Positive controls make a broken planting fail the sweep instead of passing it vacuously: each sentinel is asserted present in its raw file, and each planted file is asserted read by its route (`tracker`, `remote`, `broken` in `/api/admin/mcp`; `priv`, `scp` in sources; the planted agent; the record counted by `/api/usage`; `deepseek-flash` in `/api/admin/models`).

## 3. Threat model (delta from v4.3.0)

The v4.3.0 model still holds: a loopback console, one operator, and a process running as the operator is out of scope. e3 adds three things:

1. **Console routes that write files.** `console.yaml` and `capabilities.yaml` are written in the project's `.open-maestro/`. `sources.yaml` and the checkouts are written in `~/.open-maestro/`.
2. **Views that read credential-bearing configuration.** These are `mcp.json`, `capabilities.yaml` endpoints, `sources.yaml` URLs and the environment.
3. **Git runs on request.** It runs against URLs from `sources.yaml`.

| Attacker | Goal | Controls that hold | Gaps (this scan) |
|---|---|---|---|
| **Malicious page in the operator's browser** | CSRF on the writers, read config | Guard unchanged: Host allow-list, Origin on mutations, `SameSite=Strict`, 64 KiB cap; §4: every route 401/403/413 | — |
| **Another local listener holding a leaked cookie** (CS-01) | Replay the cookie from a non-browser process | — | **MAE-179** landed in S7 (#129). Impact before the fix grew in e3: a replayed cookie can now rewrite `console.yaml` and `capabilities.yaml` (gitignored, backed up) and start a `git` fetch of a configured URL (V4-13) |
| **Writer of `~/.open-maestro/sources.yaml`** (a hand edit, a script, an agent that can write to HOME) | Delete or redirect files | URL masking, argv-only git, `--` before URLs, ceiling dirs, process-group kill | Source name and kind used verbatim in the checkout path, and a non-checkout dir there is removed (**V4-02**, fixed); `subdir` leaves the checkout (**V4-08**, fixed); a mis-shaped file stops the console and skipped entries are erased (**V4-16**, fixed) |
| **Author of a project file** (`capabilities.yaml`, `mcp.json`, a cloned repo's committed `.open-maestro/`) | Show secrets on screen, break the console | Allowlist projections, `[REDACTED]`, `display_path`, degrade to the packaged catalogue | Loader error quotes the value (**V4-01**), non-mapping `mcpServers` → 500 (**V4-04**), an unbounded `capabilities.yaml` parsed per request (**V4-06**), all fixed |
| **A remote git server** | Inject text into the console | Fixed message vocabulary; `mask_text` over git output; HOME shown as `~` | scp user with `+/=` kept in free text (**V4-03**, fixed); a long agent description or git message made masking quadratic (**V4-14**, fixed) |

## 4. Auth result per route (MAE-298 AC2)

All results below come from `tests/test_ui_admin_security.py` on the branch head. The client is in-process, and every refusal is decided in `GuardMiddleware` before the route runs. The "Origin" and "413" columns apply to mutations only, so GET rows read "n/a".

| # | Route | No cookie | Foreign Host ×4 ¹ | Foreign Origin ×4 ² | Body 64 KiB + 1 | If-Match | Hostile path id ³ |
|---|---|---|---|---|---|---|---|
| 1 | `GET /api/console/settings` | 401 | 403 `forbidden_host` | n/a | n/a | — | — |
| 2 | `PATCH /api/console/settings` | 401 | 403 | 403 `forbidden_origin`, dir unchanged | 413 | 428 ×4 ⁴; 409 `drift` | — |
| 3 | `GET /api/admin/models` | 401 | 403 | n/a | n/a | — | — |
| 4 | `PATCH /api/admin/capabilities/{model_id}` | 401 | 403 | 403, dir unchanged | 413 | 428 ×4; 409 `drift` | 404 `unknown_model` or 405; no `open`/`stat` of the id |
| 5 | `POST /api/admin/quota/clear` | 401 | 403 | 403 | 413 | — | — |
| 6 | `GET /api/admin/agents` | 401 | 403 | n/a | n/a | — | — |
| 7 | `GET /api/admin/sources` | 401 | 403 | n/a | n/a | — | — |
| 8 | `GET /api/admin/skills` | 401 | 403 | n/a | n/a | — | — |
| 9 | `GET /api/admin/mcp` | 401 | 403 | n/a | n/a | — | — |
| 10 | `POST /api/admin/sources/{kind}/{name}/sync` | 401 | 403 | 403 | 413 | — | 404 `unknown_source` or 405; no FS access; ≤ 127 B |
| 11 | `GET /api/usage` | 401 | 403 | n/a | n/a | — | — |

Each of the four mutations is also sent with a chunked body and no `Content-Length` (413 `payload_too_large`) and with the cookie but **no `Origin`**. At scan time the latter reached the route (the V4-13 reach). MAE-179 landed in S7 (#129), and the test is now `test_a_mutation_without_origin_needs_the_session_header`: cookie only, no `Origin` → 401 `session_mismatch`; cookie plus `X-Maestro-Session`, no `Origin` → reaches the route, as the AC allows.

¹ `evil.example`, `evil.example:<port>`, `127.0.0.1:<port+1>`, and `localhost` without a port.
² `https://evil.example`, `http://127.0.0.1:<port+1>`, `http://localhost:<port+1>`, and `null`.
³ The hostile ids are encoded `../`, `..x..`, encoded absolute `/tmp/…`, `%00`, `claude-haiku%00`, encoded backslashes, and 300 characters. Measured: an encoded `/` gives **405** (the decoded path matches no route). Every other id gives **404** with a 64–127-byte body.
⁴ The four 428 cases are an absent header, an empty header, `""`, and whitespace.

The `fs_spy` fixture wraps `open`, `os.open`, `os.stat` and `os.lstat`. It proves the spy is live when the route ran (it saw `capabilities.yaml` or `sources.yaml` being read) and that no recorded path carried the hostile id or a NUL. `{model_id}` is looked up in `CapabilityRegistry.models` (`config/capability_writer.py:318-320`). `{kind}/{name}` is looked up in `SourceRegistry.get` (`ui/routes/admin_registry.py:196`). Neither is ever joined to a path. `sync_now` echoes `kind[:64]` in its 404 (request input, never config; same class as MAE-270).

## 5. Findings

Severity is rated for the v4.4.0 deployment. `file:line` refers to `main` at `4ce85b3` unless marked "branch". No CSV story covers V4-01 to V4-04, V4-06, V4-08 or V4-14 to V4-16. They are fixed under **MAE-298**, so no new story is proposed.

| ID | Sev | Finding | Location | Source | Exploit sketch / evidence | Recommendation | Status |
|---|---|---|---|---|---|---|---|
| V4-02 | **Medium** | **A source name or kind in `sources.yaml` could point a sync at any directory, and the sync removes it.** `GitSource.checkout_path` is `sources_dir() / f"{kind}-{name}"` with both fields taken verbatim from `~/.open-maestro/sources.yaml` (`_source_from_dict`: `str(data["name"])`). e3 S3 (critique #1) made `_sync` remove a directory that has no `.git` before cloning. So a name such as `team/../../../victim`, with `agents-team` checked out, resolves to `~/victim`, and Sync now, the CLI sync (`maestro --sync-sources`, or any CLI run without `--skip-sync`) or the start-up sync `rmtree`s it. The same applies to `kind`. | `sources/sync.py:124` (`checkout_path`), `:303` (`_bounded` → `_remove`), `:457-460` (`_sync` → `_remove`), `:512-516` (`remove_source`); `sources/config.py:121-123` | manual + **probe** | Probe on a temp HOME: entry `{name: 'team/../../../victim', kind: agents}`, `agents-team/.git` present, `~/victim/keep.txt` present. `sync_source` printed "… has no .git, so it is not a checkout; cloning afresh". **Result: `victim exists after sync: False`.** The precondition is a write to the operator's HOME config (outside the project deny rules), so this is not reachable from a browser. | Validate name and kind as one path segment; refuse removal outside `sources_dir()`. After the critique: an allowlist `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`, `realpath` + `is_relative_to`, a symlink is never a checkout (git ran in a link's target), and `--add-agent-source https://h/x/..` is a one-line error, not a traceback | **Fixed** (§12) |
| V4-01 | Low | **A served capability-file error quoted the offending value.** `ModelCapability.from_dict` errors (`Invalid Tier value: '<v>'`, `could not convert string to float: '<v>'`) were embedded as `model 'id': {exc}`. Only `redact_text` ran over them, not `url_text` as DN-e3.10 asks, so a URL with userinfo or a query token passed whole. The message reaches `GET /api/models`, `GET /api/project` and `GET /api/admin/models`, the 422 `config_error` refusals, and the run record's notice (`turns/service.py:125`). | `config/capability_files.py:69` (`redact_text(self.reason)`), `:213` | **redaction sweep** + probe | 11 corrupt files. `tier: <v>` → `"model 'claude-haiku': Invalid Tier value: '<v>'"`. `cost_level: https://<u>@h/x?t=<q>` → the whole URL in `message`. The sweep failed on 6 response bodies (both variants × 3 routes). | Serve a reason without quoted literals, through `mask_text`; keep the value in the local log | **Fixed** (§12) |
| V4-03 | Low | **Masking kept a piece of a token in two shapes.** (a) A raw `#`, `?` or `/` inside a URL's userinfo ends the authority early, so `urlsplit` took the token's first piece as the host: `https://tok_/Zq…@git.example.com/x` gave `https://tok_/[REDACTED]/x`, and `https://ghp_ab#cd@host` gave `https://ghp_ab`. (b) In free text, an scp-style remote whose user held `+`, `/`, `=` or `%` was not matched at all, so the whole `user@host:path` stayed. | `ui/masking.py:108-137` (`mask_url`), `:49` (`_SCP_IN_TEXT_RE`) | **property tests** | Found by `test_mask_url_never_keeps_a_secret_with_unencoded_delimiters` (8 forms) and `test_scp_remote_in_text_with_any_user_shape` (3 frames). Shape (a) is a malformed URL that git would also misparse. Shape (b) is a base64-ish token as the scp user. | (a) `[REDACTED]` when an `@` sits outside a parsed authority that does not read as a lower-case host (refined by V4-15); (b) take any user up to a delimiter, bounded (V4-14) | **Fixed** (§12) |
| V4-04 | Low | **A non-mapping `mcpServers` broke the MCP view and console start.** `resolve_mcp_config` did `dict(data["mcpServers"])` after its guarded parse, so `{"mcpServers": 5}`, `null` or a string raised `TypeError`/`ValueError` and a list of two-character strings became servers. | `mcp/config.py:76` | manual + test | `GET /api/admin/mcp` → **500** (`TypeError: 'int' object is not iterable`). `load_mcp_config` at start-up raises the same way. | Skip such a file with a warning, like an unparsable one. After the critique: the file stays the one in effect with no servers, `GET /api/admin/mcp` names it in `config_error` with a fixed reason, and a lower-priority file is no longer used instead | **Fixed** (§12) |
| V4-05 | Info | **Absolute paths in two Admin fields.** `AdminProjectFile.path` is `str(path)` (`/Users/<name>/…/.open-maestro/capabilities.yaml`), and `AdminMcp.file` is absolute when the MCP file is outside HOME. S2 L2 fixed `config_error.file` but not these. The operator's own paths on an authenticated loopback page are not secrets. | `ui/routes/admin_models.py:81,89`; `ui/routes/admin_registry.py:159` | manual | — | Optional: `display_path` for both (contract string, no shape change) | Open (optional) |
| V4-06 | Low | **YAML anchors and aliases are not rejected (S1 critique #6), and the capability file is read without a size cap on GET.** Probe: a 10⁸-node alias tree (503 B) under a model entry loads in 0.01 s at 37 MB RSS. A capability PATCH on that entry takes 0.14 s, RSS stays at 37 MB, and the file stays 492 B. PyYAML keeps references and nothing in the path deep-copies lists. `console.yaml` reads are capped at 64 KiB (`STATE_FILE_MAX_BYTES`); `capabilities.yaml` reads through `load_checked` are not. | `config/capability_files.py:113-126` (`_load_yaml`), `ui/safe_write.py:82` | probe | — | Read at most 64 KiB (`STATE_FILE_MAX_BYTES`); a larger file is `config_error` `too_large`. Critique #9 measured a plain 3.9 MB file at 12 s per `load_checked` | **Fixed** (§12) |
| V4-07 | Info | **Name heuristics in masking.** An env or header *name* and an `api_key_env` value are shown when they look like names. That means env-name or header-name characters and not secret-shaped (20+ characters mixing lower case and digits, or a redactor pattern). A pasted key **without a digit**, or one shorter than 20 characters that is identifier-shaped, is shown as a name. Issued tokens (GitHub, GitLab, OpenAI, Anthropic, Slack, AWS) all carry digits and have 20+ characters. | `ui/masking.py:80-89` (`_secret_shaped`), `:176-187` (`_names`) | property tests | — | Documented in the property tests; no change | Accepted |
| V4-08 | Low | **A source's `subdir` is not validated.** `content_path = checkout / subdir`, so `subdir: ../../..` makes the agent or skill loader read markdown from outside the checkout. This is read-only, needs the same HOME write as V4-02, and loads agent definitions the operator already trusts by configuring the source. | `sources/sync.py:131-137` (`content_path`) | manual | — | `subdir` must be relative with no `..` part (`GitSource.__post_init__`) | **Fixed** (§12) |
| V4-09 | Info | **Writer rules hold from the route** (MAE-298 AC "writer rules"). Gitignore first: `ensure_state_gitignore` runs before any write and is created with `os.link` (no replace). The write is refused if `.gitignore` is a link or missing. A tracked file gives 409 `tracked_by_git` unless `confirm_tracked` is set, and git failures fail closed. An untracked, unignored file gives 409 `state_not_ignored`. Symlinks: the state dir, the target and the lock file are refused (`O_NOFOLLOW`); the read under the lock refuses a link swapped in while waiting; backups use `O_EXCL`. Mode: the existing mode is kept (new files 0644). Backups: the first `.bak` is kept forever and timestamped copies are capped at 5. Locks: an in-process lock plus `flock` on `<file>.lock`, with a 10 s timeout and 409 `locked`. Writes are atomic: temp file, fsync, `os.replace`, then a directory fsync. Drift is re-checked under the lock. | `ui/safe_write.py:205-238,322-372,375-458,460-509`; `project_state.py:15-45` | tests + manual | Route-level tests: a write changes only files directly in `<project>/.open-maestro/` (whole tmp tree + HOME diffed) and leaves `.gitignore`; a symlinked `console.yaml` or `capabilities.yaml` → 409 `symlink_refused`, target unchanged; tracked → 409, then 200 with `confirm_tracked` | — | — |
| V4-10 | Info | **Sync now's process control and cleanup** (MAE-298 AC). One monotonic deadline (60 s, `OPEN_MAESTRO_SYNC_DEADLINE_SECONDS`) is shared by every git call. Each git call runs with `start_new_session=True`; on expiry or cancel, `killpg` sends TERM, waits a 5 s grace, then sends KILL, with a group-alive check that is safe against pid reuse. A first clone's directory is removed on abort, and only `*.lock` files that were new since the start are removed from an existing checkout. Other protections: `GIT_CEILING_DIRECTORIES` at the cwd's parent; inherited `GIT_DIR`, `GIT_WORK_TREE` and similar dropped; `--` before every URL; argv only; `gc.auto=0`, `maintenance.auto=false`. A run cannot see its registry swapped mid-launch (`_swap` under `RunManager._active`). One sync at a time (409 `sync_in_progress`), none while a run holds the slot (409 `run_in_progress`), none on the demo (409 `disabled_in_demo`). The removal itself is now bounded to `sources_dir()` (V4-02). | `sources/sync.py:53`, `:179-243` (`_run_git`, `start_new_session` at `:230`), `:245-282` (`_kill_group`), `:284-310` (`_bounded`); `ui/source_sync.py:169-280`; `ui/routes/admin_registry.py:182-206` | manual + S3 tests (`test_ui_admin_sync.py`, `test_sources.py::TestBoundedSync`, `TestCheckoutGuard`, `TestGitArgumentInjection`) | — | — | — |
| V4-11 | Info | **Records are untrusted input to `/api/usage`.** `RunRecordStore.load` uses a `SafeLoader` (`CSafeLoader` when present), validates with pydantic and skips bad files. Group labels come from validated fields. `group_by` is checked against `GROUP_BYS` (422), and `since` through `parse_stored` (422; never raises since V3-01). Attribution uses the requested source id, never the record's own `id` (S4). A non-finite or negative cost counts as unpriced (S4 critique #1, fixed in S4), and an unknown `cost_basis` is coerced to `unknown` instead of hiding the record (#3). | `turns/records.py:78,561-572`; `turns/usage_rollup.py`; `ui/routes/usage.py:31-59` | manual + S4 tests | — | — | — |
| V4-12 | Info | **Scanner hits: one new false positive, the rest unchanged.** bandit `-ll` reports 8 hits: 7 are the v4.3.0 set (B608 ×3 help text, B324 ×2 e0 L-08, B310 e0 FP, B104 V2-13 FP); the new one is **B506 `turns/records.py:566`**, `yaml.load(…, Loader=_SAFE_LOADER)` where `_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)` (`:78`), a false positive. bandit `-l` on the delta adds B404/B603/B607 for the two new `git` callers (`ui/safe_write.py:244`, `sources/sync.py:231,254`): fixed argv, no shell, `--` separators. semgrep: 5 results, the same rules and lines as v4.3.0 (sha1 ×2 L-08; logger-credential ×3: e0 L-09 + 2 FP). npm: `minimatch` GHSA-3924-r96c-gp9w Low, dev only, fix available (unchanged). | — | tools | — | — | e0 L-08/L-09 unchanged; minimatch → **MAE-170** pass |
| V4-13 | **Medium** (carried CS-01) | **MAE-179's impact grows with e3.** A cookie replayed from another loopback port (CS-01) can now also PATCH `console.yaml` and `capabilities.yaml` (project files, gitignored, backed up, If-Match needed but readable with the same cookie), clear the quota set, and start a `git` fetch of a configured source URL. Browser requests from another port are still refused (Origin/Host, §4); a request with the cookie and no `Origin` reaches every e3 mutation (pinned test, §4). | `ui/auth.py:155-176` (Origin checked only when present) | manual | — | Release dependency (§10, §11) | **Fixed: MAE-179 landed in S7 (#129)** |
| V4-14 | **Medium** | **The V4-03 scp regex was quadratic.** The fix widened the user part to `[^\s'"<>`()\[\]{}@]+` and let a match start after `=`, `,` or `:`, so on text with no `@` the engine rescanned the rest of a run from every such delimiter. `mask_text` ran it before `redact_text`'s 4 KB cap. Every Admin free-text field passes through it on every request (agent descriptions, sync and config errors). | branch before the fix: `ui/masking.py:52-54` (`_SCP_IN_TEXT_RE`), reached from `ui/routes/admin_registry.py:73` | critique #1 + **probe** | `"a=" * 20000` 1.1 s, 100 KB 6.5 s (main: 1 ms). One agent file with an 80 KB `description` made `GET /api/admin/agents` take 4.7 s, blocking the event loop on every request. A remote source repo and a project file author both control such text. | Cap the text before any regex; bound the user; start a match only after whitespace, a quote or a bracket | **Fixed** (§12): `mask_text` on seven adversarial 100 KB inputs 0.01–0.9 ms; the 80 KB `GET /api/admin/agents` 0.4 ms (was 4,737 ms at `85c26ea`, same machine) |
| V4-15 | Low | **The V4-03 fix redacted benign URLs whole.** Any `@` outside the parsed netloc gave `[REDACTED]`: `https://github.com/@user`, `https://registry.npmjs.org/@scope/pkg`, `…?email=a@b`, `…#frag@x` lost their host and path in Sources, Models and sync messages, and `email=foo@bar.com:25` lost its `email=` prefix. A regression of the control, not a leak. | branch before the fix: `ui/masking.py:133-136` | critique #2 | — | Keep the parsed result when the authority reads as a lower-case host; keep a `key=` before an scp user | **Fixed** (§12) |
| V4-16 | Low | **`sources.yaml` was loaded without a shape check, and V4-02's skip erased entries.** A list root, `sources: 5` or an unparsable file raised in `SourceRegistry.load` (500 on `GET /api/admin/sources`; `bootstrap.load_agent_registry` stopped console start), and an unparsable file was then overwritten by the start-up save. The entries V4-02 skips were dropped by `save()` on the first start-up sync, Sync now or CLI add. Same class as V4-04, in the sibling file. | `sources/config.py:60-71`; `ui/bootstrap.py:102,113`; `cli.py:868-905` | critique #3, #4 | Probed by the critique: `AttributeError`/`TypeError` on each shape | Empty registry with `config_error`, start-up warns and continues, `save()` refuses to overwrite a file it could not load; skipped entries and other top-level keys are written back as read; `GET /api/admin/sources` names the file in `config_error` | **Fixed** (§12) |

### Severity summary

| Severity | Count | Open (story) |
|---|---|---|
| Critical | 0 | — |
| High | 0 new | carried: e0 S-01 → **MAE-166** (Backlog; owner action) |
| Medium | 2 new (V4-02, V4-14, both **fixed**); V4-13 carried | CS-01 / V4-13 → **MAE-179** landed in S7 (#129), CS-02 → **MAE-180** (Backlog) |
| Low | 7 new (V4-01, V4-03, V4-04, V4-06, V4-08, V4-15, V4-16, all **fixed**) | — |
| Info | 6 | V4-05 optional |

### Items the slice critiques left open (security lens)

| Critique item | Status at this scan |
|---|---|
| S1 #6: YAML aliases not rejected | Accepted for aliases (bounded on read and on write, measured); the file itself is now capped at 64 KiB (V4-06, fixed) |
| S2 L2: absolute paths in `config_error` | Fixed in S2 (`display_path`). The parse-error 422 in `capability_writer.py:328-331` still named the absolute path; it now names the file (branch). `project_file.path` stays absolute (V4-05) |
| S3 #9: scp-style user survives masking | Fixed in S3 for plain users; the `+/=` and `/` user shapes are fixed here (V4-03) |
| S3 #16: QA fixture script may overwrite the real `sources.yaml` | Test tooling only, not shipped; unchanged |
| S4 init frames | Checked in S4: no secrets, emails, account ids or real session ids in `claude-init-*.ndjson` |
| S4 #1 non-finite cost, #3 strict `cost_basis` | Fixed in S4 |

## 6. Redaction result (MAE-298 AC1, plan X-4)

`tests/test_ui_admin_redaction.py` runs three variants (valid capability file, corrupt with a quoted value, corrupt with a token URL). Each variant makes 32 requests: 12 GETs, 15 mutation refusals or successes, and two failing syncs with a listing after each. It also captures every SSE frame and the log; a fourth test reads the live `GET /api/events` stream on a real socket while both syncs fail. **Before the V4-01 fix, the two corrupt variants failed on 6 bodies. After the fixes, all 29 sentinels are absent from every status line, header, body, frame and log line, and no planted file is served verbatim.** The sweep also asserts:

- no response is a 5xx;
- the expected status set appears: 200, 202, 404, 422 and 428, plus 409 when the file is valid (a corrupt file answers 422 `config_error` before any drift check);
- both syncs end `failed` with a `failed` SSE frame;
- `config_error.file` is `.open-maestro/capabilities.yaml`;
- the positive controls of §2 hold (each sentinel is in its raw file; each planted file is read).

`test_every_e3_get_is_covered` pins the GET list against the app.

Masking properties (`tests/test_ui_masking_properties.py`, 275 cases, seeded and reproducible; `hypothesis` is not a dev dependency):

- **Secrets:** 70 per sample, in GitHub, GitLab, Anthropic, Slack and AWS-like shapes plus short passwords, and a second sample with an unencoded `#?/+%=:;!$&'()*,~`.
- **URL forms:** 26, covering IDN hosts (punycode and raw Unicode), percent-encoded userinfo and query, userinfo, `oauth2:`, port and query, `private_token=`, fragment, `x-oauth-basic`, an upper-case scheme and host, `ssh://`, `git+ssh://`, `file://` with query and with userinfo, IPv6 with and without a zone id, padding, `wss://` and two scp forms. Each is run with and without the path.
- **Free text:** seven frames, plus scp remotes in text.
- **Other inputs:** env and header assignment lines, the MCP projection (command, args, flags, env keys and values, header names and values, URL), non-mapping servers, and `api_key_env`; a 10 KB token in userinfo, query, scp user and bare text.

The property is that the masked output never contains the secret, or, for odd delimiters, any 4+ character piece of it. Two more properties guard the control itself: **benign preservation** (a URL whose `@` is in the path, query or fragment keeps its host and path; text with a `key=` before an scp user keeps the key; text with no remote is unchanged) and **linear time** (seven adversarial 100 KB inputs through `url_text` and `mask_text`, each under 50 ms; output capped at 8,192 chars plus `…[truncated]`).

## 7. Tool results (raw)

```
bandit 1.9.4 -q -r src -ll        8 issues (exit 1): B608 interactive.py:193,196,197; B324 basic_memory_client.py:135,310;
                                   B310 openai_sdk.py:232; B506 turns/records.py:566 (new, SafeLoader: FP); B104 ui/data_handling.py:29
semgrep 1.188.0 (p/python, p/typescript, p/secrets; src ui/src)
                                   5 results, 0 errors, 387 paths: sha1 basic_memory_client.py:135,310;
                                   python-logger-credential-disclosure merven_sync.py:327, supabase_publisher.py:85,179
pip-audit (58 entries, --no-deps)  "No known vulnerabilities found"; re-run with -f json: 57 audited, 0 vulns, 1 skipped (-e .)
npm audit --omit=dev               {info 0, low 0, moderate 0, high 0, critical 0}
npm audit (full tree)              low 1: minimatch GHSA-3924-r96c-gp9w, fixAvailable true (dev only, as v4.3.0)
git log -p v4.3.0..HEAD | grep -nE (pattern in §2)
                                   1 hit over 29,103 lines: tests/test_ui_admin_redaction.py AGENT_DESC_KEY (sentinel)
bandit 1.9.4 re-run at the branch head after the critique fixes
                                   the same 8 issues; interactive.py B608 now at :192,195,196 (one line removed above)
dependency files v4.3.0..main      no diff
```

## 8. Dependencies

There is no dependency change in e3 (`git diff v4.3.0..main -- pyproject.toml uv.lock ui/package.json ui/package-lock.json` is empty). The v4.3.0 §6 recommendation stands: keep `opentelemetry-api<1.46` until the `[ui]` extra gets a `fastapi>=0.165.2` floor, and track that under MAE-170.

## 9. Status of previously open items

| Item | Source | Status at this scan | Evidence |
|---|---|---|---|
| **MAE-166**: rotate the dashboard API key in public history (e0 S-01, **High**) | e0 | **Open: Backlog**, an owner action (Merven receiver). Nothing in the repository shows a rotation, and the receiver cannot be checked from here. v3.9.0–v4.3.0 shipped with it open. **Carried user action (§11).** | CSV `Backlog`; no MAE-166 commit in `v4.3.0..main` |
| MAE-169: dashboard receiver refuses an unauthenticated public bind (e0 S-06) | e0 | Open: Backlog | CSV |
| MAE-170: pip-audit in CI + SHA-pinned actions (e0 S-07, CS-07) | e0/e1 | **Open: Backlog.** `.github/` has no diff since v4.3.0: no audit job, and `uses:` entries are still mutable tags. Also covers the dev `minimatch` Low and the FastAPI floor / OTel cap lift. | `.github/workflows/ci.yml`; CSV |
| MAE-172 / MAE-173 (CS-03, CS-11) | e1 | Open: Backlog | CSV |
| **MAE-179**: bind the session to its port (CS-01, Medium) | e1 | **Landed in S7 (#129).** At scan time it was not on `main` (`grep X-Maestro-Session src ui/src`: none). Release dependency (§10, §11) met once #129 is merged. | git log; grep; CSV |
| **MAE-180**: launch token in argv on Linux (CS-02, Medium) | e1 | Open: Backlog (not in scope here) | CSV |
| MAE-268: a missing git object yields silent `unchanged` | v4.2.0 | Open: Backlog (not in scope here) | CSV |
| MAE-269: more secret-file names | v4.2.0 | Open: Backlog (not in scope here) | CSV |
| MAE-270: static catch-all 404 echoes the whole path | v4.2.0 | Open: Backlog. Sync's 404 echoes `kind[:64]` (cut, same class) | CSV |
| MAE-280 / MAE-281 / MAE-282 (V3-01..06) | v4.3.0 | **Done** | CSV |
| e0 L-04, L-08, L-09; V2-09; CS-08 | e0 / v4.2.0 / e1 | Unchanged | V4-12 |

## 10. MAE-179 dependency check (OQ-e3-3)

**Status: landed in S7 (#129).** The paragraphs below record the state at scan time: `ui/auth.py` has no diff since v4.3.0. The session is one random cookie per port (`om_session_<port>`), `AuthState.check` tests only that cookie, and the Origin check runs only when an `Origin` header is present (`ui/auth.py:155-176`). No `X-Maestro-Session` header, per-session secret or SSE ticket exists in `src` or `ui/src`.

**What MAE-179's AC needs, and its size.**

- **Server (`ui/auth.py`):** a per-session secret beside each cookie; every `/api/*` request except `/api/health` and `/api/auth` must carry it, or it gets 401; mutations without `Origin` are refused unless the header is present. About 60 lines.
- **API change:** `POST /api/auth` changes from `204` to `200` with a JSON body that carries the secret (OpenAPI, `schema.d.ts` and the contract test change).
- **SSE:** `GET /api/events` must take the secret as a query parameter or a short-lived ticket that is never logged. That means a ticket store plus a log filter, about 40 lines.
- **SPA:** `auth.ts` (keep the secret in `sessionStorage`), `api/client.ts` (send the header on every `fetch`), `events.ts` (ticket or query for EventSource), `screens/SessionExpired.tsx`. About 40 lines plus Vitest.
- **Tests:** 19 test files call `POST /api/auth` (20 at the branch head: the live-SSE test in `test_ui_admin_redaction.py` adds one), and `ui_console_support.console_client` plus the direct `httpx` clients would need the header. The mock server and the Playwright helpers need it too. New tests for cookie-only replay (401) and the browser flow.

Estimate: **about 350–450 lines across about 25 files, including an API change.** That is above the ~150-line, no-API-change bound for doing it inside this slice, and the plan puts it in e2.2 ("Out of scope: implementing MAE-179"). **It was not implemented.**

**Recommendation: release condition, not accept.** e3 is the release that adds writers and on-demand `git` to the set of things a replayed cookie can drive (V4-13). OQ-e3-3 is "decided-pending-PM: yes", and MAE-298's AC says "MAE-179 is merged on `main` before the tag, else the release waits". If the PM decides to ship without it, the accept must be written down, and it should name the new reach: config writes, quota clear and git fetch. Interim mitigations exist and need no code. Do not run other local services that log request headers on 127.0.0.1 while a console is open. Stop the console (the session dies with the process) when it is not in use.

## 11. Go / no-go

- **v4.4.0 release: GO once this PR is merged (#129, MAE-179); MAE-166 remains a carried user action.** No-go until then.
  1. **MAE-179** merged on `main` (OQ-e3-3; MAE-298 AC "else the release waits"). Landed in S7 (#129); met once #129 is merged.
  2. The scan branch (V4-01..V4-04, V4-06, V4-08, V4-14..V4-16 fixes and the tests) merged: met (#128).
  3. **MAE-166** (carried, e0 High): the owner confirms the dashboard key was rotated, or accepts the risk again in writing for v4.4.0. A user action, not a code change.
- **Recommended, not blocking:** V4-05 (small, optional); the rest of **MAE-170** (CI audit job, SHA-pinned actions, dev `minimatch`); **MAE-180**.
- **No new dependencies.** Runtime SCA is clean (pip-audit 0, npm prod 0), and no secrets were added to history.

## 12. Remediation

The fixes are on branch `feat/298-admin-security-pass`, based on `main` at `4ce85b3`, with one commit per finding. Each finding has a test that failed before the fix and passes after it. For V4-04 the route-level test was confirmed red with the fix reverted.

| Finding | Commit | Change | Tests (`tests/…`) |
|---|---|---|---|
| **V4-01** (Low) | `4d68975` | `CapabilityFileError` gains `served`, the reason without file values that `error()` serves. Entry errors replace every quoted literal with `[REDACTED]` (`entry_problem`); a `KeyError` names a snake_case field only. `error()` runs `mask_text` (`redact_text` + `url_text`, DN-e3.10) instead of `redact_text`. The exception text, used for the local log and CLI, still names the value. `capability_writer`'s parse-error 422 names the file, not its absolute path. (Branch: `config/capability_files.py:51-79` (`CapabilityFileError`), `:93-115` (`entry_problem`), `:243-245`.) | `test_ui_admin_redaction.py` (3 variants); `test_capabilities.py::test_entry_errors_never_quote_the_value[tier, relative-cost, url]`, `::test_entry_problem_names_a_missing_field_only`, `::test_a_url_in_a_yaml_error_is_masked` |
| **V4-03** (Low) | `be0cc34` | `mask_url` returns `[REDACTED]` when an `@` follows `://` but is not in the parsed netloc. `_SCP_IN_TEXT_RE` takes any user up to a delimiter (whitespace, quote, bracket, `@`), preceded by start, whitespace, quote, bracket, `,`, `=` or `:`. (Branch: `ui/masking.py:48-54,133-136`.) | `test_ui_masking_properties.py` (208, incl. `::test_scan_v4_03_*`); `test_ui_masking.py` unchanged and green |
| **V4-02** (Medium) | `83f13bd` | `GitSource.__post_init__` refuses a name or kind that is not one path segment (empty, `.`, `..`, `/`, `\`, NUL); the message does not echo the value, and the loader skips such an entry with a warning. `sync_source` and `remove_source` refuse a checkout path whose normalised parent is not `sources_dir()` (`_inside_sources`). (Branch: `sources/sync.py:121-130` (`__post_init__`), `:162-181` (`_check_segment`, `_inside_sources`), `:480`, `:545`.) | `test_sources.py::test_a_source_name_or_kind_that_is_not_one_segment_is_refused[6 cases]`, `::test_a_traversing_entry_in_sources_yaml_is_skipped_and_nothing_is_removed`, `::test_sync_never_removes_outside_the_sources_dir` |
| **V4-04** (Low) | `1ec55d1` | `resolve_mcp_config` skips a file whose `mcpServers` is not a mapping, with a warning. (Branch: `mcp/config.py:75-80`.) | `test_mcp.py::test_a_non_mapping_mcp_servers_value_is_skipped[5 cases]`; `test_ui_admin_security.py::test_a_malformed_mcp_file_keeps_the_mcp_view_up` |
| Route tests | `302f1bb` | `tests/test_ui_admin_security.py` (§4) | 114 at that commit (incl. the V4-04 route test) |

**Critique response** (`docs/findings/e3-s6-critique-2026-12-07.md`; commit subjects, since the branch is squash-merged):

| Finding | Commit | Change | Tests (`tests/…`) |
|---|---|---|---|
| **V4-14** (Medium), **V4-15** (Low) | `fix(security): masking is linear-time and keeps benign URLs with an @` | `url_text` cuts text to 8,192 chars (back to whitespace, `…[truncated]`) before any regex; the scp user is `{1,256}` and a match starts only at the text start or after whitespace, a quote or a bracket; a `key=` before the user is kept. `mask_url` keeps the parsed URL when the `@` is outside an authority that reads as a lower-case host (`_HOST_ONLY_RE`). (Branch: `ui/masking.py`.) | `test_ui_masking_properties.py::test_masking_is_linear_time[7]`, `::test_benign_url_with_an_at_survives[8]`, `::test_benign_text_keeps_its_prefix_and_words[4]`, `::test_a_long_token_is_never_kept`, `::test_the_cut_never_leaves_half_a_token`; `test_ui_admin_registry.py::test_a_huge_agent_description_does_not_stall_the_agents_view[4]` |
| **V4-16** (Low), V4-02 and V4-08 hardening | `fix(security): sources.yaml shape guard, non-destructive save and allowlisted names` | `SourceRegistry.load` returns an empty registry with `load_error` for an unparsable or mis-shaped file and keeps skipped entries (`rejected`, with their index) and other top-level keys; `save()` writes them back and refuses while `load_error` is set; one `sync_registry` helper for the CLI, the REPL and console start. `_SEGMENT_RE` allowlist; `_inside_sources` on `realpath` + `is_relative_to`; `_is_checkout` refuses a symlink; `subdir` relative without `..`; CLI add prints one line on a bad name. (Branch: `sources/config.py`, `sources/sync.py`, `cli.py`, `interactive.py`, `ui/bootstrap.py`.) | `test_sources.py::TestRegistryShape` (incl. the `bootstrap.load_agent_registry` start-up path and a valid + rejected entry surviving a console start), `::test_a_subdir_outside_the_checkout_is_refused[4]`, `::test_a_symlinked_checkout_is_not_a_checkout`, `::test_cli_add_with_a_url_that_names_no_segment_is_a_clean_error[3]`, 4 more allowlist cases; route level: `test_ui_admin_registry.py::test_sync_now_of_a_traversing_source_removes_nothing[4]` |
| V4-16 and V4-04 views | `fix(security): Admin sources and MCP views name a broken file in config_error` | `AdminSources.config_error` and `AdminMcp.config_error` (additive, optional; OpenAPI and `schema.d.ts` regenerated); `resolve_mcp_config_checked` stops at the first existing file and names why it gives no servers. (Branch: `ui/contract.py`, `ui/routes/admin_registry.py`, `mcp/config.py`.) | `test_ui_admin_registry.py::test_a_bad_sources_file_is_a_config_error_not_a_500[3]`, `::test_skipped_sources_are_reported_and_kept`, `::test_a_malformed_mcp_file_is_named_and_not_replaced`; `test_mcp.py` (no fall-through) |
| **V4-06** (Low) | `fix(security): a capabilities.yaml over 64 KiB is a too_large config_error, not parsed` | `_load_yaml` reads at most `STATE_FILE_MAX_BYTES` + 1. (Branch: `config/capability_files.py`.) | `test_capabilities.py::test_an_oversized_capability_file_is_a_config_error` |
| Test gaps (critique #11, #12, #13) | `test(security): router-table inventory, chunked and no-Origin mutations, live SSE and positive controls` | Inventory from `app.routes`; chunked and no-`Origin` mutation tests; positive controls; planted agent description and run record; live SSE test. | `test_ui_admin_security.py` (122), `test_ui_admin_redaction.py` (5) |


**Probes after the fix**, before → after:

```
config-error probe   tier: <v>                -> "… Invalid Tier value: '<v>'"   -> "… Invalid Tier value: [REDACTED]"
                     cost_level: https://<u>@h/x?t=<q>  -> URL whole in message  -> "… Invalid CostLevel value: [REDACTED]"
traversal probe      name 'team/../../../victim' -> loaded; ~/victim removed     -> "Skipping invalid source entry: source name
                                                                                     must be one path segment …"; ~/victim kept
hostile-id probe     (unchanged) encoded '/' -> 405; every other id -> 404, 64–127 B
alias probe          (unchanged) 10^8-node alias tree: load 0.01 s, PATCH 0.14 s, RSS 37 MB
regex probe (V4-14)  80 KB 'a=' agent description, GET /api/admin/agents: 4,737 ms -> 0.4 ms
                     mask_text, 100 KB of 'a=': ~6.5 s (critique) -> 0.01 ms; ' a=' (no cut to empty) -> 0.9 ms
shape probe (V4-16)  sources.yaml '- 1' / 'sources: 5': AttributeError/TypeError, 500 -> 200 with config_error; file unchanged
```

**Gates on the branch (after the critique response):** `uv run ruff check .` gave "All checks passed!", `uv run ruff format --check .` gave "336 files already formatted", and `uv run pytest -q` gave **4065 passed, 1 skipped** (3946 before the response). `AdminSources` and `AdminMcp` gained an optional `config_error`, so `docs/api/openapi.json` and `ui/src/api/schema.d.ts` were regenerated; `scripts/dump_openapi.py` and `npm run gen:api` then leave no diff. npm gates: `npm run lint` and `npm run typecheck` clean, `npm test` 454 passed (45 files). Permalink guard: `git diff origin/main | grep -c '^+permalink'` → 0.

**Carried, not fixed here:** **MAE-179** (since landed in S7, #129), **MAE-166** (owner action), **MAE-180**, **MAE-170**, **MAE-268**, **MAE-269**, **MAE-270**.
