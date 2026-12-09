# Hosting the client demo (`maestro --ui --demo`) on the user's cloud

Date: 2026-12-09 · Base: `main` @ `c63d148` (v4.4.0) · Status: **Proposed** (the user picks the option, see the questions at the end) · Branch: `docs/demo-cloud-hosting-eval`

Method: read the code, plus one local run. Code is cited as `path:line` under `src/open_maestro/` unless the path starts with `scripts/`, `ui/` or `docs/`. I started one console with `maestro --ui --demo --no-browser --ui-port 0 --no-memory --skip-sync`, with `PATH` limited to the venv, `/usr/bin` and `/bin`, so `claude` was not on it. I measured it with `ps`, sent Host/Origin probes and two concurrent `POST /api/runs` with `curl` and a stdlib script, then stopped it with SIGTERM by PID. The user's console on port 64521 was not touched. I made no cloud API calls.

## Context

**What the demo is.** `maestro --ui --demo` serves a throwaway copy of the packaged "Acme Claims Portal" fixture. It replays `ui/demo/script.yaml` through the scripted runtime, so no model is called and no tokens are spent (`ui/demo/__init__.py:1-52`). The guided walkthrough (`docs/` client script, #131) launches design-001, answers the kickoff questions, opens gates and reviews, shows a real git diff and completes the milestone. By the end the copy's state is changed for good: the project is at 35 % and the milestone is complete.

**What `.secrets` implies (names and shape only).** The file has five non-empty lines and no `KEY=value` pairs:
- a header label `hetzner-creds`;
- a console URL on a Hetzner domain;
- a 15-character label that is not alphanumeric, probably an account or project name and not a credential;
- a label `API token`;
- one 64-character alphanumeric value.

→ **Provider: Hetzner Cloud.** The principal is a single **project-scoped Hetzner Cloud API token**, of the kind `hcloud` uses (`HCLOUD_TOKEN`). There is no key pair, no service-account JSON and no region key, so the location is open (fsn1, nbg1, hel1, ash, hil or sin). Hetzner sells VMs, Load Balancers, Firewalls, Volumes and DNS. It has **no managed container service or app platform**, and that shapes option B. The file is now ignored (first commit on this branch).

## Constraints found in code

**1. Remote binding: loopback only, enforced in three places. A public hostname gets 403 on every request, including `GET /`.**
- `--ui-host` takes only `127.0.0.1`/`localhost` (`cli.py:366-371`, `ui/launch.py:44-46`). `bind_loopback` refuses anything else and always binds `127.0.0.1` (`ui/launch.py:143-161`). There is **no `--ui-allow-remote`**: the design-doc idea was not implemented (D-2: "v1 has no remote binding").
- The Host guard accepts exactly `127.0.0.1:<port>` and `localhost:<port>` (`ui/auth.py:126-128`, checked at `:233`). It has no allowlist flag. `X-Forwarded-Host` is never read. Measured: `Host: demo.example.com` gave 403 on `/api/health` and on `/`.
- The Origin guard applies to mutations only. A **present** `Origin` must be `http://127.0.0.1:<port>` or `http://localhost:<port>` (`ui/auth.py:131-133`, `:235-237`). Measured: `POST /api/auth` with `Origin: https://demo.example.com` gave `403 forbidden_origin`. An **absent** Origin passes.
- What this means for a proxy: one that rewrites `Host` to `127.0.0.1:<port>` and drops or rewrites `Origin` gets through **with no code change**. But the proxy then has to do the CSRF/Origin check itself.
- MAE-179 makes no loopback assumption. The session secret sits in the tab's `sessionStorage` and travels as `X-Maestro-Session`. SSE tickets are single-use, last 30 s and are bound to the session (`ui/auth.py:1-30`, `:55`). All of this works through a proxy, provided the proxy disables buffering for `/api/events`.
- Cookie: `HttpOnly; SameSite=Strict; Path=/`, with **no `Secure` flag** (`ui/auth.py:350-356`; the local run showed `secure False`). The name carries the port: `om_session_<port>` (`ui/auth.py:95`). That is the **internal** port, which is unique per instance on one host, so several instances behind one public origin do not collide.
- The SPA assumes it is served at the root. It is built with `base: "/"` (`ui/vite.config.ts:13`) and calls absolute `/api/...` paths (e.g. `ui/src/auth.test.ts:43`). **A path-prefix proxy (`/d/<id>/`) would break assets and API calls.** Routing has to work by subdomain or by cookie, or the SPA needs a configurable base.

**2. Demo state: one walkthrough per process, single flight.**
- Each process makes one temp copy (`ui/demo/__init__.py:327-359`) of about 0.4 MB. SIGTERM removes it (verified). SIGKILL leaks it, and stale `maestro-demo-*` directories were already present in `$TMPDIR`.
- One run at a time per process (`ui/runs.py:1-9`, `turns/lock.py:1-20`). Measured: two concurrent `POST /api/runs` gave **202 and 409 `run_in_progress`**.
- The launch token is single-use (`ui/auth.py:1-11`). Measured: a second redeem gave 401. A second viewer with the same link gets nothing.
- So the rule is **one console per viewer**. Reset means restarting the process, because `/api/session/reset` drops only the conversation (`ui/routes/session.py:23-28`), not the project state.
- Footprint on an M-series Mac with Python 3.12: **about 131 MiB RSS idle and about 132 MiB after auth plus one scripted run**, with 0 % CPU when idle. The URL was printed in under 6 s.

**3. Token handoff.**
- `serve_ui` prints `Maestro console: http://127.0.0.1:<port>/#t=<token>` to **stderr** and opens a browser unless `--no-browser` is set (`ui/launch.py:227-243`).
- A parent can **preset the token** through `OPEN_MAESTRO_UI_TOKEN`, which is popped from the env (`ui/launch.py:48`, `:227`). A front door can therefore generate the token itself. It only needs to learn the port, or pass a fixed `--ui-port`.
- `ui/consoles.py` already has the spawn pattern: `Popen` with `TOKEN_ENV` and `start_new_session`, a 0600 log, polling for `CONSOLE_LINE` with a 10 s timeout (`ui/consoles.py:31-35`, `:100-108`, `:122-180`). It is tied to project paths, though: it uses no `--demo` flag and returns `127.0.0.1` URLs. **The pattern can be reused; the function cannot.**

**4. Packaging.**
- Python `>=3.11`, version 4.4.0 (`pyproject.toml:7`, `:11`). The `[ui]` extra is fastapi, uvicorn, sse-starlette and opentelemetry-api (`pyproject.toml:46`).
- The built SPA ships in the wheel through hatch `artifacts` (`pyproject.toml:66`). Node is needed **at build time only**.
- `scripts/check_wheel.py:38-46` requires `ui/static/index.html` plus the demo's `__init__.py`, `script.yaml` and the fixture `milestones.yaml`, `capabilities.yaml` and `mcp.json`.
- `git` is **optional**. Without it the demo starts but has no baseline, and the Artifacts view shows its no-git notice (`ui/demo/__init__.py:217-228`). The diff step needs `git` in the image.
- **`claude` is not needed**: the run went through `runtime 'scripted'` with `claude` off `PATH`. `runtime/availability.py:27-28` only calls `shutil.which` when the catalogue is asked, and nothing at start-up fails.

**5. Security posture for a public demo.**
- `HOME` points at `<tmp>/home` before any config is read. `OPEN_MAESTRO_MCP_CONFIG` points at the fixture, `OPEN_MAESTRO_CAPABILITIES` is cleared, and `skip_sync`, `no_memory`, `no_llm_route` and `runtime=scripted` are forced (`ui/demo/__init__.py:299-302`, `:337-350`). The host's `~/.open-maestro/` (`sources.yaml`, `mcp.json`, `capabilities.yaml`) is never read.
- Sync now returns 409 `disabled_in_demo` (`ui/routes/admin_registry.py:205-206`) and memory is off (`ui/routes/memory.py:84`).
- Admin › capabilities PATCH writes into the temp copy through `safe_write`, which refuses symlinks (`ui/safe_write.py:486-490`). That is acceptable. MAE-300 traversal was fixed in #128.
- **Gap:** `POST /api/projects/{id}/open` (`ui/routes/projects.py:78-113`) is not demo-gated. It returns a `127.0.0.1:<port>` URL, which is a dead link for a remote viewer. If the registry lookup misses, it spawns a **non-demo** `maestro --ui` in the copy.
- **No rate limiting anywhere** in `ui/`. The limits that do exist: 64 sessions per process (`ui/auth.py:59`, `:170-171`), 256 tickets, and a 64 KiB body cap.
- Egress is designed to be zero. FastAPI OTel is off (`ui/app.py:211-214`, MAE-271). With `--skip-sync` there are no source syncs. The only probes are Ollama at `OLLAMA_HOST` (default `localhost:11434`) and `OPENAI_BASE_URL` when set (`runtime/availability.py:31-60`, `:107`). **Unset both in the image.**

## Options

Costs are Hetzner list prices as of late 2026, as an order of magnitude. The smallest shared VM (2 vCPU / 4 GB) is about €4–6 per month plus about €0.6 for IPv4, and is billed hourly. At about 135 MiB per console, a 4 GB VM holds roughly 20 concurrent consoles.

### A. One small VM with Docker: TLS front door plus a per-visitor launcher

The parts: Caddy, with automatic Let's Encrypt certificates and optional `basic_auth`, in front of a small **demo-gate** (a Python app). For each visitor, demo-gate:
1. creates a token;
2. spawns `maestro --ui --demo --no-browser --no-memory --skip-sync --ui-host 127.0.0.1 --ui-port <picked>` with `OPEN_MAESTRO_UI_TOKEN` set;
3. waits for `CONSOLE_LINE`;
4. sets a routing cookie `om_route=<id>`;
5. redirects to `https://demo.example.com/#t=<token>`.

All later requests are proxied by the routing cookie, not by path, because of the SPA's absolute paths. Each instance is stopped with SIGTERM after N idle minutes. There is a hard cap (e.g. 15) and a per-IP rate limit on `/start`.

- **Changes in open-maestro.**
  - *Zero-change variant:* the gate rewrites `Host` to `127.0.0.1:<port>`, checks `Origin` against the public origin itself, then strips it.
  - *Proper variant:*
    - a demo-only `--ui-public-origin https://…` that adds the host and origin to the allowlist (`ui/auth.py:126-133`) and sets `Secure` on the cookie;
    - demo-gate the Projects open route;
    - optionally `--demo-idle-exit <min>` so a console stops itself.
  - Do not read `X-Forwarded-Host`: an explicit allowlist is safer.
- **Effort:** M (gate about 200 lines plus Dockerfile and Caddyfile; proper flags S on top).
- **Cost:** about €5–7 per month.
- **Exposure:** a public TLS endpoint that spawns processes on request. The cap, rate limit and optional password are required. No credentials sit on the box.
- **Presenter link:** `https://demo.example.com/start`.
- **Colleague self-serve link:** the same URL; each visit gets its own fresh instance.
- **Two simultaneous visitors:** two independent consoles with no 409. A third visitor past the cap gets a "busy, retry" page.

### B. Managed containers, one container per session

Hetzner has **no managed container service**. B would mean running Nomad or k3s on Hetzner VMs, which is A with more parts, or using a second provider such as Fly.io Machines or Cloud Run with session affinity. One container per session also fits the single-flight model well.

- **Changes in open-maestro:** the same proper-variant flags as A, plus a container entrypoint that listens on loopback inside the container. That needs a sidecar or in-container proxy, because binding is loopback-only, or a `--ui-bind-any` flag only for the container network.
- **Effort:** L on Hetzner, M elsewhere.
- **Cost:** not applicable on Hetzner; a few dollars per month elsewhere, scaling to zero.
- **Exposure:** like A, plus a second cloud account.
- **Links:** like A.
- **Two simultaneous visitors:** two containers.

**Not recommended** with these credentials.

### C. Presenter only: a VM bound to loopback, reached over an SSH tunnel

On the VM: `maestro --ui --demo --no-browser --no-memory --skip-sync --ui-port 8765`. On the laptop: `ssh -N -L 8765:127.0.0.1:8765 demo-vm`, then open the printed URL locally. **The local port must equal the remote port**, because the Host guard compares `127.0.0.1:<port>`. With `-L 9000:…:8765` every request gets 403. A Tailscale IP or MagicDNS name sends a foreign Host and also gets 403; use Tailscale only as the SSH transport.

- **Changes in open-maestro:** none.
- **Effort:** S (cloud-init that installs Python 3.12, git and the wheel).
- **Cost:** about €0.01 per hour if the VM is created and deleted around the meeting; about €5 per month if it is kept.
- **Exposure:** nothing public; a Hetzner Cloud Firewall allows only port 22, from the presenter's IP.
- **Presenter link:** the stderr URL via the tunnel. Reset: Ctrl+C and relaunch.
- **Colleague self-serve link:** none. Each colleague needs their own SSH access and port.
- **Two simultaneous visitors:** two presenters must use two ports and two processes. Sharing one process gets 409 and a spent token.

### D. What Hetzner makes trivial

An **ephemeral, firewalled VM on demand.**
- `hcloud server create --type <smallest> --image ubuntu-24.04 --user-data-from-file demo-cloud-init.yaml --firewall demo-fw`, followed by `delete` after the meeting. It is billed hourly and is up in about 1 minute.
- Combine it with C for the presenter, or with A for a few hours of self-serve. A Hetzner Cloud Firewall source allowlist (client office IPs) gives a no-password self-serve option.
- A Hetzner Load Balancer with a managed certificate (about €6 per month) can replace Caddy, but needs the domain in Hetzner DNS. It is not needed at this scale.

- **Changes in open-maestro:** none (with C) or as in A.
- **Effort:** S (one cloud-init file and a two-line runbook).
- **Cost:** cents per demo.
- **Exposure:** only while the VM exists.

| Option | open-maestro code change | Effort | €/month | Public exposure | Presenter link | Colleague self-serve | 2 visitors at once |
|---|---|---|---|---|---|---|---|
| A VM + Caddy + demo-gate | none (gate rewrites Host/Origin) or S (`--ui-public-origin`, `Secure`, gate Projects open, idle exit) | M | ~5–7 | public TLS, cap + rate limit + optional password | `/start` | yes, same URL | 2 consoles, OK |
| B managed containers | as A + in-container bind | L on Hetzner | n/a (other provider ~0–5) | as A + second account | `/start` | yes | 2 containers |
| C SSH tunnel, loopback | none | S | ~0.01/h or ~5 | none (port 22 from presenter IP) | stderr URL via tunnel (same port) | no | needs 2 ports/processes |
| D ephemeral hcloud VM + firewall | none (with C) / as A | S | cents/demo | only while it exists | as C or A | only with A | as C or A |

## Recommendation

- **Next week: C + D.** Create a smallest-tier Hetzner VM on demand with cloud-init, firewall it to SSH from the presenter's IP, run the demo on a fixed port and tunnel the **same** port. Delete the VM afterwards. No code change, no public endpoint, and a reset is Ctrl+C plus relaunch. Running the demo on the presenter's own laptop remains the zero-cost fallback.
- **Proper (when colleagues or clients need a self-serve link): A.** Use one small Hetzner VM with Docker, Caddy, demo-gate and the proper-variant flags (stories S1–S4 below), with a password or office-IP firewall, and give everyone one URL. Avoid B on Hetzner.

## Stories to file (drafts; not added to the CSV)

**S1. Demo-only public origin for the console (`--ui-public-origin`).**
Given `maestro --ui --demo --ui-public-origin https://demo.example.com`, when a request arrives with `Host: demo.example.com` and `Origin: https://demo.example.com`, then it passes the Host and Origin checks; `127.0.0.1:<port>` still passes and any other Host gets 403 `forbidden_host`.
Given the flag without `--demo`, when parsed, then argparse refuses it.
Given an `https` public origin, when `POST /api/auth` succeeds, then the cookie has `Secure; HttpOnly; SameSite=Strict`.
Given `X-Forwarded-Host: evil`, when checked, then it is ignored.

**S2. `demo-gate` front door (per-visitor spawn, cookie routing, idle reaper).**
Given a visitor opens `/start`, when fewer than `MAX` consoles run, then one demo console is spawned with a preset token, an `om_route` cookie (`HttpOnly; Secure; SameSite=Lax`) is set, and the browser is redirected to `/#t=<token>` within 10 s.
Given two visitors start at the same time, when both launch design-001, then both get 202 and neither gets 409.
Given a console idle for N minutes, when the reaper runs, then the console gets SIGTERM and its `maestro-demo-*` temp directory is gone.
Given `MAX` reached, when `/start` is hit, then 503 with a retry page.
Given more than K `/start` calls per minute from one IP, then 429.
Given `/api/events`, then the proxy does not buffer and the SSE stream stays open.

**S3. Gate `POST /api/projects/{id}/open` in demo.**
Given a demo console, when the Projects open route is called, then it answers 409 `disabled_in_demo` and spawns nothing, and the picker shows the demo project as current without an "Open" link.

**S4. Container image and Hetzner runbook.**
Given the v4.4.0 wheel built with the SPA, when `docker build` runs, then the image has Python 3.12, `open-maestro[ui]` and `git`; it has no `claude`, no Node, no `OLLAMA_HOST` and no `OPENAI_BASE_URL`; it runs as a non-root user and only `/tmp` is writable.
Given `docs/runbooks/demo-hosting.md`, when followed with `hcloud` and the cloud-init file, then a firewalled VM serves the demo (C or A) and `hcloud server delete` removes it.
Given the running image, when egress is observed for one full walkthrough, then there are no outbound connections.

**S5 (optional). `--demo-idle-exit <minutes>`.**
Given a demo console with no API request for N minutes, when the timer fires, then it shuts down gracefully (exit 0) and removes its temp copy. This is a safety net if the gate crashes.

## Open questions for the user

1. **Domain:** which hostname, for example `demo.<your-domain>`? Is DNS at Hetzner or elsewhere? (Needed for A; C needs none.)
2. **TLS:** is Caddy with Let's Encrypt (HTTP-01) acceptable, or must the certificate come from your CA or a Hetzner LB managed certificate?
3. **Audience:** presenter only (C), colleagues by password or office IP allowlist, or a public link for prospects (A with a cap and rate limit)?
4. **Session length:** how many idle minutes before a console is reaped (suggest 30), and what hard maximum (suggest 90)?
5. **Uptime:** an always-on VM (about €5 per month), or created on demand around meetings (cents per demo)? Which location (fsn1, nbg1, hel1, ash, hil, sin)?
