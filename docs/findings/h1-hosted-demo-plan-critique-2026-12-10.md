# h1 Hosted demo build plan v0.1.0: adversarial feasibility and security critique

Date: 2026-12-10. Reviewed: `docs/build-plan-h1-hosted-demo.md` v0.1.0, `docs/traceability-h1-hosted-demo.md`, CSV rows MAE-307..313, evidence `docs/findings/demo-cloud-hosting-evaluation-2026-12-09.md`, threat table `docs/security/scan-report-e3-2026-12-07.md` §3. Code read in this worktree (`main` @ `ba1de43` + plan). Read-only. `.secrets` was not read. Library behaviour was checked against the installed copies in `~/.open-maestro/venv` (uvicorn 0.52.1, httpx 0.28.1, starlette 1.6.0, sse-starlette 2.4.1); Caddy and Docker behaviour is from standards/docs knowledge and is marked where I could not run it. No Hetzner prices were checked (no network calls made).

## Verdict: NEEDS_IMPROVEMENT

No CRITICAL finding. The core design (console keeps its own Host/Origin guard, loopback bind unchanged, demo-only exposure, per-visitor console behind a cookie router) is sound and the code citations are accurate (about 30 checked, all within 1-2 lines). Five HIGH findings are text/design fixes that must land before H2 starts, because each one makes an exit criterion fail or leaks the one secret that gates the demo.

Counts: 0 CRITICAL, 5 HIGH, 9 MEDIUM, 5 LOW, 1 Info (20 findings).

## Answers to the review lenses (short)

- **Host guard (lens 1).** `Host` is compared exactly and lower-cased (`ui/auth.py:233`). A browser on 443 sends `Host: demo.x` without `:443`, so the plan's rule works, but only if the operator passes the origin without `:443` (finding 18). uvicorn's `ProxyHeadersMiddleware` only rewrites `scope["client"]` and `scope["scheme"]` from `X-Forwarded-For/Proto` (uvicorn `middleware/proxy_headers.py:35-61`); it never touches `Host`. `_build_server` (`ui/launch.py:185`) is the only `uvicorn.Config` in `src` (grep), so `proxy_headers=False` there is complete. `Origin: null` is present and not in the allowlist, so a mutation gets 403 (`auth.py:235-237`). `Referer` is not read. There is no WebSocket route (the guard's websocket branch is dead code, `auth.py:298,325`), and SSE is a safe-method GET, so Origin is not checked there. A foreign `om_session_<otherport>` cookie is ignored: the guard reads only `request.cookies.get(self.auth.cookie_name)` (`auth.py:309`). The console sets `Path=/` and no `Domain` (`auth.py:350-356`).
- **`__Host-` over plain http.** The plan's local smoke uses `https://localhost` through Caddy `tls internal`, so `__Host-demo_sid` is set over TLS and is not a design flaw. The real local risks are the untrusted Caddy root (browser warning, finding 10) and port 443 on the dev machine.
- **CSRF on `POST /_demo/start`.** Cross-site POST does not carry a `SameSite=Lax` cookie; Lax sends cookies only on top-level safe-method navigations, and the "Lax+POST" Chrome exception applies only to cookies with no explicit SameSite. So a foreign-site POST is safe. A **same-site** POST from any sibling subdomain of the registrable domain is not covered by SameSite (finding 8).
- **Idle (lens 2).** The SPA has no polling: the only `refetchInterval` is the Sync poll (`ui/src/api/adminRegistryQueries.ts:47`, disabled on the demo), `refetchOnWindowFocus: false` (`ui/src/api/queries.ts:50`), `useNow` is a client clock. But every stream **reopen** refetches 7 query groups (`ui/src/events.ts:237-241`, `LIVE_QUERIES`), and those are authenticated GETs that count as activity (findings 1 and 14).
- **/proc (lens 3).** Assessed in finding 15.

## Findings (severity ordered)

### HIGH

**1. The launcher's httpx client will cut every SSE stream after 5 s, which breaks X-h1-9 and defeats both idle clocks.**
- Plan: DN-h1.7 "Responses stream through `httpx.AsyncClient` with no buffering"; H2 test "SSE frame arrives before the stream ends".
- Actual: `httpx` default timeout is `Timeout(5.0)` for connect, read, write and pool (`httpx/_config.py:246`, DEFAULT_TIMEOUT_CONFIG). The console sends a heartbeat only every 15 s (`ui/sse.py:43`, `ping=HEARTBEAT_SECONDS`). A quiet stream therefore raises `ReadTimeout` at about 5 s. The SPA then closes and reopens (`events.ts:244-255`), a drop sooner than `STABLE_MS` (5 s) goes to back-off, and **every reopen after the first invalidates all `LIVE_QUERIES`** (`events.ts:241`). The result is a reconnect loop with authenticated GETs, so the launcher's `last_seen` and the console's `last_activity` are refreshed forever until the 90-min cap. A fake console that emits frames quickly (as in the planned test) would not show this.
- Fix (DN-h1.7): "The proxy client is `httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=None, write=10, pool=5))` for `/api/events` and `read=60` elsewhere. Bodies stream with `aiter_raw()` (not `aiter_bytes()`, which decodes and breaks `Content-Encoding`/`Content-Length`), and the upstream response is closed in a `finally` when the browser disconnects." Add to the H2 fake console a mode that sends one heartbeat comment after 20 s of silence and a test that the stream survives 25 s through the launcher. Add to H4: "an idle tab for 3 min with `DEMO_IDLE_MINUTES=2` is reaped" (this proves no reconnect loop through real Caddy).

**2. The shared password will be printed into agent transcripts, which the user's setup persists.**
- Plan: DN-h1.9 `new-password.sh` "prints the password once"; §3.3 "No agent prints, pastes or commits ... DEMO_PASSWORD"; H4 needs the password to log in; H4 exit grep `grep -c "$DEMO_PASSWORD" docs/qa/h1-* ...`.
- Actual: those two rules conflict. `/Users/jj/CLAUDE.md` states that a hook appends every turn to `memory/session-log-*.md`, so any stdout an agent sees (the `ssh ... new-password.sh` output, a QA login step) is stored durably outside the repo, where the H4 grep cannot see it. The password is the only gate to an internet-facing service (the hostname is also public in Certificate Transparency logs once Caddy issues the cert).
- Fix (DN-h1.9, §3.3): "`new-password.sh` never writes the password to stdout. It writes the plaintext to `~demo/.demo-password` (0600) and the **hash** (scrypt, `hashlib.scrypt`, stored as `DEMO_PASSWORD_HASH`) to `.env`; the operator reads the file in their own terminal. The launcher compares against the hash, so plaintext is never on the host's `.env` or in `docker inspect`. H3/H4 agents use a separate QA password generated by `new-password.sh --qa`, passed to the agent by the operator, and rotated by the operator before the link is shared. The close-out records 'QA password rotated' as a checklist line." Update X-h1-10 to include "no session-log line contains the live password (operator check)".

**3. No restart policy, and the auto-reboot time is undefined on a UTC VM: the first kernel update takes the "always on" demo down, possibly during a client meeting.**
- Plan: DN-h1.10 lists `read_only`, tmpfs, limits, no `restart:`; H3 scope "unattended-upgrades with automatic reboot at 04:00 local" (grep `restart` in the plan: zero hits).
- Actual: a Hetzner Ubuntu image runs UTC, so "04:00 local" is 04:00 UTC = 14:00 in Brisbane. Without `restart: unless-stopped` the stack stays down after any reboot (kernel or OOM) until someone notices. A reboot also drops every sid and console (the launcher is in-memory by design).
- Fix: DN-h1.10 adds `restart: unless-stopped` on both services and `systemctl enable docker`. cloud-init sets `Unattended-Upgrade::Automatic-Reboot "true"; Automatic-Reboot-WithUsers "false"; Automatic-Reboot-Time "<UTC time>"`, default `18:00` UTC (04:00 AEST), parameterised in the runbook, and H4 adds "reboot the VM once; the demo answers within 3 min without operator action".

**4. The global login lockout is an anonymous denial of service.**
- Plan: DN-h1.8 "a global ceiling of 30 failures per minute → 429 for everyone for 5 min".
- Actual: the "everyone" includes holders of the right password. Anyone on the internet needs no credential to trip it: 30 bad POSTs a minute from six IPs (or one IPv6 /64, finding 7) blocks the demo for 5 minutes, repeatedly, right before a client meeting. Per-IP limits plus a random 20-char password already make brute force infeasible.
- Fix: drop the lockout. Keep per-IP 5/min, plus a global **rate** that only delays: "above 30 attempts a minute, further attempts get 429 for that request only; a correct password is still evaluated on the next allowed slot". Keep the per-IP limits on a separate key from the correct-password path, and log `event=ratelimit` (IP hashed). Update X-h1-6 text accordingly.

**5. The secret-shape guard fails on day one: 1,921 false positives in this repo.**
- Plan: DN-h1.9 "fails on ... a 64-char `[A-Za-z0-9]` run that is not hex"; MAE-312 AC; X-h1-10.
- Actual (measured with `git ls-files` plus the literal regex): 1,921 non-hex runs of 64+ alphanumerics in 2 tracked files, 78 in `ui/package-lock.json` (npm `sha512-` integrity values are base64 and contain long alphanumeric runs) and 1,843 in `docs/requirements/Merven platform prototype.html`. Even with word boundaries and exactly 64 characters there are still 39 hits (38 in the prototype, 1 in `package-lock.json`). The S6 sentinel tokens (for example `sk-ant-api03-zqPLANT-agentdesc-96`, `tests/test_ui_admin_redaction.py:83`) do not match, so tests are not the problem. Shipping the rule as written means either a permanently red CI step or a blanket allowlist that defeats it.
- Fix (DN-h1.9): "Rule A: tracked `.secrets*`, `.env`, `*.pem` (except `.env.example`) fail. Rule B: a token regex only on a **line-bounded** `(?<![A-Za-z0-9+/=_-])[A-Za-z0-9]{64}(?![A-Za-z0-9+/=_-])`, skipping lines that contain `integrity`, `sha512-`, `sha256`, and paths `ui/package-lock.json`, `uv.lock`, `docs/requirements/**`. Rule C: `HCLOUD_TOKEN=` or `DEMO_PASSWORD=` followed by a value that is not `$...`, `<...>`, `changeme` or empty. Rule D (local only, `--local-secrets`): read the token line of `.secrets` in memory and `git grep -F` it, printing only 'found in <path>', never the value. The test file includes a clean run against the real repo (zero findings) so a false positive fails pytest, not just CI."

### MEDIUM

**6. One IP can take every slot, and the cap check can race.**
- Plan: DN-h1.8 "3 starts per minute per IP"; cap 5; Risks row "Spawn on request becomes a DoS ... Password first; ... cap 5".
- Actual: there is no per-IP concurrent limit and a console stays alive while any request arrives (reaper) up to 90 min. A password holder (a leaked shared password is the stated risk) starts 3 a minute, dropping the cookie each time, and owns 5 of 5 slots in 2 minutes. Separately, the cap test is sequential; in an asyncio launcher the slot must be reserved before the first `await` of the spawn, or 10 concurrent starts exceed the cap.
- Fix: "At most 2 live consoles per client IP (IPv6 keyed by /64). The slot is reserved synchronously, before `await`, and released in a `finally`. Test: 20 concurrent starts yield at most `DEMO_MAX_INSTANCES` children (count with `ps`)." Also check `proc.poll()` before every proxied request and drop the entry if dead, so a sid never routes to a recycled port.

**7. The client IP behind Docker can be the bridge gateway for IPv6, which makes every per-IP control meaningless. The plan also bounds nothing.**
- Plan: "IPv4-only" (H3), DN-h1.8 per-IP limits from the last `X-Forwarded-For` hop; X-h1-11 "only 22/80/443 open".
- Actual: Docker publishes `443:443` on `[::]` too (userland proxy) unless the firewall blocks it; connections that arrive via the proxy show Caddy the gateway address, so all IPv6 clients share one rate-limit bucket (I have not reproduced this on Docker 27+; treat as likely). Caddy's default `reverse_proxy` replaces incoming `X-Forwarded-For` when `trusted_proxies` is unset, so the single value is safe. The in-memory per-IP dict has no bound or TTL.
- Fix: `firewall.json` lists 80/443 with `source_ips: ["0.0.0.0/0"]` only (no `::/0`) and says why; X-h1-11 adds "`curl -6` to the server's IPv6 address times out". The launcher keeps its limiter in a TTL map capped at 10,000 keys. Add: "the launcher rejects requests whose peer is not on the `demo` network" (it only ever receives from Caddy).

**8. No Origin / fetch-metadata check on the launcher's own POSTs (same-site CSRF).**
- Plan: DN-h1.3 cookie `SameSite=Lax`; DN-h1.8 has no Origin rule; "Start again ... terminates the old console".
- Actual: `SameSite` is site-level: any sibling subdomain of the user's registrable domain (an XSS in another app on that domain) can POST to `/_demo/start` with the cookie attached. The console checks Origin on mutations (`auth.py:235-237`), the launcher does not. `__Host-` stops cookie tossing of the sid, not requests. `Lax` also buys nothing: the shared link lands on the password page anyway.
- Fix: DN-h1.3 `SameSite=Strict`. DN-h1.8: "`POST /_demo/*` must carry `Origin: https://$DEMO_HOST` or `Sec-Fetch-Site: same-origin`, else 403; the launcher also requires `Host == $DEMO_HOST` on every request (defence in depth behind Caddy). Response headers on `/_demo/*` and the 303: `Cache-Control: no-store`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, CSP with `frame-ancestors 'none'; form-action 'self'`." Test: foreign Origin → 403.

**9. A returning visitor dead-ends on a "Relaunch `maestro --ui`" page.**
- Plan: DN-h1.3 "sid cookie; `GET /` without a live sid redirects to `/_demo/`".
- Actual: the per-session secret lives in one tab's `sessionStorage` (`ui/src/auth.ts:41-66` borrows it from sibling tabs over `BroadcastChannel`, which is fine for a second tab). If the visitor closes the tab and reopens `/` (live sid, spent token, no tab), the console answers 401 `session_mismatch` and the SPA shows "Reopening did not help ... Relaunch `maestro --ui` from the project directory" (`ui/src/screens/SessionExpired.tsx:16,42-45`). That is a client-facing dead end, and nothing in H1 or H2 addresses it.
- Fix: make the shared link `https://$DEMO_HOST/_demo/`. With a live sid, that page offers "Start a fresh demo" (kills the old console) instead of the password form. Add the H1 story text: "On the demo (`GET /api/health` or a build flag), `SessionExpired` shows a link to `/_demo/` instead of the `maestro --ui` advice" (owner H1, `ui/src/screens/SessionExpired.tsx`; add to §3.2 and to MAE-309 or a new MAE). Add an H4 step: close the tab, reopen the link, recover in two clicks.

**10. Container hardening is thinner than the lens requires; the memory budget is extrapolated from a Mac.**
- Plan: DN-h1.10 (read_only, tmpfs 512 MiB, `mem_limit` 1.5 GiB, `pids_limit` 256, non-root, 5 consoles in 2 GB).
- Actual: missing: `security_opt: [no-new-privileges:true]`, `cap_drop: [ALL]` (Caddy `cap_add: NET_BIND_SERVICE` only), Caddy `read_only`, a **named volume for `/data`** (certificates and the ACME account are state, so "the VM holds no state" is wrong: `docker compose down -v` or a recreate without the volume re-issues the cert, and Let's Encrypt allows 5 duplicate certificates per week). Memory: tmpfs counts against the cgroup `mem_limit`, so 512 MiB of tmpfs plus 5 x 135 MiB plus the launcher is about 1.3 GiB inside a 1.5 GiB limit on a 2 GB host that also runs the OS, dockerd and Caddy (Ubuntu images have no swap): a full tmpfs or a spawn burst causes a host-level OOM. The 131 MiB figure is macOS arm64 with Python 3.12 (evaluation §Constraints 2); the image is Linux x86 or arm, Python 3.11. The "within 10 s" spawn (X-h1-6) comes from the same Mac (evaluation: URL printed in under 6 s) and ignores a cold 2 vCPU shared VM starting several consoles at once.
- Fix: add the options above. Set `tmpfs` to 64 MiB, `mem_limit` 1.2 GiB and `DEMO_MAX_INSTANCES=4` on a 2 GB type (5 only on 4 GB). H2 records RSS per console and the cold start time **inside the linux image** (`docker stats`, 5 simultaneous starts) and sets the cap from that. The start request returns the interstitial immediately and the page polls `/_demo/ready`, with a spawn timeout of 30 s, not a blocking 10 s POST. State "stateless except the Caddy data volume".

**11. Release coupling: "wheel >= 4.5.0 checked by `scripts/check_wheel.py`" is false, and a release is not needed to unblock H2/H3.**
- Plan: H2 `ARG WHEEL` "checked by `scripts/check_wheel.py` before docker build"; §3.1 "release v4.5.0 before H2/H3".
- Actual: `check_wheel.py` has no version check (grep `version`: no matches); it checks size, SPA and demo files. CI's `package` job builds the wheel but uploads only the `console-spa` artifact (`.github/workflows/ci.yml:70-74`, `:109-112`), and `src/open_maestro/ui/static/` is gitignored (`pyproject.toml:61`), so an operator's local `uv build` produces a wheel without the SPA unless Node ran. The launcher's start-up gate (`maestro --help` lists `--ui-public-origin`) is the right functional check, and it does not depend on a version string.
- Recommendation: do not block on a release. Add `actions/upload-artifact` for `dist/*.whl` in the `package` job (14-day retention); `deploy.sh` takes a CI wheel (`gh run download`) of the merged H1 commit, computes its sha256 and records it with the git SHA in an image label and in the QA report. Cut v4.5.0 whenever the user likes (the `/api/health` version string is visible to visitors, so release before sharing the link widely). Also pin: base image by digest, and `pip install --require-hashes` from a `uv export --frozen` file for the dependencies, so a rebuild on the VM cannot float to a new FastAPI. Replace "checked by `check_wheel.py`" with "`deploy.sh` verifies the sha256 and `check_wheel.py` passes".

**12. Logs: the planned grep is too narrow and two log sources are not covered.**
- Plan: X-h1-10 and H2 artifact `docker compose logs | grep -c "$DEMO_PASSWORD"`; H2 "Caddy's access log off"; JSON logs without query strings.
- Actual: uvicorn runs the launcher with `access_log=True` by default and prints `GET /api/events?since=..&ticket=..` (the console disables it, `ui/launch.py:187`); the Dockerfile CMD in the plan sets no flags, and the planned unit test (a fake console under ASGI) never exercises uvicorn's logger. Caddy's access log being off does not stop its **error** log, which includes the request URI (so `?ticket=`) when an SSE stream is aborted by the client (I could not run Caddy to confirm). A ticket is spent on open, so the value is low, but the criterion as written will fail on `grep ticket=`.
- Fix: CMD `uvicorn ... --no-access-log --no-server-header --no-proxy-headers --log-level warning`. Caddyfile `log { format filter { request>uri query { delete ticket } } }` (or `output discard` for the default logger). H2 and H4 greps cover the password (or its hash), `ticket=`, `#t=`, `X-Maestro-Session` and the planted secret in launcher **and** Caddy logs.

**13. Caddy `encode` and HTTP/3 can break or slow the stream and the first load.**
- Plan: Caddyfile `encode zstd gzip`, `flush_interval -1`.
- Actual: Caddy's default `encode` matcher covers `text/*`; I could not confirm that `text/event-stream` is excluded, and compressing an SSE stream buffers it. Caddy also serves HTTP/3 and sends `Alt-Svc`, while the plan opens only TCP 80/443 (compose `443:443`, firewall TCP), so clients may try QUIC into a drop.
- Fix: put `/api/events` in its own `handle` before `encode`, or restrict `encode` with `match { header Content-Type text/html* text/css* application/javascript* application/json* image/svg+xml* }`; set `servers { protocols h1 h2 }`. X-h1-9 must be run through the real Caddy (`curl -N` frames before the run ends), not only the launcher.

**14. Define "idle" once; the plan's definition is workable but untested against the reconnect behaviour.**
- Plan: DN-h1.4 activity = every authenticated non-public `/api/*` request except `GET /api/events` and `POST /api/events/ticket`; launcher: any proxied request except those two.
- Actual: with a stable stream nothing polls, so an abandoned tab is idle (good). The only sources of background authenticated requests are stream reopens (finding 1), the browser's `online` refetch (a real user event) and the Sync poll (disabled in demo). Two clocks with different definitions (the launcher also counts unauthenticated and 401 requests) can disagree.
- Recommendation: keep "authenticated `/api/*` except events and ticket" for both clocks (do not count navigation separately); make the launcher count only requests whose upstream status is not 401/403; treat the 90-min hard cap as the guarantee and the idle clock as an optimisation; add the 3-min idle-tab live check from finding 1 and a test in `tests/test_ui_idle_exit.py` that three stream reopens with the refetch burst reset the console clock only once per burst (documents the known behaviour).

### LOW

**15. `/proc/<pid>/environ` and shared uid (assessed, acceptable with two controls).**
- Plan: DN-h1.6 token via `OPEN_MAESTRO_UI_TOKEN`; all consoles run as one uid in one PID namespace.
- Actual: `os.environ.pop(TOKEN_ENV)` (`ui/launch.py:227`) does not rewrite the initial environment block that Linux serves in `/proc/<pid>/environ` (I did not run this on Linux; ~85% sure). A console can read a sibling's token and the launcher's environment. Impact is small: the token is single-use and spent on the first `POST /api/auth` (`auth.py:149-160`), the secret and session ids live only in process memory, and every visitor already knows the password. The residual case is an unredeemed token of an abandoned start (up to 30 min).
- Fix: no code change in h1. Add `cap_drop: ALL` and `no-new-privileges` (finding 10), keep `kernel.yama.ptrace_scope=1` (Ubuntu default; H4 prints it), and add an H4 probe "from console A, `cat /proc/<B>/environ` shows only a spent token (the redeem returns 401)". Document the limit in the scan report.

**16. "No egress" is stronger than `internal: true` provides.**
- Plan: DN-h1.10 `internal: true` ("no route out, metadata service unreachable"); H4 tcpdump.
- Actual: an internal network removes the default route, but containers can still reach the bridge gateway, i.e. host services bound to `0.0.0.0` (sshd on :22) (~75% sure). There is also nothing that checks DNS. The demo's other outbound code paths (`milestones/publisher.py:81`, `merven_sync.py:252`, `availability.py:43,58`) are env-driven or loopback; the env allowlist plus no route covers them.
- Fix: the H2 egress probe tries (1) `https://example.com`, (2) `getent hosts example.com`, (3) `169.254.169.254:80`, (4) the gateway `:22`, and the plan words the claim "no route to the internet, DNS or the metadata service; host gateway reachable but nothing listens except sshd". Bind sshd to the public interface only or accept and state it.

**17. `with-token.sh` path and parsing bugs.**
- Plan: DN-h1.9 `$(git rev-parse --git-common-dir)/..`.
- Actual: in the main checkout this prints `.git` (and `../.git` from a subdirectory), so `/..` is wrong; only from a worktree is it absolute (verified in this worktree and in `/Users/jj/dev/open-maestro`). `.secrets` is gitignored (`.gitignore:32-33`) and absent from the worktree, as the plan says. A CRLF line would fail `^[A-Za-z0-9]{64}$`.
- Fix: `git rev-parse --path-format=absolute --git-common-dir` then `dirname`; strip `\r`; the dry-run test covers a CRLF fake file and a file with two matching lines. `new-password.sh`: use `openssl rand -base64 24 | tr '+/' '-_'` (or hex) so the password has no `+/=`.

**18. Public-origin parsing accepts values that silently lock everyone out.**
- Plan: DN-h1.2 "parsed by `urlsplit` ... adds `netloc`".
- Actual: `https://demo.x:443` yields netloc `demo.x:443`, but browsers send `Host: demo.x`, so every request is 403. `urlsplit` does not validate the port (`netloc` accepts `:abc`), and a trailing dot or uppercase differs from what Caddy forwards.
- Fix: parse with `.hostname`/`.port` (ValueError → exit 2), drop `:443`, lower-case, reject a trailing dot, build `netloc` back from host and non-default port. Add the `:443` case to `tests/test_ui_public_origin.py`. In the launcher compare passwords with `hmac.compare_digest(a.encode(), b.encode())` (the str form raises `TypeError` on non-ASCII, a 500, precedent `auth.py:147`).

**19. The plan does not yet record the user's binding decisions, a cost figure, or one inconsistency.**
- Plan: Status "Proposed", OQ-h1-1/3/4 still Open, no price, `python:3.11-slim`.
- Actual: the user decided `DEMO_HOST=demo.merven.ai` (to appear only as the runbook example; the plan has zero hits for the hostname, which is correct), location `sin`, 90-min cap 24/7, 30-min idle, always on. The evaluation's S4 and its measurements used Python 3.12 while the plan and CSV say 3.11. DN-h1.10 says "cx22 EU-only, cpx11 all locations" without a verified type or price for `sin`.
- Fix: mark OQ-h1-3 and OQ-h1-4 Decided (sin; 90/24x7), OQ-h1-1 Decided (host is a deploy parameter; runbook example only). Add a "Cost" line to DN-h1.10 filled from `hcloud server-type describe <type> -o json` at provisioning (monthly net plus IPv4 plus the sin traffic allowance), and note that Singapore prices and traffic differ from EU. Pick one Python (3.12 matches the evidence; CI covers both) and say so.

**20. Traceability and exit-criteria gaps, and e3 retro lessons not carried over.**
- Plan: X-h1-1..5 and X-h1-12 are checked on a local console only; §3.4 merge-title check; §3.2 ownership.
- Actual: (a) "exit criteria observable on the live host": X-h1-1..5 have no live check. Add to H4: X-h1-1 (`Host`/`Origin`/`X-Forwarded-Host` curls through Caddy), X-h1-3 (the `Set-Cookie` over HTTPS), X-h1-4 (the idle reap), X-h1-5 (409 on the open route), and the SPA bundle hash equals the CI wheel's. (b) MAE-313 has one 4-clause AC for roughly 12 checks, and traceability has 3 rows for it; split to one row per X-h1. (c) H1's new 409 on `POST /api/projects/{id}/open` touches the shared literal sets in `tests/test_api_contract_e2.py` (`REFUSAL_422*`, line 407-438; e3 retro lesson 2): add the file to the H1 ownership row, and say whether the 409 goes in a per-slice set. (d) §3.4 copies the title check but not the trailer check (e3 retro lesson 5: `git log -1 --format='%(trailers:key=Co-Authored-By)' origin/main`); add it. (e) Retro lesson 4 (stale `dist/` wheel): H2/H3 `deploy.sh` must `rm -rf dist` and state the wheel build time. (f) The e3 "what can the old code do now that it is one click away" lens applies here: the demo's old Admin and file-write routes are now internet-reachable; H4's scan report must walk every route in `docs/api/openapi.json` (not only the e3 list) through Caddy with an authenticated session.

### Info

**21 (Info, not counted above). Hostname exposure.** Let's Encrypt issuance publishes `DEMO_HOST` in Certificate Transparency logs within minutes; the link is therefore discoverable, and the password is the only gate. The threat model in the H4 scan report should name "remote anonymous attacker" first (the plan does) and treat the whole `/_demo/` and proxy surface as internet-facing from the first deploy.

## Required changes before ratifying

1. Add the proxy timeout/streaming spec and the 25 s idle-stream test (finding 1); add the idle-tab live check (finding 14).
2. Replace plaintext `DEMO_PASSWORD` with a stored hash, stop printing the password, add a QA password (finding 2).
3. Add `restart: unless-stopped`, a UTC reboot time and the reboot check (finding 3).
4. Remove the global lockout (finding 4).
5. Rewrite the secret-guard rules and add a clean-repo test (finding 5).
6. Add the per-IP concurrency cap, atomic slot reservation, Origin check, `SameSite=Strict`, the IPv4-only firewall, the hardening options, the Caddy volume and the revisit flow (findings 6-10).
7. Replace the release coupling and the `check_wheel` claim with the CI-artifact wheel plus a sha256 (finding 11).
8. Fix the log flags and greps, Caddy `encode`/HTTP/3, and the remaining LOW text edits (findings 12, 13, 15-20).

## Notes

- Not flagged: `proxy_headers=False` is correct and sufficient; `Origin: null`, foreign cookies and `Referer` are handled by existing code; the port-reuse race between spawn and first request does not exist (the console binds and `listen(128)` before it prints, `ui/launch.py:234-239`); `GET /api/health` being public is acceptable.
- Not verified (no execution environment for it): Caddy log/encode/HTTP-3 behaviour, Docker IPv6 source addresses and internal-network gateway reach, Linux `/proc/environ` after `unsetenv`, Hetzner type names and prices in `sin`.
