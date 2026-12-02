# MAE-161: live review of the critic-blocking spec

- **Date:** 2026-12-02
- **Story:** MAE-161 (DN-e2-12): a live `maestro --review` PASS on `docs/spec-critic-blocking.md` is the evidence that the review gate works on real content.
- **Base commit:** `main` at `5d44ff0` (after MAE-158 #80 and MAE-243 #84). Reviewed spec commits: run 1 on `e4bb967` (spec v0.2.1), run 2 on `b8443ce` (spec v0.2.2), both on branch `docs/MAE-161-live-review`.
- **Command:** `uv run maestro --review docs/spec-critic-blocking.md`, run from the worktree root after `uv sync --all-extras`. No env overrides; `--review` always uses profile `deep-review` (blind-reader, fidelity, quote-context).
- **Runtime and model:** `--review` takes no pin. `_run_review_command` calls `deep_review(doc, project_path=cwd)` with `pin=None`, and the global `--runtime`/`--model` flags are not forwarded. So the capability router seated the personas, the same way in both runs: blind-reader on `kimi-cli` / `kimi-code/k3`, fidelity on `openai-sdk` / `deepseek-flash`. A dry seating check before run 1 predicted these seats.
- **Cost:** Claude **$0.00**: no persona ran on a Claude runtime, and there is no `~/.claude/projects/*maestro-review-ovlnutpx*` or `*g4ddwew4*` session log. Kimi and DeepSeek spend was **not observed**: `--review` writes no run record and logs no usage.
- **Verdict:** **FAIL** on both runs (the brief allowed one re-run). Run 3 (pinned claude-cli / Haiku, §6) also FAILed, on a persona-runtime defect rather than on spec content. Every gating finding is spec content, none is a persona or gate defect (§4). MAE-161 stays open.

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
