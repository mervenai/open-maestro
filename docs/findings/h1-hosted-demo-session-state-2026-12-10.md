# h1 Hosted Demo: Session State (resume file)

- **Date:** 2026-12-10
- **Status:** **Superseded — h1 delivered the same day.** Close-out is complete: plan v1.0.0 (`docs/build-plan-h1-hosted-demo.md` §9.2), traceability v1.0.0 (every row MET), `docs/qa/h1-live-qa-2026-12-10.md` + `docs/security/scan-report-h1-2026-12-10.md` (both GO), retrospective `docs/findings/h1-hosted-demo-retrospective-2026-12-10.md`, MAE-307..314 Done in Jira (MSTRO-369..376), follow-ups MAE-315/316 filed, QA password rotated to the client password. The demo serves `9549e1e` at https://demo.merven.ai. This file is kept for the record of the round's decisions and server facts only; the runbook is the operational source of truth.
- **Baseline:** `main` at `cd2542f` (#137).
- **Related:** `docs/build-plan-h1-hosted-demo.md` (v0.2.1), `docs/traceability-h1-hosted-demo.md` (v0.2.0, every row still PLANNED), `docs/ops/demo-host-hetzner.md` (runbook), `docs/findings/h1-s2-critique-2026-12-10.md` (QA response table), `docs/findings/h1-hosted-demo-plan-critique-2026-12-10.md`, `docs/findings/h1-s1-critique-2026-12-10.md`, `docs/qa/h1-s1-qa-report-2026-12-10.md`, `docs/qa/h1-s2-qa-report-2026-12-10.md`, `docs/findings/demo-cloud-hosting-evaluation-2026-12-09.md`, `docs/maestro-user-stories.csv` (rows MAE-307..MAE-314)

Server facts below are "per ops log 2026-12-10" (operator logs `mervenops-hardening-2026-12-10.md` and `mervenops-inspection-2026-12-10.md`, kept in the PM session scratchpad, not in the repo). No password, hash, token or `.env` value appears here or in those logs.

## 1. Where we are

e3 Admin shipped as v4.4.0 (`2d10d5a`). The h1 "Hosted demo on Hetzner" plan is at v0.2.1 (`docs/build-plan-h1-hosted-demo.md`); stories MAE-307..MAE-314 (Jira MSTRO-369..376, as recorded in the session; no repo file carries the Jira keys) are in the CSV. All three build slices are merged: H1 #135 `15feeef` (console flags, CI wheel artifact), H2 #136 `fb2c2db` (front door, image, Caddy), H3a #134 `ce3dad3` (provisioning), H3b #137 `cd2542f` (deploy.sh, remote-status, rotate-password, runbook for co-hosting). **The demo has been live at https://demo.merven.ai since 2026-12-10**, serving commit `cd2542f`, with a Let's Encrypt certificate (HTTP-01, expires 2027-03-09). The QA password is active; the client password has not been rotated in. **H4 (MAE-313) is in progress**: a web-qa agent was writing `docs/qa/h1-live-qa-2026-12-10.md` into the primary checkout, but when this file was written **no such file existed** in `/Users/jj/dev/open-maestro` (and `find` under `/Users/jj/dev` found none), so treat live QA as not started on disk and re-dispatch it in full. The security-scan half of H4 (`docs/security/scan-report-h1-<date>.md`) has not started.

## 2. Decisions taken this round (2026-12-10, by the user unless noted)

| Decision | Detail |
|---|---|
| Option A, self-serve public demo | Anyone with the link plus the password gets their own fresh demo console |
| Access | Link plus one shared password (QA password now, client password after `rotate-password.sh`) |
| Hostname | `DEMO_HOST=demo.merven.ai`; A record -> 178.156.160.20, set by the user |
| Limits | 30 min idle, 90 min hard cap, VM always on |
| Host | **Co-host on the existing server `mervenops`** (Hetzner `ash`, 178.156.160.20) instead of a dedicated VM (plan §9.1, DN-h1.10 amended) |
| Buzz | Retired (stopped and archived, not deleted); box hardened; the dedicated `maestro-demo` VM was destroyed (about EUR 0.23 total) |
| Credential | The Hetzner token in `.secrets` is **revoked/invalid**. Use the operator's existing hcloud context: `MAESTRO_HCLOUD_CONTEXT=merven` |
| Scope | Demo only, no Part B |

## 3. Server state (per ops log 2026-12-10)

- **Host:** `mervenops`, cpx11 (2 vCPU shared, 2 GB RAM, 40 GB disk), Ubuntu 26.04, kernel 7.0.0-48 after the hardening reboot, Docker 29.10 (reported this round; the runbook §2 and the inspection log still say 29.8.1, **fix at close-out**), Compose v5.8.1.
- **Access:** SSH key-only (`10-hardening.conf`: no passwords, `PermitRootLogin prohibit-password`, `MaxAuthTries 3`), fail2ban on `sshd`. The orphaned `coolify` root key was removed.
- **Cloud firewall:** `firewall-1` applied: in tcp 22, 80, 443 from anywhere. No ICMP, no UDP 443 (HTTP/3 falls back to TCP). Server label `app=maestro-demo-host`.
- **Patching:** unattended-upgrades with auto-reboot at 18:00 UTC (`/etc/apt/apt.conf.d/52maestro-demo-reboot`); a reboot ends live sessions.
- **Deploy user:** `demo` (uid 10001, docker group, operator key). Stack in `/opt/maestro-demo`, compose project `open-maestro-demo`: Caddy plus launcher on an internal network `172.30.0.0/24`. Launcher hardened: `cap_drop: ALL`, read-only root, `no-new-privileges`, pids 256, 1.2 GiB memory cap.
- **Archives:** `/root/archive` (root-only): buzz Postgres dump, buzz volume tarballs, `/opt/buzz`, Coolify source and ssh dirs, apt upgrade log. All gz/tgz passed `gzip -t`.
- **Still present, pending user decision:** the five `buzz_*` volumes, `/opt/buzz`, `/opt/merven` (Merven staging; do not start it next to the demo), `/data/coolify/source`. DNS `buzz.merven.ai` still points here but nothing serves it.
- **Passwords:** the `root` and `merven` login passwords are not locked (kept for console recovery); pending decision. SSH password login is off regardless.

## 4. How to operate

All from `deploy/demo-host/hcloud/` (commands as written in `docs/ops/demo-host-hetzner.md`, §4 to §7). Export `MAESTRO_HCLOUD_CONTEXT=merven` first for anything that talks to Hetzner.

```sh
ssh demo@178.156.160.20 'cat ~/.demo-password-qa'        # read the QA password: your own terminal, never an agent session
DEMO_HOST=demo.merven.ai ./remote-status.sh              # compose ps, release, filtered logs, healthz
DEMO_HOST=demo.merven.ai ./deploy.sh                     # redeploy: latest successful main-push `wheel` artifact
DEMO_HOST=demo.merven.ai ./deploy.sh --rollback          # restore the dist.prev/ release
DEMO_HOST=demo.merven.ai ./rotate-password.sh            # client password (asks to confirm; ends live sessions)
ssh demo@178.156.160.20 'cat ~/.demo-password'           # read the client password after rotation
```

`DEPLOY_DRY_RUN=1 ./deploy.sh` prints the plan and contacts nothing. `deploy.sh` refuses unless `dig +short A $DEMO_HOST` equals the server IPv4 and there is no AAAA record.

## 5. Next steps, in order

**(a) Finish H4 live QA.** Write `docs/qa/h1-live-qa-2026-12-10.md` (nothing exists yet). The deferred-to-server list is the "Deferred to the server (H3b / H4)" row of the "QA response" table at the top of `docs/findings/h1-s2-critique-2026-12-10.md` (S2 QA report rows 22 and 23-29: runtime env, in-image sizing and wheel-artifact labels, `docker compose up` walkthrough in a browser, `curl -N` SSE through real Caddy, the egress probe, and so on). Exit criteria X-h1-n are in plan §1. The per-IP cap is 1, so sequence visitors. Run the reboot test as root, **last** (X-h1-11: the demo answers within 3 min).

**(b) H4 security scan** -> `docs/security/scan-report-h1-2026-12-1x.md`. Threat table, anonymous internet client first. Checks: cookie-only 401 sweep, Host spoof 403, `/proc` probe, egress probe from inside the launcher network, tmpfs/instance-dir fill, log greps (no `om_session`, `ticket=`, `#t=`), a decision on the `via: 1.1 Caddy` header, an nmap-style port check. Restate the accepted co-hosting residual risk (runbook §2: a container escape is root on `mervenops`); it is reopened if Merven or buzz is restarted there.

**(c) `rotate-password.sh`** to put the client password in; record "QA password rotated" in the close-out.

**(d) h1 close-out.** Plan v1.0 Delivered plus corrections; traceability Evidence column (QA writes it once, plan §3.2); consolidated QA report; retrospective `docs/findings/h1-hosted-demo-retrospective-<date>.md`; stories MAE-307..MAE-314 -> Done in the CSV; follow-ups: runbook Docker version (29.10) and the runbook header status line (it still says `deploy.sh` "has not been run"), the `via` header decision, `.dockerignore` `dist*/`, H3b notes; Jira sync (`docs/jira-sync.md`).

**(e) Optional.** Add the hosted URL as an alternative to the local console in the client demo script's pre-flight (`docs/demo/live-rehearsal-script.md` §2). The presenter artifact page still carries the #109 text.

## 6. Gotchas for the next session

- **Agent kills:** a rate limit or network drop can kill an agent mid-task. Inspect its worktree first and re-dispatch only the unfinished parts.
- **Mac Docker disk is full** with the user's images. Never prune. Image builds happen on the server.
- **`curl` drops `Secure` cookies over plain http.** In loopback QA pass the console cookie as an explicit header.
- **`DEMO_HOST` needs a DNS name with at least 2 labels** (`localhost` is refused).
- **Do not touch the user's local demo console** on port 64521 (PID 4683). Never run `pkill -f 'maestro --ui --demo --no-browser --ui-port 0'`.
- **`gh pr merge` prints a local-branch error after a server-side merge.** Expected; confirm with `gh pr view <n> --json state,mergeCommit`.
- **The PR footer hook rewrites PR bodies.** Verify the footer and restore it with `gh api -X PATCH repos/<owner>/<repo>/pulls/<n> -F body=@file`.
- **Squash merges** use the trailer `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`.
- **`.secrets` is gitignored** (rule at `.gitignore:32`) and `scripts/check_no_secrets.py` runs in CI. Never read it; never paste a password, hash or token into a doc, log or PR.
- **Hetzner firewall deletion lags.** After a server delete the firewall stays `resource_in_use` for about 60 s (seen in `destroy.sh`).

## 7. Open user items

1. MAE-166 dashboard key rotation (carried since v4.2).
2. Purge the buzz data (`buzz_*` volumes, `/opt/buzz`, `/data/coolify/source`, later `/root/archive`)?
3. Lock the `root` and `merven` passwords?
4. Tighten `firewall-1` port 22 (open to anywhere today; key-only plus fail2ban)?
5. Distribute the client password out-of-band after rotation.
6. Remove DNS `buzz.merven.ai` if buzz is gone for good.
