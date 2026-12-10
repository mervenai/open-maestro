# h1 Hosted Demo on Hetzner: retrospective

- **Date:** 2026-12-10
- **Epic:** h1 "Hosted demo on Hetzner" (MAE-307..MAE-314)
- **Range:** plan v0.1.0 → delivered v1.0.0; PRs #134 (H3a), #135 (H1), #136 (H2), #137 (H3b), #138 (resume doc), #139 (H4 fix), #140-area close-out docs; demo live at `https://demo.merven.ai` serving `9549e1e` with the client password
- **Sources:** `docs/build-plan-h1-hosted-demo.md` (v1.0.0, §9 corrections), `docs/traceability-h1-hosted-demo.md` (v1.0.0, all rows MET), `docs/qa/h1-s1-qa-report-2026-12-10.md`, `docs/qa/h1-s2-qa-report-2026-12-10.md`, `docs/qa/h1-live-qa-2026-12-10.md` (GO), `docs/security/scan-report-h1-2026-12-10.md` (GO), `docs/findings/demo-cloud-hosting-evaluation-2026-12-09.md`, `docs/findings/h1-hosted-demo-plan-critique-2026-12-10.md`, `docs/findings/h1-s1-critique-2026-12-10.md`, `docs/findings/h1-s2-critique-2026-12-10.md`, `docs/ops/demo-host-hetzner.md`

## Context and objective

h1 put the scripted demo console behind one public HTTPS URL: Caddy (TLS) in front of a launcher that starts one `maestro --ui --demo` console per password-holder and routes by cookie, co-hosted on the existing Hetzner server `mervenops`. Link plus one shared password, 30-minute idle, 90-minute hard cap, IPv4 only, zero egress, no release prerequisite (CI wheel artifact with sha256). All thirteen exit criteria X-h1-1..13 are MET live. This document records what changed the plan, what the critic caught, how the process held, and the rules the next epic should adopt.

## 1. What shipped

| Slice | PR | One line |
|---|---|---|
| H3a | #134 | Provisioning scripts (`with-token.sh`, `new-password.sh`, cloud-init, firewall), secret guard + CI step (MAE-312 part 1) |
| H1 | #135 | `--ui-public-origin` (demo-only), `--ui-idle-exit`, Projects-open 409, hosted Session-expired link, CI `wheel` artifact (MAE-307/308/309/314) |
| H2 | #136 | Front door: password gate with bounded scrypt admission, per-visitor consoles, cookie-routed proxy with unbuffered SSE, reaper and caps, Caddy/compose image (MAE-310/311) |
| H3b | #137 | `deploy.sh` with wheel-artifact provenance, `remote-status.sh`, `rotate-password.sh`; runbook rewritten for co-hosting (MAE-312 part 2) |
| H4 fix | #139 | `Referrer-Policy: same-origin` on launcher pages — the LQ-1 gate fix (MAE-313) |
| Close-out | — | Live QA report, security scan report, plan v1.0, traceability v1.0, this retrospective; MAE-307..314 Done; Jira synced |

## 2. What the evaluation changed before code

The pre-plan evaluation (`demo-cloud-hosting-evaluation-2026-12-09.md`, constraints 1–6) and the user's answers turned five premises into decisions: option A (self-serve, one shared password); Caddy+Let's Encrypt on a user-supplied `DEMO_HOST`; the 30/90-minute clocks; co-hosting on `mervenops` instead of a dedicated VM (§9.1, after the inspection found the host fixable for less than a new VM); and a CI wheel artifact rather than a release gate (DN-h1.12). The mid-flight host change was the single biggest money/time saver: the dedicated VM lived 7 h 42 min and cost EUR 0.23 before destruction; the demo now runs on a server already paid for.

## 3. What the critic caught

### 3.1 Before code

The plan critique returned NEEDS_IMPROVEMENT on v0.1.0 with 20 findings, all folded into v0.2.0 (plan §8): the httpx 5 s SSE cut (finding 1, the deepest one — it would have frozen the run view), transcript-persisted passwords (2), restart/reboot policy (3), the global-lockout DoS (4), the false-positive secret guard (5), per-IP caps (6), IPv6 key collapse (7), same-site CSRF (8), the returning-visitor dead end (9), Mac-extrapolated memory sizing (10), release coupling (11), log-grep width (12), Caddy encode/HTTP-3 (13), the two idle-clock definitions (14), `/proc` exposure (15), the overstated "no egress" claim (16), `with-token.sh` path/CRLF bugs (17), origin parsing (18), and the decision/cost/traceability gaps (19–21).

### 3.2 After code

| Slice | Verdict | Findings | Response |
|---|---|---|---|
| H2 #136 | WARN | 13 (2 HIGH, 6 MED, 5 LOW) | all fixed or verified in the PR |
| H4 live | **Critical ×1** (LQ-1) | the gate 403'd every real browser | fixed in #139 and re-verified in three browsers |

Totals: 2 HIGH and 6 MEDIUM before merge, all fixed. Two stand out:

- **F1 (HIGH): the unbounded scrypt queue.** A distributed flood would queue correct passwords behind attacker guesses forever. Fixed with bounded admission (`MAX_HASH_QUEUE=8`, 429 before the body is read) plus a global hash budget — the "no lockout" promise survived as "the next allowed correct attempt succeeds", verified under a 50-request flood.
- **LQ-1 (Critical, live): `Referrer-Policy: no-referrer` broke every real browser.** The launcher pages followed DN-h1.8's `no-referrer` header and meta; under the Fetch standard a form-navigation POST then carries `Origin: null`, which the strict Origin guard 403s. curl-based QA sent explicit Origins and never saw it; the local browser walkthrough had been deferred twice (first for the Mac Docker disk, then post-merge). Fixed by `same-origin` (PR #139). This is the epic's defining lesson — §5 rule 1.

The security pass also verified, live, several things the plan had only claimed: the gateway sshd is not reachable from the launcher container at all (better than the DN-h1.10 "reachable, stated" design); a 13 MiB instance-dir fill is reaped as `quota` within ~10 s; an idle tab left open dies at the idle clock (one SSE reconnect burst resets it once, by design); and a full port scan finds 22/80/443 and nothing else.

## 4. Process

1. **The deferred browser walkthrough hid the epic's only Critical defect for a day.** Every prior check of the gate was curl with an explicit `Origin`, or a browser driven past the form by a workaround. The moment a real browser submitted the real form, LQ-1 appeared. Cost: one fix PR, one re-deploy, one re-run — small because H4 was still open.
2. **Two agent kills happened and the resume protocol held both times.** The first H4 agent died mid-run leaving placeholders (`IDLE_RESULT`, `REBOOT_RESULT`) and an orphaned Playwright still holding an idle tab; the resume file + inspecting the worktree let the next session finish only the unfinished parts — the orphaned browser even produced the row-22 evidence before being retired. Re-dispatch, never redo.
3. **Ad-hoc QA harnesses are a liability.** This session's throwaway scripts carried four separate bugs that each cost a cycle: a cookie jar pointed at a directory, a missing `Origin` on `/api/auth` (twice), `docker compose exec` silently swallowing the rest of a `bash -s` script via stdin, and an `.mjs`/`require` mismatch. None touched the product; all burned wall-clock against a 2-minute idle clock and a per-IP cap of 1.
4. **The per-IP cap of 1 makes live QA strictly serial.** Every check that needs a console contends for one slot per source IP; the race test could only fire from two IPs. The cap is correct for production; QA should plan its live sequence around it (or ask the operator for a second network — the phone hotspot was listed in the plan and never needed).
5. **The launcher log keys sids by a per-process HMAC tag** (`inst.tag`), so no client-side script can correlate its own session's log lines. Correct for privacy; QA must correlate by stop-count or port, not sid. (Not a defect — a documented harness constraint.)
6. **Trailer and title checks held.** #134..#139 all squash-merged with `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>` exactly once; titles match §3.4.
7. **The wheel-artifact provenance worked end to end twice.** `deploy.sh` downloaded the CI `wheel`, verified `SHA256SUMS`, built on the server, and the live SPA bundle hash equalled the wheel's on both releases; the #139 fix changed no package code, so the wheel was byte-identical and X-h1-13 transferred with new image labels.

## 5. Lessons and rules for the next epic

| # | Lesson | Evidence | Rule for the next epic |
|---|---|---|---|
| 1 | **A gate is not done until a real browser has passed it.** curl with explicit `Origin` cannot see Fetch-standard behaviour; security headers that change request serialization (referrer policy, CORS) must be tested through a real browser form, not just asserted on the response | LQ-1 ( Critical, found live in H4) | Every `Origin`/`Host`-gated flow gets one Playwright test that submits the real form in the real page before the slice is called done; deferring the browser walkthrough defers the risk, not the cost |
| 2 | Deferring a check to "the server phase" twice made it nobody's check | local walkthrough deferred in H2 for the Mac Docker disk, then again post-merge | Every deferred row gets a named owner and a deadline slice in the plan (H4 now owns all server-deferred rows explicitly) |
| 3 | Security defaults can conflict with each other | `no-referrer` (DN-h1.8) vs the strict `Origin` check (also DN-h1.8) | A decision that sets two properties of the same response carries a note on their interaction; the critic lens asks "which standard governs this header's effect on request serialization" |
| 4 | Throwaway QA scripts need the same care as product code | four harness bugs this session (§4.3) | Live-QA scripts live in the scratchpad but get a 2-minute review before first run: cookie-jar paths are files, mutations carry `Origin`, `compose exec` takes `</dev/null`, extensions match the module system |
| 5 | The resume protocol pays off on every kill | two kills, zero redone work | Keep §3.3 as is; add "inspect the worktree and running processes before re-dispatching" — the orphaned browser was an asset, not just a mess |
| 6 | Cheap stack, honest residuals | co-hosting accepted risk restated in the scan report; gateway egress better than designed | When a design states an accepted residual ("gateway sshd reachable"), verify it live rather than restating it — it may have improved |

## 6. Carried forward

Follow-ups (from the scan report and QA findings; none blocking):

- **Launcher/front door:** `-Via` next to `-Server` and a `:443 { abort }` catch-all (LQ-4); HEAD aliases for `/_demo/*` so an HEAD-based uptime monitor sees 200 (LQ-6); Caddy log filter extended to drop `remote_ip`/`client_ip`/`X-Forwarded-For` (LQ-5).
- **UAT copy:** the hosted console header still says "Runs locally with your credentials. Nothing leaves this machine." and the Projects row shows an internal path and `live :<port>` (LQ-2); run detail shows token counts beside the "scripted" banner (LQ-2).
- **Docs:** runbook Docker version now 29.10.1; the session-expired screen's two expected 401 console errors count against "zero console errors" on that screen (LQ-7).
- **Backlog (new):** MAE-315 (LQ-4/LQ-5/LQ-6 front-door polish, one PR), MAE-316 (hosted-demo UAT copy pass, LQ-2), MAE-166 (dashboard key rotation, still carried since v4.2).

Open user items unchanged: purge the buzz data (volumes, `/opt/buzz`, `/data/coolify/source`, later `/root/archive`); lock the `root`/`merven` passwords; tighten `firewall-1` port 22; distribute the client password out of band (done by the operator at rotation); remove the `buzz.merven.ai` DNS record if buzz is gone for good.

## 7. Verdict

Ship it. The demo went from ratified plan to GO in one day of build and one day of QA; the only Critical defect found was cheap because it was found while H4 was still open. The process — research → critique → per-slice critics → observed QA → live scan — caught everything else before a client could.
