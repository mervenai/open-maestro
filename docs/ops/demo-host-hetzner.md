# Hosted demo on Hetzner: operator runbook

- **Story:** MAE-312 (h1 slice H3; `docs/build-plan-h1-hosted-demo.md` §H3, DN-h1.9, DN-h1.10, §9 host change)
- **Scripts:** `deploy/demo-host/hcloud/`: `deploy.sh`, `remote-status.sh`, `rotate-password.sh` (H3b; host side in `remote.sh`), `new-password.sh`, and the dedicated-VM scripts (§12)
- **Worked example hostname:** `DEMO_HOST=demo.merven.ai` (the only place the real hostname appears; every script takes `DEMO_HOST` as a parameter)
- **Status (2026-12-10, h1 delivered):** the demo is **co-hosted on the existing server `mervenops`** (user decision, 2026-12-10; §2) and **live at https://demo.merven.ai** serving `9549e1e` (PR #139). `deploy.sh` and `rotate-password.sh` have both been run; H4 live QA and the security scan are GO (`docs/qa/h1-live-qa-2026-12-10.md`, `docs/security/scan-report-h1-2026-12-10.md`); the QA password was rotated to the client password after H4. Host retired from buzz, hardened, deploy user `demo` created, DNS set. The dedicated VM `maestro-demo` was destroyed.

## 1. Prerequisites

| What | Check |
|---|---|
| `gh` (signed in to the repo), `git`, `ssh`, `rsync`, `dig`, `curl`, `jq`, `shasum`, `openssl`, `tar` | `deploy.sh` checks them before it contacts anything; macOS's `openrsync` is fine |
| Operator SSH key | `~/.ssh/id_ed25519` (fingerprint `SHA256:llpXax…`), authorised for `demo@178.156.160.20` and `root@178.156.160.20` |
| Host key of mervenops in `~/.ssh/known_hosts` | ED25519 `SHA256:syfZJvA+F2zAq9VGU2DfG8NBcIxg2bcEBo9B6jlKXLE`, ECDSA `SHA256:F80d2QX3CMzBQMiSaRvlrGGtOrK5b0YiXO7SixZfBG0`, RSA-3072 `SHA256:fQvUkm30BGfCCWBBv2HNucc/YBqfGjoNLT1NvpbHa+4`; compare with `ssh-keygen -F 178.156.160.20 -l` |
| A green `main` CI run with the `wheel` artifact | `gh run list --workflow ci.yml --branch main --event push --status success --limit 1`; the artifact expires after 14 days (re-run CI on `main` to refresh it) |
| Hetzner Cloud API credentials (only for `status.sh` and the dedicated-VM scripts; deploying needs none) | in `.secrets` (§1.1), or an existing hcloud context (§1.2) |

### 1.1 `.secrets` and the with-token rule

`.secrets` sits at the root of the **primary** checkout (`/Users/jj/dev/open-maestro/.secrets`), untracked and gitignored. A worktree has none; `with-token.sh` finds the primary checkout's copy through `git rev-parse --path-format=absolute --git-common-dir`. Format, five lines:

```text
hetzner-creds
<URL on a Hetzner domain>
<15-character label>
API token
<64-character alphanumeric token>
```

Rules:

- Every `hcloud` call runs as `deploy/demo-host/hcloud/with-token.sh hcloud …`. The wrapper takes the **single** line matching `^[A-Za-z0-9]{64}$` (CR stripped), exports it as `HCLOUD_TOKEN` for that one command and `exec`s it. No `set -x`, no echo, nothing on disk.
- Never `cat`, `grep`, `Read` or paste `.secrets`; never `hcloud context create` (it writes the token to `~/.config/hcloud/cli.toml`). Agent stdout is persisted by the session-log hook, so anything printed is kept outside the repo.
- A missing file, or zero or several token lines, exits 2 with `expected one token line in <path>, found <n>`: the count, never the content.
- Override the location with `MAESTRO_SECRETS_FILE=/path/to/file` (alias `OM_SECRETS_FILE`).
- Rotate the token in the Hetzner Console (Security > API tokens) and replace line 5. After rotation, `scripts/check_no_secrets.py --local-secrets` confirms no tracked file contains the new token (it prints paths only).
- **Current state (2026-12-10):** the token in `.secrets` is revoked (the API answers `unauthorized`). Use an existing hcloud context instead (§1.2). Replace line 5 with a valid token before using the `.secrets` path again.

### 1.2 Using an existing hcloud context

If the operator already has a context in `~/.config/hcloud/cli.toml` (created by hand, in their own terminal), point the scripts at it:

```bash
export MAESTRO_HCLOUD_CONTEXT=merven     # any context name from `hcloud context list`
./status.sh                              # every call runs as: hcloud --context merven ...
```

With `MAESTRO_HCLOUD_CONTEXT` set, `lib.sh`'s `hc()` runs `hcloud --context "$MAESTRO_HCLOUD_CONTEXT" …` with any `HCLOUD_TOKEN` dropped from the environment, and skips `with-token.sh` and `.secrets` entirely. Unset it to return to the `.secrets` default. Do not print the token: no `cat ~/.config/hcloud/cli.toml`, and never run `hcloud context create` from an agent session (the token would land in a persisted log).

## 2. The host: `mervenops`

| Item | Value |
|---|---|
| Server | `mervenops`, id `161951427`, hostname `merven-staging-ash-2`, label `app=maestro-demo-host` (deliberately **not** `app=maestro-demo`, which `destroy.sh` deletes) |
| Type, location | `cpx11`: 2 vCPU (shared, x86), 2 GB RAM, 40 GB disk; `ash` (Ashburn, VA) |
| Addresses | IPv4 `178.156.160.20`; IPv6 `2a01:4ff:f4:c96c::/64` (the demo does not listen on it, §2.4) |
| OS | Ubuntu 26.04.1 LTS, kernel `7.0.0-48-generic` (rebooted onto it 2026-12-09 22:26 UTC) |
| Docker | Engine 29.10.1 (≥ 26.0, CVE-2024-29018; 29.8.1 at provisioning, upgraded by unattended-upgrades 2026-12-10), Compose v5.8.1, rootful |
| Deploy user | `demo`, uid 10001, groups `demo` and `docker`, password locked (key login only), `/opt/maestro-demo` owned by `demo`, mode 0750 |
| Cloud firewall | `firewall-1` (id 11393509): in tcp 22, 80, 443 from `0.0.0.0/0` and `::/0`; nothing else (no ICMP, no UDP 443) |
| Capacity (2026-12-09, nothing running) | RAM 1914 MiB total, 1493 MiB available, 4 GiB swapfile; `/` 38 GB with 25 GB free |

### 2.1 What was there (inspection, 2026-12-10)

- **buzz** (`/opt/buzz/docker-compose.yml`): Caddy on the host network holding 80/443 for `buzz.merven.ai`, plus relay, Postgres 17, Redis and MinIO on loopback, up about two months.
- **Not running:** `/opt/merven` (the Merven staging app, owned by user `merven`: compose with Keycloak and Postgres, `deploy/.env` and `deploy/.env.bak.phase3`), `/opt/buzz-m3` (a second buzz compose), `/data/coolify` (Coolify remains with `source/.env*`, plus 2.4 GB of Coolify images).
- **Posture:** SSH password authentication on, `root` and `merven` with usable passwords (`merven` has NOPASSWD sudo and is in `docker`), no cloud or host firewall, no fail2ban, no automatic reboot, kernel about six builds behind. The inspection therefore recommended the dedicated VM unless these were fixed first; the user chose to fix them and co-host.

### 2.2 What was done (2026-12-10; server clock 2026-12-09 21:2x to 23:03 UTC)

| Area | Change |
|---|---|
| buzz | Postgres dumped (`pg_dumpall`, verified: 66 `CREATE TABLE`, 64 `COPY`, trailer `dump complete`), stopped, every volume and `/opt/buzz` archived, then `docker compose down` **without** `-v`: the 5 `buzz_*` volumes are kept. Ports 80/443 are free |
| Coolify | `/data/coolify/{source,ssh}` archived (no private key files on disk: only a 0-byte lock); the three Coolify images removed (13 GB → 11 GB used); `/data/coolify` (132 KiB) left in place; the orphaned `coolify` root `authorized_keys` line removed (backup kept). Two keys remain for root: the operator ED25519 and `ranjeet-rsa-pubkey` |
| SSH | `/etc/ssh/sshd_config.d/10-hardening.conf`: `PasswordAuthentication no`, `KbdInteractiveAuthentication no`, `PermitRootLogin prohibit-password`, `MaxAuthTries 3`; a password login is refused with `Permission denied (publickey)` |
| fail2ban | 1.1.0, `sshd` jail on the systemd backend, active and enabled |
| Cloud firewall | `firewall-1` applied to `mervenops`; label `app=maestro-demo-host` added |
| Updates | `unattended-upgrades` 1/1 and `/etc/apt/apt.conf.d/52maestro-demo-reboot` (`Automatic-Reboot "true"`, `Automatic-Reboot-WithUsers "false"`, `Automatic-Reboot-Time "18:00"`); full upgrade, `linux-image-virtual`, reboot onto 7.0.0-48; 0 upgradable afterwards |
| Deploy user | `demo` created (above), the operator's ED25519 key in `~demo/.ssh/authorized_keys` (0600); verified: login, `docker ps` without sudo, Compose v5.8.1 |
| Dedicated VM | `maestro-demo` (cpx12, `sin`) and `maestro-demo-fw` destroyed with `destroy.sh`; nothing labelled `app=maestro-demo` remains |

**Archive inventory** (`/root/archive`, 0700, every file 0600, root only; all 8 gzip archives pass `gzip -t`):

| File | Content |
|---|---|
| `buzz-pg-2026-12-10.sql.gz` | `pg_dumpall` of buzz Postgres (337,826 bytes uncompressed) |
| `buzz-<volume>-2026-12-10.tgz` × 5 | `buzz_buzz_db_data` (69 MB, 1735 entries), `buzz_buzz_minio_data` (104), `buzz_buzz_redis_data` (`dump.rdb`), `buzz_caddy_data` (18), `buzz_caddy_config` (3) |
| `buzz-opt-2026-12-10.tgz` | `/opt/buzz` (`docker-compose.yml`, `Caddyfile`; buzz credentials are inline in that compose file) |
| `coolify-2026-12-10.tgz` | `/data/coolify/source` and `/data/coolify/ssh` (13 entries) |
| `root-authorized_keys.bak-2026-12-10` | root's `authorized_keys` before the `coolify` line was removed |
| `apt-upgrade-2026-12-10.log` | the upgrade transcript |

### 2.3 What else lives on the box

Nothing else runs (`docker ps -a` was empty before the demo). On disk, stopped or archived: `/opt/buzz`, `/opt/buzz-m3`, `/opt/merven` (Merven staging with its `.env` files: **do not start it next to the demo**, Keycloak does not fit in the remaining RAM), `/data/coolify`, the five `buzz_*` volumes, the Coolify database volume (it holds the private half of the removed `coolify` key), the leftover `coolify` Docker network, and `/root/archive`. DNS `buzz.merven.ai` still points at this IPv4 but nothing serves it any more.

### 2.4 Shared-daemon risk (accepted by the user, 2026-12-10)

The demo shares one Docker daemon and one kernel with everything above. Control of that daemon, or a container escape, is root on `mervenops`, and root can read the Merven staging secrets in `/opt/merven/deploy/.env*`, the buzz data volumes and archives, the Coolify database volume and root's SSH material. The design keeps that path narrow: the Docker socket is never mounted into the launcher (DN-h1.6); the launcher is non-root with `cap_drop: ALL`, `no-new-privileges`, a read-only root and an `internal` network with no egress (H2); the host is patched and reboots daily if needed. What is not narrowed: buzz's loopback-published ports were reachable from other bridges via Docker's DNAT rules, untested from the `demo` network, which no longer matters while buzz is down. The user accepted this residual risk instead of a dedicated VM; H4's scan report restates it, and it is reopened if Merven or buzz is restarted here.

Two differences from the dedicated-VM design that H4 must expect (X-h1-11): **22/tcp is open to the internet**, not only to the operator IP (mitigated by key-only SSH, `MaxAuthTries 3` and fail2ban); and the server **has IPv6** with 80/443 allowed on `::/0`, but Caddy publishes `0.0.0.0` only, so `curl -6` to port 80 or 443 is **refused**, not timed out, and there is no AAAA record. Per-IP limits still key on a real client IPv4 (DN-h1.8).

## 3. DNS (already set)

```text
A   demo.merven.ai   ->  178.156.160.20      (set by the user; no AAAA)
```

`deploy.sh` refuses to start unless `dig +short A $DEMO_HOST` is exactly the server's IPv4 and there is no AAAA record (Caddy's HTTP-01 challenge needs the A record; IPv6 is not served).

## 4. What `deploy.sh` does

Run from the operator's Mac, in any checkout or worktree of this repo. Parameters: `DEMO_HOST` (required, no default), `DEMO_SSH` (default `demo@178.156.160.20`; must log in as `demo`), `WHEEL_RUN_ID` (optional CI run id). `DEPLOY_DRY_RUN=1` prints the plan and contacts nothing.

1. **Preflight.** Local tools; over SSH (`remote.sh preflight`, streamed so the host never needs a copy): `id -un` is `demo`, `/opt/maestro-demo` writable, `python3` and `rsync` present, Docker Engine ≥ 26.0, the server's IPv4 (`curl https://api.ipify.org` on the host, else `hostname -I`), no Docker network overlapping the demo's `172.30.0.0/24`, and ports 80/443 free (`ss -Htln`) unless the stack's own Caddy holds them (then it is an upgrade). Locally: `dig +short A` equals that IPv4 and no AAAA exists.
2. **Wheel (DN-h1.12, X-h1-13).** The newest `gh run list --workflow ci.yml --branch main --event push --status success` run, or `WHEEL_RUN_ID`; `gh run view` must show `event == push`, `headBranch == main`, `conclusion == success` and workflow `CI`, or nothing happens. `gh run download <id> -n wheel` into a fresh temp directory (no stale `dist/`), `shasum -a 256 -c SHA256SUMS`, exactly one wheel. Prints run id, commit, build time and sha256.
3. **Files.** `git archive <that commit> deploy/demo-host` is rsynced with `--delete` to `/opt/maestro-demo/` (excluding `.env`, `*.hdr`, `dist*/` and `wheels/*.whl`), so the compose file, Caddyfile and launcher are those of the wheel's own commit. The wheel and `SHA256SUMS` go to `dist.new/`; `remote.sh stage` verifies them again, moves the current `dist/` to `dist.prev/` (one kept; a re-run with the same wheel does not rotate), writes `dist/release.env` (`WHEEL_FILE`, `WHEEL_SHA256`, `GIT_SHA`, `WHEEL_RUN_ID`: build inputs, no secrets), copies the wheel into `wheels/` (the Dockerfile's input), makes the stack files world-readable (Caddy reads its bind-mounted Caddyfile as "other") and resets `/opt/maestro-demo` to 0750.
4. **`.env`** (0600). Adds any missing `DEMO_HOST`, `DEMO_MAX_INSTANCES=4`, `DEMO_MAX_PER_IP=1`, `DEMO_IDLE_MINUTES=30`, `DEMO_MAX_MINUTES=90`, `DEMO_PROXY_ADDR=172.30.0.2`, `DEMO_TLS_MODE=acme`, printing key names only; an existing different `DEMO_HOST` stops the run. **First run only** (no password hash yet): `new-password.sh --qa` on the host (§6).
5. **Build and start.** `docker compose --env-file .env --env-file dist/release.env build launcher` (the Dockerfile verifies the wheel's sha256 again and labels the image `org.opencontainers.image.revision=<commit>` and `org.openmaestro.wheel.sha256=<sha256>`; `docker image inspect` must show both), then `up -d --remove-orphans`. If the Caddyfile changed, Caddy is recreated: compose does not see a bind-mounted file's content, and rsync's rename leaves a running container on the old file, so `remote.sh up` compares the Caddyfile's sha256 inside the container with the host's.
6. **Live checks.** `curl -fsS https://$DEMO_HOST/_demo/healthz` up to 36 times 5 s apart (the first Let's Encrypt certificate takes 30 to 60 s); `GET https://$DEMO_HOST/_demo/` headers (Set-Cookie not printed): `Strict-Transport-Security` present and without `includeSubDomains`; certificate issuer and expiry; `docker compose ps`; Caddy's `certificate obtained successfully` log line.
7. **Last line:** the `ssh … 'cat ~/.demo-password-qa'` command (or `.demo-password` once rotated). The script never prints a password, a hash or any `.env` value.

Layout on the host afterwards:

```text
/opt/maestro-demo/            demo:demo 0750
  .env                        0600   DEMO_HOST, caps, DEMO_QA_PASSWORD_HASH (later DEMO_PASSWORD_HASH)
  docker-compose.yml Caddyfile Dockerfile launcher/ hcloud/ ...   deploy/demo-host at GIT_SHA
  wheels/<wheel>              build input (copy of dist/)
  dist/{<wheel>,SHA256SUMS,release.env}        current release
  dist.prev/{...}             previous release (rollback target)
~demo/.demo-password-qa       0600   QA password (until rotate-password.sh)
```

Every compose command on the host needs both env files (`DEMO_HOST` is required and `GIT_SHA` names the image); by hand:

```bash
ssh demo@178.156.160.20
cd /opt/maestro-demo && alias dc='docker compose --env-file .env --env-file dist/release.env'
dc ps; dc logs --since 1h launcher caddy
```

## 5. First deploy (after H2 merges and `main`'s CI is green)

```bash
cd deploy/demo-host/hcloud
DEMO_HOST=demo.merven.ai DEPLOY_DRY_RUN=1 ./deploy.sh   # read the plan; contacts nothing
DEMO_HOST=demo.merven.ai ./deploy.sh                    # deploy; ends with the ssh ... cat line
DEMO_HOST=demo.merven.ai ./remote-status.sh             # compose ps, release, filtered logs, healthz
ssh demo@178.156.160.20 'cat ~/.demo-password-qa'       # in your own terminal, never an agent session
```

A main commit from before H2's merge has no `deploy/demo-host/docker-compose.yml`; `deploy.sh` stops with "is H2 merged there?". Expected result: healthz 200, HSTS `max-age=31536000`, a Let's Encrypt issuer, image labels equal to the run's commit and sha256 (H3b's observable; H4 runs the full live pass).

## 6. Demo password

`new-password.sh` runs **on the host** and never prints the password or its hash. `deploy.sh` calls it once (`--qa`) on the first run; `rotate-password.sh` calls the client form.

- Plaintext (32 hex chars) only in `~demo/.demo-password` or `~demo/.demo-password-qa` (0600).
- `DEMO_PASSWORD_HASH=scrypt:16384:8:1:<salt hex>:<hash hex>` (32-byte key; no `$`, so compose does not interpolate it), or `DEMO_QA_PASSWORD_HASH=…` with `--qa`, replaces the previous line of that name in `/opt/maestro-demo/.env` (0600); other lines are kept.
- The client form also removes any `DEMO_QA_PASSWORD_HASH` line, so rotating to a client password retires the QA password.
- The operator reads the file **in their own terminal** (`ssh demo@178.156.160.20 'cat ~/.demo-password-qa'`), never through an agent session.

**Handover.**

1. **Now (H3b/H4):** the QA password is the only active password. The operator reads it and hands it to the H4 QA agents only.
2. **After H4:** `DEMO_HOST=demo.merven.ai ./rotate-password.sh` asks for confirmation (`--yes` skips it), writes the client password, removes the QA hash and `~/.demo-password-qa`, and recreates the launcher (`docker compose up -d launcher`; `restart` would keep the old environment). Live sessions end. It prints only `ssh demo@178.156.160.20 'cat ~/.demo-password'`. Record "QA password rotated" in the close-out.
3. **Distribution rule:** out of band (phone, a separate channel), **never in the same message as the link**; **rotate after each client engagement**.

## 7. Day-2 operations

| Task | Command (from `deploy/demo-host/hcloud/`) |
|---|---|
| Status, release, logs | `DEMO_HOST=demo.merven.ai ./remote-status.sh [N]`: compose ps, `release.env`, the last N launcher lines and 20 Caddy lines with any line matching `om_session`, `ticket=`, `#t=` dropped, `free -m`, `df -h /`, public healthz |
| Longer logs | `ssh demo@178.156.160.20 'cd /opt/maestro-demo && docker compose --env-file .env --env-file dist/release.env logs --since 1h launcher caddy' \| grep -vE 'om_session\|ticket=\|#t='` |
| Update the wheel | re-run `DEMO_HOST=demo.merven.ai ./deploy.sh` after a newer green `main` run (or `WHEEL_RUN_ID=<id>`); the previous release moves to `dist.prev/` |
| Roll back | `DEMO_HOST=demo.merven.ai ./deploy.sh --rollback`: `docker compose down` with the current files, restores the `dist.prev/` commit's files, swaps `dist/` and `dist.prev/`, `up -d` (the old image is reused if still present), live checks. A second rollback returns to the newer release |
| Rotate the password | `DEMO_HOST=demo.merven.ai ./rotate-password.sh` (§6) |
| Change caps or clocks | edit the key in `/opt/maestro-demo/.env` on the host, then `dc up -d launcher` (§4 alias) |
| Pending security updates | `ssh root@178.156.160.20 'unattended-upgrade --dry-run -d \| tail'` (`demo` has no sudo) |
| Hetzner view and labels | `MAESTRO_HCLOUD_CONTEXT=merven hcloud --context merven server describe mervenops` (read-only) |

## 8. Reboot window

`unattended-upgrades` reboots at **18:00 UTC** (04:00 Brisbane, no daylight saving) when an update needs it, ending every live demo session (the launcher keeps them in memory). Docker starts at boot and both services have `restart: unless-stopped` (H2), so the stack returns by itself without compose or the env files; **H4 verifies** this with one reboot (X-h1-11: the demo answers within 3 min). Change the window in `/etc/apt/apt.conf.d/52maestro-demo-reboot` (as root). A manual `docker compose stop` survives the reboot (that is what `unless-stopped` means); use `up -d` to bring it back.

## 9. Taking the demo off the host

`destroy.sh` is for a dedicated VM and never touches `mervenops`. To remove the co-hosted demo:

```bash
ssh demo@178.156.160.20 'cd /opt/maestro-demo && docker compose --env-file .env --env-file dist/release.env down'   # add -v to drop the certificate volume
ssh demo@178.156.160.20 'rm -rf /opt/maestro-demo/* /opt/maestro-demo/.env ~/.demo-password ~/.demo-password-qa'
```

Then remove the `demo.merven.ai` A record. Without `-v` a redeploy reuses the certificate (Let's Encrypt allows 5 duplicate certificates a week).

## 10. Pending user decisions

| Decision | Current state |
|---|---|
| Purge the buzz volumes (and `/opt/buzz`, `/opt/buzz-m3`, the Coolify database volume, `/data/coolify`, the `coolify` network) | Kept on purpose; everything needed to restore buzz is in `/root/archive` (§2.2). Purging shrinks the shared-daemon blast radius (§2.4) |
| Lock the `root` and `merven` passwords (`passwd -l`) | Not locked, so the Hetzner console can still recover the box. SSH no longer accepts passwords, so the passwords matter only on the console |
| Remove the `buzz.merven.ai` A record | Points at this IPv4; nothing serves it |

## 11. Cost

> **Cost:** no new server. The demo runs on `mervenops` (`cpx11`, `ash`), which is already paid for; no extra volume, IPv4 or firewall. The dedicated `maestro-demo` VM (`cpx12`, `sin`, EUR 0.0288/h net) lived 2026-12-09 15:17:35 to 22:59:46 UTC (7 h 42 min, 8 started hours) and cost about **EUR 0.23 net** before it was destroyed. 2026-12-10.

## 12. Dedicated-VM variant (historical; not in use)

Kept for a future dedicated demo VM. `create-server.sh`, `cloud-init.yaml`, `firewall.json`, `pick-type.sh`, `update-ssh-ip.sh`, `status.sh` and `destroy.sh` work as before; `deploy.sh` works against such a VM by setting `DEMO_SSH=demo@<its IPv4>`.

- **Creates** (label `app=maestro-demo`): SSH key `maestro-demo-host`; firewall `maestro-demo-fw` (22/tcp from `OPERATOR_IP/32` only, 80 and 443 from `0.0.0.0/0`, no IPv6 rules); server `maestro-demo` (`ubuntu-24.04`, `sin` with fallback `hil`, the cheapest shared x86 type with ≥ 2 GB RAM, `--without-ipv6`, cloud-init).
- **Cloud-init** (no secrets; user-data stays readable from the metadata service): user `demo` (locked password, key login, docker group), Docker Engine and the compose plugin from Docker's apt repository, `unattended-upgrades` with the reboot at `REBOOT_UTC` (default 18:00), SSH password and root login off (`/etc/ssh/sshd_config.d/10-maestro-demo.conf`), UFW off (the Cloud Firewall is the control), `/opt/maestro-demo` owned by `demo` (0750), timezone UTC.
- **Run:**

  ```bash
  cd deploy/demo-host/hcloud
  ./pick-type.sh sin && ./create-server.sh && ./status.sh   # idempotent; prints host keys and the Cost line
  ./update-ssh-ip.sh                                         # after the operator's IP changes
  ./destroy.sh                                               # type "maestro-demo" to confirm
  ```

  `destroy.sh` deletes only resources labelled `app=maestro-demo`; anything else (the operator's `ranjeet@merven.ai` key, `mervenops`, `firewall-1`) is reported as "left alone".
- **Record of the destroyed VM:** `maestro-demo`, id `179771768`, `cpx12` (1 vCPU, 2 GB) in `sin`, IPv4 `5.223.47.130`, created 2026-12-09T15:17:35Z, destroyed 22:59:46Z; `maestro-demo-fw` (id `12305900`) deleted at 23:02:17Z once Hetzner released it (`resource_in_use` for about 60 s after the server delete). Cost line at provisioning: EUR 0.0288/h net, EUR 17.99/month net, 0.55 TB traffic included.

## 13. Repository secret guard

`scripts/check_no_secrets.py` runs in the CI `test` job and in pytest (`tests/test_check_no_secrets.py`, including a clean run over the real repo). Rules: **A** tracked `.env`, `.env.*` (except `.env.example`), `.secrets*`, `*.pem`, `id_*`; **B** a line-bounded 64-character non-hex alphanumeric token outside lockfile, integrity, minified, prototype-HTML and base64-image contexts; **C** a real value after `HCLOUD_TOKEN=`, `DEMO_PASSWORD=`, `DEMO_PASSWORD_HASH=` or their `DEMO_QA_` forms; **D** (`--local-secrets`, operator machine only, never CI) any tracked file containing the real `.secrets` token. Findings print path, line and rule, never the value. A synthetic token in a test carries the marker `secret-guard: test-sentinel` on its own line or the line above. `tests/test_deploy_script.py` covers the H3b scripts offline (syntax, `shellcheck -x`, the dry run, and `remote.sh` against a temp root with stubbed `docker`).
