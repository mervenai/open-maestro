# MAE-161: live review of the critic-blocking spec

- **Date:** 2026-12-02
- **Story:** MAE-161 (DN-e2-12): a live `maestro --review` PASS on `docs/spec-critic-blocking.md` is the evidence that the review gate works on real content.
- **Base commit:** `main` at `5d44ff0` (after MAE-158 #80 and MAE-243 #84). Reviewed spec commits: run 1 on `e4bb967` (spec v0.2.1), run 2 on `b8443ce` (spec v0.2.2), both on branch `docs/MAE-161-live-review`.
- **Command:** `uv run maestro --review docs/spec-critic-blocking.md`, run from the worktree root after `uv sync --all-extras`. No env overrides; `--review` always uses profile `deep-review` (blind-reader, fidelity, quote-context).
- **Runtime and model:** `--review` takes no pin. `_run_review_command` calls `deep_review(doc, project_path=cwd)` with `pin=None`, and the global `--runtime`/`--model` flags are not forwarded. So the capability router seated the personas, the same way in both runs: blind-reader on `kimi-cli` / `kimi-code/k3`, fidelity on `openai-sdk` / `deepseek-flash`. A dry seating check before run 1 predicted these seats.
- **Cost:** Claude **$0.00**: no persona ran on a Claude runtime, and there is no `~/.claude/projects/*maestro-review-ovlnutpx*` or `*g4ddwew4*` session log. Kimi and DeepSeek spend was **not observed**: `--review` writes no run record and logs no usage.
- **Verdict:** **FAIL** on both runs (the brief allowed one re-run). Run 3 (pinned claude-cli / Haiku, §6) also FAILed, on a persona-runtime defect rather than on spec content. Run 4 (same pin, after MAE-249, §7) FAILed on blind-reader `blocking=2` (spec content); fidelity did not run because the Claude account hit its session limit. Every gating finding is spec content, none is a persona or gate defect (§4). **Run 5** (spec v0.2.4, same pin, §8) **PASSed** on 2026-12-03, ledger `5a0160e39ab8262d`: **MAE-161 is MET**.

## 1. Results per persona

Thresholds (`review/gate.py::THRESHOLDS`): blind-reader `correct == 10`, `blocking == 0`; fidelity `blockers == 0`, `contradictions == 0`, `weakened == 0`.

| Run | Ledger (`.open-maestro/gates/<id>.json`) | Persona | Seat | RESULT line (verbatim, as written in the report) | Gate |
|---|---|---|---|---|---|
| 1 (v0.2.1) | `597c55dc7f159272` | blind-reader | kimi-cli / kimi-code/k3 | `RESULT correct=10/10 reconciles=1 confusions=6 blocking=2` | FAIL (blocking=2) |
| 1 | `597c55dc7f159272` | fidelity | openai-sdk / deepseek-flash | `RESULT blockers=0 should_fix=2 contradictions=1 weakened=0` | FAIL (contradictions=1) |
| 1 | `597c55dc7f159272` | quote-context | — | — | skipped: `no companion document` |
| 2 (v0.2.2) | `1c5129cb87ca2f42` | blind-reader | kimi-cli / kimi-code/k3 | `RESULT correct=9/10 reconciles=1 confusions=6 blocking=1` | FAIL (correct=9, blocking=1) |
| 2 | `1c5129cb87ca2f42` | fidelity | openai-sdk / deepseek-flash | `RESULT blockers=0 should_fix=4 contradictions=1 weakened=0` | FAIL (contradictions=1) |
| 2 | `1c5129cb87ca2f42` | quote-context | — | — | skipped: `no companion document` |

Both runs exited 1 with `Gate: FAIL (profile deep-review)`. Wall time: 7 min 42 s (run 1) and 5 min 54 s (run 2).

**MAE-243 tolerance was not needed.** All four RESULT lines are plain `RESULT ...` lines at the start of a line, with no bold or code formatting. The ledger counts match them exactly.

## 2. Staging and the no-state-read check (MAE-158)

- Both runs staged the project: `INFO: staged 780 files (11923013 bytes, git) for review at /var/folders/.../T/maestro-review-ovlnutpx` (run 1) and `... 11924270 bytes ... maestro-review-g4ddwew4` (run 2).
- Run 1's fidelity report confirms the staged root has no `.git`: "`.git/HEAD` does not exist in the clone, so commit identity ... cannot be checked".
- None of the four persona reports contains the string `.open-maestro` (`/usr/bin/grep -c` → 0 in each). Neither run's stdout or stderr contains `permission_denials`, `denied` or a permission error. No persona tried to read the gate state, and none was refused.
- `git status` showed nothing under `.open-maestro/` after either run (it ignores itself). This PR commits nothing from it.

## 3. Findings that gate

### Run 1 (v0.2.1)

| # | Persona | Finding (verbatim excerpt) | Class |
|---|---|---|---|
| 1-a | blind-reader, BLOCKING | "Cited commit disagreement: 'every `path:line` below was checked against `main` at **`5d44ff0`**' (line 6) vs '**Changed since v0.1:** re-cited on `db536e3` (after #81)' (line 17)." | (a) spec wording. The pre-step re-cite left status item 5 stale. |
| 1-b | blind-reader, BLOCKING | "`decided_by` mapping conflict: §4.2 step 6 says ... `False` = reject (`operator`) ... but R2 says 'on `HeadlessIO` with no seeded `critic.gate` answer the hook records `decided_by: auto`'." | (a) spec wording |
| 1-c | fidelity, contradiction | "§5.2 R3 gate numbering can repeat inside one run ... `TurnService._run` ... calls `self.renderer.execute(handle_with(prompt, None), ...)` — i.e. a second `pm.handle` call inside the same run/recorder." | (a) spec defect, confirmed in code (`turns/service.py:584-600`): a counter reset per `handle` call breaks "`n` equals the recorder's numbering". |

**Fixed in v0.2.2** (`b8443ce`), then re-run once. R3 now keys the counter on the bound run id, which `TurnService.run` holds for the whole run (`turns/service.py:257`), so it restarts per run, keeping R3's accepted "run level" intent. §4.2 step 6 names the unseeded-`HeadlessIO` exception. Status item 5 names the v0.2.1 re-cite. Fidelity's should-fix on OQ-e1-9 was also addressed: the row now states that `docs/build-plan-e2-gates-review.md` §8 re-targeted it from B9 to B1.4. The citation verifier reports 0 mismatches.

### Run 2 (v0.2.2)

| # | Persona | Finding (verbatim excerpt) | Class |
|---|---|---|---|
| 2-a | blind-reader, BLOCKING | "Gate-counter scope contradicts itself across the change-history table. v0.2 row: '... the gate counter lives on `ProjectManager` **per `handle` call**'. But v0.2.2 row: '... restarts per run, not per `handle` call' ... The v0.2 row is never marked superseded inline." | (a) spec wording, introduced by the v0.2.2 fix |
| 2-b | blind-reader, correct=9/10 | Answer 4, "What changed since the previous round — Had to reconcile. Confidence: medium.": the status block says "Changed since v0.1", but two point releases have landed since. | (a) spec wording, a side effect of the v0.2.1/v0.2.2 rows |
| 2-c | fidelity, contradiction | "the live card and title count are B2.3, but §8's qa-003 acceptance and OQ-e1-9's mitigation are due at B1.4 ... the B1.4-only world has no card UI and no title count, so neither the qa-003 script nor OQ-e1-9's mitigation can be executed as written." | (a) spec slicing/wording. The text predates this branch; run 1 did not flag it. |

Run 2's should-fix items, which do not gate:

- "the one-shot CLI *does* bind a run id" (`cli.py:1055`, `with bound_run_id(rid), lock, recorder:`). This is true, and it was introduced by the v0.2.2 R3 wording: "with no bound run, as in the one-shot CLI".
- §4.2 step 10 tags the prompt-history/milestone skip **[built]**, but `service.py:654` has no reject guard. It should be **[planned: B1.4]**.
- §7 justifies the goldens' byte-identity by `--no-chain`, yet B1.2's additive events land in that configuration (`pm.py:952-975`).
- Nits: the v0.2 history row is not marked superseded; the last-step override is tagged B1.4 where §5.3 says B1.3; `pm.py :953-975` / `:978-993` and `chain.py :375-377` are one line off.

### Next round (not done here: the re-run budget is spent)

The spec stays exactly as run 2 reviewed it (`b8443ce`, ledger `1c5129cb87ca2f42`). A third round should:

1. Mark the §10 v0.2 row "(R3 counter superseded by 0.2.2)" (2-a), and make status item 5 "Changed since v0.2" (or the previous round) instead of "since v0.1" (2-b).
2. Re-scope §8's qa-003 observation and OQ-e1-9's "the card states the deadline" to B2.3, or move the card and title count into B1.4 (2-c, a slicing decision for the PM).
3. Drop "as in the one-shot CLI" from R3 (the CLI binds a run id at `cli.py:1055`, so it restarts per CLI run). Re-tag §4.2 step 10 **[planned: B1.4]**. Re-argue §7's golden safety. Fix the three off-by-one ranges.

## 4. Persona and gate behaviour

No persona or gate defect affected a verdict. Both personas produced well-formed RESULT lines, their counts match the ledger, quote-context was skipped with the documented reason, and fidelity independently checked about 50 cites against the staged code.

One reporting defect that does not gate: in the review register, `admission_summary` (`review/blueprint.py:305-326`) counts findings only on lines that start `N.` or `N)`. Run 2's fidelity report used `### 1. should-fix ...` headings, so the register printed `findings: 0, admitted to register: 0` for a report with `should_fix=4 contradictions=1`. The gate decision does not depend on this count (it uses the RESULT line), but the register under-reports. A follow-up could accept an optional `#{1,6}\s*` prefix.

Noise: both runs end with an `httpcore2` "generator didn't stop after athrow()" traceback on stderr when the event loop closes after the DeepSeek seat. It is harmless (exit code and ledger are unaffected).

## 5. Not observed

- Kimi and DeepSeek token counts and dollar cost (no run record, no usage log on the `--review` path).
- A Claude-seated run: `--review` cannot be pinned to `claude-cli` / Haiku 4.5 without a code change (forwarding `--runtime`/`--model` as `deep_review(pin=...)`).
- quote-context on real content: it was skipped because there is no companion `docs/blueprint*.md`.

## 6. Run 3 (spec v0.2.3, pinned claude-cli / Haiku): FAIL on a persona-runtime defect

- **Base:** `main` at `e97601f` (spec v0.2.3, cited on `8cb1c0a`). `git diff 8cb1c0a e97601f -- src/` is empty. The citation verifier reports `cites checked: 106; mismatches: 0`, so the spec was not changed.
- **Command:** `uv run maestro --review docs/spec-critic-blocking.md --runtime claude-cli --model claude-haiku`, run from the worktree root after `uv sync --all-extras`. MAE-248 (#88) forwards the pin. Exit 1, wall time 306 s.
- **Staging:** `INFO: staged 783 files (11969330 bytes, git) for review at /var/folders/.../T/maestro-review-h9iqvqlg`.
- **Seating:** `INFO: Seated review persona on claude-haiku via claude-cli`, logged once for each persona.
- **Verdict:** **FAIL**. Blind-reader passed with clean counts. Fidelity errored before it wrote a report. The cause is a claude-cli turn-cap defect, not spec content (§6.2), so the spec was not changed and the run was not repeated. MAE-161 stays open.

### 6.1 Results per persona (ledger `e4e2153ff6db9dc4`)

| Persona | Seat | RESULT line (verbatim) | Gate |
|---|---|---|---|
| blind-reader | claude-cli / claude-haiku (`claude-haiku-4-5-20251001`) | `RESULT correct=10/10 reconciles=0 confusions=0 blocking=0` | PASS |
| fidelity | claude-cli / claude-haiku (`claude-haiku-4-5-20251001`) | none (no report written) | ERROR, so the gate fails with `fidelity: not run on this version (e4e2153ff6db9dc4)` |
| quote-context | none | none | skipped: `no companion document` |

The ledger has two rows: blind-reader `pass` (`correct 10, reconciles 0, confusions 0, blocking 0`) and quote-context `skipped`. It has no fidelity row. The register prints:

```
## Errored personas
- fidelity: 

Errors:
  - fidelity: 

Gate: FAIL (profile deep-review)
  - fidelity: not run on this version (e4e2153ff6db9dc4)
review: blind-reader claude-cli/claude-haiku $0.142 · fidelity claude-cli/claude-haiku $0.163 · total $0.305
```

### 6.2 Fidelity root cause

Fidelity made 40 tool calls (33 `Read` and 7 `Grep`, all inside the staged root) and then stopped at `done: 13 turn(s)`. Turn 13 is one more than `PERSONA_MAX_TURNS = 12`. Its last call was a `Read` with `"offset": "\"99"`, which the CLI rejected (`InputValidationError ... offset type is expected as number but provided as string`). That bad call was not what ended the run: the turn cap did.

The persona was then recorded as errored with an empty reason, and nobody retried it:

1. A claude-cli turn-cap stop arrives as `{"type": "result", "subtype": "error_max_turns", "is_error": true, "result": null, "num_turns": <cap+1>}`. A one-turn probe on Haiku 4.5 returned exactly this, with `num_turns` 2 for cap 1. `tests/fixtures/stream/claude-edge-cases.ndjson:12` already holds the same shape.
2. `runtime/claude_cli.py::_result_from_dict` builds `text` from `result`, which is null or absent here, and drops `subtype` from `metadata`. So `AgentResult.text` contains no turn-cap marker.
3. `review/blueprint.py::_is_max_turns_error` looks for `error_max_turns` and similar markers only in `out.text`. It returns False, so the MSTRO-135 retry at twice the budget (`PERSONA_MAX_TURNS * 2`) never runs. The session log shows one fidelity session, not two.
4. `raise RuntimeError(out.text[:200])` then raises with an empty message. That is why the reason reads `fidelity: ` with nothing after it.

The unit tests for the retry (`tests/test_review.py:1176-1216`, `tests/test_review_persona_tools.py:102`) use a synthetic `AgentResult(text="error_max_turns: exceeded")`. The real claude-cli result never puts that marker in `text`, so the retry has never worked on a claude-cli seat. **Class (b), persona/runtime defect.**

Suggested fix, for a follow-up story: keep `subtype` and `terminal_reason` in the claude-cli `AgentResult.metadata`, or put the subtype into `text` when `result` is empty, and have `_is_max_turns_error` check metadata as well. Add a test that feeds the fixture's real `error_max_turns` event through the claude-cli parser and into `deep_review`. Also print a non-empty error reason such as `turn cap (num_turns=13)`.

### 6.3 Pin, usage and cost (MAE-248 behaviour observed live)

- **Usage line (stdout, verbatim):** `review: blind-reader claude-cli/claude-haiku $0.142 · fidelity claude-cli/claude-haiku $0.163 · total $0.305`.
- **Run record:** `.open-maestro/runs/01M8V1D6N7PQSSQP07S0Q6CGAB.yaml`, with `surface: cli-review`, `runtime: claude-cli`, `model: claude-haiku`, `cost: 0.3047529`, `critic_verdict: FAIL`, `error: 'fidelity: '` and `permission_denials: []`. Its steps:
  - Step 1: blind-reader, claude-cli / claude-haiku, `models_seen: [claude-haiku-4-5-20251001]`, cost 0.1418, verdict `pass`.
  - Step 2: fidelity, claude-cli / claude-haiku, `models_seen: [claude-haiku-4-5-20251001]`, cost 0.1629, verdict `error`, `is_error: true`.
- **Claude session logs:** `~/.claude/projects/-private-var-folders-...-T-maestro-review-h9iqvqlg/`, two sessions, with the last line counted per message (`cost_fixed.py`):
  - `7f22e887` (blind-reader): $0.1418.
  - `e7a32dbd` (fidelity): $0.1629.
  - Total: **$0.3048**, 14 messages, all `claude-haiku-4-5-20251001`. This matches the record.
- **Root-cause probe:** one `claude -p` call on Haiku 4.5 with `--max-turns 1` in a scratch directory, costing $0.0684. Total Claude spend for this run was about **$0.37**, under the $4.00 cap.
- **Record defects that do not gate (follow-up):**
  - The record says `status: completed` even though a persona errored and the gate failed.
  - The top-level `models_seen: []` is empty, while both steps carry `claude-haiku-4-5-20251001`.

### 6.4 Staging and permissions (MAE-158)

- Every persona tool call (blind-reader: one `Read`; fidelity: 33 `Read` and 7 `Grep`) targeted a path under the staged root `maestro-review-h9iqvqlg`. None went outside it.
- Each session log mentions `.open-maestro` once, inside the `Read` result of the spec itself (the spec cites `.open-maestro/runs/`). No tool call targeted `.open-maestro`.
- `blind-reader.md` contains `.open-maestro` 0 times.
- The record has `permission_denials: []`. stdout and stderr contain `denied` or `permission_denials` 0 times.
- `git status` was clean after the run. Nothing under `.open-maestro/` is committed.

### 6.5 Next round

Fix the claude-cli turn-cap detection described in §6.2. Then re-run the pinned command once on spec v0.2.3, unchanged. Blind-reader has already passed v0.2.3 on Haiku with zero confusions, so only fidelity is still missing.

## 7. Run 4 (spec v0.2.3, pinned claude-cli / Haiku, after MAE-249): FAIL on spec content

- **Base:** `main` at `f766906` (MAE-249, #91), worktree branch `docs/MAE-161-run4`. The spec is byte-identical to run 3: `git diff e97601f f766906 -- docs/spec-critic-blocking.md` is empty and the ledger key is the same, `e4e2153ff6db9dc4`. #91 changed five files under `src/` (`review/blueprint.py`, `review/run_record.py`, `runtime/base.py`, `runtime/claude_cli.py`, `runtime/claude_sdk.py`), and the spec cites none of them.
- **Command:** `uv run maestro --review docs/spec-critic-blocking.md --runtime claude-cli --model claude-haiku`, from the worktree root. Started `2026-12-02T09:55:12Z`, ended `09:58:47Z` (215 s).
- **Verdict:** **FAIL**. Blind-reader failed with `blocking=2`. Fidelity errored before its first model turn because the Claude account hit its session limit: `error: 'fidelity: You''ve hit your session limit · resets 11pm (Australia/Brisbane)'`. Blind-reader's result fails the gate whatever fidelity would have returned, and blocking finding 2 is a real spec gap that a re-run cannot fix. So the run was **not repeated** on the unchanged spec. MAE-161 stays open.
- **Variance:** on the same document and model, run 3's blind-reader returned `confusions=0 blocking=0`, and run 4's returned `confusions=8 blocking=2`. One blind-reader sample on Haiku is not a stable signal (§7.5).

### 7.1 Results per persona (ledger `e4e2153ff6db9dc4`)

| Persona | Seat | RESULT line (verbatim) | Gate |
|---|---|---|---|
| blind-reader | claude-cli / claude-haiku (`claude-haiku-4-5-20251001`) | `RESULT correct=10/10 reconciles=0 confusions=8 blocking=2` | FAIL (blocking=2) |
| fidelity | claude-cli / claude-haiku (no model turn) | none (no report written) | ERROR (account session limit), so the gate also reports `fidelity: not run on this version` |
| quote-context | none | none | skipped: `no companion document` |

The ledger in the run-4 worktree has two records: record 0, blind-reader `fail` (`correct 10, reconciles 0, confusions 8, blocking 2`, at `2026-12-02T19:58:47`), and record 1, quote-context `skipped` (`no companion document`, same time). There is no fidelity record. Run 3's records were written in run 3's own worktree, so this ledger file holds only run 4's records.

### 7.2 Findings that gate (blind-reader, both BLOCKING)

Both are class (a), spec wording. The changes below are suggested edits only. They have not been applied and the review has not been re-run.

1. **Gate counter scope in the §10 v0.2 row.** The v0.2 history row still states the superseded rule, "the gate counter lives on `ProjectManager` per `handle` call (R3 counter superseded by 0.2.2: per run, D-B)". The reader set it against §5.2 and the 0.2.2 row ("restarts per run, not per `handle` call") and marked it BLOCKING, as the persona rule allows: "Mark each one BLOCKING if it would change a reader's understanding of a verdict, count, severity, status, owner, decision or what changed". Runs 1 and 2 also flagged R3's counter. v0.2.3's added "superseded" marker did not stop it. *Minimal edit:* in the v0.2 row, replace that clause with "R3 accepted with the critic's correction: the gate counter lives on `ProjectManager`, not `ChainExecutor`, because a quota fallback re-runs `_execute_once` with a new `ChainExecutor` (§5.2; its per-run scope is v0.2.2 and D-B)". Then drop the now-unneeded **Superseded:** sentence from status item 5, and reword the 0.2.3 row's "the v0.2 row's 'per `handle` call' is marked superseded" to "the v0.2 row no longer states a per-`handle` scope". Trade-off: this edits a history row. The alternative is to keep stating the superseded rule and accept that it keeps drawing a BLOCKING from the reader.
2. **Where a gate's `n` comes from.** §5.1 gives the B1.2 `chain.critic_gate` payload without `n`. §5.3 gives the record row `CriticGate` with `n` first and never says who sets it. §5.2 says the ProjectManager counter feeds `CriticGateInfo.gate` and `critic.decision`'s `n`. B1.2 (PR #86, open) has the recorder set it: "`RunRecorder` keeps each `chain.critic_gate` of a run as a `CriticGate` row (`n` = its 1-based order)". *Minimal edit:* in §5.3, after the `CriticGate` field list, add "`n` is the gate's 1-based order among the run's `chain.critic_gate` events, assigned by the recorder; the event carries no `n`". In §5.2, after "which goes into `CriticGateInfo.gate` and the live `critic.decision`'s `n`", add "; it counts the same events as the recorder's `n` (§5.3), so the two agree".

The six MINOR confusions are optional fixes. None is a persona defect.
- "after all work is done" (line 38) and the artifact critic "after the chain's final step" (§5.1) do not say how the artifact critic and the swarm aggregate critic are ordered.
- Status item 5's "step 10 re-tagged" does not name the old tag.
- The `critic: code-critic | artifact-critic` payload values do not cover the single-agent or swarm critics.
- "R3 accepted" next to "superseded" (fixed by edit 1).
- The post-hoc endpoint on an `awaiting_input` run does not say how it interacts with a pending live decision.
- The rationale for normalising `APPROVE` to `PASS` on read is not given.

### 7.3 Pin, retry, usage and cost

- **Run record** `.open-maestro/runs/01M8V2VYNDWP8EG6NAFTETYZWN.yaml`: `surface: cli-review`, `status: failed`, `runtime: claude-cli`, `model: claude-haiku`, `critic_verdict: FAIL`, `cost: 0.1466047`, `tokens {input: 18, output: 23026}`, `usage_partial: false`, `notices: []`, `permission_denials: []`, top-level `models_seen: [claude-haiku-4-5-20251001]`. The steps:
  - Step 1: blind-reader, claude-cli / claude-haiku, `models_seen: [claude-haiku-4-5-20251001]`, cost 0.1466, tokens 18 / 23026, verdict `fail`.
  - Step 2: fidelity, claude-cli / claude-haiku, `models_seen: []`, cost 0.0, verdict `error`, `is_error: true`.
- **MAE-249 behaviour seen live:** the record says `status: failed` when a persona errors (run 3's said `completed`). The top-level `models_seen` is filled in (run 3's was `[]`). The error reason is no longer empty (run 3's was `'fidelity: '`). The persona double-budget retry was **not exercised**. Fidelity did not stop on a turn cap, so `notices` correctly holds no `turns: … → retried at 24` entry.
- **Claude session logs:** `~/.claude/projects/-private-var-folders-…-T-maestro-review-lq4pragk/`, two sessions, last line counted per message (`cost_fixed.py`):
  - `c6c1472e` (blind-reader): **$0.1466**, 2 messages, all `claude-haiku-4-5-20251001`. Its `cost-state` line gives `totalCostUSD 0.1466047`.
  - `d69b107a` (fidelity): one `<synthetic>` message carrying "session limit · resets 11pm (Australia/Brisbane)", no tool calls, `cost-state` `totalCostUSD 0`.
  - Total **$0.1466**, which matches the record. No other Claude spend: no re-run and no probe.

### 7.4 Staging and permissions (MAE-158)

- The review was staged at `maestro-review-lq4pragk`, the project dir name of both sessions. The `INFO: staged …` stderr line was not captured.
- Blind-reader made one tool call, a `Read` of the staged spec, inside the staged root. Fidelity made no tool calls.
- The blind-reader session log mentions `.open-maestro` once, inside the `Read` result of the spec, which cites `.open-maestro/runs/`. No tool call targeted `.open-maestro`. `blind-reader.md` contains `.open-maestro` 0 times.
- The record has `permission_denials: []`, and the session logs hold no tool errors.
- `git status` was clean after the run. Nothing under `.open-maestro/` is committed.

### 7.5 Not observed, and next round

- **Not observed:** fidelity's verdict on v0.2.3, the MAE-249 retry firing on a real turn cap, the process exit code and stdout/stderr (the agent that ran the command was interrupted), and the staging file count.
- **Persona/gate observation, class (b) only in effect:** the same document on the same model gave `blocking=0` (run 3) and then `blocking=2` (run 4). The thresholds require `blocking == 0` on one sample, so a PASS on v0.2.3 would show only that one sample passed. Consider requiring two blind-reader samples, or adding a rule to the persona that §10 history rows marked superseded are not contradictions.
- **Also:** an account session limit is recorded as a persona error with no fallback seat. That is correct for a pinned run, but the reason could name the quota cause, as the turn path's quota fallback does.
- **Next round:** apply the two edits in §7.2 (spec v0.2.4; no `src/` re-cite needed, because no cited file changed), then re-run the pinned command once. That run exercises fidelity, and the MAE-249 retry if fidelity hits the cap.

## 8. Run 5 (spec v0.2.4, pinned claude-cli / Haiku): PASS

- **Date:** 2026-12-03 (Brisbane); the account session limit had reset at 23:00 on 2026-12-02.
- **Base:** `main` at `6bf26d2` (run 4's record, #92) plus spec v0.2.4 (`docs(spec): critic-blocking spec v0.2.4 — run-4 wording fixes`), branch `docs/MAE-161-run5`. v0.2.4 applies the two BLOCKING fixes from §7.2 and five of the six MINOR ones (the sixth, "R3 accepted" next to "superseded", is fixed by the first BLOCKING fix). Wording only: no behaviour, tag or cite changed, and the cite checker reports `cites checked: 106; mismatches: 0` on `8cb1c0a`. The document changed, so the ledger key is new: `5a0160e39ab8262d`.
- **Command:** `uv sync --all-extras`, then `uv run maestro --review docs/spec-critic-blocking.md --runtime claude-cli --model claude-haiku` from the worktree root. Record `started 2026-12-02T22:18:39Z`, `ended 22:28:14Z` (575 s). Exit code `0`.
- **Verdict:** **PASS**. Last stdout lines, verbatim:

```
Gate: PASS (profile deep-review: blind-reader, fidelity, quote-context)
  - quote-context: skipped (no companion document)
review: blind-reader claude-cli/claude-haiku $0.176 · fidelity claude-cli/claude-haiku $0.454 · total $0.630
```

**MAE-161/AC1 is MET.**

### 8.1 Results per persona (ledger `5a0160e39ab8262d`)

| Persona | Seat | RESULT line (verbatim) | Gate |
|---|---|---|---|
| blind-reader | claude-cli / claude-haiku (`claude-haiku-4-5-20251001`) | `RESULT correct=10/10 reconciles=0 confusions=2 blocking=0` | PASS |
| fidelity | claude-cli / claude-haiku (`claude-haiku-4-5-20251001`), retried at 24 turns | `RESULT blockers=0 should_fix=0 contradictions=0 weakened=0` | PASS |
| quote-context | none | none | skipped: `no companion document` |

The ledger `.open-maestro/gates/5a0160e39ab8262d.json` has three records: blind-reader `pass` (`correct 10, reconciles 0, confusions 2, blocking 0`, `2026-12-03T08:23:15`), fidelity `pass` (`blockers 0, should_fix 0, contradictions 0, weakened 0`, `08:28:14`) and quote-context `skipped` (`no companion document`, `08:28:14`). The register reports `findings: 0, admitted to register: 0` for both personas.

The two blind-reader confusions are MINOR and do not gate. They are left for a later wording pass:
- Status item 5 says v0.2.3 was read by "the third and fourth live reviews", but §10 has no row for the third review. Run 3 produced no spec change, so it has no version row.
- `metadata["critic_rejected"] = {"step", "total", "gate"}` (§4.2 step 7) reads like a Python set literal rather than a dict with those keys.

### 8.2 MAE-249 retry, observed live

Fidelity hit the claude-cli turn cap and the MAE-249 double-budget retry fired. This is the first time it has been seen on a real run.
- stderr: `WARNING: persona fidelity hit the turn cap on /Users/jj/dev/open-maestro-worktrees/agent-a7fa840e7f132b8e5/docs/spec-critic-blocking.md; retrying with 24 turns`
- The first attempt (session `8507375c`) ended `done: 13 turn(s), $0.14`. The retry (session `6959ad5d`) ended `done: 81 turn(s), $0.32` and wrote the passing report.
- Record `notices`: `'fidelity: turns: 13 → retried at 24 (finished in 81)'`.
- The retry's "81" is the CLI's own turn count, which is higher than the `--max-turns 24` it was given. The retry still finished with a `RESULT` line, so the gate is unaffected. Whether claude-cli counts turns the way the cap expects was not investigated.

### 8.3 Pin, usage and cost

- **Run record** `.open-maestro/runs/01M8WDD7Z9RXDMYMQFTCXN0WCB.yaml`: `surface: cli-review`, `status: completed`, `runtime: claude-cli`, `model: claude-haiku`, `critic_verdict: PASS`, `error: null`, `cost: 0.6296666`, `tokens {input: 278, output: 62901}`, `usage_partial: false`, `permission_denials: []`, top-level `models_seen: [claude-haiku-4-5-20251001]`. The steps:
  - Step 1: blind-reader, claude-cli / claude-haiku, `models_seen: [claude-haiku-4-5-20251001]`, cost 0.1757, tokens 18 / 28280, verdict `pass`.
  - Step 2: fidelity, claude-cli / claude-haiku, `models_seen: [claude-haiku-4-5-20251001]`, cost 0.4540 (both attempts), tokens 260 / 34621, verdict `pass`.
- **Claude session logs:** `~/.claude/projects/-private-var-folders-…-T-maestro-review-lguhe9s6/`, three sessions, last line counted per message (`cost_fixed.py`):
  - `e2ef2c57` (blind-reader): **$0.1757**; `cost-state` `totalCostUSD 0.1757032`.
  - `8507375c` (fidelity, first attempt): **$0.1387**; `cost-state` `0.1387086`.
  - `6959ad5d` (fidelity, retry): **$0.3153**; `cost-state` `0.3152548`.
  - Total **$0.6297** over 34 messages, all `claude-haiku-4-5-20251001`. This matches the record's `0.6296666` and the usage line's `$0.630`. No other Claude spend in this run: no re-run and no probe. The $4.00 cap was not approached.
- **Pin:** every step and every session ran on Haiku 4.5. No other model appears in the record or in any session log.

### 8.4 Staging and permissions (MAE-158)

- stderr: `INFO: staged 785 files (11996693 bytes, git) for review at /var/folders/dv/3nsp_y0568b23gy_r12gdh4r0000gn/T/maestro-review-lguhe9s6`. All three sessions ran with that staged root as their cwd.
- Tool calls: blind-reader made 1 (a `Read` of the staged spec), fidelity's first attempt made 37 and its retry made 80. Every call targeted the staged root, either by path or through a path-less `Grep` that runs in the staged cwd. **No tool call targeted `.open-maestro`.** Each session log mentions `.open-maestro` once, inside the `Read` result of the spec, which cites `.open-maestro/runs/`. Neither report contains `.open-maestro`.
- Fidelity's first attempt had one tool error (`File does not exist`), a `Read` of `src/open_maestro/orchestrator/cli.py` inside the staged root (the file is `src/open_maestro/cli.py`). The persona then read the right file. The record has `permission_denials: []`.
- `git status` was clean after the run. Nothing under `.open-maestro/` is committed.

### 8.5 Not observed

- Whether claude-cli's `81` turns on a 24-turn retry means the cap is not applied as expected (§8.2).
- The blind-reader variance from §7.5 is not resolved by one more PASS. Run 5 is one sample, and MAE-250 tracks sampling blind-reader more than once.
