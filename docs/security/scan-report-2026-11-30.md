# e0 Backend seams: security scan report

- **Date:** 2026-11-30
- **Epic / milestone:** `e0-backend-seams` / `implementation` (playbook prompt `impl-005`, "Run security scan gate")
- **Scanned commit:** `main` at `25f6dda` (after MAE-116 #35 and the QA report #36). The fixes in §5 are in this PR.
- **Environment:** macOS (Darwin 25.5.0), Python 3.12.13, uv, git 2.50.1. Scanners ran from a throwaway venv in the session scratchpad; none were added to `pyproject.toml`.
- **Sources:** `docs/security-scanning-parity-plan.md` (tool suite), `skills/universal/security/security-scanning/SKILL.md` § "Milestone scan gate (impl-005)" (gate rules), build plan §5 (`docs/build-plan-operator-console-2026-11-27.md`), design §7.7-§7.9 and R-3 (`docs/ui-operator-console-design-2026-11-26.md`).
- **SBOM:** [`docs/security/sbom-2026-11-30.json`](sbom-2026-11-30.json) (CycloneDX 1.6, 58 components, from `uv.lock`).

**Verdict: GO WITH CONDITIONS for QA handoff.** One High is still open: S-01, the dashboard API key in public git history. It is triaged to MAE-166, owned by the maintainer of the Merven staging dashboard receiver, and must be rotated before e0 demo-delivery (release-001, v3.9.0). This PR fixes the other High (S-02, path-traversal delete in run-record pruning), adding a test. There are no Critical findings.

## 1. Scope

The e0 surface, per build plan §5 and the QA report's story table:

| Area | Files |
|---|---|
| Turn service and seams | `src/open_maestro/turns/**` (`lock.py`, `records.py`, `service.py`, `io.py`, `repo_clarify.py`, `context.py`, ...) |
| Runtimes | `runtime/scripted.py`, `runtime/permissions.py`, `runtime/stream_parse.py` (plus its reader, `runtime/stream_printer.py::pump_stream`) |
| Events | `events/context.py` (and `events/stream.py::ndjson_line`, which the run log uses) |
| Milestones / MCP | `milestones/mutations.py::add_epic`, `mcp/server.py` |
| Review gate | `review/gate.py` |
| Sources | `sources/sync.py` default-branch resolution (MAE-151) |
| Dashboard | `dashboard_server/server.py` (the import-time side effect was removed in #18) |
| Test / CI | `tests/conftest.py`, `.github/workflows/ci.yml` |
| History | The `MAESTRO_DASHBOARD_API_KEY` value scrubbed from `docs/DASHBOARD.md` in #17 |

SAST and SCA ran over the whole package (`src/`, `tests/`, `uv.lock`), not only the e0 files. Findings outside e0 are reported but rated against e0.

## 2. Method

| Layer | Playbook tool | What ran | Notes |
|---|---|---|---|
| Secrets | `gitleaks detect` | **Skipped: not installed.** Substitutes: `detect-secrets 1.5.0 scan --all-files` (working tree), plus a pattern scan of `git log --all -p` (11.2 MB of history) for the scrubbed key and for Anthropic, OpenAI, GitHub, AWS, Slack, PEM and Supabase-JWT shapes. | Values were redacted in every output. |
| SAST | `semgrep scan --config auto` | `semgrep 1.187.0 --config auto` over `src/` and `tests/` (116 files); `--config p/github-actions` over a copy of `ci.yml` | The worktree guard blocked a direct `.github/` path, so semgrep scanned a scratch copy of `ci.yml`. |
| SAST (extra) | — | `bandit 1.9.4 -r src -f json` (23,385 LOC); `ruff 0.16.3 check --select S src` | Requested in the task brief. |
| SCA | `pip-audit` | `pip-audit 2.10.1 -r <uv export --frozen --all-extras> --no-deps --disable-pip` | Audits the locked set (58 pins), not the host venv. |
| SBOM | `syft` | **Skipped: not installed.** Substitute: `cyclonedx-py 9.0.0 requirements` over the same `uv export` | Output: `docs/security/sbom-2026-11-30.json`. |
| Manual | — | Line-by-line review of the §1 files, plus seven probes (below) | — |

Probes (scratch scripts; nothing touched the network except `pip-audit`, the semgrep rule download and one `ls-remote` to this repo):

1. **Argument injection.** `sources.sync` was called with url `--upload-pack=touch <marker>;false`, and `git fetch` was called with the same string as the ref.
2. **Symlink escape.** `scripted._resolve_inside` was tried with a directory symlink, a dangling symlink, `../`, an absolute path and `docs/../../`.
3. **Secrets in the run log.** Claude stream-json lines carrying a fake `sk-ant-…` key were sent through `RunRecorder`.
4. **Crafted run records.** 201 crafted `runs/*.yaml` files were followed by one `RunRecordStore.finalize`.
5. **Crafted lock files.** `run.lock` was written with `pid: 2**64` and with `pid: 1`.
6. **Deep JSON.** `json.loads("[" * 200000)`.
7. **Dashboard auth.** The receiver was run on port 0 with good, bad, bare and non-ASCII keys (these are now tests).

## 3. Findings

Severity is rated against e0's deployment: a local CLI/REPL working on a client checkout, a stdio MCP server, and an optional self-hosted dashboard receiver. Each tool result counts as its own record; where a scanner also flagged a manual finding, it is named in the Source column.

| ID | Sev | Finding | Location | Source | Recommendation | Status / story |
|---|---|---|---|---|---|---|
| S-01 | **High** | The shared dashboard publish key (64-hex `MAESTRO_DASHBOARD_API_KEY`, which equals `MERVEN_MAESTRO_DASHBOARD_API_KEY` on the Merven core server) sat in the **public** repo next to its endpoint `https://api.staging.merven.ai/maestro/dashboard` from `05dae53` (2026-08-31, `docs/DEPLOY.md`), then in `docs/DASHBOARD.md` from `1453ecd` (2026-09-11), until #17 (`137f666`, 2026-11-29) removed it. HEAD is clean (no working-tree file contains it). Anyone could publish or overwrite dashboard snapshots on that receiver. | git history: `docs/DEPLOY.md`, `docs/DASHBOARD.md` | history scan | **Rotate the key now**, on the server (`deploy/.env`) and in every CLI environment. Then check that the old key gets 401, and review stored snapshots for tampering since 2026-08-31. **Do not rewrite history:** the repo has been public for about 90 days, so clones, forks, caches and GitHub's `refs/pull/*` already hold the commits. A rewrite would break every clone and would not take the key back; rotation is the only real control. Add secret scanning (gitleaks) to CI or pre-commit. | Open: **MAE-166** (owner: Merven staging receiver maintainer; due before e0 release-001) |
| S-02 | **High** | **Path traversal in run-record pruning (CWE-22).** `prune()` deleted `runs_dir / f"{record.id}{suffix}"`, taking `id` from the YAML's contents. `.open-maestro/` is not gitignored in client projects (S-04), so a cloned repo can ship 201 records with old `started` times and `id: ../../README`. The next turn (`finalize` → `prune`) then deletes any `*.yaml` / `*.ndjson` / `*.md` file the user can write, inside or outside the project. Reproduced: both the project `README.md` and a file outside the project were deleted. | `turns/records.py:245-246` (before the fix) | manual | Take sibling paths from the globbed file (`path.with_suffix`), never from file content. Make `RunRecordStore.path()` reject ids that are not a single file name, which also protects the future `GET /api/runs/{id}`. | **Fixed in this PR** (`records.py`, +4 lines). Tests: `test_prune_never_deletes_outside_runs_dir`, `test_path_rejects_ids_that_are_not_one_file_name` (failed first, now pass). |
| S-03 | Medium | **Git argument injection (CWE-88) in source sync.** `url` and `ref` went to `git ls-remote` / `clone` / `fetch` as positional arguments with no `--`. A source URL of `--upload-pack=<cmd>` ran `<cmd>` from both `resolve_remote_default_branch` (MAE-151, e0) and `_get_remote_head`; a ref of `--upload-pack=<cmd>` ran it from `fetch`. Reproduced with a marker file. URLs come from `~/.open-maestro/sources.yaml` or `--add-*-source=<url>`, so exploiting this takes a socially engineered source URL or write access to the home config. | `sources/sync.py:92,142,183,191,213` (before the fix) | manual; ruff S603 / bandit B603 flagged `sync.py:75` only generically | Pass `--` before every untrusted positional. | **Fixed in this PR** (`sync.py`, 5 call sites). Tests: `TestGitArgumentInjection` (3 cases failed first; the explicit-ref clone case is a guard, because `clone` puts the destination in the repository slot). |
| S-04 | Medium | **Secrets persisted unredacted in the run log.** `RunRecorder` appends every tagged bus event to `runs/<id>.ndjson` through `ndjson_line` with no redaction. Design §7.9 says so, and §7.7 / R-3 plan redaction for SSE only. Reproduced with a fake key: `tool.call.input_summary` (first line of a Bash command, 100 chars), `tool.result.summary` (160 chars of output, for example `cat .env`) and `runtime.text.delta` (2 KB) all store the key verbatim. `<id>.md` (full result) and `prompt` (2 KB) are also unredacted. | `turns/records.py:193-198`; `events/stream.py:54-65`; `runtime/stream_parse.py:107-121,146-151,165-168` | manual | Run the sidecar and the SSE bridge (MAE-125) through one redactor (`api_key`, `token`, `authorization`, `sk-…`, `ghp_…`, `AKIA…`, PEM, `KEY=value` env lines) before `ndjson_line`. Apply it to `.md` and `prompt` too. Add a redaction test. | Open: **MAE-167** |
| S-05 | Medium | **`.open-maestro/` is not gitignored in client projects.** Maestro never writes an ignore rule. Run records, prompts and results (S-04) are one `git add -A` away from being committed. Going the other way, a cloned repo can ship `.open-maestro/` state that Maestro trusts: S-02, a `run.lock` with `pid: 1` that blocks every turn (L-01), or a symlinked `.open-maestro/` (L-04). | project bootstrap (no ignore rule anywhere in `src/`); this repo's own `.gitignore:2` covers only itself | manual | On first write, create `.open-maestro/.gitignore` containing `*`. This needs no change to the client's root `.gitignore`. | Open: **MAE-168** |
| S-06 | Medium | **The dashboard receiver fails open.** With no `--dashboard-api-key` or `MAESTRO_DASHBOARD_API_KEY`, `POST /maestro/dashboard` accepts any publisher and logs no warning. `docs/DASHBOARD.md` documents running it on `--dashboard-host 0.0.0.0`. `Content-Length` has no upper bound (the whole body is read into memory), and `HTTPServer` is single-threaded, so one slow client blocks it. | `dashboard_server/server.py:39-45,182`; `cli.py:597-603` | manual | Refuse to start on a non-loopback host without a key (or require `--insecure-no-auth`), cap the body at a few MB (413), and use `ThreadingHTTPServer`. | Open: **MAE-169** |
| S-07 | Medium | **SCA: 25 advisories (24 unique) in 4 transitive packages.** `certifi 2026.7.22` (PYSEC-2026-4320: ships the distrusted emSign ECC Root CA G3; affects all TLS); `httpx2 2.10.0` (3; via `openai`, including a decompression bomb, CVE-2026-84382); `mcp 1.29.0` (5); `pyjwt 2.13.0` (15; via `mcp`). Reachability: Maestro's MCP server and client are **stdio-only**, so the Streamable-HTTP, OAuth, bearer-auth and redirect CVEs in `mcp` are not reachable. `pyjwt` is never imported by Maestro. `certifi` is reachable; `httpx2` is reachable only against a hostile model endpoint; the `mcp` outputSchema CVE-2026-116686 affects the stdio client. | `uv.lock` | pip-audit | `uv lock --upgrade-package certifi --upgrade-package httpx2 --upgrade-package mcp --upgrade-package pyjwt` (certifi ≥ 2026.10.18, httpx2 ≥ 2.12.0, mcp ≥ 1.30.0 < 2, pyjwt ≥ 2.15.0), run the full suite, and add `pip-audit` to CI. | Open: **MAE-170** |
| S-08 | Low | Dashboard API-key comparison used `==` (not constant-time). | `dashboard_server/server.py:43-49` (before the fix) | manual | `hmac.compare_digest` on bytes, so a non-ASCII header gets a clean 401. | **Fixed in this PR**. Tests: `tests/test_dashboard_server_auth.py` (7 tests; the comparison spy failed first). |
| L-01 | Low | A crafted `run.lock` with `pid ≥ 2**63` makes `acquire` raise `OverflowError` instead of `RunLockHeld`; one with `pid: 1` (or any long-lived pid) refuses every turn until the operator deletes the file. Reproduced. | `turns/lock.py:74,107-120` | manual | In `pid_alive`, treat `OverflowError`/`ValueError` as stale and cap `pid` at `2**31`. S-05 removes the cloned-repo vector. | Backlog with MAE-168 if convenient |
| L-02 | Low | Reclaim race (TOCTOU). The second read and the `unlink` are separate steps, so a lock taken by another surface in between can be deleted and two turns run at once. Needs a crashed holder plus two near-simultaneous starters. | `turns/lock.py:246-249` | manual | Rename the stale file to a unique name, then verify the bytes and unlink; or hold `fcntl.flock` on a sidecar. | — |
| L-03 | Low | `pump_stream` holds unbounded `pending` bytes and re-splits the whole buffer on every 64 KiB chunk, so a newline-free line of N bytes costs O(N²). The input is the CLI subprocess (trusted), but its content mirrors files the agent reads. `RecursionError` from a deep-JSON line is already caught (probe 6). | `runtime/stream_printer.py:250-257` | manual | Search only the new chunk for `\n`, and drop or truncate a line beyond about 16 MB with a warning. | — |
| L-04 | Low | A symlinked `.open-maestro/` (or `runs/`) is followed: lock temp files, run records and gate ledgers are written to the link target. File names are fixed or ULIDs, so this cannot overwrite chosen files. | `turns/lock.py:186-205`; `turns/records.py:133-145`; `review/gate.py:117,141` | manual | S-05 removes the cloned-repo vector. Optionally refuse a symlinked state directory. | — |
| L-05 | Low | `add_epic` validates the id (`^[a-z0-9_-]+$` after `strip()`, so the `$`-before-newline quirk does not apply), uniqueness and order, then re-validates the plan. `name` and `description` have no length cap, and `name` is written to project memory, so an MCP caller can persist arbitrary text that later reaches agent context. | `milestones/mutations.py:303-311`; `mcp/server.py:202-223` | manual | Cap `name` at about 120 characters and `description` at about 4 KB, and strip control characters. | — |
| L-06 | Low | `_clone_repo` runs `git clone <url> <path>` without `--`. The probe could not make `clone` execute (the destination takes the repository slot, and existing paths are skipped), and MAE-159 says this path has never worked. | `turns/repo_clarify.py:599` | manual; ruff S603/S607 | Add `--` when MAE-159 is fixed. | — (MAE-159) |
| L-07 | Low | CI pins actions to mutable tags (`actions/checkout@v4`, `astral-sh/setup-uv@v5`) and has no security job. Positives: top-level `permissions: contents: read`, `pull_request` (not `pull_request_target`), no secrets used. | `.github/workflows/ci.yml:23-24` | semgrep `github-actions-mutable-action-tag` ×2 | Pin to commit SHAs (Dependabot keeps them fresh). Add `pip-audit`, `ruff --select S` and gitleaks as a job (tracked in MAE-166 and MAE-170). | — |
| L-08 | Low | SHA1 is used to name memory projects, not for security. | `memory/basic_memory_client.py:91,218` | bandit B324 (High/High) ×2; semgrep `insecure-hash-algorithm-sha1` ×2; ruff S324 ×2 | Pass `usedforsecurity=False` to silence the scanners. | — |
| L-09 | Low | The full dashboard project token (a capability URL) is logged at INFO when it resolves. | `milestones/merven_sync.py:327` | semgrep `python-logger-credential-disclosure` | Log `token[:8]…`, as `supabase_publisher.py:179` does. | — |
| I-01 | Info | `scripted.write_files` containment holds. `_resolve_inside` resolves before checking, so a directory symlink, a dangling symlink, `../`, an absolute path and `docs/../../` are all rejected (probe 2). The script itself is operator-supplied and trusted. Paths are resolved before event delays and written after them (a theoretical TOCTOU). | `runtime/scripted.py:190-202,270,284-286` | manual | — | — |
| I-02 | Info | Permission mapping fails closed: unknown modes raise. `read-only` maps to Claude `plan`, not `dontAsk`, which honours allow rules. | `runtime/permissions.py:50-64` | manual | — | — |
| I-03 | Info | `run_id` is a server-minted ULID (`os.urandom`). No caller-supplied id reaches the file system today; S-02's `path()` check covers the future UI route. | `turns/context.py:21-27`; `turns/service.py:191` | manual | — | — |
| I-04 | Info | The dashboard server import side effect is gone: `store` is set in `serve_remote_dashboard`, with no import-time `mkdir`. The store keeps only `[A-Za-z0-9_.-]` in tokens, so no traversal is possible; HTML output is escaped via `_escape`. Error responses echo exception text (`server.py:93,113,141`). | `dashboard_server/server.py`, `store.py:26-30` | manual | Return generic 500 bodies. | — |
| I-05 | Info | `tests/conftest.py` isolates `HOME`, the cwd, `MAESTRO_PROJECT_ROOT` and REPL history, but not provider keys (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) or `GIT_CONFIG_GLOBAL`, so a developer's real keys and git config reach the tests. | `tests/conftest.py:19-38` | manual | `monkeypatch.delenv` the provider keys and set `GIT_CONFIG_GLOBAL=/dev/null`. | — |
| I-06 | Info | False positives: bandit B608 ×3 (`interactive.py:160-164`, help text); B310 / semgrep `dynamic-urllib-use` (`openai_sdk.py:230`, a configured Ollama host); semgrep `non-literal-import` (`runtime/factory.py:43`, a registry-controlled name); semgrep logger-credential at `supabase_publisher.py:85,179` (path / 8-character prefix). detect-secrets: 96 hits in 48 files, all placeholders (`"sk-test"`, `"your-api-key"`, `api_key_env:` names, the Crockford alphabet at `turns/context.py:18`) or skill-doc examples. History scan: one `BEGIN PRIVATE KEY` header, a doc example in `agents/ops.md` (`9ad7ac4`). | — | tools | — | — |

### Severity summary

| Severity | Count | Fixed here | Open (story) |
|---|---|---|---|
| Critical | 0 | — | — |
| High | 2 | S-02 | S-01 (MAE-166) |
| Medium | 5 | S-03 | S-04 (MAE-167), S-05 (MAE-168), S-06 (MAE-169), S-07 (MAE-170) |
| Low | 10 | S-08 | L-01..L-09 (no stories; L-01 can ride with MAE-168) |
| Info | 6 | — | — |

## 4. Scanner summaries

Raw outputs are in the session scratchpad (`out/*.json`). Counts are from the base commit `25f6dda`; the fixes added no new scanner hits (ruff S was re-run after them: 40, unchanged).

| Tool | Scope | Result |
|---|---|---|
| gitleaks | — | **Skipped (not installed)**. Replaced by detect-secrets plus the history scan. |
| detect-secrets 1.5.0 | working tree | 96 hits in 48 files; **0 real secrets** (I-06) |
| History pattern scan | `git log --all -p` | **1 real secret**: the dashboard key (S-01), added in `05dae53` and `1453ecd`, removed in `137f666`. 1 false positive (PEM header in a doc). |
| semgrep 1.187.0 `--config auto` | `src/`, `tests/` (116 files) | 7 findings, all WARNING: SHA1 ×2 (L-08), logger-credential-disclosure ×3 (L-09, I-06), non-literal-import ×1, dynamic-urllib ×1 (I-06); 0 errors |
| semgrep `p/github-actions` | `ci.yml` | 2: mutable action tag ×2 (L-07) |
| bandit 1.9.4 | `src/` (23,385 LOC) | 51: **High 2** (B324 SHA1, L-08), **Medium 4** (B608 ×3 FP, B310 ×1 FP), Low 45 (B603 ×12, B607 ×10, B110 ×7, B404 ×7, B112 ×4, B101 ×3, B107 ×1, B311 ×1) |
| ruff 0.16.3 `--select S` | `src/` | 40: S607 ×10, S110 ×9, S603 ×8, S112 ×4, S101 ×3, S310 ×2, S324 ×2, S311 ×1, S608 ×1. Of these, 10 fall in the e0 files (`repo_clarify.py` ×8, `sync.py:75`, `gate.py:138`). |
| pip-audit 2.10.1 | 58 locked pins | **25 advisories (24 unique) in 4 packages**: pyjwt 15, mcp 5, httpx2 3, certifi 2 (PYSEC-2026-4320 reported twice). pip-audit reports no CVSS; the severities are rated by reachability in S-07. |
| syft | — | **Skipped (not installed)**. Replaced by cyclonedx-py. |
| cyclonedx-py 9.0.0 | `uv export --frozen --all-extras` | `docs/security/sbom-2026-11-30.json`: CycloneDX 1.6, 58 components |

None of the tools found S-02, S-03, S-04, S-05 or S-06. Only the manual review and the probes found them, so the SAST/SCA counts above are not a measure of e0's real exposure.

## 5. Changes in this PR

| Finding | File | Change | Test |
|---|---|---|---|
| S-02 | `src/open_maestro/turns/records.py` | `prune` deletes `path.with_suffix(...)` (the globbed file), not `self.path(record.id, ...)`; `path()` raises `ValueError` for an id that is not a single file name | `tests/test_run_records.py::test_prune_never_deletes_outside_runs_dir`, `::test_path_rejects_ids_that_are_not_one_file_name` ×4 |
| S-03 | `src/open_maestro/sources/sync.py` | `--` before the url/ref positionals in `ls-remote` ×2, `clone`, `fetch` and `config` | `tests/test_sources.py::TestGitArgumentInjection` ×4 |
| S-08 | `src/open_maestro/dashboard_server/server.py` | `hmac.compare_digest(presented.encode(), key.encode())` | `tests/test_dashboard_server_auth.py` ×7 |

Every fix has tests that failed on the unfixed code: 5 of 5 for S-02, 3 of 4 for S-03, and 1 of 7 for S-08. The remaining cases pin behaviour that did not change. All pass after the fix. Full suite after the change: `ruff check .` clean, `ruff format --check .` clean, **1064 passed** (1048 before, plus 16 new).

## 6. Go / no-go

- **QA handoff: GO WITH CONDITIONS.** The condition is S-01, triaged as MAE-166 with an owner and a deadline (before e0 release-001). The gate's "secrets in git-tracked files awaiting rotation" NO-GO rule does not apply, because HEAD no longer tracks the key; rotation is still mandatory.
- **Unaddressed Critical/High:** S-01 only.
- **Before e1 starts:** MAE-167 (redaction) should land with or before MAE-125, which serves the same events over SSE. MAE-168 should land before any demo that clones a client repo. MAE-169 is needed before anyone deploys the receiver beyond loopback.
