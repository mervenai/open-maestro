# v4.2.0 (e2 Gates & Review): security scan report

- **Date:** 2026-12-03
- **Release candidate:** v4.2.0, Phase 2 "Gates & Review" (critic gates, `--critic-blocking` pause, decisions API, gates/reviews/artifacts routes, Gates & Review screen, demo git baseline)
- **Scanned commit:** `main` at `21186ec` (#86–#103 since v4.1.0 `64c8d23`). Nothing in the repository was changed by this scan. During the scan another process fast-forwarded `main` to `e34e3fd` (#104, docs only: QA report, retro, stories MAE-258–265; `git diff --stat 21186ec e34e3fd -- src ui pyproject.toml uv.lock` is empty), so the findings apply to `e34e3fd` as well. Probes and scanner output are in the session scratchpad (`secscan-4.2.0/`).
- **Environment:** macOS (Darwin 25.5.0), Python 3.12.13, uv 0.11.29, git 2.50.1 (Apple Git-155), Node 26.4.0 / npm 11.17.0. Scanners ran through `uv run --with …` (ephemeral) and were not added to `pyproject.toml` or `ui/package.json`.
- **Sources:** `docs/security/scan-report-e1-2026-12-01.md` (format, open items), `docs/security/scan-report-2026-11-30.md` (e0 items), `docs/maestro-user-stories.csv`, `docs/spec-critic-blocking.md`, module docstrings of `milestones/safe_git.py` and `milestones/artifact_diff.py` (DN-e2-6, PR #101 critique H1/M1/M2/L2/L4/L5).

**Verdict: GO WITH CONDITIONS.** There are no Critical findings and no new High. One new **Medium (V2-01) is reproduced end to end**: the artifact diff's "no repo-configured command" invariant can be bypassed. A `GET /api/artifacts` runs a command named in `.git/config`, either through a promisor-remote lazy fetch or through a submodule's filter driver. The fix is three config/env lines plus tests. **Condition 1:** fix V2-01 before tagging, or have the owner accept it in writing. **Condition 2:** the e0 High **MAE-166** (rotate the dashboard key exposed in public history) is still `Backlog`, and nothing in the repository shows it was rotated. It is outside the e2 surface and owned by the user; it is carried here, not fixed. The owner needs to confirm the rotation or accept the risk again for v4.2.0. Every SCA run is clean: pip-audit 0 (down from 25 at e1; deps bumped in #68), npm audit 0.

## 1. Scope

What changed since v4.1.0 (`git diff --stat 64c8d23..21186ec -- src ui/src`: 102 files, +12,127/−452). Reviewed by hand:

| Area | Files |
|---|---|
| Hardened git, artifact diff | `milestones/safe_git.py` (new, 290 lines), `milestones/artifact_diff.py` (new, 616), `ui/routes/artifacts.py` (new) |
| Gates, decisions, blocking | `ui/routes/gates.py` (new), `turns/critic_gates.py` (new), `turns/blocking.py` (new), `orchestrator/gate_hook.py` (new), `orchestrator/chain.py`, `turns/records.py` (live decisions, gate flush), `ui/webio.py`, `ui/routes/runs.py` (`chain_forced_off`) |
| Reviews listing | `review/listing.py` (new, 549), `ui/routes/reviews.py` (new), `review/run_record.py` |
| Redaction | `events/redact.py` (AWS secret key, Stripe, URL credentials, `secret_access_key`) |
| Demo | `ui/demo/__init__.py` (`_git_baseline`, `copy_fixture`), fixture additions |
| Also touched (light review) | `ui/routes/todos.py`, `ui/routes/memory.py`, `memory/basic_memory_client.py`, `runtime/scripted.py` (event schema), `ui/src/**` (Gates & Review, Todos & Notes screens) |
| Unchanged, re-confirmed | `ui/auth.py` (no diff since v4.1.0), `ui/sse.py` (no diff) |

Dependencies: `git diff 64c8d23..21186ec -- pyproject.toml uv.lock ui/package.json ui/package-lock.json` is **empty (0 lines)**, so v4.2.0 adds no runtime or dev dependencies.

## 2. Method

| Layer | What ran | Notes |
|---|---|---|
| SAST (Python) | `bandit 1.9.4 -q -r src -ll` | The brief's `uv run --all-extras bandit …` **failed** (`Failed to spawn: bandit`: bandit is not in the project env; the call also re-synced `.venv`, uninstalling and installing 5 packages). Re-run as `uv run --with bandit bandit -q -r src -ll`. |
| SAST (Python + TS + secrets) | `semgrep 1.188.0 --metrics=off --config p/python --config p/typescript --config p/secrets src ui/src --json` | via `uv run --no-project --with semgrep`; 262 rules, 324 files, 0 errors. |
| SCA (Python) | `pip-audit 2.10.1 -r <uv export --frozen --all-extras --no-hashes> --no-deps --disable-pip` | The first run printed "No known vulnerabilities found", which contradicts e1's 25 advisories, so per defect #573 it was **re-run** with `-f json`: 58 entries, 57 audited (the `-e` project itself skipped), 0 vulns. The cause is `ce9f506` (#68), which bumped pyjwt 2.15.1, certifi 2026.11.20, mcp 1.30.0 and httpx2 2.12.0. |
| SCA (npm) | `npm audit --omit=dev --json`, `npm audit --json` | Both exit 0. |
| Secrets in history | `git log -p 64c8d23..21186ec \| grep -nE 'AKIA…\|sk_live_\|ghp_…\|-----BEGIN (RSA\|OPENSSH\|EC) PRIVATE'` | One hit, traced to its source (§5). |
| Not run | gitleaks, detect-secrets (not installed); SBOM refresh (no dependency change); `semgrep p/github-actions` (CI unchanged since e1) | |
| Manual + probes | Line-by-line review of §1; 6 scratch probes (below); the 12 security-relevant test files | |

Probes (scratch scripts; none touched the network, and none wrote to the repository):

1. **Lazy fetch** (`probes/lazyfetch.py`, `lazyfetch_e2e.py`): a project whose `.git/config` declares `extensions.partialClone=origin` and a promisor remote with `remote.origin.uploadpack = touch <marker>; …`. The probe calls `safe_git.commit()`, then `artifact_diff.list_artifacts()` (the code behind `GET /api/artifacts`) with a **legitimate** run record whose commit object was later removed (`reset --hard`, reflog expire, unlink).
2. **Config vectors** (`probes/vectors.py`): `core.pager`, `diff.external`, `diff.<drv>.command`/`textconv` via `info/attributes`, a filter via `include.path`, `core.hooksPath` + `post-index-change`, `core.fsmonitor` via `includeIf`, a submodule with its own filter/fsmonitor, and a `.git` gitfile pointing outside the project.
3. **Submodule isolation** (`probes/submodule.py`): filter vs fsmonitor in `.git/modules/<sub>/config`, with and without `-c diff.ignoreSubmodules=all`.
4. **Mitigations**: probe 1 re-run with `GIT_NO_LAZY_FETCH=1`, `GIT_PROTOCOL_FROM_USER=0` and `-c protocol.allow=never`.
5. **ReDoS** (`probes/redos.py`): 18 adversarial 1 MB inputs through `redact_text(max_bytes=None)` (the artifact-diff path) and the default capped path.
6. **Guard** (`probes/guard.py`): the real app (`create_app`) over ASGI. The new mutations and reads are sent without a cookie, with a foreign Origin and with a foreign Host. Also tested: token reuse, post-hoc `approved`, `decided_by` in the body, and an oversized `review_id`/`persona`.

Tests: `uv run pytest` over `test_artifact_diff, test_demo_mode, test_redact, test_ui_app, test_ui_artifacts, test_ui_critic_gate, test_ui_gates, test_ui_hardening, test_ui_interactions, test_ui_memory, test_ui_reviews, test_ui_todos`: **361 passed in 36.52 s**.

## 3. Threat model (delta from e1)

The e1 model still holds: a loopback console, one operator, and a process running as the operator is out of scope. e2 adds two things. First, **git runs in an agent-writable repository on a GET** (the Artifacts view). Second, **an operator decision now gates a running chain** (`--critic-blocking`).

| Attacker | Goal | Controls that hold | Gaps |
|---|---|---|---|
| **Agent in a run** (or an unpacked project archive that includes `.git/`) writing `.git/config`, `.git/modules/*`, `.git/index` | Run a command later, outside the agent's permission rules and run record, in the console process (with its environment) | argv only; `GIT_*` dropped; `GIT_LITERAL_PATHSPECS=1`; `--no-ext-diff --no-textconv`; `core.fsmonitor=false`; filter override for every superproject `filter.*` (any scope, includes too); `GIT_ATTR_SOURCE` = empty tree; private index copy; 10 s per call, 20 s per request; stdout capped at 32 MiB | Lazy fetch from a promisor remote and the submodule filter drivers still run commands (**V2-01, reproduced**). `.git/index` symlink is copied with no cap (V2-03). Nothing stops agent writes to `.git/` (`PROTECTED_STATE_PATHS` covers only `.open-maestro/`). |
| **Agent approving its own BLOCK gate** | Continue a chain the critic blocked | The gate is answered only via `WebIO.confirm` → `POST /api/interactions/{id}` (session cookie, `token_hex(8)` id); timeout and cancel mean reject/`auto`; `critic.decision` is emitted only by `chain.py:1012` and `gates.py:171`; the scripted runtime's `EventType` Literal excludes `critic.decision` (`extra=forbid`); post-hoc decisions on a `running` record get 409 (`RunNotTerminal`); `decided_by` is set server-side | Whoever holds the session cookie decides, so CS-01 / MAE-179 (cookie sent to other loopback ports) now also covers live gates (V2-06). |
| **Malicious page in the operator's browser** | CSRF on new mutations, reading diffs | Guard unchanged: Host allow-list, Origin on mutations, `SameSite=Strict`, CSP `frame-ancestors 'none'`, 64 KiB body cap (probe 6: all new routes 401/403) | A page on another loopback port is same-site (CS-01). It cannot read responses, but it can fire `GET /api/artifacts` blind, which triggers V2-01 when `.git/config` is already hostile. |
| **Model output / stored reports** | Secrets on screen, XSS, ReDoS | Diff text, reports and decision notes go through `redact_text`; SSE frames through `redact_payload` with a 100-char `input_summary`; React text nodes only (diff lines included); the new regexes are linear (probe 5) | The deny-list of secret file names has gaps that the redactor does not cover (V2-02). |

## 4. Findings

Severity is rated for the v4.2.0 deployment. `file:line` refers to `21186ec`. Story numbers: at `e34e3fd` the CSV runs to MAE-265, and none of MAE-258–265 covers V2-01–V2-03. Proposed new ids are **MAE-266** (V2-01 + V2-03) and **MAE-267** (V2-02), to be filed by the owner.

| ID | Sev | Finding | Location | Source | Exploit sketch | Recommendation | Status / story |
|---|---|---|---|---|---|---|---|
| V2-01 | **Medium** | **The artifact diff's hardened git still runs repo-configured commands (H1 bypass).** Path (a) is **lazy fetch**: in a repo with `extensions.partialClone` and a promisor remote, any read of a missing object fetches it from that remote. That fetch runs `remote.<r>.uploadpack` (and `core.sshCommand`, `credential.helper` for ssh/https remotes). `safe_git` sets neither `GIT_NO_LAZY_FETCH` nor `protocol.allow`. The `rev-parse --verify <git_head>^{commit}` in `resolve_base` reads the run's recorded commit, and `git diff` reads blobs, so both reach it. Path (b) is **submodules**: `_deleted` runs a repo-wide `git diff <base> --` (no pathspec), and for each gitlink git spawns `git status` in the submodule. That child reads the submodule's own `.git/modules/<s>/config` and `info/attributes`, so its `filter.<x>.clean` runs. The filter override lists only the superproject's filter names. `core.fsmonitor=false` does propagate (probe 3: fsmonitor did not fire). A genuine `--filter=blob:none` clone also makes the view-only request fetch over the network with the user's credential helpers. | `milestones/safe_git.py:70-87` (`_GIT_ENV`, `_GIT_ARGV`: no lazy-fetch, protocol or submodule setting), `:233-255` (override from superproject names only), `:284-290` (`commit`); `milestones/artifact_diff.py:322` (`_commit(repo, f"{sha}^{{commit}}")`), `:464-471` (`_deleted`, repo-wide diff), `:441-459` | manual + **probes 1–4** | An agent (or a shipped archive) writes `[extensions] partialClone=origin` and `[remote "origin"] url=file:///x; promisor=true; uploadpack=<cmd>; …`, then rewrites history so the recorded `git_head` is missing, or adds any submodule with a filter. When the operator opens Gates & Review → Artifacts (or a page on another loopback port fires the GET, CS-01), `<cmd>` runs as the operator in the console process. Probe output: `commit(missing) None` / `MARKER CREATED: True`; end to end through `list_artifacts`: `notice: Run 01JRUN… recorded a git_head that is not a commit…` / `MARKER CREATED: True`; submodule: `filter [] EXECUTED: True`. | Add `GIT_NO_LAZY_FETCH=1` to `_GIT_ENV` and `-c protocol.allow=never` plus `-c diff.ignoreSubmodules=all` to `_GIT_ARGV` (or `--ignore-submodules=all` in `DIFF_ARGS`). Probe 4 shows each of the first two alone stops path (a) in a repo that sets no `protocol.*` key. (§8: neither is enough alone. A repo-level `protocol.<name>.allow=always` beats `-c protocol.allow=never`, and `GIT_NO_LAZY_FETCH` exists only in git ≥ 2.44, so the fix also sets an empty `GIT_ALLOW_PROTOCOL`.) Probe 3 shows `diff.ignoreSubmodules=all` stops path (b). Add regression tests next to `test_a_repo_clean_filter_never_runs` (promisor `uploadpack`, submodule filter). Optionally refuse a gitfile `.git` whose gitdir is outside the root (V2-05). | **Open: to file as MAE-266** ("Artifact diff: no lazy fetch, no network protocols, no submodule recursion"); release condition 1 |
| V2-02 | Low | **The secret-file deny-list has gaps that the redactor does not cover.** These are not `excluded` and are served with their secret: `.pgpass` (`db:5432:*:app:Sup3rS3cret`), `.htpasswd` (`$apr1$…`), kubeconfig `client-key-data`, docker `config.json` `"auth"`, PuTTY `*.ppk`. Covered only by the redactor (shown, with the secret replaced): `.git-credentials` (URL creds), `id_ecdsa*`, `id_dsa*` (PEM), `*.tfstate` and service-account JSON (assignment/PEM). Binary keystores (`*.jks`, `*.keystore`) show no text. | `milestones/artifact_diff.py:99-114` (`SECRET_NAME_PATTERNS`), `:202-214` | manual + redactor check | A milestone glob such as `deploy/` or `config/**` puts `deploy/.pgpass` or `kubeconfig` on screen with its content. `milestones.yaml` is protected state, so the operator or the plan sets the glob, not the agent. | Add `.pgpass`, `.htpasswd`, `.git-credentials`, `id_*` (or `id_dsa*`, `id_ecdsa*`), `*.ppk`, `*.jks`, `*.keystore`, `kubeconfig`, `*.kubeconfig`, `.dockercfg`, `*.tfstate*`, `*.tfvars` to the deny-list. Optionally add a redactor rule for `client-key-data:`/`"auth":` values. | **Open: to file as MAE-267** (small) |
| V2-03 | Low | **`.git/index` is copied without a symlink check or size cap.** `open_repo` copies the path `rev-parse --git-path index` returns, using `Path.is_file()` and `shutil.copy2`, both of which follow symlinks. A symlinked or huge index is copied in full into the temp dir. The copy runs in a worker thread that the 20 s `asyncio.timeout` does not stop, so a 504 leaves it copying. There is no disclosure: the copy is private, deleted after use, and git rejects a non-index file. | `milestones/safe_git.py:274-281` | manual (code review; not probed) | An agent writes `ln -sf /path/to/50GB.img .git/index`. Each Artifacts view then copies 50 GB to `$TMPDIR`. | `os.open(real, O_RDONLY\|O_NOFOLLOW)` + `fstat` regular file + a size cap (e.g. 256 MiB), as `_read_untracked` already does. | **Open: MAE-266** (with V2-01) |
| V2-04 | Low | **Review routes echo unbounded input in error bodies.** `GET /api/reviews/{review_id}/{persona}`: `persona` (path) has no length limit, and the 404 body repeats the full `review_id` and `persona`, though only the exception argument is cut to 200. `GET /api/artifacts*` echoes `milestone` (≤256) and `path` (≤1024). Responses are `application/json` with `nosniff` and the SPA renders text, so there is no XSS. This is log and response noise only, bounded by h11's request-line limit. | `ui/routes/reviews.py:66-90`; `ui/routes/artifacts.py:88-90,113-118` | manual + probe 6 | — | `persona: str = Path(..., max_length=64)`, and echo the cut value. | Known: **MAE-262** (Backlog: "404 body should truncate an over-long review_id"); add the `persona` bound to it |
| V2-05 | Info | **`.git` gitfile / `core.worktree` outside the project are followed.** A `.git` file containing `gitdir: /elsewhere` is accepted (probe 2: `git: True`). Config is then read from outside the project, so this is the same trust problem as V2-01, and V2-01's fix closes the execution path. Paths served remain the in-project matched files, read with `O_NOFOLLOW`. | `milestones/safe_git.py:195-202,266-270` | probe 2 | — | Optional: require `rev-parse --absolute-git-dir` to be inside the root, or log a notice when it is not. | — |
| V2-06 | Low | **CS-01's impact grows with live gates.** Cookie bearers decide `--critic-blocking` gates (`POST /api/interactions/{id}` approve). With MAE-179 open, an agent-spawned background listener on another loopback port can make the browser send it `om_session_<P>` (e.g. `open http://127.0.0.1:Q`). It can then replay the cookie with no Origin and approve its own BLOCK gate. Without the cookie this cannot be done (probe 6: 401). | `ui/auth.py:151-153` (unchanged); `turns/blocking.py:74-83`; `ui/webio.py:199` | manual | Needs a process that outlives the agent's step, plus a browser navigation. | Land **MAE-179** (bind the session to the origin with a header). | Open: **MAE-179** (impact note added) |
| V2-07 | Info | **Gate and decision controls verified.** `decided_by` is server-set: `operator` for the console, `auto` for a timeout, cancel or unseeded headless run. A `decided_by` in the body is ignored. Post-hoc words are `acknowledged`/`overridden` only (`approved` → 422 `invalid_decision`). A `running`/`queued` record → 409 (`RunNotTerminal`, `records.py` amend lock). Note is redacted once, before the record, log, bus and response. `WebIO` timeout is 30 min (`INTERACTION_TIMEOUT_SECONDS`) → `None` → reject/`auto` (fail closed). Interaction ids use `secrets.token_hex(8)`. The scripted runtime may emit `chain.critic_gate` but not `critic.decision` (operator-supplied script; replaying `chain.critic_gate` under a hook shifts numbering, documented at `gate_hook.py:80-86`). Critic/step turns send `--disallowedTools Agent,Task`. | `ui/routes/gates.py:108-172`; `turns/blocking.py`; `ui/webio.py:38,199-212`; `runtime/scripted.py:140`; `runtime/claude_cli.py:75-77,396`; `turns/records.py:569-578` | manual + probe 6 + tests | — | `CriticDecisionBody`: `extra="forbid"`, so a client sending `decided_by` learns it is ignored. | — |
| V2-08 | Info | **Guard covers every new route.** `auth.py` is unchanged since v4.1.0, and `GuardMiddleware` wraps all `/api/*`. Probe 6: `POST …/critic-gates/1/decision`, `POST/PUT /api/todos`, `POST /api/memory/remember` → 401 without a cookie, 403 with a foreign Origin, 403 with a foreign Host. `GET /api/artifacts`, `/api/reviews`, `/api/gates/docs` → 401 / 403 (Host). `POST /api/auth` → 204 with `HttpOnly; Path=/; SameSite=strict`; second use of the token → 401. | `ui/app.py:205-208`; `ui/auth.py:155-175` | probe 6 | — | — | — |
| V2-09 | Info | **Reviews listing containment holds.** `review_id` must fully match `(?P<stem>[^/\\\x00]{1,100})-[0-9a-f]{16}`, so it is a single path segment and never `..`. `persona` must be one of `THRESHOLDS`. The report path is `resolve()`d and must be `is_relative_to(.open-maestro/reviews)`. A symlinked report or review dir is refused. Text is redacted and cut at `REPORT_MAX_BYTES`. `resolve_doc` refuses absolute paths, `..`, NUL and symlink escapes. Residual: resolve-then-`read_text` is a TOCTOU (no `O_NOFOLLOW`, unlike the artifact diff), and a symlinked `.open-maestro/` is still followed (e0 L-04). | `review/listing.py:85-87,110-140,316-361` | manual + tests | Agent race only; output is redacted. | Read with `O_NOFOLLOW` + `fstat`, as `_read_untracked` does. | — |
| V2-10 | Info | **Redactor: the new patterns are linear.** 18 adversarial 1 MB inputs, uncapped (`max_bytes=None`, the artifact-diff path): worst 105.2 ms (`a://b:` + `c:`×N, no `@`). AWS-secret lookaheads are bounded at 40 chars, and URL schemes start only at a word start. Capped path: ≤ 90.6 ms. Raw output is in §5. | `events/redact.py:86-104` | probe 5 | — | — | — |
| V2-11 | Info | **Demo baseline isolation holds.** `base_env()` (no `GIT_*`), `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `XDG_CONFIG_HOME` = empty temp dir, `--template=<empty>`, `core.hooksPath=/dev/null`, `commit.gpgsign=false`, `core.excludesFile`/`attributesFile=/dev/null`, `--no-verify`, 30 s timeout, `.git` removed on failure. The base dir comes from `mkdtemp` (0700) and is removed on exit. `shutil.copytree(FIXTURE_DIR, root)` follows symlinks (default `symlinks=False`), but the packaged fixture contains none (`find -type l`: empty). | `ui/demo/__init__.py:215-268,282,325` | manual + tests | — | Optional: `copytree(..., symlinks=True)` as defense in depth. | — |
| V2-12 | Info | **SSE / events.** `critic.decision`, `chain.critic_gate` and `interaction.requested` (`critic.gate`, whose message names files and agent) are bus events and go through `sse.frame` → `redact_payload`. `_summarise_tools` (100-char redacted `input_summary`) is unchanged. Run records redact on write (`records.py:327`) and flush gates during the pause (`_flush_gates`). Decision notes are pre-redacted. | `ui/sse.py:60-82` (unchanged); `turns/records.py:327,583-600` | manual | — | — | — |
| V2-13 | Info | **Scanner hits: all false positives or known.** bandit `-ll` (7): B608 ×3 `interactive.py:192-196` (help text, FP); B324 ×2 `basic_memory_client.py:135,310` (e0 L-08; line numbers moved); B310 `openai_sdk.py:232` (e0 FP); B104 `ui/data_handling.py:29` (a set of local host names compared against a parsed URL, not a bind; FP, file from #75, pre-v4.1.0). semgrep (5): sha1 ×2 (L-08); `python-logger-credential-disclosure` ×3: `merven_sync.py:327` (e0 **L-09**, still logs the full token), `supabase_publisher.py:85` (logs the project path, FP), `:179` (`token[:8]`, FP). | — | tools | — | L-09: log `token_or_id[:8]…`. | e0 L-08/L-09 unchanged |

### Severity summary

| Severity | Count | Open (story) |
|---|---|---|
| Critical | 0 | — |
| High | 0 new | carried: e0 S-01 → **MAE-166** (Backlog) |
| Medium | 1 | V2-01 (MAE-266 to file; release condition) |
| Low | 4 | V2-02 (MAE-267 to file), V2-03 (MAE-266), V2-04 (**MAE-262**), V2-06 (**MAE-179**) |
| Info | 8 | V2-05, V2-07 … V2-13 |

## 5. Tool results (raw)

**bandit**: the brief's form, which failed:

```
$ uv run --all-extras bandit -q -r src -ll
Uninstalled 5 packages in 131ms
Installed 5 packages in 50ms
error: Failed to spawn: `bandit`
  Caused by: No such file or directory (os error 2)
exit=2
```

Re-run with `uv run --with bandit bandit -q -r src -ll` (exit 1 = issues found); issue headers and totals:

```
>> Issue: [B608:hardcoded_sql_expressions] ... Severity: Medium   Confidence: Low   Location: src/open_maestro/interactive.py:192:8
>> Issue: [B608:hardcoded_sql_expressions] ... Severity: Medium   Confidence: Low   Location: src/open_maestro/interactive.py:195:10
>> Issue: [B608:hardcoded_sql_expressions] ... Severity: Medium   Confidence: Low   Location: src/open_maestro/interactive.py:196:10
>> Issue: [B324:hashlib] Use of weak SHA1 hash for security. ... Severity: High   Confidence: High   Location: src/open_maestro/memory/basic_memory_client.py:135:29
>> Issue: [B324:hashlib] Use of weak SHA1 hash for security. ... Severity: High   Confidence: High   Location: src/open_maestro/memory/basic_memory_client.py:310:17
>> Issue: [B310:blacklist] Audit url open for permitted schemes. ... Severity: Medium   Confidence: High   Location: src/open_maestro/runtime/openai_sdk.py:232:13
>> Issue: [B104:hardcoded_bind_all_interfaces] ... Severity: Medium   Confidence: Medium   Location: src/open_maestro/ui/data_handling.py:29:59
Code scanned:
	Total lines of code: 37354
	Total lines skipped (#nosec): 0
Run metrics:
	Total issues (by severity):
		Undefined: 0
		Low: 65
		Medium: 5
		High: 2
```

No hit is in a file new in v4.2.0 (`safe_git.py`, `artifact_diff.py` and the new routes have no Medium+ hits). Totals at e1 were 56 (High 2, Medium 4, Low 50) over 27,111 LOC; now 72 (High 2, Medium 5, Low 65) over 37,354 LOC.

**pip-audit**: `uv export --frozen --all-extras --format requirements-txt --no-hashes > reqs.txt; uv run --with pip-audit pip-audit -r reqs.txt --no-deps --disable-pip`:

```
WARNING:pip_audit._cli:--no-deps is supported, but users are encouraged to fully hash their pinned dependencies
WARNING:pip_audit._cli:Consider using a tool like `pip-compile`: https://pip-tools.readthedocs.io/en/latest/#using-hashes
No known vulnerabilities found
Name Skip Reason
---- -----------------------------------------------------
-e - could not deduce package version from URL requirement
exit=0
```

Re-run (#573), `-f json`: `deps 58 audited 57 vulns 0`. Pins: `certifi==2026.11.20`, `pyjwt==2.15.1`, `mcp==1.30.0`, `httpx2==2.12.0`, `fastapi==0.165.0`, `starlette==1.6.0`, `uvicorn==0.52.3`, `sse-starlette==2.4.1`, `h11==0.16.0`.

**npm audit**: `cd ui && npm audit --omit=dev --json` (exit 0); `npm audit --json | jq '.metadata.vulnerabilities'` gives the same block (exit 0):

```json
{
  "auditReportVersion": 2,
  "vulnerabilities": {},
  "metadata": {
    "vulnerabilities": { "info": 0, "low": 0, "moderate": 0, "high": 0, "critical": 0, "total": 0 },
    "dependencies": { "prod": 15, "dev": 274, "optional": 29, "peer": 0, "peerOptional": 0, "total": 288 }
  }
}
```

**semgrep 1.188.0**: `--config p/python --config p/typescript --config p/secrets src ui/src --json -o semgrep.json`:

```
✅ Scan completed successfully.
 • Findings: 5 (5 blocking)
 • Rules run: 262
 • Targets scanned: 324
 • Parsed lines: ~100.0%
 • Scan skipped:
   ◦ Files matching .semgrepignore patterns: 9
 • Scan was limited to files tracked by git
Ran 262 rules on 324 files: 5 findings.
exit=0

WARNING insecure-hash-algorithm-sha1 src/open_maestro/memory/basic_memory_client.py 135
WARNING insecure-hash-algorithm-sha1 src/open_maestro/memory/basic_memory_client.py 310
WARNING python-logger-credential-disclosure src/open_maestro/milestones/merven_sync.py 327
WARNING python-logger-credential-disclosure src/open_maestro/milestones/supabase_publisher.py 85
WARNING python-logger-credential-disclosure src/open_maestro/milestones/supabase_publisher.py 179
```

`p/secrets`: 0 findings.

**Secrets in history since v4.1.0**:

```
$ git log -p 64c8d23..21186ec | grep -nE 'AKIA[0-9A-Z]{16}|sk_live_|ghp_[A-Za-z0-9]{36}|-----BEGIN (RSA|OPENSSH|EC) PRIVATE' | head
6717: PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA7\n-----END RSA PRIVATE KEY-----"
6720:@@ -57,6 +63,27 @@ PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA7\n-----END RSA PRIVATE
```

Both lines are an **unchanged context line** and a hunk header in `tests/test_redact.py`. The value is a 17-character truncated fake from MAE-167 (#42, `4f0109e`), before this range. `git log -G'BEGIN RSA PRIVATE' 64c8d23..21186ec` (added or removed lines only) returns nothing. The fakes added in this range are assembled at run time (`"sk_" + "live_" + …`, `"wJalrXUtnFEMI/K7MDENG/" + "bPxRfiCYEXAMPLEKEY"`), so the patterns do not match them. **No real secret.**

**Probes 1–4** (git hardening):

```
$ uv run python probes/lazyfetch.py …                # promisor remote, uploadpack = touch <marker>
in_work_tree True
commit(missing) None
MARKER CREATED: True
$ … GIT_NO_LAZY_FETCH=1        -> MARKER CREATED: False
$ … GIT_PROTOCOL_FROM_USER=0   -> MARKER CREATED: False
$ … -c protocol.allow=never    -> MARKER CREATED: False
$ uv run python probes/lazyfetch_e2e.py …            # list_artifacts, legit record, commit object removed
Artifact diff: run 01JRUN0000000000000000000A has an unusable git_head; using HEAD
base: kind='head' ref='56604da8…' | notice: Run 01JRUN0000000000000000000A recorded a git_head that is not a commit of this repository; showing changes since HEAD.
MARKER CREATED: True
$ uv run python probes/vectors.py …                  # list_artifacts + milestone_diff per vector
pager/ext-diff/diff.x.command/textconv: False
filter via include.path: False
post-index-change hook: False
fsmonitor via includeIf: False
submodule filter/fsmonitor (repo-wide _deleted diff): True
.git file -> outside gitdir (git still used?): True
$ uv run python probes/submodule.py … filter|fsmonitor [diff.ignoreSubmodules=all]
filter [] EXECUTED: True …/ext.sh
filter ['diff.ignoreSubmodules=all'] EXECUTED: False
fsmonitor [] EXECUTED: False
fsmonitor ['diff.ignoreSubmodules=all'] EXECUTED: False
```

Pathspec magic (`:(glob)`, `:/`, `:!`) was checked by code review only, not probed. `GIT_LITERAL_PATHSPECS=1` is set for every call, every pathspec follows `--`, and `path` from the query is an allow-list lookup (`path not in matched` → 404). `core.sshCommand` and `credential.helper` are reached only through the fetch in V2-01. The other keys in the brief (`gpg.program`, `merge.*.driver`, `uploadpack.*` server side) are not used by `rev-parse`, `ls-files`, `diff` or `config --get-regexp`.

**Probe 5** (ReDoS, 1 MB each; `redact_text(max_bytes=None)` / default cap):

```
     88.2 ms  (capped    0.6 ms)  aws: base64 run (no boundary)
     73.8 ms  (capped    0.4 ms)  aws: 39-char groups split by '='
     75.1 ms  (capped    0.4 ms)  aws: 41-char groups split by space
     75.7 ms  (capped    0.4 ms)  url: scheme+user, no ':'
    105.2 ms  (capped    0.6 ms)  url: one scheme, password run, no '@'
     98.8 ms  (capped    0.6 ms)  url: repeated 'x://u:' no '@'
    103.1 ms  (capped    0.6 ms)  url: '-a://' runs
     92.4 ms  (capped    0.5 ms)  url: scheme chars only
     81.2 ms  (capped    0.5 ms)  stripe: sk_live_ prefixes
     83.4 ms  (capped    0.5 ms)  stripe: rk_test_ + 15 chars
      7.6 ms  (capped   19.1 ms)  assign: secret_access_key=
     59.1 ms  (capped    1.0 ms)  assign: secret-access-key: '
     88.5 ms  (capped    0.5 ms)  assign: token token token
     98.8 ms  (capped    0.5 ms)  bearer: 'Bearer ' repeated
     39.2 ms  (capped   90.6 ms)  bearer: Bearer + long token
      7.6 ms  (capped   17.3 ms)  pem: BEGIN headers, no END
     99.3 ms  (capped    0.6 ms)  pem: BEGIN + [A-Z ]* no PRIVATE
      2.5 ms  (capped    5.9 ms)  cookie: 'cookie:' repeated
SLOW (>2s): none
```

**Probe 6** (guard, real app over ASGI):

```
POST /api/runs/01JX/critic-gates/1/decision        no-cookie=401 evil-origin=403 evil-host=403
PUT  /api/todos                                    no-cookie=401 evil-origin=403 evil-host=403
POST /api/todos                                    no-cookie=401 evil-origin=403 evil-host=403
POST /api/memory/remember                          no-cookie=401 evil-origin=403 evil-host=403
GET  /api/artifacts?milestone=a/b                  no-cookie=401 evil-origin=401 evil-host=403
GET  /api/reviews                                  no-cookie=401 evil-origin=401 evil-host=403
GET  /api/gates/docs                               no-cookie=401 evil-origin=401 evil-host=403
auth 204 set-cookie: [[' HttpOnly', ' Path=/', ' SameSite=strict']]
token reuse -> 401
decision 'approved' post-hoc -> 422 invalid_decision
decided_by in body -> 404 {'error': 'unknown_run', 'detail': "No run '01JX'."}
```

### Scanner summary

| Tool | Scope | Result | Change since e1 (2026-12-01) |
|---|---|---|---|
| bandit 1.9.4 `-ll` | `src/` (37,354 LOC) | 7 Medium+ (High 2, Medium 5); all FP or known (V2-13) | +1 Medium (B104 `data_handling.py`, FP) |
| semgrep 1.188.0 `p/python`, `p/typescript`, `p/secrets` | `src`, `ui/src` (324 files) | 5 WARNING; 0 secrets | same rules as e0/e1 hits |
| pip-audit 2.10.1 | 57 of 58 pins | **0** (re-run confirmed) | −25 (deps bumped in #68) |
| npm audit (npm 11.17.0) | `--omit=dev` (15 prod) and all (288) | **0** at every level | unchanged |
| git history grep | `64c8d23..21186ec` | 1 hit = an unchanged fake in a context line; 0 real | — |
| gitleaks / detect-secrets | — | **Not run** (not installed) | — |
| SBOM | — | **Not refreshed**: dependency files unchanged since v4.1.0 | — |

As in e0 and e1, no scanner found the Medium; the probes did.

## 6. Status of previously open items

| Item | Source | Status at `21186ec` | Evidence |
|---|---|---|---|
| **MAE-166**: rotate the dashboard API key in public history (e0 S-01, **High**) | e0 | **Open: Backlog**, owned by the user (Merven receiver). Not fixed here. Nothing in the repository shows a rotation, and the receiver can't be checked from here. Releases v3.9.0–v4.1.0 shipped with it open. | CSV `Backlog`; `git log 7dd02d5..21186ec` has no MAE-166 commit; `docs/DASHBOARD.md:180,203` show only the placeholder `your-secret-key`. |
| MAE-169: dashboard receiver refuses an unauthenticated public bind (e0 S-06) | e0 | Open: Backlog | CSV |
| MAE-170: dependency upgrades + pip-audit in CI (e0 S-07, CS-07) | e0/e1 | **Partly done**: deps bumped (`ce9f506`, #68; pip-audit now 0). Still open: no audit job in CI, and 10 `uses:` entries in `ci.yml` are still mutable tags (`actions/checkout@v4`, `astral-sh/setup-uv@v5`, `actions/setup-node@v4`, `actions/upload-artifact@v4`, `actions/download-artifact@v4`). | `.github/workflows/ci.yml:22-105`; CSV `Backlog` |
| MAE-172 / MAE-173: verify a reused console; redact the token in spawn errors (CS-03, CS-11) | e1 | Open: Backlog | CSV |
| **MAE-179**: bind the session to its port (CS-01, Medium) | e1 | **Open: Backlog**. e1 asked for it before the e1 release, and it is still not landed (no session header in `auth.py` / `api/client.ts`). Impact grows in v4.2.0 (V2-06), and it also widens V2-01's trigger. | `grep X-Maestro` gives nothing; CSV |
| MAE-180: launch token in argv on Linux (CS-02, Medium) | e1 | Open: Backlog | CSV |
| CS-08: Inbox prompt-injection surface | e1 | Documented, unchanged | — |
| e0 L-04: symlinked `.open-maestro/` followed | e0 | Unchanged (also V2-09) | — |
| e0 L-08 (SHA1 naming), L-09 (full token logged at `merven_sync.py:327`) | e0 | Unchanged | V2-13 |
| MAE-262: `/api/reviews` 404 body should truncate an over-long review_id | e2 QA (#104) | Open: Backlog; V2-04 adds the unbounded `persona` path param | CSV at `e34e3fd` |

## 7. Go / no-go

- **v4.2.0 release: GO WITH CONDITIONS.**
  1. **V2-01** is fixed before tagging (`GIT_NO_LAZY_FETCH=1`, `-c protocol.allow=never`, `-c diff.ignoreSubmodules=all` in `safe_git`, plus two regression tests; V2-03 fits in the same change), or the owner accepts it in writing for this release. It contradicts the invariant the module states ("a view-only request must run no repo-configured command"), it fires on a GET, and with CS-01 open a page on another loopback port can trigger it.
  2. **MAE-166**: the owner (the user) confirms the dashboard key was rotated, or accepts the risk again for v4.2.0. Not fixed by this scan.
- **Recommended, not blocking:** V2-02 (deny-list additions), MAE-179 (now also covers live gate approval), and the rest of MAE-170 (CI audit job, SHA-pinned actions).
- **No new dependencies**, both SCA runs are clean, and no secrets were added to history.

## 8. Remediation

Branch `fix/sec-v4.2.0-git-lazy-fetch-submodules`, based on `main` at `9ed08d3` (#105). One commit per finding. Every new test failed before its fix and passes after it. Release condition 1 (V2-01) is met by this PR **with the verification fix pass** (below): the first V2-01 commit alone was bypassable by a repo-level `protocol.file.allow=always` on git before 2.44, where `GIT_NO_LAZY_FETCH` does not exist. With the empty `GIT_ALLOW_PROTOCOL` it holds on any git that honours that variable (added in git 2.6.1, 2015, for CVE-2015-7545), whether or not it knows `GIT_NO_LAZY_FETCH`. Stories: **MAE-266** (V2-01 + V2-03) and **MAE-267** (V2-02) are filed `In Progress`; MAE-262 moves to `In Progress` because V2-04 covers all of its acceptance criteria. The PM sets all three to `Done` on merge.

| Finding | Commit | Change | Tests (`tests/…`) |
|---|---|---|---|
| **V2-01** (Medium) | `96b793f`, verification fix pass | `safe_git`: `GIT_NO_LAZY_FETCH=1` and an empty `GIT_ALLOW_PROTOCOL` in `_GIT_ENV`; `-c protocol.allow=never` and `-c diff.ignoreSubmodules=all` in `_GIT_ARGV`; `--ignore-submodules=all` in `DIFF_ARGS`, which every `git diff` uses, including `_deleted`'s repo-wide `git diff <base> --`. The module invariant now reads "run no repo-configured command, reach no network and write nothing". Three no-fetch layers, each enough on its own. `GIT_ALLOW_PROTOCOL=` (empty) allows no transport and overrides every `protocol.*` config, including a repo-level `protocol.file.allow=always`, which defeats `-c protocol.allow=never`, and an `ext::` remote reached through `url.<base>.insteadOf`. `GIT_NO_LAZY_FETCH` skips the fetch only on git ≥ 2.44. `-c protocol.allow=never` covers a repo that sets no `protocol.*` key. | `test_artifact_diff.py::test_a_promisor_remote_is_never_fetched`, `::test_each_no_fetch_layer_alone_stops_a_lazy_fetch_of_a_base_blob[allow-protocol-env]`, `[allow-protocol-env-ext-insteadof]`, `[no-lazy-fetch-env]` (skipped before git 2.44), `[protocol-allow-never]` (missing base blob, so `git diff` triggers the fetch; each case drops the other two layers), `::test_a_submodule_filter_never_runs[None]`, `[none]` |
| **V2-03** (Low) | `3272e6b`, verification fix pass | New `safe_git.copy_index`: `os.open(O_RDONLY\|O_NOFOLLOW\|O_NONBLOCK)`, an `fstat` regular-file check on the raw descriptor before `fdopen` (the descriptor is closed on every refusal; a mode-000 index is refused too), `INDEX_MAX_BYTES` = 256 MiB, and a copy of at most the size `fstat` reported (times kept for X-10). Otherwise it raises `IndexRefused`. `open_repo` now asks for a **relative** `--git-path index`, because `--path-format=absolute` resolves a symlinked index to its target and `O_NOFOLLOW` would never see the link. `artifact_diff` answers a refused index with `git: false` and `NOTICE_INDEX_REFUSED`, never a 500 and never a diff against an empty index. Linked worktrees, whose index path is absolute, are still copied. | `test_artifact_diff.py::test_a_symlinked_or_oversized_index_is_a_notice[symlink]`, `[oversized]` (a 300 MiB sparse index, so nothing is written), `[directory]`, `[unreadable]` (mode 000; skipped as root); `::test_a_refused_index_leaks_no_file_descriptor` (50 views of a directory index, open-fd count unchanged) |
| **V2-02** (Low) | `9faaf5e` | `SECRET_NAME_PATTERNS` += `.pgpass`, `.htpasswd`, `.git-credentials`, `id_dsa*`, `id_ecdsa*`, `*.ppk`, `*.jks`, `*.keystore`, `kubeconfig`, `*.kubeconfig`, `.dockercfg`, `*.tfstate*`, `*.tfvars`. New `SECRET_PATH_PATTERNS = ("*/.docker/config.json",)` so that `config.json` is excluded only under a `.docker/` dir. The redactor (`events/redact.py`, 8 lines added) blanks `client-key-data:` values (YAML or JSON) and docker `"auth": "<base64>"` values of at least 8 base64 characters (so `"auth": "basic"` stays), and keeps `client-certificate-data`. | `test_artifact_diff.py::test_is_secret_name` (+20 cases), `::test_more_secret_named_files_are_excluded_never_read` (15 files, tracked and untracked; a `_read_untracked` spy shows none is read); `test_redact.py::test_secret_shapes_are_redacted` (+4), `::test_ordinary_text_is_unchanged` (+2), `::test_pathological_inputs_fast` (+2 inputs × capped/uncapped) |
| **V2-04** (Low) | `76e98e0` | `GET /api/reviews/{review_id}/{persona}`: `persona = Path(..., max_length=64)` (422 `invalid_request`, which echoes no input). An id over `REVIEW_ID_MAX` is echoed cut to 100 chars plus "…"; an id within the limit is echoed in full (MAE-262's criteria). Contract: `openapi.json` gains `maxLength: 64` on `persona` and the new route description; `schema.d.ts` changes only in that JSDoc text, and no type changes. | `test_ui_reviews.py::test_review_report_bounds_what_a_404_echoes` |
| V2-05 (Info) | not changed | Refusing a git dir outside the project would also refuse every linked `git worktree` (its git dir is `<main>/.git/worktrees/<id>`) and every project checked out as a submodule. An agent can fake either layout, so the check cannot tell them apart. V2-01 already closes the execution path this finding leads to. Carried as Info. | — |

**Found while fixing V2-01.** `-c diff.ignoreSubmodules=all` alone, the remedy this report proposed, is **not** enough. A `submodule.<name>.ignore = none` in the work tree's `.gitmodules`, which is agent-writable, overrides the config value but not the `--ignore-submodules` flag. Measured with the submodule filter in `.git/modules/<s>/config` + `info/attributes`: config only, with `.gitmodules` `ignore = none` → `EXECUTED: True`; with the flag → `False`. The `[none]` test case pins this: it fails when the flag is removed from `DIFF_ARGS`. A `.gitattributes` inside the submodule's work tree was already harmless, because the child `git status` inherits `GIT_ATTR_SOURCE` (the empty tree). Only the submodule's `info/attributes` reached the filter.

**Probes after the fix** (`uv run --all-extras python probes/<probe> <dir>`, probes unchanged):

```
lazyfetch.py       commit(missing) None / MARKER CREATED: False
lazyfetch_e2e.py   notice: Run 01JRUN0000000000000000000A recorded a git_head that is not a commit … / MARKER CREATED: False
vectors.py         pager/ext-diff/diff.x.command/textconv: False
                   filter via include.path: False
                   post-index-change hook: False
                   fsmonitor via includeIf: False
                   submodule filter/fsmonitor (repo-wide _deleted diff): False
                   .git file -> outside gitdir (git still used?): True   (V2-05, not changed; not an execution)
submodule.py       filter [] EXECUTED: False
                   fsmonitor [] EXECUTED: False
```

**ReDoS** (`probes/redos.py`, unchanged, after the V2-02 redactor rule): the worst case is 118.8 ms uncapped (`url: one scheme, password run, no '@'`) and 93.3 ms capped, `SLOW (>2s): none`. Nine more adversarial 1 MB inputs aimed at the new rule (`client-key-data` runs with and without `:`, the quoted name, `"auth": "` runs, a 1 MB base64 value): the worst is 108.8 ms uncapped and 110.4 ms capped, none over 200 ms.

**Gates:** `ruff check .` gave "All checks passed!" and `ruff format --check .` gave "285 files already formatted". `uv run --all-extras pytest -q` gave **2886 passed, 1 skipped**. `npm run typecheck` was clean, and `npx vitest run` gave 31 files and 311 tests passed. After `scripts/dump_openapi.py` and `npm run gen:api`, `git status --short` lists no contract file (the V2-04 commit includes the regenerated `openapi.json`/`schema.d.ts`).

**Verification fix pass** (PR #106 review, 2026-12-03). Probes from the review (`verify-106/`), before → after:

```
lazy_bypass.py   file+fileallow+noenv               MARKER CREATED: True  -> False
                 path+fileallow+noenv               MARKER CREATED: True  -> False
                 ext+extallow+noenv                 MARKER CREATED: True  -> False
                 file+insteadof+fileallow+noenv     MARKER CREATED: True  -> False
                 (all 13 variants after the fix: MARKER CREATED: False)
index_probe.py   index is a directory   EXC GitFailed: cannot copy the git index: Is a directory -> git=False refused=True
                 index mode 000         EXC GitFailed: cannot copy the git index: Permission denied -> git=False refused=True
fdleak_e2e.py    fds before 7 after 300 views: 307 -> 7
```

`noenv` drops `GIT_NO_LAZY_FETCH` (what git before 2.44 does); `fileallow`/`extallow` add a repo-level `protocol.<name>.allow = always`. Found and filed, not fixed here: **MAE-268** (a deleted base object makes a modified artifact read `unchanged` with no notice, `hide_change.py`), **MAE-269** (more secret-file names), **MAE-270** (the static catch-all 404 echoes the whole request path).

**Carried, not fixed here:** **MAE-166** (e0 S-01, High: rotate the dashboard key in public history; owner action, release condition 2); **MAE-179** (CS-01 / V2-06: bind the session to its port); **MAE-170** (the rest: a pip-audit job in CI and SHA-pinned actions). Also unchanged: V2-09 (TOCTOU in the review report read), e0 L-04, L-08 and L-09.
