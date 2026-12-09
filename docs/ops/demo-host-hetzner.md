# Hosted demo on Hetzner: operator runbook

- **Story:** MAE-312 (h1 slice H3; `docs/build-plan-h1-hosted-demo.md` §H3, DN-h1.9, DN-h1.10)
- **Scripts:** `deploy/demo-host/hcloud/`
- **Worked example hostname:** `DEMO_HOST=demo.merven.ai` (the only place the real hostname appears; every script takes `DEMO_HOST` as a parameter)
- **Status (2026-12-10, H3a):** scripts, cloud-init, firewall template and the CI secret guard are in the repo. **The VM is provisioned** (`maestro-demo`, `cpx12` in `sin`, IPv4 `5.223.47.130`; §3.1). The token in `.secrets` is revoked, so provisioning used the operator's existing hcloud context `merven` (`MAESTRO_HCLOUD_CONTEXT=merven`, §1.2). Next: the DNS A record (§4), then H3b deploys.

## 1. Prerequisites

| What | Check |
|---|---|
| `hcloud` CLI (tested with v1.67.0) | `hcloud version`; install with `brew install hcloud` |
| `jq`, `curl`, `ssh`, `dig` | `command -v jq curl ssh dig` |
| Operator SSH key | `~/.ssh/id_ed25519.pub` (used as is). If absent, `create-server.sh` generates `~/.ssh/maestro-demo-host` (ed25519) and says so. |
| Hetzner Cloud API credentials | Read/write token of the project that will own the VM: in `.secrets` (§1.1), or an existing hcloud context (§1.2) |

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
- **Current state (2026-12-10):** the token in `.secrets` is revoked (the API answers `unauthorized`). H3a provisioned with an existing hcloud context instead (§1.2). Replace line 5 with a valid token before using the `.secrets` path again.

### 1.2 Using an existing hcloud context

If the operator already has a context in `~/.config/hcloud/cli.toml` (created by hand, in their own terminal), point the scripts at it:

```bash
export MAESTRO_HCLOUD_CONTEXT=merven     # any context name from `hcloud context list`
./status.sh                              # every call runs as: hcloud --context merven ...
```

With `MAESTRO_HCLOUD_CONTEXT` set, `lib.sh`'s `hc()` runs `hcloud --context "$MAESTRO_HCLOUD_CONTEXT" …` with any `HCLOUD_TOKEN` dropped from the environment, and skips `with-token.sh` and `.secrets` entirely. Unset it to return to the `.secrets` default. Do not print the token: no `cat ~/.config/hcloud/cli.toml`, and never run `hcloud context create` from an agent session (the token would land in a persisted log).

## 2. What gets created

| Resource | Name | Notes |
|---|---|---|
| SSH key | `maestro-demo-host` | operator's public key; label `app=maestro-demo` |
| Firewall | `maestro-demo-fw` | `firewall.json`: 22/tcp from `OPERATOR_IP/32` only; 80/tcp and 443/tcp from `0.0.0.0/0`; **no IPv6 rules** and nothing else |
| Server | `maestro-demo` | `ubuntu-24.04`, location `sin` (fallback `hil`), cheapest shared x86 type with ≥ 2 GB RAM, `--without-ipv6`, cloud-init `cloud-init.yaml` |

**Why IPv4 only:** the demo's per-IP limits key on a real client IPv4 (DN-h1.8); an IPv6 path through Docker's gateway would collapse clients into one key (critique 7). The server has no IPv6 address and the firewall has no `::/0` rule. The A record is the only DNS record; there is no AAAA.

**Cloud-init (`cloud-init.yaml`, no secrets):** user `demo` (locked password, key login, passwordless sudo, member of `docker`); Docker Engine and the compose plugin from Docker's apt repository; `systemctl enable docker`; `unattended-upgrades` with `Automatic-Reboot "true"`, `Automatic-Reboot-WithUsers "false"`, `Automatic-Reboot-Time "<REBOOT_UTC>"`; SSH password and keyboard-interactive auth off, root login off (`/etc/ssh/sshd_config.d/10-maestro-demo.conf`, which sorts before Ubuntu's `50-cloud-init.conf` because sshd keeps the first value); UFW off (the Hetzner Cloud Firewall is the control, and Docker publishes ports past UFW anyway); `/opt/maestro-demo` owned by `demo` (0750); timezone UTC. User-data stays readable from the metadata service for the server's life, which is why it carries no password, `.env` or token. `create-server.sh` renders two placeholders into a temporary copy: `__SSH_PUBKEY__` (public) and `__REBOOT_UTC__`.

**Reboot window:** `REBOOT_UTC=18:00` by default. 18:00 UTC = 04:00 Brisbane (AEST, no daylight saving). A reboot ends every live demo session (the launcher keeps them in memory); Docker starts at boot and the compose services use `restart: unless-stopped` (H2), so the stack returns by itself. To change the window, set `REBOOT_UTC=HH:MM` before `create-server.sh`, or on a running VM edit `/etc/apt/apt.conf.d/52maestro-demo-reboot`.

## 3. Provisioning

Run from any checkout or worktree:

```bash
cd deploy/demo-host/hcloud
./with-token.sh hcloud server list            # quote it first: touch nothing unrelated
./pick-type.sh sin                            # cheapest shared x86 >= 2 GB in stock in sin
./create-server.sh                            # idempotent; reuses existing key/firewall/server
./status.sh                                   # server, firewall rules (IP masked), Cost line
```

`create-server.sh` does, in order: lists existing servers; picks the type (`pick-type.sh sin`, else `hil`) from `hcloud server-type list -o json` filtered to `cpu_type=shared`, `architecture=x86`, `memory >= 2`, not deprecated, in stock in the location, cheapest monthly price; registers the SSH key; gets the operator IPv4 from `https://api.ipify.org` (the one outbound lookup) and creates the firewall; creates the server with `--without-ipv6`; waits for SSH and `cloud-init status --wait` (≤ 5 min), then runs:

```bash
ssh demo@<IPv4> 'docker --version && docker compose version && cat /etc/timezone && systemctl is-enabled docker &&
  grep -h Automatic-Reboot /etc/apt/apt.conf.d/52maestro-demo-reboot; cloud-init status'
```

The reboot settings are in `52maestro-demo-reboot`; a `*unattended*` glob only finds Ubuntu's `50unattended-upgrades`, whose `Automatic-Reboot` lines are commented defaults.

and prints the host key fingerprints and the Cost line. If `~/.ssh/id_ed25519.pub` is already registered in the project under another name, `create-server.sh` references that key (Hetzner rejects a duplicate fingerprint) and leaves it unmodified; `destroy.sh` deletes only resources labelled `app=maestro-demo`, so that key (and `mervenops`, `firewall-1`) is never deleted, whatever the name overrides say. Overrides (`lib.sh`): `MAESTRO_HCLOUD_CONTEXT`, `LOCATION`, `FALLBACK_LOCATION`, `REBOOT_UTC`, `SSH_PUBKEY_FILE`, `SERVER_NAME`, `FIREWALL_NAME`, `SSH_KEY_NAME`, `MIN_MEMORY_GB`.

Before stopping work (build plan §3.3), record what exists so a resumed agent neither duplicates nor orphans billable resources:

```bash
./with-token.sh hcloud server list -o noheader
./with-token.sh hcloud firewall list -o noheader
./with-token.sh hcloud ssh-key list -o noheader
```

### 3.1 Provisioning record

| Item | Value |
|---|---|
| Date | 2026-12-10 (AEST; Hetzner `created` 2026-12-09T16:17:35Z) |
| Credentials | hcloud context `merven` (`MAESTRO_HCLOUD_CONTEXT=merven`); `.secrets` token revoked |
| Server | `maestro-demo`, id `179771768`, status `running`, image `ubuntu-24.04`, label `app=maestro-demo` |
| Server type | `cpx12`: 1 vCPU (shared, x86), 2 GB RAM; cheapest qualifying type in `sin` per `pick-type.sh` |
| Location | `sin` (Singapore). Datacenter: not reported (the API returns `datacenter: null`; Hetzner has deprecated datacenters in favour of locations) |
| Public IPv4 | `5.223.47.130` |
| IPv6 | none (`--without-ipv6`; no global inet6 address on the VM) |
| SSH key | the operator's `~/.ssh/id_ed25519.pub`, already registered as `ranjeet@merven.ai` (referenced, not modified) |
| Host key fingerprints | ED25519 `SHA256:c25Xi80Tu+UNMwC8ljX+ZyQIQrnH426kSC8Tee0zhus` (primary); RSA `SHA256:3ugjRZQdGJeaHdC+BwYhMOvM9HjTD7DXUfPbBKpjmS0`; ECDSA `SHA256:KaWMGxh6dJ4lCctZ8oPpIgKIfzYvpMhhLbHewnDylZY` (`ssh-keygen -F 5.223.47.130 -l`) |
| Firewall | `maestro-demo-fw`, id `12305900`, applied to `maestro-demo` |
| Unrelated resources | server `mervenops`, firewall `firewall-1`, ssh-keys `ranjeet@merven.ai` and `ranjeet-rsa-pubkey` exist in the project and were not touched |

Firewall rules (`hcloud firewall describe maestro-demo-fw`, operator IP masked):

| Direction | Protocol/port | Source | Description |
|---|---|---|---|
| in | tcp/22 | `174.220.x.x/32` (operator IPv4 at provisioning) | ssh from the operator only |
| in | tcp/80 | `0.0.0.0/0` | http (ACME HTTP-01 and redirect) |
| in | tcp/443 | `0.0.0.0/0` | https |

No IPv6 rules, no other inbound rules; outbound is unrestricted (Hetzner default).

Verification over SSH after cloud-init:

```text
Docker version 29.10.1, build c48360f
Docker Compose version v5.8.1
Etc/UTC
enabled                                        # systemctl is-enabled docker
demo 750 /opt/maestro-demo
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-WithUsers "false";
Unattended-Upgrade::Automatic-Reboot-Time "18:00";
status: done                                   # cloud-init status
```

### 3.2 Cost line

> **Cost:** `cpx12` (1 vCPU, 2 GB) in `sin`, EUR 0.0288/h net, EUR 17.99/month net (EUR 17.99 gross) plus the primary IPv4 (billed separately), 0.55 TB (512 GiB) traffic included, 2026-12-10.

Format, produced by `create-server.sh` and `status.sh` from the CLI's own price data:

> **Cost:** `<type>` (`<n>` vCPU, `<m>` GB) in `<location>`, EUR `<x>`/h net, EUR `<y>`/month net (EUR `<z>` gross) plus the primary IPv4 (billed separately), `<t>` TB traffic included, `<date>`.

Singapore (`sin`) and Hillsboro (`hil`) prices and included traffic differ from the EU locations; quote the line from the CLI, not from the website.

## 4. DNS (the user's step)

After provisioning, create **one** record at the DNS provider:

```text
A   demo.merven.ai   ->  5.223.47.130   TTL 300
```

No AAAA record. Verify before the first deploy (Caddy's HTTP-01 challenge needs it):

```bash
dig +short demo.merven.ai        # must print exactly 5.223.47.130
```

## 5. Deploy (*filled by H3b after H2 merges*)

H2 owns `deploy/demo-host/{Dockerfile,launcher,Caddyfile,docker-compose.yml,…}`; H3b adds `deploy/demo-host/hcloud/deploy.sh` and fills this section. Intended flow:

1. `deploy.sh <run-id|latest-main>`: `rm -rf dist`, `gh run download <run> -n wheel -D dist`, `sha256sum -c SHA256SUMS` in `dist/`, print the run id, git SHA and build time.
2. `scp -r deploy/demo-host/ dist/ demo@<IPv4>:/opt/maestro-demo/`.
3. On the VM, once: `bash -s -- --qa < new-password.sh` (writes `DEMO_QA_PASSWORD_HASH` to `.env`, see §6), and `DEMO_HOST=demo.merven.ai` in `/opt/maestro-demo/.env`.
4. `ssh demo@<IPv4> 'cd /opt/maestro-demo && docker compose build --label org.opencontainers.image.revision=<sha> && docker compose up -d'`.
5. Check: `curl -sI https://demo.merven.ai/_demo/healthz` → 200 with a Let's Encrypt chain.

## 6. Demo password

`new-password.sh` runs **on the VM** and never prints the password or its hash:

```bash
ssh demo@<IPv4> 'bash -s'        < deploy/demo-host/hcloud/new-password.sh   # client password
ssh demo@<IPv4> 'bash -s -- --qa' < deploy/demo-host/hcloud/new-password.sh   # QA password
ssh demo@<IPv4> 'cd /opt/maestro-demo && docker compose up -d launcher'      # apply (ends live sessions)
```

- Plaintext (32 hex chars) only in `~demo/.demo-password` or `~demo/.demo-password-qa` (0600).
- `DEMO_PASSWORD_HASH=scrypt:16384:8:1:<salt hex>:<hash hex>` (32-byte key; no `$`, so compose does not interpolate it), or `DEMO_QA_PASSWORD_HASH=…` with `--qa`, replaces the previous line of that name in `/opt/maestro-demo/.env` (0600); other lines are kept.
- The client form (no `--qa`) also removes any `DEMO_QA_PASSWORD_HASH` line, so rotating to a client password retires the QA password; `--qa` leaves the client hash alone.
- The operator reads the file **in their own terminal** (`ssh -t demo@<IPv4> cat ~/.demo-password`), never through an agent session.

**Distribution rule:** the password goes out of band (phone, a separate message channel), **never in the same message as the link**. The **QA password** is separate: it is the active password only during H3/H4 and is handed only to the QA agents. After H4, and **after each client engagement**, rotate to a fresh client password (`new-password.sh` without `--qa`, which also drops `DEMO_QA_PASSWORD_HASH`), apply it, and record "QA password rotated" in the close-out.

## 7. Day-2 operations

| Task | Command |
|---|---|
| Status, rules, cost | `./status.sh` |
| Rotate the password | §6, then `docker compose up -d launcher` |
| Logs | `ssh demo@<IPv4> 'cd /opt/maestro-demo && docker compose logs --since 1h launcher caddy'` |
| Update the wheel | `deploy.sh` with a newer `main` CI run (H3b; verifies `SHA256SUMS` first) |
| Operator IP changed | `./update-ssh-ip.sh` (uses `api.ipify.org`) or `./update-ssh-ip.sh <IPv4>`; changes only the source of the inbound 22/tcp rule to the new `/32`; 80/443 and any other rule are sent back unchanged |
| Change the reboot window | edit `Automatic-Reboot-Time` in `/etc/apt/apt.conf.d/52maestro-demo-reboot` (UTC) |
| Pending security updates | `ssh demo@<IPv4> 'sudo unattended-upgrade --dry-run -d \| tail'` |

If SSH stops answering after the operator's network changes, the firewall is still pinned to the old address: run `./update-ssh-ip.sh` from the new network.

## 8. Destroy

```bash
./destroy.sh        # asks you to type "maestro-demo"; deletes server, firewall, ssh-key labelled app=maestro-demo
```

Anything without the `app=maestro-demo` label is reported as "left alone": the operator's `ranjeet@merven.ai` key (which this VM references), `mervenops` and `firewall-1` are never deleted.

Then remove the `demo.merven.ai` A record at the DNS provider. The Caddy data volume (certificate and ACME account) goes with the server; a redeploy issues a new certificate (Let's Encrypt allows 5 duplicate certificates a week).

## 9. Repository secret guard

`scripts/check_no_secrets.py` runs in the CI `test` job and in pytest (`tests/test_check_no_secrets.py`, including a clean run over the real repo). Rules: **A** tracked `.env`, `.env.*` (except `.env.example`), `.secrets*`, `*.pem`, `id_*`; **B** a line-bounded 64-character non-hex alphanumeric token outside lockfile, integrity, minified, prototype-HTML and base64-image contexts; **C** a real value after `HCLOUD_TOKEN=`, `DEMO_PASSWORD=`, `DEMO_PASSWORD_HASH=` or their `DEMO_QA_` forms; **D** (`--local-secrets`, operator machine only, never CI) any tracked file containing the real `.secrets` token. Findings print path, line and rule, never the value. A synthetic token in a test carries the marker `secret-guard: test-sentinel` on its own line or the line above.
