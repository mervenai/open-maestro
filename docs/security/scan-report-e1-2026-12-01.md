# e1 Console MVP: security scan report

- **Date:** 2026-12-01
- **Epic / milestone:** `e1-console-mvp` / `implementation` (playbook prompt `impl-005`, "Run security scan gate")
- **Scanned commit:** `main` at `c515146` (Slice A and Slice B of the Operator Console merged: #41, #42, #45, #46, #51, #53). The fixes in §5 are in this PR.
- **Environment:** macOS (Darwin 25.5.0), Python 3.12.13, uv, Node 26.4.0 / npm 11.17.0, Chromium (Playwright) for the browser probes. Scanners ran from a throwaway venv in the session scratchpad; none were added to `pyproject.toml` or `ui/package.json`.
- **Sources:** `docs/security/scan-report-2026-11-30.md` (format, tools, open items), `docs/security-scanning-parity-plan.md`, design §7.10 (local auth) and §13 (`docs/ui-operator-console-design-2026-11-26.md`), e1 build plan §7 (`docs/build-plan-e1-console-mvp.md`).
- **SBOMs:** [`sbom-2026-12-01.json`](sbom-2026-12-01.json) (Python, CycloneDX 1.6, 61 components, from `uv.lock`) and [`sbom-npm-2026-12-01.json`](sbom-npm-2026-12-01.json) (SPA, CycloneDX 1.5, 259 components, from `ui/package-lock.json`).

**Verdict: no unaddressed Critical or High findings in the e1 surface. GO for QA handoff.** Two Medium findings are open as stories: CS-01 (the session cookie reaches every other loopback port; reproduced) → **MAE-179**, and CS-02 (the one-time launch token appears in the browser's command line on Linux) → **MAE-180**. This PR fixes three Low findings: security headers (CS-04), a 64 KiB request-body cap (CS-05) and `since` validation (CS-06), each with tests. The e0 High S-01 (MAE-166, key rotation on the Merven receiver) is outside the e1 surface and is still listed as Backlog.

## 1. Scope

| Area | Files |
|---|---|
| Server, auth, launcher | `src/open_maestro/ui/app.py`, `auth.py`, `launch.py`, `static.py`, `bootstrap.py` |
| Projects picker, spawn, init | `ui/consoles.py`, `ui/registry.py`, `ui/init.py`, `project_state.py` (MAE-168) |
| Runs, SSE, interactions | `ui/runs.py`, `ui/sse.py`, `ui/webio.py`, `events/redact.py` (as used by SSE) |
| Routes | `ui/routes/*.py` (awaiting, catalog, interactions, milestones, project, projects, prompts, runs) |
| SPA | `ui/src/**` (in particular `auth.ts`, `events.ts`, `api/client.ts`, `screens/Projects.tsx`, `ds/theme.ts`), `ui/index.html`, `ui/vite.config.ts` |
| Dev only | `ui/mock/server.mjs` |
| Build and CI | `scripts/build_ui.sh`, `ui/package.json`, `ui/package-lock.json`, `.github/workflows/ci.yml` (`ui` job) |

There is no `demo` module on `main` yet (Slice C). SAST and SCA ran over the whole repository; findings outside e1 are counted in §4 and rated in the e0 report.

## 2. Method

| Layer | What ran | Notes |
|---|---|---|
| Secrets | `detect-secrets 1.5.0 scan --all-files` (excluding `node_modules/` and the SPA build) | gitleaks is still not installed. |
| SAST (Python) | `bandit 1.9.4 -r src` and `-r src/open_maestro/ui`; `ruff 0.16.3 check --select S src`; `semgrep 1.187.0 --config auto` over `src`, `tests`, `ui/src` (224 files); `--config p/python --config p/fastapi` over `src/open_maestro/ui` | |
| SAST (SPA) | `semgrep --config p/javascript --config p/typescript --config p/react` over `ui/src` and `ui/mock` (82 files) | Plus a manual grep for `dangerouslySetInnerHTML`, `innerHTML`, `eval`, `new Function`, `window.open`, `target=`, `localStorage`/`sessionStorage`, markdown renderers. |
| SAST (CI) | `semgrep --config p/github-actions` over a scratch copy of `ci.yml` | As in e0, the worktree guard blocks the `.github/` path directly. |
| SCA (Python) | `pip-audit 2.10.1 -r <uv export --frozen --all-extras> --no-deps --disable-pip` | 61 pins exported; 58 audited (3 are Windows/Emscripten-only). |
| SCA (npm) | `npm ci`, then `npm audit --omit=dev`, `npm audit --include=dev`, `npm audit signatures`; lockfile inspection (integrity, registry hosts, install scripts) | |
| SBOM | `cyclonedx-py 9.0.0 requirements` (Python); `npm sbom --sbom-format cyclonedx` (npm) | `cyclonedx-npm` is not installed. `npm sbom --omit=dev` dropped `react`, `react-dom` and `scheduler` (8 of 13 runtime packages), so the committed npm SBOM is the full tree; runtime packages have `scope: required` like the dev ones, so use `npm ls --omit=dev` for the runtime set. |
| Manual | Line-by-line review of the §1 files against the threat model in §3, plus the probes below | |

Probes (scratch scripts; nothing beyond `pip-audit`, the semgrep rule download and the npm registry touched the network):

1. **Cross-port cookie.** A real console (`maestro --ui --runtime scripted`) on port P, signed in through Chromium; a second plain HTTP server on another loopback port Q; the browser then loads a page from Q.
2. **CSP smoke.** The real console with the built SPA (`npm run build`) and the new headers, loaded in Chromium across Dashboard, Milestones, Launch, Runs, Inbox and Projects; console errors and CSP violations collected.
3. **Body cap and `since` over a real socket** (after the fix): a 1 MB `POST /api/runs`, a 2 MB unauthenticated `POST /api/auth`, `?since=abc`, `?since=<5000 digits>`.
4. **Oversized integers.** `int("9" * 5000)` (Python's 4,300-digit limit), as reached through `?since=` and `Last-Event-ID` before the fix.
5. **Browser launch.** The `webbrowser` source on Python 3.12: macOS `MacOSXOSAScript.open` writes the URL to `osascript` on stdin; Linux `BackgroundBrowser`/`GenericBrowser` passes it as an argument.
6. **Existing guard tests** (`tests/test_ui_app.py`): foreign Host (including `evil.example:<port>` and another port), Origin `null`/another port/evil, path variants (`//api`, `/API`), `root_path`, static traversal and symlinks. All pass.

## 3. Threat model

The console is a single-user server bound to `127.0.0.1` that can start agent turns running with `--permission-mode auto` in the operator's project, so console access is close to code execution as the operator. A process running as the operator's own user is out of scope (it can already read everything).

| Attacker | Goal | Controls that hold | Gaps |
|---|---|---|---|
| **Malicious web page** in the operator's browser | CSRF, DNS rebinding, clickjacking, open redirect, token theft | Host allow-list (`127.0.0.1:<port>`, `localhost:<port>`; `0.0.0.0`, `[::1]`, rebinding names → 403); Origin check on every mutation including `POST /api/auth`; `SameSite=Strict` cookie (not sent on cross-site requests or in cross-site frames); no CORS headers; token only in the URL fragment, stripped with `history.replaceState` before the exchange; `<meta name="referrer" content="no-referrer">`; the SPA makes no external requests | No `frame-ancestors` (CS-04, fixed). |
| **Another local user or service on loopback** | Steal a session or the launch token | 256-bit token, single-use, `compare_digest`; random 256-bit session ids distinct from the token; `ui-servers.yaml` and spawn logs are 0600 and hold no token; spawned consoles get the token through the environment; uvicorn access log off | Cookies ignore ports, so the session cookie reaches every other loopback service (CS-01). On Linux the token is in the browser's argv until the SPA redeems it (CS-02). Pre-auth `POST /api/auth` read any body size (CS-05, fixed). |
| **Malicious project checkout** (`.open-maestro/*`, plan, prompts, awaiting-input marker) | Path traversal, file writes, steering the operator | Run ids go through `RunRecordStore.path()` (S-02 fix); all YAML is `safe_load`; `.open-maestro/.gitignore` is created but never overwritten and a symlinked one is refused; static serving resolves inside the build directory | Crafted awaiting-input questions reach the next prompt verbatim (CS-08, documented). Output printed by a spawned console before its URL line could steer the picker (CS-03). A symlinked `.open-maestro/` is still followed (e0 L-04). |
| **Malicious model output** (tool payloads, text deltas, results, questions) | XSS in LogStream, Inbox, Run detail | SSE frames are JSON in `data:`; event names are code constants; payloads go through `redact_payload` and tool inputs become a 100-character `input_summary`; React renders every model string as a text node (no `dangerouslySetInnerHTML`, no markdown renderer, no `eval`); links are react-router paths under `/runs/` | None found (CS-12). |

## 4. Findings

Severity is rated for the e1 deployment: a loopback-only console on the operator's machine. Where a scanner also flagged a manual finding it is named in the Source column. `file:line` refers to `c515146` unless marked "after the fix".

| ID | Sev | Finding | Location | Source | Recommendation | Status / story |
|---|---|---|---|---|---|---|
| CS-01 | **Medium** | **The session cookie reaches every other loopback port.** The cookie is named per port (`om_session_<port>`) to avoid collisions, but browsers scope cookies by host, not port, and `SameSite` treats every `127.0.0.1` port as the same site. Any request the operator's browser makes to another loopback service (a page on port Q, or any sub-request that page makes) carries the console's cookie. Reproduced (probe 1): the server on Q received `om_session_P`, and replaying it from a plain process (no `Origin` header, so the mutation check does not apply) returned 200 for `GET /api/project`; `POST /api/runs` is reachable the same way. Exploiting this needs another local user's or a compromised service's listener on loopback while the console runs. | `ui/auth.py:52-57` (`cookie_name`), `:151-153` (mutation without `Origin` allowed), `:224-230` (`set_cookie`) | manual + probe | Bind the session to the origin: `POST /api/auth` also returns a random secret that the SPA keeps in `sessionStorage` (origin-scoped, so per port) and sends as `X-Maestro-Session`; a cookie alone gets 401. SSE takes it as a query value or a short-lived ticket. Refuse mutations without `Origin` unless they carry the header. | Open: **MAE-179** |
| CS-02 | **Medium** | **The launch token is in a process command line on Linux.** `webbrowser.open(url)` passes the `#t=` URL as an argument to `xdg-open` or the browser (probe 5), and `/proc/*/cmdline` is readable by other local users. The token is single-use, but whoever redeems it first owns the session: a local user polling `ps` during the second or two before the SPA posts it gets full console access, and the operator only sees "session expired". macOS is not affected (the URL goes to `osascript` on stdin). `--no-browser` avoids it. | `ui/launch.py:223-231` | manual | Open the browser on a mode-0600 redirect file under `~/.open-maestro/` that forwards to the `#t=` URL (Jupyter's approach), delete it after the exchange or on exit. | Open: **MAE-180** |
| CS-03 | Low | **Spawned console URL is taken from the first matching log line.** `spawn_console` uses the first `Maestro console: http://<host>:<port>/#t=…` match in the child's combined stdout/stderr, with any host. Output the child prints before its own line (warnings that echo project content) could inject a different URL, which the picker then opens with `window.open` (with `noopener`). No token leaks. | `ui/consoles.py:35,164`; `ui/src/screens/Projects.tsx:58` | manual | Return the token from `_start`, match only the line that contains it, and build the URL as `http://127.0.0.1:<port>/#t=<token>`. Fold into MAE-173, which already changes token handling in this file. | MAE-173 (recommendation added here) |
| CS-04 | Low | **No security headers.** No `X-Frame-Options`, CSP, `X-Content-Type-Options` or `Referrer-Policy`. A cross-site frame is unauthenticated (Strict cookie), but a page on another loopback port is same-site (CS-01), so it could frame the signed-in console and clickjack Launch, Mark complete or rulings. | `ui/auth.py:175-205` (no response headers anywhere) | manual | Add `X-Frame-Options: DENY`, `frame-ancestors 'none'` and a same-origin CSP to every response. | **Fixed in this PR** (`SECURITY_HEADERS` in the guard, including its refusals). CSP: `default-src 'self'; img-src 'self' data:; font-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`. The built SPA has no inline script and no `eval`; probe 2 shows 0 console errors or violations. Tests: `test_every_response_forbids_framing_and_sniffing` ×4. |
| CS-05 | Low | **No request-body cap.** uvicorn and Starlette read any body into memory; QA saw a 1 MB `POST /api/runs` accepted, and the public `POST /api/auth` read any size before authentication, so any local process could make the console allocate memory. The largest legitimate body (an edited prompt) is a few KB; the largest playbook string in the repo is 2.5 KB. | `ui/auth.py:208-219`, every mutation route | manual, QA | Refuse mutations over 64 KiB, or with no or a malformed `Content-Length`, with 413 before routing. | **Fixed in this PR** (`body_too_large` in the guard; after authentication, so an unauthenticated request still gets 401, except on the public `/api/auth`, which is capped). Probe 3: 1 MB `/api/runs` → 413, 2 MB `/api/auth` → 413. Tests: `test_oversized_body_is_413_before_the_route`, `test_body_at_the_cap_reaches_the_route`, `test_chunked_body_without_length_is_413`, `test_malformed_content_length_is_413` ×3. |
| CS-06 | Low | **`since` is not validated.** A non-integer `?since=` was silently treated as "live only", and a `since` or `Last-Event-ID` of more than 4,300 digits made `int()` raise `ValueError` (a 500 and a traceback in the log). | `ui/sse.py:214-222`; `ui/routes/runs.py:273-281` | manual | 422 `invalid_since` for a bad `since`; ignore an oversized `Last-Event-ID`. | **Fixed in this PR** (`parse_since` accepts at most 18 digits; the route returns 422). Tests: `test_invalid_since_is_422` ×4, `test_parse_since_ignores_absurdly_long_numbers`. |
| CS-07 | Low | **CI supply chain.** Five actions are pinned to mutable tags (`actions/checkout@v4` ×2, `astral-sh/setup-uv@v5`, `actions/setup-node@v4`, `actions/upload-artifact@v4`); no `npm audit` or `pip-audit` job. Positives: `permissions: contents: read`, `pull_request` (not `pull_request_target`), no secrets, `npm ci` against a lockfile, `setup-node` cache keyed on `ui/package-lock.json`. | `.github/workflows/ci.yml:22,23,40,41,53` | semgrep `github-actions-mutable-action-tag` ×5 | Pin to commit SHAs; add `npm audit --omit=dev --audit-level=high` next to the `pip-audit` step MAE-170 adds. | MAE-170 (its acceptance criteria already require SHA pinning, e0 L-07) |
| CS-08 | Low | **Prompt-injection surface through the Inbox.** `GET /api/awaiting-input` shows whatever `.open-maestro/awaiting-input.yaml` contains, and `POST /api/awaiting-input` builds the follow-up prompt with `format_answers_message`, which repeats each question's text, audience and the operator's answer verbatim; the follow-up runs with `--permission-mode auto`. A checkout that tracks a crafted marker (MAE-168's ignore file does not untrack files already committed) shows it as if an agent had asked, with `source_run_id: null`. This adds little to what the repository's own files can already inject into the agent's context. Rendering is React text, so no XSS. | `ui/routes/awaiting.py:114-161`; `awaiting_input.py:161-190` | manual | Mark batches with no matching run in this project as "not from a recorded run" in the Inbox, and quote question text as data in `format_answers_message`. | Documented; no story |
| CS-09 | Info | **Auth implementation matches design §7.10.** Token: `secrets.token_urlsafe(32)`, constant-time compare, single-use with no `await` between check and spend, never logged (uvicorn access log off) and never stored (`ui-servers.yaml` holds pid/port/path only). Cookie: `HttpOnly; SameSite=Strict; Path=/`, a random session id rather than the token, newest 64 kept, per-process (a console that later reuses a port does not accept an older process's cookie: 401 and the "relaunch" screen). Host: exact `127.0.0.1:<port>` or `localhost:<port>` (case-folded); `0.0.0.0`, `[::1]` and rebinding names get 403. Origin: checked on every non-GET/HEAD/OPTIONS request including the token exchange; absent `Origin` is allowed (see CS-01). Drift: build plan §7 says `--ui-host` accepts `::1`; the code accepts only `127.0.0.1` and `localhost` and always binds `127.0.0.1`, so `[::1]` is consistently refused. | `ui/auth.py`, `ui/launch.py:45,143-159` | manual, tests | Correct the build plan row (done in this PR). | — |
| CS-10 | Info | **SSE buffer.** One 2,000-frame in-memory ring per console process, shared by every session of the one operator; frames are redacted (`redact_payload`, tool inputs summarised to 100 characters) before buffering; nothing is persisted beyond the per-run NDJSON (already redacted, MAE-167). A slow client is dropped, not buffered without bound. | `ui/sse.py` | manual | — | — |
| CS-11 | Info | **Spawn.** argv is fixed (`maestro --ui --no-browser --ui-port 0`, the `maestro` script next to `sys.executable`); `cwd` is the registry path from `~/.open-maestro/projects.yaml`; the token travels in `OPEN_MAESTRO_UI_TOKEN`; the log is 0600 (its directory uses the default umask and names only project ids). Registry ids are read back from the file unvalidated and used in `ui_log_path`, but the only caller takes the id from a path parameter that cannot contain `/`, so no traversal is reachable. Known open items: MAE-172 (verify a reused console before returning it), MAE-173 (redact the bare token in `log_tail`). | `ui/consoles.py:91-143`; `ui/registry.py:175` | manual; bandit B603/B404, ruff S603 | Recompute ids from the path when reading the registry. | MAE-172, MAE-173 |
| CS-12 | Info | **SPA.** No `dangerouslySetInnerHTML`, `innerHTML`, `eval` or markdown renderer; run results, log lines, Inbox questions and interaction messages render as text. Internal links are react-router paths (`/runs/${id}`), so no `javascript:` URL can be built. The one external navigation (`window.open` of a spawned console URL, and its fallback `<a target="_blank">`) uses `noopener`; the page sets `no-referrer` (now also as a header). `localStorage` holds only the theme; no `sessionStorage`. `apiFetch` uses `credentials: "same-origin"` and the SSE `EventSource` sends only an integer `since`. | `ui/src/**` | manual; semgrep (0 findings) | — | — |
| CS-13 | Info | **Milestone and run bodies.** `PATCH /api/milestones` `force: true` skips the artifact and review gates exactly like the REPL's `/complete --force` (operator authority); the ETag is optional, but the commit still detects drift by mtime. `POST /api/runs`: `runtime` is a dictionary lookup, `model` is passed as its own argv element after `--model`, `permission_mode` accepts only `auto`. `POST /api/interactions/{id}` values are type-checked per kind (bool, a listed choice, a list of listed choices, a string). | `ui/routes/milestones.py:239-273`; `ui/routes/runs.py:51-78`; `ui/webio.py:104-124` | manual | — | — |
| CS-14 | Info | **npm supply chain.** Lockfile v3 with 286 entries, all with `sha512` integrity and all resolved from `registry.npmjs.org`; `npm audit signatures`: 259 verified registry signatures, 106 attestations. `ui/package.json` has no lifecycle scripts (`prepare`, `postinstall`, ...). One dependency has an install script, `fsevents@2.3.3` (optional, macOS-only, not installed on the Linux CI runner); npm 11's `allow-scripts` check flags it. `build_ui.sh` uses `npm ci`. Runtime dependencies: 13 packages (React 19.3.1, react-router 8.5.3, TanStack Query, zustand, Geist fonts). | `ui/package-lock.json`, `ui/package.json`, `scripts/build_ui.sh` | npm | Optionally add `ignore-scripts=true` to `ui/.npmrc` (the build does not need `fsevents`). | — |
| CS-15 | Info | **Dev-only mock server.** Binds `127.0.0.1` with no auth or Host check, so a rebinding page could read fixture data while it runs; its static path handling stays inside the build directory. The Vite dev server is not part of the shipped console. | `ui/mock/server.mjs:393-398,496` | manual | — | — |
| CS-16 | Info | **False positives.** bandit B105 ×3 and ruff S105 ×3 (`"bad_token"` error code, its detail text, the `OPEN_MAESTRO_UI_TOKEN` variable name); semgrep `detect-non-literal-regexp` in a test (`ui/src/screens/Projects.test.tsx:30`). detect-secrets: the new hits are ULID run-id fixtures (`ui/mock/server.mjs:105`, `ui/src/events.test.tsx:29`, `ui/src/screens/Runs.test.tsx:14`, `ui/src/test/fixturesRuns.ts:9-11,42`) and a redaction-test value (`tests/test_ui_sse.py:83`). | — | tools | — | — |

### Severity summary

| Severity | Count | Fixed here | Open (story) |
|---|---|---|---|
| Critical | 0 | — | — |
| High | 0 | — | — |
| Medium | 2 | — | CS-01 (MAE-179), CS-02 (MAE-180) |
| Low | 6 | CS-04, CS-05, CS-06 | CS-03 (with MAE-173), CS-07 (MAE-170), CS-08 (documented) |
| Info | 8 | — | CS-11 refers to MAE-172/173 |

## 5. Scanner summaries

Raw outputs are in the session scratchpad (`e1scan/*.json`). Counts are from the base commit `c515146`; the fixes add no new hits (ruff S re-run after them: 44, unchanged).

| Tool | Scope | Result | Change since e0 (2026-11-30) |
|---|---|---|---|
| gitleaks | — | **Skipped (not installed).** Replaced by detect-secrets. | — |
| detect-secrets 1.5.0 | working tree (no `node_modules`, no SPA build) | 113 hits in 57 files; **0 real secrets** (CS-16) | +17 hits, all fixtures |
| bandit 1.9.4 | `src/` (27,111 LOC) | 56: **High 2** (B324 SHA1, e0 L-08), **Medium 4** (B608 ×3, B310 ×1; e0 false positives), Low 50 | +5, all in `ui/`: B105 ×3, B404, B603 |
| bandit 1.9.4 | `src/open_maestro/ui` (3,193 LOC) | 5 Low: B105 ×3 (FP), B404 and B603 (`consoles.py` spawn, CS-11) | new |
| ruff 0.16.3 `--select S` | `src/` | 44; the 4 in `ui/` are S105 ×3 (FP) and S603 (`consoles.py:133`) | +4 |
| semgrep 1.187.0 `--config auto` | `src/`, `tests/`, `ui/src` (224 files, 486 rules) | 8 WARNING: the 7 e0 findings plus `detect-non-literal-regexp` in a test (CS-16) | +1 |
| semgrep `p/python`, `p/fastapi` | `src/open_maestro/ui` (21 files) | 0 | new |
| semgrep `p/javascript`, `p/typescript`, `p/react` | `ui/src`, `ui/mock` (82 files) | 0 | new |
| semgrep `p/github-actions` | `ci.yml` | 5: mutable action tag (CS-07) | +3 (the `ui` job) |
| pip-audit 2.10.1 | 58 of 61 locked pins | **25 advisories (24 unique) in 4 packages**, unchanged: pyjwt 15, mcp 5, httpx2 3, certifi 2. None in the e1 additions (fastapi 0.165.0, starlette 1.6.0, uvicorn 0.52.3, sse-starlette 2.4.1, h11 0.16.0). | unchanged (MAE-170) |
| npm audit (npm 11.17.0) | `--omit=dev` (15 prod) and `--include=dev` (285) | **0** vulnerabilities at every level, both runs | new |
| npm audit signatures | 259 installed packages | 259 verified signatures, 106 verified attestations, 0 invalid | new |
| cyclonedx-py 9.0.0 | `uv export --frozen --all-extras` | `sbom-2026-12-01.json`: CycloneDX 1.6, 61 components (+ fastapi, annotated-doc, opentelemetry-api; sse-starlette 3.4.8 → 2.4.1 under the `<3` pin) | refreshed |
| npm sbom | `ui/package-lock.json` | `sbom-npm-2026-12-01.json`: CycloneDX 1.5, 259 components | new |

As in e0, no tool found any of the Medium findings or the fixed Lows; the manual review and the probes did.

## 6. Changes in this PR

| Finding | File | Change | Test |
|---|---|---|---|
| CS-04 | `src/open_maestro/ui/auth.py` | `SECURITY_HEADERS` (X-Frame-Options DENY, nosniff, no-referrer, CSP with `frame-ancestors 'none'`) added by the guard to every HTTP response, including its own 401/403/413 | `tests/test_ui_hardening.py::test_every_response_forbids_framing_and_sniffing` ×4 |
| CS-05 | `src/open_maestro/ui/auth.py` | `MAX_BODY_BYTES = 64 KiB`; `body_too_large()` refuses a mutation with a missing (chunked), malformed or oversized `Content-Length` with 413 `payload_too_large` before routing | `test_oversized_body_is_413_before_the_route`, `test_body_at_the_cap_reaches_the_route`, `test_chunked_body_without_length_is_413`, `test_malformed_content_length_is_413` ×3 |
| CS-06 | `src/open_maestro/ui/sse.py`, `ui/routes/runs.py` | `parse_since` accepts at most 18 digits; `GET /api/events` answers 422 `invalid_since` for a bad `since` | `test_invalid_since_is_422` ×4, `test_parse_since_ignores_absurdly_long_numbers` |
| — | `docs/maestro-user-stories.csv` | MAE-179 (CS-01), MAE-180 (CS-02) | — |
| — | `docs/build-plan-operator-console-2026-11-27.md`, `docs/build-plan-e1-console-mvp.md` | e1 implementation row links this report; §7 gains a scan row (and notes the `::1` drift) | — |

All 15 new tests failed before the change (14 on behaviour; the import of `MAX_BODY_BYTES` was added first so the module collected) and pass after it. Full suite after the change: `ruff check .` clean, `ruff format --check .` clean, **1344 passed**. The SPA is untouched; probe 2 confirms it runs under the new CSP.

## 7. Go / no-go

- **QA handoff: GO.** No Critical or High finding is open in the e1 surface.
- **Before the e1 release (release-001):** MAE-179 should land, because the console's only defence against a stolen cookie is that nothing else on loopback sees it. MAE-180 matters for Linux operators on shared hosts; until it lands, those operators should use `--no-browser` and paste the URL.
- **Carried from e0:** MAE-166 (rotate the exposed dashboard key) is still Backlog in the story CSV; MAE-169 and MAE-170 are open; MAE-167 and MAE-168 have merged (#42, #41) although the CSV still lists them as Backlog.
