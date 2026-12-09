# h1 Hosted Demo on Hetzner Build Plan

- **Date:** 2026-12-10
- **Version:** 0.1.0
- **Status:** **Proposed.** DN-h1.1..10 are recommendations, not yet ratified (OQ-h1-1..5 are open). Branch `docs/h1-hosted-demo-plan`; the critic reviews it before a PR.
- **Epic / stories:** h1 "Hosted demo on Hetzner"; MAE-307..MAE-313 (Backlog)
- **Baseline:** `main` at `ba1de43` (v4.4.0 plus the hosting evaluation). `path:line` refers to `src/open_maestro/` unless the path starts with `ui/src`, `docs/`, `tests/` or `scripts/`.
- **Related:** `docs/findings/demo-cloud-hosting-evaluation-2026-12-09.md` (authoritative: constraints 1–6, option A, drafts S1–S5), `docs/ui-operator-console-design-2026-11-26.md` §7.2 (line 144: non-loopback binding needs the hosted trust model), §7.10 (Local auth), roadmap Phase 4 row (line 289, "Trust-model change (hosting)"), `docs/security/scan-report-e3-2026-12-07.md` §3 (threat model), `docs/traceability-h1-hosted-demo.md`, `docs/maestro-user-stories.csv`

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-12-10 | First draft. Four slices H1–H4, DN-h1.1..10, OQ-h1-1..5, exit criteria X-h1-1..X-h1-12. MAE-307..MAE-313 filed (Backlog). User decisions encoded: option A, link plus shared password, Caddy and Let's Encrypt on `DEMO_HOST`, 30 min idle, always-on smallest VM, Hetzner token only in the untracked `.secrets`. |

---

## 1. Context and objective

The evaluation recommends **option A**: one small Hetzner VM running Caddy (TLS) in front of a launcher that starts one `maestro --ui --demo` console per visitor and routes to it by cookie. The user chose A with these binding parameters: anyone with the link plus a **shared password**; Let's Encrypt via Caddy on a user-supplied subdomain (`DEMO_HOST`, a deploy-time parameter that is never hard-coded); **30 min** idle timeout; the VM **always on**, smallest shared type; a project-scoped Hetzner Cloud API token kept only in the operator's untracked `.secrets`.

What `main` has (evaluation §"Constraints found in code", re-checked on `ba1de43`):

| Seam | Where | State |
|---|---|---|
| Binding | `ui/launch.py:44-46,143-161`, `cli.py:366-371` | Loopback only; `bind_loopback` always binds `127.0.0.1`. **Kept as is in h1**: the console never binds a public interface. |
| Host/Origin guard | `ui/auth.py:125-133` (allowlists), `:233-237` (check) | Exactly `127.0.0.1:<port>`/`localhost:<port>`; `X-Forwarded-Host` is never read. A public Host gets 403 on every path. |
| Cookie | `ui/auth.py:90-95` (`om_session_<port>`), `:350-356` | `HttpOnly; SameSite=Strict; Path=/`, **no `Secure`**. The port in the name exists because cookies ignore ports, so two consoles on one host must not overwrite each other (`:6-7`, `:91`). |
| MAE-179 | `ui/auth.py:12-21,180-251` | The cookie alone opens nothing: a per-session secret in `sessionStorage` plus single-use, 30 s SSE tickets. Proxy-safe if `/api/events` is not buffered. |
| Proxy headers | `ui/launch.py:185-191` | `uvicorn.Config` keeps `proxy_headers=True`, and uvicorn trusts `X-Forwarded-For/Proto` from `127.0.0.1` by default (`FORWARDED_ALLOW_IPS`). A same-host proxy is therefore trusted implicitly. `access_log=False` holds. |
| Token handoff | `ui/launch.py:48,227,236-239`; `ui/consoles.py:31-35` (`CONSOLE_LINE`), `:122-147` (`_start`) | A parent presets `OPEN_MAESTRO_UI_TOKEN`; the URL with the token is printed to **stderr**. The spawn pattern exists, but `spawn_console` is tied to project paths and the non-demo argv (`:100-108`). |
| Demo sandbox | `ui/demo/__init__.py:292-302` (forced flags), `:327-359` (`mkdtemp`, `HOME`, env, `rmtree`) | Temp copy, temp `HOME`, scripted runtime, no sync or memory. SIGKILL leaks `maestro-demo-*` (evaluation constraint 2). |
| Demo gaps | `ui/routes/projects.py:78-113` | `POST /api/projects/{id}/open` is not demo-gated: it returns a `127.0.0.1` URL and may spawn a **non-demo** console. Precedent for the gate: `admin_registry.py:205-206` (409 `disabled_in_demo`). |
| Rate limits | `ui/auth.py:59` (64 sessions), `:56` (256 tickets), `:62` (64 KiB body) | None per IP; the front door has to provide them. |

**Objective.** Ship option A as four slices: **H1** console flags (open-maestro code, release v4.5.0), **H2** front door and image (`deploy/demo-host/`), **H3** provisioning and runbook, **H4** live QA and security pass over HTTPS on the real hostname.

**Out of scope.** Part B (the live claude-cli rehearsal) or any non-demo console exposed publicly (DN-h1.1); user accounts or SSO; a Hetzner Load Balancer; one container per visitor (DN-h1.6); a configurable SPA base path; MAE-300 (picker flags, untouched except where H1 gates the route in demo); IPv6-only access.

### 1.1 Exit criteria

| # | Criterion | Check | Slice |
|---|---|---|---|
| X-h1-1 | Public origin is accepted exactly, nothing more | `maestro --ui --demo --ui-public-origin https://demo.test`: `Host: demo.test` → 200 on `/`; `Origin: https://demo.test` POST passes; `Host: 127.0.0.1:<port>` still 200; `Host: evil.test` → 403 `forbidden_host`; `X-Forwarded-Host: demo.test` with a foreign Host → 403 | H1 |
| X-h1-2 | Exposure is demo-only | `--ui-public-origin` without `--demo` → argparse error, exit 2; `OPEN_MAESTRO_UI_PUBLIC_ORIGIN` without `--demo` → ignored with one stderr warning | H1 |
| X-h1-3 | Session cookie is `Secure` behind https | `POST /api/auth` → `Set-Cookie: om_session_<port>=…; HttpOnly; Path=/; SameSite=strict; Secure` | H1 |
| X-h1-4 | Idle exit | `--ui-idle-exit 1`: after 60–90 s without an authenticated request (an open SSE stream does not count) the process exits 0 and its `maestro-demo-*` directory is gone | H1 |
| X-h1-5 | Demo blocks the Projects open route | `POST /api/projects/{id}/open` on the demo → 409 `disabled_in_demo`, nothing spawned; the Projects screen shows no Open button on the demo | H1 |
| X-h1-6 | Password gate | Wrong password → 401; the 6th attempt within 60 s from one IP → 429; right password → console within 10 s | H2, H4 |
| X-h1-7 | One console per visitor | Two browsers each run design-001 at once → both 202, two distinct internal ports, no 409 | H2, H4 |
| X-h1-8 | Reaper, cap, cleanup | Idle instance reaped (SIGTERM) and its instance directory removed; instance N+1 → 503 "demo is full" page | H2, H4 |
| X-h1-9 | SSE through both proxies | `/api/events` frames arrive unbuffered (a run's events show live in the browser; `curl -N` shows frames before the run ends) | H2, H4 |
| X-h1-10 | No secret in the repo, the logs or the image | CI secret guard green; container logs from a full walkthrough contain no password, launch token, session secret or ticket | H2, H3, H4 |
| X-h1-11 | Live HTTPS posture | HSTS present; only 22/80/443 open; 22 only from the operator IP; no egress from the launcher container during a walkthrough; 10-step walkthrough passes | H4 |
| X-h1-12 | Nothing else moved | Defaults unchanged (no new flag → byte-identical behaviour); goldens, OpenAPI and `schema.d.ts` drift, Playwright demo walkthrough green | all |

## 2. Decisions (decided-pending-PM)

| # | Decision | Evidence | Options | Recommendation | Status |
|---|---|---|---|---|---|
| DN-h1.1 | **Trust-model change: only the demo may be exposed** | First exposure beyond loopback. Design §7.2 line 144 and the Phase 4 row (line 289) reserve non-loopback use for a hosted trust model (users, real auth, TLS). A non-demo console holds the operator's claude login, `~/.open-maestro/` (sources, MCP, capabilities), writers into client repos and runs that spend money. MAE-179 accepted the `sessionStorage` XSS trade-off for loopback only (design §7.10). The demo has a temp copy, a temp `HOME`, the scripted runtime and no credentials (`demo/__init__.py:292-302,337-350`). | A: `--ui-public-origin` requires `--demo`, with no override. B: allow it without `--demo` behind `--ui-i-understand-public-exposure`. | **A.** argparse refuses `--ui-public-origin` without `--demo`. The env fallback is read only under `--demo`; otherwise it is ignored with one warning, so a stale variable never blocks a local console and never exposes one. **Against B:** one extra flag bypasses every reason in the evidence, gets copied into how-tos, and pre-empts the Phase 4 design. If a real need appears, it is a Phase 4 story, not a flag. The console still binds loopback only; exposure happens only through the front door. | Proposed |
| DN-h1.2 | **Public origin semantics** | Guard compares exact `host:port` (`auth.py:126-133`); browsers send `Host: demo.x` (no `:443`) and `Origin: https://demo.x`. uvicorn trusts XFF from `127.0.0.1` (§1). | A: explicit allowlist from one origin. B: trust `X-Forwarded-Host`. | **A.** `--ui-public-origin <origin>` (env fallback `OPEN_MAESTRO_UI_PUBLIC_ORIGIN`) is parsed by `urlsplit`. It must be `https`, with no userinfo, path other than `/`, query or fragment (otherwise exit 2, "invalid public origin"). It adds `netloc` to `allowed_hosts` and `https://<netloc>` to `allowed_origins`, compared lower-case; the loopback entries stay. It sets `Secure` on the session cookie. `X-Forwarded-Host` stays unread. `_build_server` sets `proxy_headers=False` (one line): the console never needs the client IP or scheme, so no forwarded header can change it. `AuthState` gains `public_origin: str \| None = None`; `create_app(..., public_origin=None)`. | Proposed |
| DN-h1.3 | **Cookies and routing** | `om_session_<port>` exists so that consoles on one host do not overwrite each other (`auth.py:91`). Behind the front door every console shares one public host, but the internal ports are unique on the VM (kernel-assigned, `--ui-port 0`). The SPA calls absolute `/api/...` (evaluation constraint 1), so routing must be by cookie, not by path. `sessionStorage` is per origin, so one browser holds one console's secret at a time. | A: keep `om_session_<port>`; the front door uses its own cookie. B: a stable `om_session` name when a public origin is set. | **A, no code change to the name.** The front door sets `__Host-demo_sid` (opaque, 256-bit, `Secure; HttpOnly; SameSite=Lax; Path=/`; `Lax` so a link from email lands authenticated) and keeps `{sid → port, pid, started, last_seen}` in memory. When it proxies, it **forwards only `om_session_<target port>`** and drops `demo_sid` and every other `om_session_*`. So the console never sees the front-door cookie, and a stale cookie from a reaped console never reaches a new one. One browser has one console at a time: **Start again** from a browser that has a live console terminates the old console first. B gains nothing: names cannot collide when each browser reaches only its own console, and B means more code. The internal port in the cookie name is not reachable from outside (DN-h1.10). | Proposed |
| DN-h1.4 | **Idle exit** | Nothing stops an abandoned console; SIGKILL leaks temp (evaluation constraint 2). The SPA keeps one SSE stream open and has no periodic `/api` request outside a running sync (`ui/src/api/adminRegistryQueries.ts:47`; Sync now is disabled on the demo). | A: idle clock in the guard. B: front-door reaper only. | **A and B.** `--ui-idle-exit <minutes>` (positive int; works with or without `--demo`; default off). The guard stamps `last_activity` (monotonic) on every request it lets through to a non-public `/api/*` path **except** `GET /api/events` and `POST /api/events/ticket` (stream reconnects are not activity). A lifespan task checks every 15 s. Once idle ≥ N and the run lock is free, it sets `server.should_exit`, so the shutdown is graceful, the temp copy is removed and the exit code is 0. A running run defers the exit. The front door starts consoles with `--ui-idle-exit $((DEMO_IDLE_MINUTES + 5))`, so its own reaper (30 min) is the normal path and the console's exit is the backstop if the launcher dies. | Proposed |
| DN-h1.5 | **What the demo blocks** | Evaluation constraint 5: the Projects open route (`projects.py:78-113`) is ungated; Sync now (`admin_registry.py:205`) and memory (`memory.py:84`) are already gated; Admin writes land in the temp copy (`safe_write`, symlinks refused). `launch.py:243` opens a browser unless `--no-browser`. | A: gate open with 409. B: 404. | **A, 409 `disabled_in_demo`** (same code and status as Sync now). `ctx.demo` → refuse **before** the registry lookup; nothing is spawned. The Projects screen (`ui/src/screens/Projects.tsx:48-60`) hides Open when `GET /api/project` says `demo: true`. Pin stays allowed (it writes the temp `HOME`). No other route needs a gate: the guard already requires a session on `/api/openapi.json`, and `/api/health` (public; it shows the version) is accepted as Info. | Proposed |
| DN-h1.6 | **Front-door shape** | Hetzner has no managed containers (evaluation option B). About 135 MiB RSS per console. One container per visitor would need the Docker socket inside the launcher, which is root on the host. | A: one launcher container that runs N console processes. B: a container per visitor. | **A.** A small FastAPI app in `deploy/demo-host/launcher/` that imports `CONSOLE_LINE`, `TOKEN_ENV` and `MAX_BODY_BYTES` from the installed wheel (no copies). It spawns `maestro --ui --demo --no-browser --no-memory --skip-sync --ui-host 127.0.0.1 --ui-port 0 --ui-public-origin https://$DEMO_HOST --ui-idle-exit 35`. The child env is an **allowlist** (`PATH`, `LANG`, `HOME=<inst>/home`, `TMPDIR=<inst>/tmp`, `OPEN_MAESTRO_UI_TOKEN`). `DEMO_PASSWORD`, `OLLAMA_HOST` and `OPENAI_BASE_URL` never reach a console. Because `TMPDIR` is per instance, the launcher `rmtree`s `<inst>` after any exit, which closes the SIGKILL leak. stderr goes to a 0600 file under `<inst>`, which is polled for `CONSOLE_LINE` for 10 s, the pattern of `consoles.py:149-180`. `consoles.py` is not refactored in h1, because MAE-300 owns its argv. Launcher routes sit under a reserved prefix, `/_demo/` (`GET /_demo/` password page, `POST /_demo/start`, `GET /_demo/healthz`), and `GET /` without a live sid redirects there. The SPA owns every other path, including the `*` catch-all (`ui/src/App.tsx:73`), so a bare `/start` could shadow a client route. | Proposed |
| DN-h1.7 | **Proxy mode** | With H1 the console checks the public Host/Origin itself. The zero-change variant (rewrite `Host`, re-check `Origin` in the proxy) moves CSRF defence out of the console. | A: H1 flags only. B: a Host-rewrite fallback. | **A, no Host rewrite.** The launcher forwards `Host` and `Origin` unchanged and strips hop-by-hop and `X-Forwarded-*` headers. At start-up it refuses to run unless `maestro --help` lists `--ui-public-origin`, so the image pins a wheel ≥ v4.5.0. Bodies over `MAX_BODY_BYTES` get 413 at the launcher. Bodies are read whole and re-sent with `Content-Length`, because the console refuses chunked mutations (`auth.py:281-283`). Responses stream through `httpx.AsyncClient` (a core dependency) with no buffering, and `/api/events` is passed through chunk by chunk. | Proposed |
| DN-h1.8 | **Access control** | User decision: link plus a shared password. No rate limit exists anywhere (§1). | A: password page, random opaque sid, server-side state. B: an HMAC-signed sid. C: Caddy `basic_auth`. | **A.** `DEMO_PASSWORD` (≥ 20 chars, else the launcher exits) is checked with `hmac.compare_digest`. Wrong → 401. Rate limits: per client IP (the last `X-Forwarded-For` hop, which Caddy sets and replaces because no `trusted_proxies` is configured) 5 password attempts per minute → 429; 3 starts per minute → 429; a global ceiling of 30 failures per minute → 429 for everyone for 5 min. The sid is 256-bit random and looked up in memory, so a signature adds nothing (B). A launcher restart drops every sid, and its consoles die with it. Against C: browser basic-auth prompts cannot be styled or rate-limited and re-prompt in some flows. | Proposed |
| DN-h1.9 | **Secrets handling** | `.secrets` has no `KEY=value` lines; the token is the single 64-char alphanumeric line (evaluation §Context). `.gitignore:32-33` ignores it. In a worktree the file sits only in the main checkout. Cloud-init user-data stays readable from the metadata service and the Hetzner API for the server's life. No secret scan exists in CI (`.github/workflows/ci.yml`). | A: wrapper script plus no secrets in user-data plus a repo guard. B: `hcloud context create` (writes the token to `~/.config/hcloud/cli.toml`). | **A.** `deploy/demo-host/hcloud/with-token.sh <cmd…>` resolves `.secrets` in the main checkout (`$(git rev-parse --git-common-dir)/..`, override `OM_SECRETS_FILE`), takes exactly one line matching `^[A-Za-z0-9]{64}$` (otherwise exit 1 with "expected one token line", **never the content**), then `HCLOUD_TOKEN=… exec "$@"`. It has no `set -x` and never echoes. Agents never `cat`, `grep` or `Read` `.secrets`. User-data installs Docker and the repo **without secrets**. `.env` (`DEMO_HOST`, `DEMO_PASSWORD`, `DEMO_MAX_INSTANCES`) is written over SSH (`umask 077`, mode 0600, owner `demo`) by `hcloud/new-password.sh`, which runs `openssl rand -base64 24` on the VM and prints the password once. Repo guard: `scripts/check_no_secrets.py`, run in CI and by pytest. It fails on a tracked `.secrets*`/`*.env` (except `.env.example`), on a 64-char `[A-Za-z0-9]` run that is not hex (sha256 values in fixtures stay legal), and on `HCLOUD_TOKEN=`/`DEMO_PASSWORD=` followed by a non-placeholder value. | Proposed |
| DN-h1.10 | **Host layout and egress** | Docker publishes ports past `ufw`; the Hetzner Cloud Firewall sits outside the VM. Egress is designed to be zero (evaluation constraint 5). | A: Cloud Firewall plus a compose `internal` network. B: `ufw`. | **A.** Cloud Firewall: 22/tcp from `OPERATOR_IP/32` only; 80 and 443 from anywhere; nothing else. Compose: `caddy` on `edge` and `demo` networks, publishing 80/443; `launcher` **only** on `demo` (`internal: true`: no route out, metadata service unreachable), not published, `read_only: true` with tmpfs `/tmp` and `/var/lib/demo` (512 MiB), `mem_limit` 1.5 GiB, `pids_limit` 256, non-root `demo` user, json-file logs 10 MB × 3. Smallest type (**verify at provisioning**: `hcloud server-type list`; at writing `cx22` 2 vCPU/4 GB EU-only, `cpx11` 2 vCPU/2 GB in all locations; Hetzner renamed generations in 2025, so take the cheapest shared type with ≥ 2 GB where the location offers it). 5 consoles × ~135 MiB fit in 2 GB, so `DEMO_MAX_INSTANCES=5`. | Proposed |

## 3. Slices

Sizes as in e3 (S ≈ ≤ 1 day, M ≈ 2–3 days). One branch per slice (`feat/h1-H<n>-<slug>`), one PR, squash merge, CI plus code-critic. H1 follows the contract rules of e3 §3 (`ui/contract.py`, `scripts/dump_openapi.py`, `npm run gen:api`, drift check).

### 3.1 Dependency order and parallelism

| Slice | Stories | Size | Depends on (hard) | Parallel with |
|---|---|---|---|---|
| H1 Console flags | MAE-307, MAE-308, MAE-309 | M | — | H2 |
| H2 Front door and image | MAE-310, MAE-311 | M | — (codes against the flag names of DN-h1.2/4; tests use a fake console); the image build needs v4.5.0 | H1 |
| H3 Provisioning and runbook | MAE-312 | S | H2 merged; v4.5.0 released (H1) | — |
| H4 Live QA and security pass | MAE-313 | S | H3 deployed on `DEMO_HOST` | — |

Merge order: H1 → release **v4.5.0** (minor: new flags) → H2 (any time before H3) → H3 → deploy → H4. Traceability evidence is written once at close-out.

### H1 Console flags (MAE-307, MAE-308, MAE-309)

- **Scope.** `cli.py` (`--ui-public-origin`, `--ui-idle-exit`; both require `--ui`; the first requires `--demo`), `ui/auth.py` (`AuthState.public_origin`, allowlists, `Secure`, activity stamp), `ui/app.py:217` (pass-through, idle lifespan task), `ui/launch.py` (env fallback resolved here, where `args.demo` is known; `proxy_headers=False`; `should_exit`), `ui/demo/__init__.py` (owned to avoid conflicts; touched only if a test needs a hook), `ui/routes/projects.py` (409 gate), `ui/src/screens/Projects.tsx` (no Open on the demo).
- **Out of scope.** Non-loopback binding; `X-Forwarded-*` support; changes to the `om_session_<port>` name; MAE-300.
- **API & contract.** `POST /api/projects/{id}/open` documents 409 `disabled_in_demo`; OpenAPI and `schema.d.ts` regenerated. CLI: two flags, one env variable. Defaults unchanged.
- **Tests.** `tests/test_ui_public_origin.py` (new): exact Host and Origin match incl. case; `:443` not implied; loopback kept; foreign Host and `X-Forwarded-Host` → 403; `Secure` only with a public origin; invalid origins → exit 2; `--ui-public-origin` without `--demo` → exit 2; env without `--demo` → warning, loopback only. `tests/test_ui_idle_exit.py` (new; fake clock): ticket and stream do not count; a run defers the exit; exit 0 and temp gone (subprocess, `--ui-idle-exit 1`). `tests/test_ui_projects.py` (+ demo 409, Popen not called), `Projects.test.tsx` (+ no Open on the demo), `tests/test_cli_ui.py` (+ flag parsing), `tests/test_demo_mode.py`, `tests/test_ui_hardening.py` unchanged and green.
- **Observable QA artifact.** "Demo console with `--ui-public-origin https://demo.test --ui-idle-exit 1`: curl `-H 'Host: demo.test'` → 200, `-H 'Host: evil.test'` → 403 `forbidden_host`; `POST /api/auth` with `Origin: https://demo.test` → `Set-Cookie … Secure`; `POST /api/projects/<id>/open` → 409 `disabled_in_demo`; idle 90 s → `echo $?` = 0 and `ls $TMPDIR/maestro-demo-*` empty; `maestro --ui --ui-public-origin https://demo.test` → exit 2."
- **Exit.** X-h1-1..5, X-h1-12.

### H2 Front door and image (MAE-310, MAE-311)

- **Scope.** New `deploy/demo-host/`: `launcher/app.py` (password page, `POST /_demo/start`, proxy, reaper, cap, `/_demo/healthz`, JSON logs), `launcher/static/` (password, full and failed pages; no inline script, CSP `default-src 'self'`), `Dockerfile` (`python:3.11-slim`, `git`, non-root `demo`, `ARG WHEEL` = a `open_maestro-*.whl` ≥ 4.5.0 checked by `scripts/check_wheel.py` before `docker build`, installed with `[ui]`; no `claude`, no Node; `OLLAMA_HOST`/`OPENAI_BASE_URL` unset; `HEALTHCHECK` on `/_demo/healthz`), `Caddyfile` (`{$DEMO_HOST}` → `reverse_proxy launcher:8080 { flush_interval -1 }`, `encode zstd gzip`, `header` HSTS `max-age=31536000`, `-Server`; Caddy's access log off), `Caddyfile.local` (`tls internal`), `docker-compose.yml` (DN-h1.10), `docker-compose.local.yml`, `.env.example` (placeholders only), `README.md` (5 lines → runbook). Reaper: every 30 s, SIGTERM after `DEMO_IDLE_MINUTES` (30) since `last_seen` (any proxied request except the SSE stream and ticket) or after `DEMO_MAX_MINUTES` (90, OQ-h1-4), then SIGKILL after 10 s, then `rmtree <inst>`. A console that exits by itself is noticed by `poll()` and dropped. Cap `DEMO_MAX_INSTANCES` (5) → 503 "The demo is full; try again in a few minutes." Logs: `event`, `sid` as sha256[:8], port, pid, client IP as sha256[:8]. No query strings, cookies, bodies or child stderr in the logs.
- **Out of scope.** TLS in the launcher; multiple VMs; persistence across a launcher restart.
- **API & contract.** Front-door paths `/_demo/*`; cookie `__Host-demo_sid`; env `DEMO_HOST`, `DEMO_PASSWORD`, `DEMO_MAX_INSTANCES`, `DEMO_IDLE_MINUTES`, `DEMO_MAX_MINUTES`. The console API is untouched.
- **Tests.** `tests/test_demo_launcher.py` (new; loads `deploy/demo-host/launcher/app.py` by path as `tests/test_check_wheel.py:18-27` does; a **fake console**, a 30-line script that prints `CONSOLE_LINE`, serves `/`, `/api/events` (SSE) and records request headers): wrong password 401, 6th attempt 429, global ceiling; start → redirect `/#t=<token>`, token equals the env the fake received; `Host`/`Origin` forwarded unchanged; only `om_session_<port>` forwarded, `demo_sid` stripped; `X-Forwarded-*` stripped; SSE frame arrives before the stream ends; 413 above 64 KiB; reaper SIGTERM then SIGKILL, `<inst>` removed; cap 503; Start again kills the old instance; child env holds no `DEMO_PASSWORD`; the captured log contains none of the planted password, token, secret or `ticket=`; refuses to start when `--ui-public-origin` is missing from `maestro --help`. Smoke (manual, recorded in the PR): `DEMO_HOST=localhost docker compose -f docker-compose.yml -f docker-compose.local.yml up`, `curl -k https://localhost/_demo/healthz`, then one walkthrough in a browser.
- **Observable QA artifact.** "`curl -ksi https://localhost/` → 303 `/_demo/`; wrong password → 401; right password → 303 `/#t=…` and the SPA loads; two browser profiles → two `"event":"start"` log lines with different ports; `docker compose logs | grep -c "$DEMO_PASSWORD"` → 0; `docker compose exec launcher python -c "import urllib.request as u; u.urlopen('https://example.com', timeout=5)"` → fails (no route)."
- **Exit.** X-h1-6..10 locally; the live run is H4.

### H3 Provisioning and runbook (MAE-312)

- **Scope.** `docs/ops/demo-host-hetzner.md` (runbook) and `deploy/demo-host/hcloud/`: `with-token.sh`, `cloud-init.yaml` (Docker Engine and the compose plugin from Docker's apt repo, `unattended-upgrades` with automatic reboot at 04:00 local, user `demo`, `git clone` of the repo at a tag or an `scp` of `deploy/demo-host/`; **no secrets**), `firewall.json` (DN-h1.10; `OPERATOR_IP` filled at run time), `new-password.sh`, `deploy.sh` (`scp` the wheel, `docker compose build && up -d`). Runbook steps: `with-token.sh hcloud ssh-key create`; `firewall create --rules-file`; `server create --type <verified> --image ubuntu-24.04 --location <OQ-h1-3> --ssh-key … --firewall demo-fw --user-data-from-file cloud-init.yaml`; DNS **A** record `DEMO_HOST` → the server's IPv4 at the user's DNS provider (no AAAA in h1: the compose stack is IPv4-only), and wait until `dig +short` matches before the first `up` (HTTP-01); `new-password.sh` over SSH; `deploy.sh`. Day-2: rotate the password (`new-password.sh` + `docker compose up -d launcher`, which ends live sessions); update the wheel (`deploy.sh` with the new wheel); logs (`docker compose logs --since 1h launcher`); change the operator IP (`firewall replace-rules`); destroy (`server delete`, `firewall delete`, remove the DNS record). `scripts/check_no_secrets.py` + `tests/test_check_no_secrets.py` + one CI step in `.github/workflows/ci.yml` (DN-h1.9).
- **Out of scope.** Terraform; a Hetzner DNS zone; backups (the VM holds no state).
- **API & contract.** None.
- **Tests.** `tests/test_check_no_secrets.py` (synthetic token-shaped string, sha256 hex allowed, tracked `.env` refused, `.env.example` allowed); `shellcheck deploy/demo-host/hcloud/*.sh`; `bash -n`; a dry run of `with-token.sh env` against a fake `.secrets` whose output shows `HCLOUD_TOKEN` set but the transcript never shows its value (`with-token.sh sh -c 'test -n "$HCLOUD_TOKEN" && echo set'`).
- **Observable QA artifact.** "`with-token.sh hcloud server list -o columns=name,status,ipv4,location` shows `demo` running; `hcloud firewall describe demo-fw` lists 3 rules; `dig +short $DEMO_HOST` = the IPv4; `curl -sI https://$DEMO_HOST/_demo/healthz` → 200 with a Let's Encrypt chain; `python3 scripts/check_no_secrets.py` → 0 findings."
- **Exit.** X-h1-10 (repo part); the VM serves `DEMO_HOST`.

### H4 Live QA and security pass (MAE-313)

- **Scope.** Over HTTPS on `DEMO_HOST`: X-h1-6..11 live; the 10-step walkthrough (`docs/demo/` client script) end to end; two browsers at once; the reaper observed with `DEMO_IDLE_MINUTES=2` set for the test, then restored; the cap at N+1; cookies (`__Host-demo_sid` and `om_session_<port>`: `Secure; HttpOnly`, the console's `SameSite=Strict`); HSTS; a `Host` spoof (`curl --resolve evil.test:443:<ip> https://evil.test/` → Caddy refuses, and a spoof inside the proxy path → console 403); cookie-only `/api/project` → 401 `session_mismatch`; `docker compose logs` grep for the planted password, a token and `ticket=` → 0; an external port check (`nmap -Pn -p- <ip>` from outside the operator IP → only 80/443; from the operator IP 22 as well); egress from the launcher container during a walkthrough (`docker run --net container:<launcher> nicolaka/netshoot ss -tnp` plus `tcpdump -i any not net 172.16.0.0/12` on the host for the walkthrough window → 0 outbound packets from the launcher); 10 sequential start/reap cycles (RSS and `<inst>` count back to baseline). Files: `docs/qa/h1-hosted-demo-qa-report.md`, `docs/security/scan-report-h1-<date>.md` (threat-model delta to e3 §3: a remote anonymous attacker, a password holder, a co-visitor; findings table; go/no-go).
- **Out of scope.** Load beyond 10 sequential starts; a third-party pen test.
- **Observable QA artifact.** The two reports, each check quoting command output; `grep -c "$DEMO_PASSWORD" docs/qa/h1-* docs/security/scan-report-h1-*` → 0.
- **Exit.** X-h1-6..12 PASS or a story per gap.

### 3.2 File ownership

| Files | Owner |
|---|---|
| `src/open_maestro/cli.py`, `ui/auth.py`, `ui/app.py`, `ui/launch.py`, `ui/demo/__init__.py`, `ui/routes/projects.py`, `ui/src/screens/Projects.tsx`, `Projects.test.tsx`, `tests/test_ui_public_origin.py`, `tests/test_ui_idle_exit.py`, `tests/test_ui_projects.py`, `tests/test_cli_ui.py`, `tests/test_demo_mode.py`, generated `docs/api/openapi.json`, `ui/src/api/schema.d.ts` | H1 |
| `deploy/demo-host/**` except `hcloud/`, `tests/test_demo_launcher.py` | H2 |
| `deploy/demo-host/hcloud/**`, `docs/ops/**`, `scripts/check_no_secrets.py`, `tests/test_check_no_secrets.py`, `.github/workflows/ci.yml` (one step) | H3 |
| `docs/qa/h1-*`, `docs/security/scan-report-h1-*` | H4 |
| this plan, `docs/traceability-h1-hosted-demo.md`, `docs/maestro-user-stories.csv` (status columns) | close-out (QA / PM) |

### 3.3 Resume protocol

As e3 §3.3. The brief names the worktree, branch, owned files (§3.2) and the test files. Commit and push `wip: h1-H<n> <what>` after each file or test group. On a dead agent, inspect `git -C <wt> log --oneline main..` and `status --short`, then re-dispatch only the unfinished parts. **H3/H4 add:** record every created Hetzner resource (`hcloud server|firewall|ssh-key list -o noheader`) in the PR or QA report before stopping, so a resumed agent neither duplicates nor orphans billable resources. No agent prints, pastes or commits `.secrets`, `.env` or `DEMO_PASSWORD`.

### 3.4 Merge-title check

As e3 §3.4: print `gh pr view <n> --json title -q .title`, check that it starts with `feat(h1-H<n>)`, `fix(h1-H<n>)` or `docs(h1)` and names the stories, merge with `gh pr merge <n> --squash --subject "<title>"`, then verify `git log -1 --format=%s origin/main`.

## 4. Open questions

| ID | Question | Owner | Needed by | Status |
|---|---|---|---|---|
| OQ-h1-1 | The hostname `DEMO_HOST` (e.g. `demo.<your-domain>`) and who edits its DNS A record | User | H3 | Open |
| OQ-h1-2 | How the shared password reaches colleagues and clients, and how often it rotates | User | H3 | Open (recommend a password manager share or Signal, never in the same message as the link; rotate after each client engagement, since rotation is one command) |
| OQ-h1-3 | Hetzner location | User | H3 | Open. The user is in Brisbane. Hetzner lists `sin` (Singapore) besides `fsn1`/`nbg1`/`hel1` (EU) and `ash`/`hil` (US) (evaluation §Context). Approximate RTT from Brisbane: `sin` ~100 ms, `hil` ~150 ms, `ash` ~220 ms, EU ~280–320 ms. **Recommend `sin` if the smallest type is offered there at provisioning (verify; APAC traffic allowance and prices differ), else `hil`; EU only if the audience is European.** The SPA makes few requests per step, so even 300 ms is usable, but slower. |
| OQ-h1-4 | Keep-alive: the hard maximum session length regardless of activity, and whether starts are allowed 24/7 | User | H2 | Open (recommend `DEMO_MAX_MINUTES=90`, 24/7; the cap bounds the cost of an always-on VM) |
| OQ-h1-5 | Should the colleague link also expose Part B (the live claude-cli run)? | PM | — | **Decided-pending-PM: no.** Demo only (DN-h1.1); Part B needs credentials and spends money. |

## 5. Verification plan

1. **Per PR.** CI (pytest 3.11/3.12, ruff, Vitest, drift checks, Playwright, wheel check, and from H3 the secret guard); code-critic; the slice's observable artifact in the PR body; §3.4 title check.
2. **H1 local.** The X-h1-1..5 curl captures on a demo console; the full Playwright demo walkthrough without the new flags (X-h1-12).
3. **H2 local.** `docker compose` with `Caddyfile.local` on `localhost`: one walkthrough in a browser, two profiles at once, the log grep, the egress probe.
4. **Live (H4, on `DEMO_HOST`, no model spend: scripted runtime).** Every check in H4 Scope, run from two networks (the operator IP and a phone hotspot for the firewall view). Cost: VM hours only.
5. **Security (H4).** `docs/security/scan-report-h1-<date>.md`: threats from DN-h1.1, the proxy header rules (DN-h1.7), the rate limits, `bandit -ll` and `pip-audit` on the launcher, image user and capabilities (`docker inspect`), TLS (`curl -vI`, `openssl s_client`), secrets (repo guard plus a log grep).
6. **Close-out.** Traceability evidence and `MET` written once; plan v1.0.0; MAE-307..313 → Done.

## 6. Risks

| Risk | Mitigation |
|---|---|
| A non-demo console gets exposed | DN-h1.1: argparse refusal, env ignored without `--demo`, loopback bind unchanged; X-h1-2 test |
| Spawn on request becomes a DoS | Password first; 3 starts per minute per IP; cap 5; `mem_limit`, `pids_limit`; idle and max reapers |
| Proxy buffers SSE, so the run view freezes | `flush_interval -1` in Caddy; chunk pass-through in the launcher; X-h1-9 test with a fake SSE console |
| Forwarded headers change console behaviour | `proxy_headers=False` in the console; the launcher strips `X-Forwarded-*`; Host/Origin forwarded verbatim |
| Temp copies leak (SIGKILL, launcher crash) | Per-instance `TMPDIR` removed by the launcher; console idle-exit backstop; a tmpfs that a restart clears |
| Hetzner token or password leaks | `with-token.sh` (exec, no echo); no secrets in user-data; `.env` 0600 on the VM only; CI guard; log grep in H2 and H4 |
| Let's Encrypt issuance fails (DNS not yet propagated; rate limit) | Runbook waits for `dig` before the first `up`; local smoke uses `tls internal`, never the LE staging or production endpoints |
| Server type or location names changed | "Verify at provisioning" with `hcloud server-type list`; cheapest type with ≥ 2 GB |
| Billable resources orphaned by a dead agent | §3.3 resource list; the runbook's destroy section |
| High latency from Brisbane | OQ-h1-3 location choice |

## 7. Story index

| Story | Summary | Slice | Status |
|---|---|---|---|
| MAE-307 | Demo-only public origin for the console (`--ui-public-origin`, `Secure` cookie, refusal without `--demo`) | H1 | Backlog |
| MAE-308 | `--ui-idle-exit <minutes>`: the console exits after N idle minutes | H1 | Backlog |
| MAE-309 | Demo mode blocks the Projects open/spawn route (409 `disabled_in_demo`) and hides Open | H1 | Backlog |
| MAE-310 | Demo front door: password gate, per-visitor console, cookie routing, reaper and cap | H2 | Backlog |
| MAE-311 | Demo host image and Caddy/compose stack with zero egress | H2 | Backlog |
| MAE-312 | Hetzner provisioning, runbook and repo secret guard | H3 | Backlog |
| MAE-313 | Hosted demo live QA and security pass | H4 | Backlog |
