# Hosted demo host (h1 slice H2)

A password-gated front door that gives each visitor their own `maestro --ui --demo`
console behind one HTTPS hostname. Design: `docs/build-plan-h1-hosted-demo.md`
(DN-h1.3..12). The host and day-2 operations are H3b's runbook
(`docs/ops/demo-host-hetzner.md`).

The stack assumes nothing about the machine beyond Docker Engine >= 26.0 with
Compose v2, host ports 80/443 free for Caddy, and no other Docker network on
172.30.0.0/24 (`demo`). It runs unchanged on a fresh VM or on an existing host
that already runs other containers, provided nothing else binds 80/443.

```
internet ──80/443──▶ caddy (TLS, HSTS, h1/h2) ──▶ launcher :8080 ──▶ console per visitor
                      networks: edge + demo          demo only (internal, no egress)
```

| File | Purpose |
|---|---|
| `launcher/` | FastAPI front door: password page, `/_demo/{start,resume,wait,healthz}`, cookie-routed proxy (SSE included), reaper, caps, rate limits |
| `Dockerfile` | `python:3.12-slim` by digest, hashed `requirements.txt`, the open-maestro wheel by sha256, non-root `demo` |
| `Caddyfile` | `{$DEMO_HOST}`; `DEMO_TLS_MODE=acme` (Let's Encrypt) or `internal` (local CA) |
| `docker-compose.yml` | caddy + launcher, hardened; `docker-compose.local.yml` switches Caddy to its internal CA |
| `.env.example` | every setting; copy to `.env` (0600) |
| `hcloud/new-password.sh` | (H3a) writes a new password to a 0600 file and only its scrypt hash to `.env` |
| `smoke.sh` | local end-to-end check through Caddy; `--measure N` runs step 0 sizing (`measure.py`) |
| `egress_probe.py` | the egress gate `smoke.sh` runs in the launcher container; any reachable target fails |

## Run locally

Needs **Docker Engine >= 26.0** (CVE-2024-29018: older engines leak DNS from
`internal` networks through the embedded resolver; `smoke.sh` refuses them) with
Compose v2, free ports 80/443, and a wheel that contains the SPA and the h1
console flags (`maestro --help` lists `--ui-public-origin`).

> **For the H3b runbook owner** (copy into `docs/ops/demo-host-hetzner.md`): "Check
> `docker version --format '{{.Server.Version}}'` is >= 26.0 before the first `up`."


```sh
npm --prefix ui ci && npm --prefix ui run build && uv build   # or use the CI `wheel` artifact
deploy/demo-host/smoke.sh                     # builds, starts, checks, tears down
deploy/demo-host/smoke.sh --measure 4 --keep  # plus step 0 numbers; leaves it running
```

`smoke.sh` uses a throwaway password that it never prints. To click through by
hand, start the stack yourself and open `https://demo.localhost/_demo/` (accept the
local CA warning):

```sh
cd deploy/demo-host
cp .env.example .env && chmod 600 .env        # set DEMO_HOST=demo.localhost
DEMO_ROOT=$PWD bash hcloud/new-password.sh --qa  # ~/.demo-password-qa; read it yourself
cp /path/to/open_maestro-*.whl wheels/
WHEEL_FILE=$(basename wheels/*.whl) WHEEL_SHA256=$(shasum -a 256 wheels/*.whl | cut -d' ' -f1) \
  docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
```

## Settings (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `DEMO_HOST` | required | public hostname; the only `Host` and `Origin` accepted |
| `DEMO_PASSWORD_HASH` | one of the two | `scrypt:<n>:<r>:<p>:<salt>:<hash>` from `hcloud/new-password.sh` (n, r, p and key length are read from the string) |
| `DEMO_QA_PASSWORD_HASH` | one of the two | QA password (`--qa`); the first deploy sets only this one, and the client rotation removes it; the launcher logs `qa_password_enabled` while it is set |
| `DEMO_MAX_INSTANCES` | 4 | consoles at once; the next visitor sees "The demo is full" (503) |
| `DEMO_MAX_PER_IP` | 1 | consoles per client IP (IPv6: per /64); at most 2 |
| `DEMO_IDLE_MINUTES` | 30 | reaped after this long without API activity; the console's own `--ui-idle-exit` is +5 |
| `DEMO_MAX_MINUTES` | 90 | hard cap per console, active or not |
| `DEMO_SPAWN_TIMEOUT` | 30 | seconds a console may take to start; also how long a ready console may wait for its token to be redeemed |
| `DEMO_INSTANCE_MAX_MB` | 12 | bytes one console's instance dir may hold (and its largest file); above it the console is stopped |
| `DEMO_PROXY_ADDR` | 172.30.0.2 | compose only: Caddy's fixed address, which the launcher trusts for `X-Forwarded-For` |

Set by compose, not `.env`: `DEMO_TRUSTED_PROXY` (from `DEMO_PROXY_ADDR`) and
`DEMO_INSTANCE_ROOT` (`/run/demo`, tmpfs). The launcher receives only these named
`DEMO_*` variables, never the whole `.env`. `DEMO_CONSOLE_CMD` (default
`maestro`) exists for tests.

## Security properties

- Only scrypt hashes reach the container; the check is constant-time over bytes.
  5 password attempts and 3 starts per IP per minute; above 30 failures a minute
  globally a single attempt is refused (429) with no lockout. At most 8 password
  checks are admitted at once and 20 per second globally; beyond either the request
  gets 429 with `Retry-After: 5` before its body is read. A request with a live sid
  resumes without hashing.
- Client IP only from Caddy's `X-Forwarded-For` when the TCP peer is Caddy; any
  other peer, a wrong `Host`, or a `POST /_demo/*` without `Origin: https://$DEMO_HOST` gets 403.
- `__Host-demo_sid` (256-bit, `Secure; HttpOnly; SameSite=Strict`) maps to one
  console; the proxy forwards only that console's `om_session_<port>` cookie,
  strips `X-Forwarded-*`, keeps `Host`/`Origin`, refuses bodies over 64 KiB.
  Per visitor: at most 16 in-flight requests and 4 event streams (reserved before
  the upstream call); the upstream pool holds every visitor's 16 at once.
- Consoles get an allowlisted environment (`PATH`, `LANG`, per-instance `HOME`
  and `TMPDIR`, a one-shot token); the instance directory (0700) is removed after
  any exit. A console whose token is not redeemed within `DEMO_SPAWN_TIMEOUT` is
  stopped. Consoles run with `oom_score_adj` 500 (the launcher keeps 0) and a
  per-file and per-directory byte cap.
- Logs are JSON lines with fingerprints only; no password, hash, token, cookie,
  query string or console output. Caddy has no access log and deletes `ticket`.
- Containers: non-root launcher, `cap_drop: ALL`, `no-new-privileges`, read-only
  root, tmpfs, `pids_limit`, `mem_limit`, `restart: unless-stopped`; the launcher
  network is `internal` (no egress) with fixed addresses outside `ip_range`.

### Residual risk for H4: same-uid consoles

Every console runs as uid 10001 and shares 127.0.0.1, so a process that could
run code inside one console could read a sibling's `/proc/<pid>/environ` (its
launch token: the console has no token-file option, and `os.environ.pop` does not
scrub `/proc`), its instance directory and `console.log`, and reach its port. The
token is one-shot and an unredeemed one lives at most `DEMO_SPAWN_TIMEOUT`, so a
read token is normally already spent. The load-bearing assumption is that **no
visitor-reachable route in `--demo` executes a process, writes `mcp.json` or
`.git/hooks`, or loads a plugin**; H4's `/proc` probe must test exactly that.
Follow-up for the console (H1): read the token from an inherited pipe fd.
