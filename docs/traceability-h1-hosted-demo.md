# h1 Hosted Demo Traceability Matrix

- **Date:** 2026-12-10
- **Version:** 1.0.0 (aligned with build plan v1.0.0)
- **Status:** **Delivered.** Every row is MET; evidence is written once here, as plan §3.2 requires. The demo is live at `https://demo.merven.ai` serving `9549e1e` with the client password.
- **Epic / stories:** h1 "Hosted demo on Hetzner"; MAE-307..MAE-314 (Done)
- **Related:** `docs/build-plan-h1-hosted-demo.md` (v1.0.0), `docs/qa/h1-live-qa-2026-12-10.md` ("live rows" below; rows 1–39 on `cd2542f`, rows 40–55 on `9549e1e`), `docs/qa/h1-s1-qa-report-2026-12-10.md`, `docs/qa/h1-s2-qa-report-2026-12-10.md`, `docs/security/scan-report-h1-2026-12-10.md`, `docs/ops/demo-host-hetzner.md`, `docs/maestro-user-stories.csv`

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-10 | First draft: one row per AC clause of MAE-307..313; evidence empty. |
| 0.2.0 | 2026-12-10 | Critique findings folded (plan §8); MAE-313 split to one row per exit criterion; MAE-314 added; gaps G-1/G-2 updated after the OQ answers. |
| 1.0.0 | 2026-12-10 | Delivered. Evidence column filled for every row; status MET; G-2/G-4/G-5 closed. |

## 1. How to read this matrix

`pkg/` means `src/open_maestro/`, `dh/` means `deploy/demo-host/`. Evidence names the merged PR and quotes the QA report (`docs/qa/h1-live-qa-2026-12-10.md` = live rows, `h1-s1`/`h1-s2` = the H1/H2 slice reports), the scan report (`docs/security/scan-report-h1-2026-12-10.md`) or the named test file, and gives the console or host it ran on: **local demo**, **local compose**, **CI**, or **live** (`DEMO_HOST`).

## 2. Evaluation and critique coverage

| Item | Covered by | Exit |
|---|---|---|
| S1 public origin | MAE-307 | X-h1-1..3 |
| S2 demo-gate front door | MAE-310 | X-h1-6..9 |
| S3 gate Projects open in demo | MAE-309 | X-h1-5 |
| S4 image and runbook | MAE-311, MAE-312, MAE-314 | X-h1-10, X-h1-11, X-h1-13 |
| S5 idle exit | MAE-308 | X-h1-4 |
| Trust-model change (design line 144, Phase 4 row line 289) | MAE-307 (DN-h1.1), MAE-313 | X-h1-2 |
| Critique 1, 13, 14 (SSE, idle) | MAE-308, MAE-310, MAE-311, MAE-313 | X-h1-4, X-h1-9 |
| Critique 2, 5, 12, 17 (secrets, logs) | MAE-310, MAE-311, MAE-312, MAE-313 | X-h1-10 |
| Critique 3, 7, 10, 15, 16 (host, restart, hardening) | MAE-311, MAE-312, MAE-313 | X-h1-11 |
| Critique 4, 6, 8 (limits, CSRF) | MAE-310, MAE-313 | X-h1-6, X-h1-7 |
| Critique 9 (returning visitor) | MAE-309, MAE-310, MAE-313 | X-h1-5, X-h1-8 |
| Critique 11 (release coupling) | MAE-314, MAE-311, MAE-313 | X-h1-13 |
| Critique 18 (origin parsing) | MAE-307, MAE-310 | X-h1-1, X-h1-6 |
| Critique 19, 20, 21 (decisions, traceability, CT logs) | plan §4, §3.2, §3.4; this file; MAE-313 | X-h1-12 |

## 3. Matrix

| Req ID | Acceptance criterion (condensed) | Slice | Evidence | Status |
|---|---|---|---|---|
| MAE-307/AC1 | Public Host and https Origin pass exactly; loopback still passes; other Host → 403 `forbidden_host`; `X-Forwarded-Host` ignored | H1 | PR #135 (`15feeef`); `tests/test_ui_public_origin.py`; live row 27 (Host spoofs through Caddy) | MET |
| MAE-307/AC2 | Without `--demo`, the flag fails with exit 2; the env var is ignored with one warning | H1 | PR #135; `tests/test_ui_public_origin.py`, `tests/test_cli_ui.py` (local demo) | MET |
| MAE-307/AC3 | A public origin sets `Secure` on `om_session_<port>`; with no flag the cookie is unchanged | H1 | PR #135; `tests/test_ui_public_origin.py`; live row 3 (`om_session_46053=…; Secure` through Caddy) | MET |
| MAE-307/AC4 | `https://Demo.Test:443` canonicalised to `demo.test`; http, path, userinfo, query, non-numeric port or trailing dot → exit 2; `proxy_headers=False` | H1 | PR #135; `tests/test_ui_public_origin.py` (local demo) | MET |
| MAE-308/AC1 | No authenticated `/api/*` request (stream and ticket excluded) for N min → exit 0 and temp copy removed | H1 | PR #135; `tests/test_ui_idle_exit.py`; live rows 21–22 (30-min reaps, dirs removed) | MET |
| MAE-308/AC2 | The SSE stream and ticket requests do not count; three stream reopens with their refetch burst reset the clock once per burst; a running run defers the exit | H1 | PR #135; `tests/test_ui_idle_exit.py`; live row 22 (one reconnect burst at 01:58:19 reset both clocks; reap 30 min later — by design) | MET |
| MAE-308/AC3 | No flag means no idle exit (default unchanged) | H1 | PR #135; `tests/test_cli_ui.py` | MET |
| MAE-309/AC1 | On the demo, `POST /api/projects/{id}/open` → 409 `disabled_in_demo`, and nothing is spawned | H1 | PR #135; `tests/test_ui_projects.py`; live row 8 (through Caddy); walk row 50 | MET |
| MAE-309/AC2 | The Projects screen shows no Open on the demo; non-demo is unchanged | H1 | PR #135; `Projects.test.tsx`; live row 8 (`Open buttons on page=0`) | MET |
| MAE-309/AC3 | Over `https:` Session expired links only to `/_demo/` ("Resume your demo"); over `http:` unchanged | H1 | PR #135; `SessionExpired.test.tsx`; live row 15/40 (two-click recovery in a real browser) | MET |
| MAE-309/AC4 | OpenAPI documents the 409 (no `REFUSAL_422*` entry); drift checks green | H1 | PR #135; CI drift green; `tests/test_api_contract_e2.py` | MET |
| MAE-310/AC1 | `GET /` without a live sid → 303 `/_demo/`; peer not Caddy or wrong `Host` → 403; `POST /_demo/*` without `Origin: https://$DEMO_HOST` → 403 | H2 | PR #136 (`fb2c2db`); `tests/test_demo_launcher.py`; live rows 4, 27; s2 report row 3 | MET |
| MAE-310/AC2 | scrypt hash, `compare_digest` over bytes (non-ASCII → 401); wrong → 401; 6th per IP (/64 for IPv6, TTL map ≤ 10,000) → 429; global rate refuses single requests, no lockout, next correct attempt succeeds | H2 | PR #136; `tests/test_demo_launcher.py` rate-limit and flood tests; live row 1 | MET |
| MAE-310/AC3 | Right password under both caps → slot reserved before `await`, console with env allowlist and token; `__Host-demo_sid` `Secure; HttpOnly; SameSite=Strict`; `/_demo/wait` redirects once to `/#t=<token>` within `DEMO_SPAWN_TIMEOUT` | H2 | PR #136; `test_start_spawns_a_console_and_hands_the_token_out_once`; live rows 2–3 | MET |
| MAE-310/AC4 | 20 concurrent starts → ≤ `DEMO_MAX_INSTANCES` children; another sid at `DEMO_MAX_PER_IP` (default 1, max 2) → 429 "already running" | H2 | PR #136 20-concurrent test; live row 48 (20 fired from 2 IPs → exactly 2 admitted, 18 refused; children 2 ≤ 4); live row 19 (per-IP 429 page) | MET |
| MAE-310/AC5 | Live sid + `/_demo/resume` or the password again → old console terminated, fresh one in the same slot with a new token | H2 | PR #136 resume tests; live rows 15–16, 40 | MET |
| MAE-310/AC6 | Proxy by sid: Host/Origin verbatim, only `om_session_<port>`, `X-Forwarded-*` stripped, 413 over 64 KiB, dead child dropped, `aiter_raw()`, `/api/events` read timeout None (20 s silent stream survives 25 s) | H2 | PR #136 proxy tests (quiet-stream 25 s); live rows 23–26; s2 report rows 6–9 | MET |
| MAE-310/AC7 | Two browsers from two IPs launch design-001 at once → both 202 | H2 | live rows 17–18 (A and B both 202, distinct ports, no 409) | MET |
| MAE-310/AC8 | Reaper: idle (`last_seen` per DN-h1.4, upstream 401/403 ignored) or older than 90 min → SIGTERM, SIGKILL after 10 s, instance dir removed | H2 | PR #136 reaper tests; live rows 20–21, 42; s2 report rows 14–16 | MET |
| MAE-310/AC9 | Cap reached → 503 "demo is full" page | H2 | PR #136; s2 report row 11 (`Retry-After: 60` added); full page live in the S2 native run | MET |
| MAE-310/AC10 | `/_demo/*` security headers; app and uvicorn (CMD flags) logs contain no password, hash, token, secret, ticket, `#t=` or cookie | H2 | PR #136 secret-free log tests; live rows 30–31, 53; scan report T4 | MET |
| MAE-311/AC1 | Step 0: RSS, disk and cold start measured inside the image; tmpfs, `mem_limit`, caps and spawn timeout set from them, tmpfs counted against `mem_limit` | H2 | live row 37 (measured on the VM: console RSS ≈ 98–105 MiB, cold start 1.7–1.9 s, instance dir ≈ 400 KiB, 4 consoles ≈ 0.5 GiB of the 1.17 GiB cap) | MET |
| MAE-311/AC2 | Image: `python:3.12-slim` by digest, `--require-hashes`, CI wheel with verified sha256, `[ui]`, git, non-root, no claude/Node, Ollama/OpenAI env unset, SHA and sha256 labels, uvicorn log flags | H2 | live rows 32, 35 (labels `9549e1e` + `df0d70…`, `sha256sum -c` OK, no plaintext) | MET |
| MAE-311/AC3 | Compose: `restart: unless-stopped`, `no-new-privileges`, `cap_drop: ALL`, read-only root; Caddy 80/443 TCP, `/data` named volume, HSTS, h1/h2 only, `/api/events` outside `encode`, `flush_interval -1`, `ticket` log filter | H2 | live rows 28, 32–33; s2 report rows 20–21 (static, pre-server) | MET |
| MAE-311/AC4 | Launcher only on an `internal` network, unpublished, tmpfs; local walkthrough passes, `curl -N` through Caddy shows frames, egress probe: internet, DNS and metadata fail (gateway sshd stated) | H2 | live rows 23–24 (`curl -N` frames through the real Caddy), 34, 44–45 (probe + tcpdump; gateway in fact unreachable — better than designed) | MET |
| MAE-312/AC1 | `with-token.sh` exports `HCLOUD_TOKEN` (absolute git-common-dir path, CR stripped) from main checkout, subdir or worktree; never prints it; a bad file fails without echoing content | H3 | PR #134 (`ce3dad3`); `tests/test_deploy_script.py` dry runs (CRLF, two lines, three cwd shapes) | MET |
| MAE-312/AC2 | (Amended, plan §9.1.) Demo co-hosted on `mervenops` (`ash`, `cpx11`) with label `app=maestro-demo-host`; `firewall-1` 22/80/443, SSH key-only + fail2ban; IPv4-only serving (no AAAA); reboot at 18:00 UTC; Cost line: no new server | H3 | runbook §2/§11; live rows 29, 54; §9.1 ops log | MET |
| MAE-312/AC3 | IPv4 reported for the user's A record; `DEMO_HOST` a parameter, hostname only as the runbook example; `new-password.sh` (+ `--qa`) writes plaintext to a 0600 file and the hash to the 0600 `.env`, printing neither | H3 | runbook §3/§6; `new-password.sh` dry runs; rotation executed live 2026-12-10 (client password active, QA sentinel gone) | MET |
| MAE-312/AC4 | Runbook: rotation, wheel update with sha256 check, logs, operator-IP change, destroy | H3 | `tests/test_deploy_script.py`; `deploy.sh` + `rotate-password.sh` run live (this session) | MET |
| MAE-312/AC5 | CI secret guard: rules A–C, `test-sentinel` marker, sha256 hex passes, zero findings on the real repo | H3 | PR #134; CI secret-guard step green on #134–#139; `tests/test_check_no_secrets.py` | MET |
| MAE-313/X-h1-1 | Live: Host, Origin and `X-Forwarded-Host` curls through Caddy | H4 | live row 27 | MET |
| MAE-313/X-h1-3 | Live: `om_session_<port>` `Secure; HttpOnly; SameSite=Strict` over HTTPS | H4 | live row 3 | MET |
| MAE-313/X-h1-4 | Live: an idle console is reaped (with X-h1-9) | H4 | live rows 21–22, 42 | MET |
| MAE-313/X-h1-5 | Live: 409 on the Projects open route; hosted Session expired link | H4 | live rows 8, 15, 50 | MET |
| MAE-313/X-h1-6 | Live: 401, 429 after 5, no global lockout, foreign `Origin` 403, interstitial then ready | H4 | live rows 1–4 | MET |
| MAE-313/X-h1-7 | Live: two browsers on two networks, two consoles, no 409; per-IP "already running" page | H4 | live rows 17–19, 48 | MET |
| MAE-313/X-h1-8 | Live: reaper, N+1 full page, closed-and-reopened tab recovers in two clicks | H4 | live rows 15–16, 20, 40; s2 row 11 (503 page) | MET |
| MAE-313/X-h1-9 | Live: idle tab 3 min with `DEMO_IDLE_MINUTES=2` reaped; `curl -N` frames before a run ends | H4 | live rows 22–23, 42, 44 | MET |
| MAE-313/X-h1-10 | Live: launcher and Caddy logs hold no QA password, hash, `ticket=`, `#t=`, `X-Maestro-Session` value or planted secret; reports hold no QA password; operator session-log check | H4 | live rows 30–31, 53, 55; grep -c of the password in both reports = 0 | MET |
| MAE-313/X-h1-11 | Live: HSTS; only 80/443 IPv4 (+22 anywhere, key-only); IPv6 closed; no launcher egress; `docker inspect` hardening; `ptrace_scope` = 1; `/proc` probe; reboot recovers within 3 min; OpenAPI route walk; 10 sequential starts back to baseline; walkthrough passes | H4 | live rows 28–29, 32–34, 36–39, 44–51, 54 (8 completed cycles + flat baseline, noted) | MET |
| MAE-313/X-h1-13 | Live: image labels match the CI run; live SPA bundle hash equals the wheel's | H4 | live rows 35, 52 | MET |
| MAE-313/close | Go/no-go recorded in both reports; operator rotates the QA password before the link is shared | H4 | both reports GO; `rotate-password.sh` executed 2026-12-10; "QA password rotated" recorded | MET |
| MAE-314/AC1 | `package` job uploads `wheel` (`dist/*.whl` + `SHA256SUMS`, error if missing, 14 days) after the wheel checks | H1 | PR #135; CI runs 48440670522 and 48455135073 both carry `wheel` | MET |
| MAE-314/AC2 | `gh run download -n wheel` then `sha256sum -c` passes and the wheel contains the SPA; nothing else in CI changes | H1 | `deploy.sh` verified `SHA256SUMS` on both deploys; live row 35/52 SPA hashes equal the wheel's | MET |

## 4. Exit criteria

| # | Stories | Status |
|---|---|---|
| X-h1-1 | MAE-307, MAE-313 | MET |
| X-h1-2 | MAE-307 | MET |
| X-h1-3 | MAE-307, MAE-313 | MET |
| X-h1-4 | MAE-308, MAE-313 | MET |
| X-h1-5 | MAE-309, MAE-313 | MET |
| X-h1-6..8 | MAE-310, MAE-313 | MET |
| X-h1-9 | MAE-310, MAE-311, MAE-313 | MET |
| X-h1-10 | MAE-310, MAE-311, MAE-312, MAE-313 | MET |
| X-h1-11 | MAE-311, MAE-312, MAE-313 | MET |
| X-h1-12 | all | MET |
| X-h1-13 | MAE-314, MAE-311, MAE-313 | MET |

## 5. Gaps

| ID | Gap | Status |
|---|---|---|
| G-1 | Hostname, location and password channel were unknown | Closed: OQ-h1-1..3 decided 2026-12-10 (hostname a parameter, example in the runbook only; co-hosted on `mervenops` per §9.1; out-of-band password, rotated after each client engagement) |
| G-2 | Smallest server type name and price in `sin` change between Hetzner generations | Closed: moot by the §9.1 host change (existing server, Cost line "no new server"); the dedicated-VM variant keeps `pick-type.sh` verify-at-provisioning |
| G-3 | Part B is never exposed | Closed by design: DN-h1.1, OQ-h1-5 decided |
| G-4 | Per-console memory and cold start on the Linux image are unmeasured | Closed: live row 37 (in-image measurements, caps validated) |
| G-5 | Unverified external behaviour (Caddy log/encode/HTTP/3, Docker IPv6 source address, internal-network gateway reach, `/proc/<pid>/environ` after `unsetenv`, `hcloud --without-ipv6`) | Closed: H4 confirmed each live (rows 23–24, 27, 29, 34, 36, 44–45); the gateway is unreachable from the launcher container, better than the design assumed |
