# Security scan report: h1 hosted demo on mervenops (MAE-313)

- **Date:** 2026-12-10
- **Target:** `https://demo.merven.ai` (178.156.160.20, Hetzner `mervenops`, `cpx11`, `ash`), compose project `open-maestro-demo` in `/opt/maestro-demo`
- **Release under test:** `9549e1e860b50aa46d9a66ea362c9607b38a2e0a` (PR #139, the LQ-1 fix), wheel `open_maestro-4.4.0-py3-none-any.whl` sha256 `df0d705d0587b9bfddb6eb269136bfefb12c694e961a91f84ea9fffd3fa57755` (CI run 48455135073; the wheel is byte-identical to the `cd2542f` release — the fix touches only `deploy/demo-host/launcher/`)
- **Companion QA report:** `docs/qa/h1-live-qa-2026-12-10.md` (rows 1–39 + the post-fix second half)
- **Scope:** the internet-facing front door (`/_demo/*`), the proxy, the consoles it spawns, the host posture. Anonymous internet client first, then a password holder, then a co-visitor (delta to `docs/security/scan-report-e3-2026-12-07.md` §3).

## Threat model (ordered)

| # | Attacker | Capability | Primary controls |
|---|---|---|---|
| T1 | Remote anonymous client (the hostname is public in CT logs since first issuance) | No credential; arbitrary requests to 80/443 | Password gate, scrypt admission bound (F1), per-IP and global rate limits, `Host`/`Origin`/peer checks, IPv4-only real client keys, Caddy edge hardening |
| T2 | Password holder | One demo console; can drive the console API and try to reach siblings or the network | MAE-179 session model, per-visitor cookie routing, stream/request caps, demo gates (409 `disabled_in_demo`), container confinement, internal network with no egress |
| T3 | Co-visitor | Holds their own console; shares uid 10001 and the tmpfs with siblings | Instance dir 0700 + per-instance quota reaper, `RLIMIT_FSIZE`, `pids_limit`, `no-new-privileges`, `CapDrop ALL`, token one-shot, same-uid documented residual |
| T4 | Log reader | Reads launcher/Caddy logs | Logs carry HMAC fingerprints only; query `ticket` and `Cookie`/`X-Maestro-Session` deleted at the Caddy log filter |
| T5 | Host-level | Anything that compromises the Docker daemon or escapes a container | Shared-daemon residual (§"Co-hosting residual risk"), key-only SSH, fail2ban, cloud firewall 22/80/443, unattended upgrades |

## Checks and results

### T1 — anonymous surface

| Check | Result | Verdict |
|---|---|---|
| Password gate: wrong → 401, 6th/min per IP → 429 + `Retry-After`, global rate refuses single requests without lockout, foreign/missing `Origin` on `POST /_demo/*` → 403 | QA rows 1, 4 (live, both networks); hash-queue flood bound by test (`test_correct_password_succeeds_within_2s_under_a_50_request_flood`) | PASS |
| Full TCP connect scan, all 65535 ports, from an external network (operator Mac, 2026-12-10 03:1x UTC) | `22 80 443` and nothing else | PASS |
| Listener view from the host (`ss -Htln`) | `0.0.0.0:22 0.0.0.0:80 0.0.0.0:443` only (`127.0.0.53:53`, `127.0.0.54:53` loopback resolvers); `[::]:22` sshd only | PASS |
| IPv6 | No AAAA record; `curl -6` to `2a01:4ff:f4:c96c::1` ports 22/80/443 from the host → refused; Caddy publishes `0.0.0.0` only (amended X-h1-11, plan §9.1) | PASS |
| Host-spoofed requests | `--resolve evil.test:443:178.156.160.20` → TLS alert (Caddy refuses); SNI `demo.merven.ai` + `Host: evil.test` → empty 200 `server: Caddy`, never reaches the launcher (QA row 27, LQ-4 below); `X-Forwarded-Host` overwritten by Caddy | PASS |
| HSTS | `strict-transport-security: max-age=31536000` on every response, no `includeSubDomains` (QA row 28) | PASS |
| TLS | Let's Encrypt (HTTP-01), issuer `CN=YE1`, notAfter 2027-03-09; h1/h2 only, no Alt-Svc | PASS |
| `via: 1.1 Caddy` header on every response | **Decision: accepted.** Discloses "a Caddy"; `Server` is already stripped inside the site block; hiding the product is not a control at this tier. Follow-up candidate: `-Via` next to `-Server`, plus a `:443 { abort }` catch-all for the unmatched-Host empty 200 (LQ-4) | ACCEPTED |
| `bandit -ll` on `deploy/demo-host/launcher/` | 0 findings (2026-12-10, uvx bandit) | PASS |
| `pip-audit -r deploy/demo-host/requirements.txt` | No known vulnerabilities | PASS |

### T2 — password holder

| Check | Result | Verdict |
|---|---|---|
| Cookie-only API access (MAE-179 at the edge) | a valid `om_session_<port>` cookie with no `X-Maestro-Session`: **39/39 routes → 401** (second half row 51) | PASS |
| Every OpenAPI operation through Caddy with a live session (57 ops) | all 200 or precise 4xx, zero 5xx; demo gates hold (`open` 409 `disabled_in_demo`, admin sync 409, memory 503 `memory_unavailable`); admin/file routes land in the temp copy; `session/reset` 200 (second half row 50) | PASS |
| Projects open route | 409 `disabled_in_demo` through Caddy; no spawn (QA row 8) | PASS |
| Egress from the launcher container (post-`9549e1e` image) | DNS (getaddrinfo, getent, UDP/53 to gateway), `1.1.1.1:443`, `169.254.169.254:80`, gateway `:22` — all blocked (`OSError`/`TimeoutError`); probe exit 0. tcpdump window during a live SSE session: 68 packets, peers exclusively `172.30.0.2 ↔ 172.30.0.3`, zero outside `172.30.0.0/24` | PASS |
| Per-visitor caps | 16 in-flight + 4 streams per sid (QA row: stream #5 → 429 `too_many_streams`); one visitor cannot exhaust the upstream pool (F3 fix, test-covered) | PASS |
| Hard cap | 90 min (`DEMO_MAX_MINUTES`); enforced by reaper (`max_age`, test-covered) | PASS (by test + config) |

### T3 — co-visitor

| Check | Result | Verdict |
|---|---|---|
| `/proc/<pid>/environ` of a live console, host uid 10001 (same uid) | Readable by design (same uid, `ptrace_scope=1`); contents: `HOME LANG OPEN_MAESTRO_UI_TOKEN PATH TMPDIR` only — the token is the spent one-shot console token; replay → 401 `bad_token` (QA row 36, re-verified on `9549e1e` during the cycle run) | PASS (documented residual, see below) |
| Instance-dir fill from one visitor | 13 MiB written into a live console's instance dir (as uid 10001) → reaper stopped the console `{"event":"stop","reason":"quota"}` within ~10 s (`DEMO_INSTANCE_MAX_MB=12`) | PASS |
| Shared tmpfs | `/run/demo` 64 MiB tmpfs mounted per-instance dirs; the quota reaper + `RLIMIT_FSIZE` bound a single visitor's writes (F6) | PASS |
| Cross-visitor isolation | two visitors on two IPs: distinct consoles/ports/cookies, B's run list shows only B's runs (QA rows 17–18) | PASS |

### T4 — logs

| Check | Result | Verdict |
|---|---|---|
| Launcher log secret grep (QA rows 30) | 0 × QA password / hash / token / `om_session` / `ticket=` / `#t=` / `X-Maestro-Session` (22 lines with two live consoles) | PASS |
| Caddy log secret grep (QA row 31) | 47 lines: 0 × `ticket=` / `om_session` / `#t=` / `X-Maestro-Session` / password / hash; error lines carry request headers minus `Cookie`/`X-Maestro-Session`, URI minus `ticket` | PASS |
| Post-`9549e1e` greps over the second-half window (03:20→04:45 UTC; 145 launcher + 11 caddy lines) | 0 × password, 0 × scrypt salt, 0 × hash, 0 × `om_session`/`ticket=`/`#t=`/`X-Maestro-Session`; the spent walk ticket appears nowhere; the QA password appears in no operator session-log or memory file (grepped by value) | PASS |
| LQ-5: Caddy error lines record client IP + full request headers | **Accepted for h1.** Error logs are operator-only (docker logs, no access log anywhere); `remote_ip`/`client_ip`/`X-Forwarded-For` are real client data but stay on the host. Follow-up: extend the Caddy log filter to drop `request>remote_ip`, `request>client_ip`, `request>headers>X-Forwarded-For` | ACCEPTED |

### T5 — host

| Check | Result | Verdict |
|---|---|---|
| Container hardening (`docker inspect`, launcher) | `User=10001:10001 ReadonlyRootfs=true CapDrop=[ALL] CapAdd=[] NoNewPrivs Privileged=false Restart=unless-stopped PidsLimit=256 Memory=1258291200 Init=true` (re-verified on `9549e1e`) | PASS |
| Caddy container | `CapAdd=[CAP_NET_BIND_SERVICE]` only, read-only, 256 MiB cap | PASS |
| `docker ps -a` | only `open-maestro-demo-caddy-1` and `open-maestro-demo-launcher-1` | PASS |
| `kernel.yama.ptrace_scope` | 1 | PASS |
| Confinement from inside | `deploy.sh` tree is a `git archive` of the wheel's commit; image builds on the server; launcher refuses to start without `--ui-public-origin` | PASS |
| Reboot recovery | one `reboot` as root at 04:46:53 Mac-time (server boot `uptime -s` = 04:46:14): healthz 200 by the first poll ~15–20 s later; total outage <20 s (budget 3 min); release, image and containers unchanged after boot | PASS |

## Co-hosting residual risk (restated, runbook §2.4)

The demo shares one Docker daemon and one kernel with `mervenops`. Control of that daemon, or a container escape, is root on the host, and root can read the Merven staging secrets in `/opt/merven/deploy/.env*`, the buzz archives/volumes, the Coolify database volume and root's SSH material. The design keeps the path narrow: no Docker socket in the launcher (DN-h1.6), non-root launcher with `cap_drop: ALL`, `no-new-privileges`, read-only root, an `internal` network with zero observed egress (68-packet tcpdump window: only `172.30.0.2 ↔ 172.30.0.3`), key-only SSH with fail2ban, cloud firewall limited to 22/80/443, daily patched with an 18:00 UTC auto-reboot. **This risk is accepted by the user (2026-12-10) and is reopened if Merven staging or buzz is ever restarted on this host.** The buzz data (five volumes, `/opt/buzz`, `/data/coolify/source`, `/root/archive`) awaits the user's purge decision; purging shrinks the blast radius.

Same-uid residual (LQ-3): host user `demo` (uid 10001) shares its uid with the launcher and every console. `demo` can therefore read each console's `/proc/<pid>/environ`; the only secret there is the spent, single-use `OPEN_MAESTRO_UI_TOKEN` (replay → 401). `demo` is in the `docker` group and is root-equivalent regardless. Documented limit, accepted.

## Findings

| # | Sev | Finding | Disposition |
|---|---|---|---|
| LQ-1 | Critical (QA) | Real browsers sent `Origin: null` under `Referrer-Policy: no-referrer`; the gate 403'd every form post | **Fixed in PR #139 (`9549e1e`), deployed; gate re-verified in Chromium, Firefox and WebKit with the real form** |
| LQ-4 | Low | Unmatched `Host` with valid SNI gets Caddy's empty 200 + `server: Caddy`; never reaches the launcher | Accepted; follow-up: `:443 { abort }` catch-all |
| LQ-5 | Info | Caddy error lines record client IP + full browser headers (minus `Cookie`/`X-Maestro-Session`/`ticket`) | Accepted for h1; follow-up: extend the log filter |
| LQ-6 | Low | `HEAD` on `/_demo/*` → 404 (routes are GET-only); an HEAD-based uptime monitor would see "down" | Accepted; follow-up: `@app.head` aliases |
| — | Info | Gateway sshd (DN-h1.10 "reachable, accepted and stated") is in fact **not** reachable from the launcher container (internal network has no route); strictly better than designed; the probe statement should be reworded | Doc fix at close-out |

## Go/no-go

**GO for sharing the link** (with the client password in place after the post-scan rotation, per DN-h1.9).

All exit criteria with a live form (X-h1-1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13) pass on the deployed `9549e1e`; the one Critical finding of the first live pass (LQ-1, the `Referrer-Policy`/`Origin: null` gate) was fixed in PR #139 and re-verified with real browser forms in Chromium, Firefox and WebKit. Residual items are accepted follow-ups, none blocking: LQ-4 (unmatched-Host empty 200 + `server: Caddy`), LQ-5 (client IP in operator-only error logs), LQ-6 (HEAD → 404 on `/_demo/*`), LQ-2/7 (UAT copy and the expected 401 console noise on the Session-expired screen), the `via: 1.1 Caddy` header (accepted), and the documented co-hosting/same-uid residuals restated above.
