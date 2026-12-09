# Hosted demo host (h1 slice H2)

A password-gated front door that gives each visitor their own `maestro --ui --demo`
console behind one HTTPS hostname. Design: `docs/build-plan-h1-hosted-demo.md`
(DN-h1.3..12). Provisioning the Hetzner VM and day-2 operations are H3's runbook
(`docs/ops/demo-host-hetzner.md`).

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
| `new-password.sh` | writes a new password to a 0600 file and only its scrypt hash to `.env` |
| `smoke.sh` | local end-to-end check through Caddy; `--measure N` runs step 0 sizing (`measure.py`) |

## Run locally

Needs Docker with Compose v2, free ports 80/443, and a wheel that contains the SPA
and the h1 console flags (`maestro --help` lists `--ui-public-origin`):

```sh
npm --prefix ui ci && npm --prefix ui run build && uv build   # or use the CI `wheel` artifact
deploy/demo-host/smoke.sh                     # builds, starts, checks, tears down
deploy/demo-host/smoke.sh --measure 4 --keep  # plus step 0 numbers; leaves it running
```

`smoke.sh` uses a throwaway password that it never prints. To click through by
hand, start the stack yourself and open `https://localhost/_demo/` (accept the
local CA warning):

```sh
cd deploy/demo-host
cp .env.example .env && chmod 600 .env        # set DEMO_HOST=localhost
./new-password.sh ~/.demo-password            # read it in your own terminal
cp /path/to/open_maestro-*.whl wheels/
WHEEL_FILE=$(basename wheels/*.whl) WHEEL_SHA256=$(shasum -a 256 wheels/*.whl | cut -d' ' -f1) \
  docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
```

## Settings (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `DEMO_HOST` | required | public hostname; the only `Host` and `Origin` accepted |
| `DEMO_PASSWORD_HASH` | required | `scrypt:<n>:<r>:<p>:<salt>:<hash>` from `new-password.sh` |
| `DEMO_QA_PASSWORD_HASH` | empty | optional second password (QA agents); remove after H4 |
| `DEMO_MAX_INSTANCES` | 4 | consoles at once; the next visitor sees "The demo is full" (503) |
| `DEMO_MAX_PER_IP` | 1 | consoles per client IP (IPv6: per /64); at most 2 |
| `DEMO_IDLE_MINUTES` | 30 | reaped after this long without API activity; the console's own `--ui-idle-exit` is +5 |
| `DEMO_MAX_MINUTES` | 90 | hard cap per console, active or not |
| `DEMO_SPAWN_TIMEOUT` | 30 | seconds a console may take to start |

Set by compose, not `.env`: `DEMO_TRUSTED_PROXY` (Caddy's fixed address on the
`demo` network) and `DEMO_INSTANCE_ROOT` (`/run/demo`, tmpfs). `DEMO_CONSOLE_CMD`
(default `maestro`) exists for tests.

## Security properties

- Only scrypt hashes reach the container; the check is constant-time over bytes.
  5 password attempts and 3 starts per IP per minute; above 30 failures a minute
  globally a single attempt is refused (429) with no lockout.
- Client IP only from Caddy's `X-Forwarded-For` when the TCP peer is Caddy; any
  other peer, a wrong `Host`, or a `POST /_demo/*` without `Origin: https://$DEMO_HOST` gets 403.
- `__Host-demo_sid` (256-bit, `Secure; HttpOnly; SameSite=Strict`) maps to one
  console; the proxy forwards only that console's `om_session_<port>` cookie,
  strips `X-Forwarded-*`, keeps `Host`/`Origin`, refuses bodies over 64 KiB.
- Consoles get an allowlisted environment (`PATH`, `LANG`, per-instance `HOME`
  and `TMPDIR`, a one-shot token); the instance directory is removed after any exit.
- Logs are JSON lines with fingerprints only; no password, hash, token, cookie,
  query string or console output. Caddy has no access log and deletes `ticket`.
- Containers: non-root launcher, `cap_drop: ALL`, `no-new-privileges`, read-only
  root, tmpfs, `pids_limit`, `mem_limit`, `restart: unless-stopped`; the launcher
  network is `internal` (no egress).
