# Console API contract

- **Decision:** DN-e2-10 (`docs/build-plan-e2-gates-review.md`), slice B1.0
- **Why:** e1's contract was a table in a doc, and event names and fields drifted between the backend and the SPA (`docs/findings/e1-console-mvp-retrospective-2026-12-01.md` §3 row 6). The contract is now generated from the code, committed, and checked in CI.

## Where it lives

| Artefact | Role |
|---|---|
| `src/open_maestro/ui/contract.py` | Pydantic request and response models for every `/api` route. Domain models are imported and re-exported, not redefined: `RunRecord`, `RunStep`, `TokenUsage`, `PermissionDenial` (`turns/records.py`); `CriticGate`, `CriticFinding` (`turns/critic_gates.py`, e2 B1.2); `MilestonePlan`, `Milestone`, `Blocker`, `Summary` (`milestones/models.py`); `ArtifactList`, `ArtifactDiff`, `ArtifactFile`, `ArtifactFileDiff`, `DiffBase` (`milestones/artifact_diff.py`, e2 B1.6); `ProjectEntry` (`ui/registry.py`); `LiveServer` (`ui/consoles.py`). `turns/` and `milestones/` never import `open_maestro.ui`. |
| `docs/api/openapi.json` | `create_app().openapi()`, written by `scripts/dump_openapi.py`: sorted keys, 2-space indent, `info.version` pinned to `"0"`. Committed. |
| `ui/src/api/schema.d.ts` | `openapi-typescript` output from `openapi.json` (`npm run gen:api`). Committed; ESLint ignores it. |
| `ui/src/api/types.ts`, `runTypes.ts` | SPA aliases into `components["schemas"]` (see "Leniency" below). |
| `tests/fixtures/api/*.json` | One worked example per major response and, from B1.2, per event payload (`event-<name, dots as dashes>.json`). `tests/test_api_contract_e2.py` and `ui/src/api/contract.test.ts` both load them. |

## Regenerate

After changing a route, a contract model or a domain model a route returns:

```bash
uv run --all-extras python scripts/dump_openapi.py   # -> docs/api/openapi.json
cd ui && npm run gen:api                             # -> ui/src/api/schema.d.ts
```

Commit both files with the change. If a response shape changed, update the matching example in `tests/fixtures/api/` too; both test suites tell you which one.

## The drift rule

The CI `ui` job runs, from `ui/`:

```bash
uv run python ../scripts/dump_openapi.py && git diff --exit-code -- ../docs/api/openapi.json
npm run gen:api && git diff --exit-code -- src/api/schema.d.ts
```

Either diff fails the build. Locally, `tests/test_api_contract_e2.py` fails first, and also checks that:

- every example validates against its model, dumps back to itself (no key lost or invented) and has every key the schema lists as required;
- every `/api` operation in the OpenAPI document has a 2xx JSON response referencing a model (except `POST /api/auth` and `POST /api/interactions/{id}`, which answer 204, and the SSE stream `GET /api/events`). The check reads the document, not `app.routes`: FastAPI 0.165 includes routers lazily, so `app.routes` holds no included `APIRoute`;
- every operation documents `ApiError` for `4XX` and `5XX`, and its 422 as below;
- live responses of a scripted console match the models. This matters for the milestone routes, which answer a `JSONResponse` (for the `ETag` header) and so skip FastAPI's own response validation;
- `turns/` and `milestones/` import nothing from `open_maestro.ui`, and `contract.py` imports no FastAPI.

Contract response models forbid unknown keys (`extra="forbid"`): a handler that starts returning a key the model does not declare fails its tests rather than having the key silently dropped. Fields with a default are listed as `required` in the response schema (`json_schema_serialization_defaults_required`) because the server always sends them; request bodies keep their defaults optional. The run-event frame (`RunEvent`) is the one open model: each event type carries its own payload keys.

## Versioning policy

- **Additive changes are fine** without a decision: a new endpoint, a new response field, a new optional request field, a new enum member the SPA can ignore. Regenerate, commit, add or extend the example.
- **Renames, removals, type changes and new required request fields need a plan DN** (a decision row in the current build plan) before the PR, because they break a consumer: the SPA, the REPL's records, or a saved run record.
- `info.version` stays `"0"`. The contract is versioned by git, not by the package version; the console SPA ships in the same wheel as the server it talks to.
- Error envelopes are unchanged from e1 (`{"error", "detail", ...}`, e1 build plan §4.2). Every operation documents `ApiError` as its `4XX` and `5XX` response (401, 403, 404, 409, 413, 500, 503...). A route that takes a parameter or a body documents its 422 as `InvalidRequest` (the validation envelope); the eight routes whose handler also refuses a well-formed value with its own code document `InvalidRequest | ApiError`: `PATCH /api/milestones/{epic}/{ms}` (`invalid_status`), `POST .../blockers` (`invalid_blocker`), `POST /api/runs` (`unknown_pin`), `GET /api/events` (`invalid_since`), `POST /api/awaiting-input` (`unknown_question`), `POST /api/interactions/{id}` (`invalid_value`), and from B1.3 `POST /api/runs/{id}/critic-gates/{n}/decision` (`invalid_decision`) and `GET /api/gates` (`doc_out_of_scope`), and from B2 `GET /api/gates/report` (`unknown_persona`, `doc_out_of_scope`), and from B1.5 `GET /api/reviews` (`doc_out_of_scope`). A route with neither parameter nor body (`GET /api/health`, `POST /api/session/reset`...) documents no 422.

## Endpoints and models

| Method and path | Request | 2xx response model | Example |
|---|---|---|---|
| `GET /api/health` | — | `Health` | `health.json` |
| `POST /api/auth` | `{token}` | 204 | — |
| `GET /api/project` | — | `ProjectInfo` (`lock: LockStatus`, `data_handling: DataHandling`, `critic_mode`: `off` \| `advisory` \| `blocking`, from B1.4) | `project.json` |
| `POST /api/project/init` | — | `ProjectInitResult` (201 created, 200 already initialised) | `project-init.json` |
| `GET /api/milestones` | — | `MilestonePlanView` (`epics[].milestones[]: MilestoneView` with `artifact_check`, `gate_advisory`; `etag`, `warnings`) | `milestones.json` |
| `POST /api/milestones/restore` | — | `MilestonePlanView` | `milestones.json` |
| `POST /api/milestones/acknowledge-external` | — | `MilestonePlanView` | `milestones.json` |
| `PATCH /api/milestones/{epic}/{ms}` | `StatusChange` | `StatusChangeResult` | `milestone-status-change.json` |
| `POST /api/milestones/{epic}/{ms}/blockers` | `NewBlocker` | `BlockerAdded` (201) | `blocker-added.json` |
| `DELETE /api/milestones/{epic}/{ms}/blockers/{id}` | `BlockerResolution` (optional) | `BlockerResolved` | `blocker-resolved.json` |
| `GET /api/projects` | — | `ProjectList` (`projects[]: ProjectItem`) | `projects.json` |
| `POST /api/projects/{id}/pin` | `PinRequest` | `ProjectItem` | — |
| `POST /api/projects/{id}/open` | — | `OpenResult` | `project-open.json` |
| `GET /api/prompts?milestone=` | — | `PromptList` (`prompts[]: PromptCard`, `inputs[]: PromptInputField`, `history: PromptHistory`) | `prompts.json` |
| `POST /api/runs` | `RunBody` | `RunAccepted` (202) | `run-accepted.json` |
| `GET /api/runs?limit=` | — | `RunList` (`runs[]: RunRecord`) | `runs.json` |
| `GET /api/runs/{id}` | — | `RunDetail` (`RunRecord` + `result_text`; `steps`, `notices`, `models_seen`, `usage_partial`, `chained`, `steps[].handoff`...; from B1.2 `critic_gates[]: CriticGate`, `git_head` (the project's HEAD when the run opened, from B1.6; null outside git or on an unborn HEAD), `review_doc` and `review_sha` (B1.5 fix pass, additive: on a `cli-review` record, the reviewed doc's project-relative path and sha16 when the review opened; null otherwise and on older records), `critic_verdict` and `steps[].verdict` as `PASS\|WARN\|BLOCK\|null`) | `run-detail.json` |
| `GET /api/runs/{id}/events` | — | `RunEventList` (`events[]: RunEvent`, open) | `run-events.json` |
| `POST /api/runs/{id}/cancel` | — | `CancelAccepted` (202) | `run-cancel.json` |
| `POST /api/runs/{id}/critic-gates/{n}/decision` (B1.3) | `CriticDecisionBody` (`{decision: acknowledged\|overridden, note?}`, note at most 2000 characters) | `CriticDecisionResult` (`{gate: CriticGate}`, the gate with `decisions[]: CriticDecision` `{decision, decided_by: operator\|auto, note, at, surface}`, `surface` is `ui` today); every POST appends: a repeated or double-clicked decision is recorded twice (latest wins in the gates view), accepted as an audit log; 404 `unknown_run\|unknown_gate`, 409 `run_in_progress` (`run_status`) while the record is `queued`/`running` (`awaiting_input` is terminal), 422 `invalid_decision` (`allowed`) | `critic-decision.json` |
| `GET /api/gates?doc=` (B1.3) | — | `GateStatus` (`{doc, sha, profile: deep-review, gate_passed, problems[], rows[]: GateRow}`; persona rows from `GateLedger.history`, `carried` for rows `carry()` moved, `missing` for a profile persona with none; critic rows from retained records whose gate `files` include the doc, with `decision`, `run_id`, `n`, `sha`, `current`). `doc` is a `BLUEPRINT_PATTERNS` doc, a milestone artifact or any in-project `.md` (patterns match per path segment); only the first is persona-gated, the others have critic rows only and `gate_passed: true`. `current` is best-effort (run end vs the ledger record of the current bytes, else the file's mtime, which a `git checkout` resets); B1.6's `git_head` is the planned fix (MAE-133). 404 `not_initialized\|unknown_doc`, 422 `doc_out_of_scope` | `gates.json` |
| `GET /api/gates/docs` (B2) | — | `GateDocList` (`{docs[]: GateDoc}`, `GateDoc` = `{doc, gated, sha, reviewed, gate_passed, critic_gates, open_blocks}`): the Gates & Review doc picker. A doc is listed when it is a `BLUEPRINT_PATTERNS` artifact on disk (reviewed or not) or an in-scope, existing doc named in a retained run's critic gate `files`; `reviewed` = the ledger has a row for the current bytes; `gate_passed` = `GateLedger.check(doc, "deep-review")` (true when not `gated`); `open_blocks` = BLOCK gates with no decision. Order: open BLOCKs first, then gates not passed, then by path. The doc picker; B1.5's `GET /api/reviews` lists the reviews themselves. 404 `not_initialized` | `gate-docs.json` |
| `GET /api/gates/report?doc=&persona=` (B2, MAE-133) | — | `PersonaReport` (`{doc, persona, sha, path, text, truncated}`): the report `deep_review` wrote to `.open-maestro/reviews/<doc-stem>-<sha>/<persona>.md` for the doc's current bytes, else (a `carried` row) for the sha it was carried from (one hop). `text` is redacted and cut at 256 KiB (`truncated`); model-written markdown that the SPA renders as text only. Read-only: no review is started from the console (DN-e2-7). `persona` is the bare name (`fidelity`) or the `GateRow.gate` name (`persona:fidelity`); the response's `persona` is always bare (MAE-257, from B1.5). 404 `not_initialized\|unknown_doc\|unknown_report`, 422 `unknown_persona\|doc_out_of_scope` | `gate-report.json` |
| `GET /api/reviews?doc=&limit=` (B1.5, MAE-133) | `doc` optional, root-relative, the same scope as `GET /api/gates`; `limit` 1-500, default 100 | `ReviewList` (`{reviews[]: ReviewEntry}`, newest first by `at`). One `ReviewEntry` `{id, doc, sha, profile: deep-review, gate_passed, current, stale, at, run_id, personas[]}` per stored review dir `.open-maestro/reviews/<stem>-<sha16>/` (`deep_review` names it `f"{doc.stem}-{sha}"`, so `<stem>` is any 1-100 characters without `/`, `\` or NUL, spaces, `+` and unicode included, matched whole (`fullmatch`); a dir that does not match, or a symlinked dir, is skipped, never an error) and per ledger version of a known doc's current bytes (a `carry()` writes no dir). Known docs: `BLUEPRINT_PATTERNS` artifacts on disk and the docs named by retained `cli-review` records. `doc` = the known doc with that stem whose bytes match, else the only one with that stem, else `null`; `current` = the sha is the doc's current bytes; `stale` = the doc exists and changed since (OQ-e2-4: listed, tagged `stale`); a `null` doc is neither. `gate_passed` = `GateLedger.check_sha(sha, "deep-review")`. `at` (UTC `Z`) = the latest ledger time, else the dir's mtime; note the entry's `at` is normalised to UTC while `personas[].at` mirrors the ledger row as written (naive local time, no zone; MAE-253 tracks the ledger's clock). `run_id` = the newest retained `cli-review` record (MAE-248) stamped with `review_sha` = the entry's sha and `review_doc` = its doc (for a `null` doc: a `review_doc` with that stem); else, for records written before the stamp only, the newest whose reviewed doc (full project-relative path, not the stem) is the entry's doc and whose `started`..`ended` (±2 s) holds the latest non-carried ledger time (the dir's mtime when there is no ledger row); a record with no `ended` counts as open only while younger than 1 h (an older one was orphaned and matches nothing); `null` for carried-only versions. All entries are built, then sorted and cut to `limit` (records are parsed and docs hashed once per request); the console asks for `limit=100` and says "showing newest 100" when the list is full. `personas[]`: `ReviewPersona` `{persona, result: pass\|fail\|skipped\|carried\|missing, counts, reason, carried_from, at (ledger local time), has_report}`, the profile personas first, then any other ledger gate. 404 `not_initialized\|unknown_doc`, 422 `doc_out_of_scope` | `reviews.json` |
| `GET /api/reviews/{review_id}/{persona}` (B1.5) | `review_id` `<stem>-<sha16>` (as listed: stem 1-100 chars without `/`, `\` or NUL; at most 200 chars); `persona` bare or `persona:` prefixed | `ReviewReport` (`{review_id, persona, sha, path, text, truncated}`): the stored report of any listed review, stale and doc-less ones included, read and redacted by the same code as `GET /api/gates/report` (for a doc's current or carried-from bytes the two return the same text). 404 `not_initialized\|unknown_review` (an id over 200 chars or not `<stem>-<sha16>`, an unknown persona, no stored report, a symlinked report file or review dir, or a path the OS refuses (too long); the path is resolved and must stay under `reviews/`; never a 500) | `review-report.json` |
| `GET /api/artifacts?milestone=<epic>/<ms>&base=` (B1.6, MAE-134) | `milestone` (`<epic>/<ms>` or a bare milestone id), `base` optional: `head` or `run:<id>` (else 422 `invalid_request`) | `ArtifactList` (`{git, notice, base: DiffBase \| null, truncated, files[]: ArtifactFile}`; `DiffBase` = `{kind: run\|head, ref, run_id, at}`; `ArtifactFile` = `{path, status: added\|modified\|deleted\|untracked\|unchanged\|excluded, added, removed, binary}`). Files are the milestone's artifact globs expanded with the detector's matcher (plus matched files deleted since the base; git-ignored ones dropped; `.git/` and `.open-maestro/`, so every `PROTECTED_STATE_PATHS` file, never listed); a secret-named file (base name `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `id_ed25519*`, `.netrc`, `*.kdbx`, `credentials*`, `*secret*`, `.npmrc`, `.pypirc`, case-insensitive) is listed with `status: excluded`, counts 0 and no diff, and is never read or passed to git. Caps (PR #101 critique M1): at most 500 files per milestone and 2 MiB of diff text per response; past either, `truncated: true` and `notice` names the cap (files past the byte cap keep their counts, `diff: null`, `truncated: true`); `notice` joins several notices with a space; the base is the `git_head` of the milestone's earliest retained run record that has one, else HEAD (DN-e2-6); a malformed or non-commit `git_head` falls back to HEAD with a `notice`. Outside git: `200 {git: false, notice, base: null, files: []}` (MAE-134/AC2). Unborn HEAD: `base: null`, notice `no commits yet`, every file new. `404 not_initialized \| unknown_milestone \| unknown_run`, `504 git_timeout` (one git call past 10 s, or the whole request past 20 s; the git child is killed), `500 diff_failed` (git could not start, or a matched file could not be read; a file that vanished since listing is dropped) | `artifacts.json` |
| `GET /api/artifacts/diff?milestone=&path=&base=` (B1.6, MAE-134) | as `GET /api/artifacts`; `path` optional, one matched file (an allow-list: anything else is `404 unknown_artifact`) | `ArtifactDiff` (as `ArtifactList`, `files[]: ArtifactFileDiff` adding `truncated` and `diff`: redacted unified text, null when binary or unchanged, cut at 256 KiB). Read-only and runs no repo-configured command (`milestones/safe_git.py`): no shell; no inherited `GIT_*` variable; every configured `filter.<name>.clean/smudge/process` emptied and `.required` false through `GIT_CONFIG_COUNT` (names listed with `git config --name-only --get-regexp`, which runs nothing); `GIT_ATTR_SOURCE` = the empty tree (git >= 2.40: work-tree `.gitattributes` ignored; `info/attributes` is covered by the filter override); `--no-optional-locks`, `core.fsmonitor=false`, `--no-ext-diff --no-textconv`, `--src-prefix=a/ --dst-prefix=b/`, `GIT_LITERAL_PATHSPECS=1`; a private index copy (mtime kept, so racy entries are compared by content); paths passed in argv chunks of at most 64 KiB; a 10 s timeout per call. Untracked files are rendered as new-file diffs, opened with `O_NOFOLLOW`, at most 256 KiB read (`added` counts those lines). Diff text goes through the shared redactor (`events/redact.py`, which now also masks AWS secret keys, Stripe `sk_/rk_/pk_` keys and URL passwords) | `artifact-diff.json`, `artifact-diff-not-git.json` |
| `GET /api/events?since=` | — | SSE (`text/event-stream`), not modelled | — |
| `GET /api/awaiting-input` | — | `AwaitingInput` (`batch: AwaitingBatch \| null`) | `awaiting-input.json` |
| `POST /api/awaiting-input` | `RulingsBody` | `RunAccepted` (202) | `run-accepted.json` |
| `GET /api/interactions` | — | `InteractionList` (`pending[]: Interaction`; `choices` only on select/checkbox) | `interactions.json` |
| `POST /api/interactions/{id}` | `AnswerBody` | 204 | — |
| `GET /api/models` | — | `ModelCatalog` (`models[]: ModelInfo`, `default: ConsoleDefault`) | `models.json` |
| `GET /api/agents` | — | `AgentList` | `agents.json` |
| `POST /api/session/reset` | — | `SessionReset` | `session-reset.json` |
| `GET /api/todos?status=&tag=&all=` | — | `TodoList` (`todos[]: Todo`, the domain `TodoItem`; open todos unless `all` or `status`) (e2 B3.1) | `todos.json` |
| `POST /api/todos` | `TodoCreate` | `TodoResult` (201, `ETag: "<updated_at>"`); `409 todos_unreadable` (as every todo write, when `todos.json` exists but does not parse) | `todo.json` |
| `PATCH /api/todos/{id}` | `TodoPatch`; `If-Match: "<updated_at>"` | `TodoResult` (`ETag`); `404 unknown_todo`, `409 drift` (with `todo`: the current item), `422 invalid_status \| invalid_todo`, `428 if_match_required` | `todo.json` |
| `DELETE /api/todos/{id}` | `If-Match` | 204; errors as PATCH | — |
| `GET /api/memory/status` | — | `MemoryStatus` (`available`, `backend: basic-memory\|kuzu\|null`, `project`, `reason`) (e2 B3.2) | `memory-status.json` |
| `GET /api/memory/search?q=&limit=` | `q` 1-200 chars, `limit` 1-25 | `MemorySearchResults` (`results[]: MemorySearchResult {title, permalink, snippet}`); `503 memory_unavailable`, `504 memory_timeout` | `memory-search.json` |
| `POST /api/memory/notes` | `MemoryNoteCreate` (`content`, `note_type: note\|decision\|gotcha\|milestone`) | `MemoryNote` (201 new; 200 with `duplicate: true` and the existing note); `422 empty_note \| secret_detected` (a high-confidence secret shape; `detail` names its class), `503`, `504` | `memory-note.json` |
| any (`4XX`/`5XX`) | — | `ApiError` (`{error, detail, ...}`, open), attached to every operation; 422 `InvalidRequest` (or `InvalidRequest \| ApiError`, see the versioning policy) | `error.json`, `invalid-request.json` |

e2 B3's todo and memory routes also refuse well-formed values with their own 422 codes, so they document `InvalidRequest | ApiError`: `GET /api/todos` and `PATCH /api/todos/{id}` (`invalid_status`), `POST /api/todos` and `PATCH` (`invalid_todo`), `POST /api/memory/notes` (`empty_note`, `secret_detected`).

e2 endpoints (§4.2 of the build plan) add their models to `contract.py` and their examples to `tests/fixtures/api/` in the PR that adds the route.

## Events

Event payloads are contract models from B1.2. No route returns them, so `contract.event_payloads()` lists them and `ui/app.py` adds each model (with the models it references) to the document's `components.schemas`; `schema.d.ts` then types them. On SSE and in `<id>.ndjson` the payload keys follow the frame keys (`seq`, `event`, `run_id`, `ts`; `run_seq` on live run frames).

| Event | Payload model | Example |
|---|---|---|
| `chain.critic_gate` | `CriticGateEvent` (DN-e2-5): `{verdict: PASS\|WARN\|BLOCK, critic: code-critic\|artifact-critic, scope: chain\|turn\|swarm, mode: advisory\|blocking, step?, total?, step_agent, files[], findings[]: {loc?, text}, review_path?}`. One event per critic pass on every path: the chain's per-step code critic (`scope: chain`, `step`/`total` set; a planner-chosen `code-critic` step is a step, not a pass, and emits none, spec §1), the artifact critic after a chain's final step (`scope: chain`, DN-e2-16), the single-agent code and artifact critics (`scope: turn`; `review_path` for the artifact critic's written review), the swarm aggregate critic (`scope: swarm`). The critic's `APPROVE` arrives as `PASS`; terminal text keeps `APPROVE`. `findings` is every finding (uncapped `parse_findings`), not the REPL's 6-line summary. | `event-chain-critic-gate.json` |
| `critic.decision` | `CriticDecisionEvent` (spec §5.2): `{run_id, n, decision: approved\|rejected\|acknowledged\|overridden, note, decided_by: operator\|auto}`, one per decision. From B1.3 the post-hoc decision endpoint emits it (`acknowledged`/`overridden`, `decided_by: operator`) on the bus (so SSE carries it, tagged with the run id) and appends it to the run's `<id>.ndjson`; B1.4 adds the live answers. The record row (`CriticGate.decisions[]`) adds `at` and `surface` (`ui` post hoc). | `event-critic-decision.json` |
| `run.completed` | open (`RunEvent`); from B1.2 adds `critic_gate_count` (rows in `critic_gates`) | `run-events.json` |
| `todo.updated` | `TodoUpdatedEvent` (e2 B3.1): `{id, status}`, `status` a `TodoStatus` value or `deleted`. Emitted by every console todo write (not by the REPL's `/todo`). | `event-todo-updated.json` |

`RunRecorder` keeps each `chain.critic_gate` of a run as a `CriticGate` row (`n` = its 1-based order) and writes them at finalize; `critic_verdict` is the worst gate verdict (BLOCK > WARN > PASS), else the result metadata's verdict (the demo's `rulings` turn sets `PASS` with no gate event); the metadata verdict also counts when gates exist, so a critic verdict that had no gate event can never be outranked by a milder gate. A record written before e2 that holds `APPROVE` reads as `PASS`; the file is not rewritten until amended (a post-hoc decision rewrites it, with `PASS`). The `critic_verdict` type change (free string to `PASS|WARN|BLOCK|null`) is DN-e2-5's decision.

Post-hoc decisions (B1.3, DN-e2-4) are appended to a gate's `decisions` through `RunRecordStore.amend` (re-read, refuse unless terminal, append, atomic rewrite under an exclusive `flock` on `runs/.amend.lock`, so two processes cannot lose one another's decision) and never written to the GateLedger. A record written before B1.3 loads with `decisions: []`. An override of a BLOCK on an ended run changes nothing else (OQ-e2-2). Decisions age out with their run: records are pruned to the newest 200.

## Leniency on the SPA side

`types.ts` and `runTypes.ts` take every field's type from `schema.d.ts`. Where SPA code deliberately tolerates a field being absent, and a test covers that, the alias marks only that field optional with `Optional<T, K>`:

- `RunRecord` / `RunDetailRecord`: the fields added after e1 (`steps`, `chained`, `notices`, `models_seen`, `usage_partial`...). Run detail still renders a record without them.
- `Summary`: the server's field names are optional and the Slice A brief's spellings (`overall_pct`, `current_milestone`, `next_milestone`) are accepted extras (`normalizeSummary`, `planWeight`).
- `DataHandling.pinned`, `LockStatus.held`, `ModelInfo.available`: a missing value reads as pinned, held and available.

The `Wire*` types `normalize.ts` reads stay hand-written because they accept both the brief's and build plan §4.2's spellings and bare arrays. `WireShapesAcceptServer` in `runTypes.ts` fails the typecheck if a canonical server response stops fitting them, and `MilestoneStatusMatchesServer` / `RunStatusMatchesServer` fail it if the server's enums diverge from the SPA's runtime lists.

A playbook input's `question` and `default` are raw YAML, so `PromptInputField.label` and `.default` are any JSON value (`JsonValue`). The route JSON-encodes them as e1 did (a YAML date becomes its ISO string; lists, mappings and numbers stay as they are). Typing them as a scalar union in the first B1.0 draft made a list, mapping or date default, or a numeric `question`, a server 500 for the whole `GET /api/prompts`, not only a TypeScript gap; fixed in the review follow-up (`tests/test_api_contract_e2.py::test_prompts_with_non_string_input_defaults_are_200`). `WirePromptInput` takes them as `unknown`, `normalizePrompt` renders text, and `PromptList` is in `WireShapesAcceptServer`. `ApiErrorMatchesServer` (`types.ts`) fails the typecheck if the server's `ApiError` stops fitting the SPA's `ApiErrorBody`.

`RunEvent.event` and `.run_id` are optional: a valid-JSON ndjson line without them is served as written (`GET /api/runs/{id}/events` excludes unset keys), not a 500.
