# Console API contract

- **Decision:** DN-e2-10 (`docs/build-plan-e2-gates-review.md`), slice B1.0
- **Why:** e1's contract was a table in a doc, and event names and fields drifted between the backend and the SPA (`docs/findings/e1-console-mvp-retrospective-2026-12-01.md` §3 row 6). The contract is now generated from the code, committed, and checked in CI.

## Where it lives

| Artefact | Role |
|---|---|
| `src/open_maestro/ui/contract.py` | Pydantic request and response models for every `/api` route. Domain models are imported and re-exported, not redefined: `RunRecord`, `RunStep`, `TokenUsage`, `PermissionDenial` (`turns/records.py`); `MilestonePlan`, `Milestone`, `Blocker`, `Summary` (`milestones/models.py`); `ProjectEntry` (`ui/registry.py`); `LiveServer` (`ui/consoles.py`). `turns/` and `milestones/` never import `open_maestro.ui`. |
| `docs/api/openapi.json` | `create_app().openapi()`, written by `scripts/dump_openapi.py`: sorted keys, 2-space indent, `info.version` pinned to `"0"`. Committed. |
| `ui/src/api/schema.d.ts` | `openapi-typescript` output from `openapi.json` (`npm run gen:api`). Committed; ESLint ignores it. |
| `ui/src/api/types.ts`, `runTypes.ts` | SPA aliases into `components["schemas"]` (see "Leniency" below). |
| `tests/fixtures/api/*.json` | One worked example per major response. `tests/test_api_contract_e2.py` and `ui/src/api/contract.test.ts` both load them. |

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
- Error envelopes are unchanged from e1 (`{"error", "detail", ...}`, e1 build plan §4.2). Every operation documents `ApiError` as its `4XX` and `5XX` response (401, 403, 404, 409, 413, 500, 503...). A route that takes a parameter or a body documents its 422 as `InvalidRequest` (the validation envelope); the six routes whose handler also refuses a well-formed value with its own code document `InvalidRequest | ApiError`: `PATCH /api/milestones/{epic}/{ms}` (`invalid_status`), `POST .../blockers` (`invalid_blocker`), `POST /api/runs` (`unknown_pin`), `GET /api/events` (`invalid_since`), `POST /api/awaiting-input` (`unknown_question`), `POST /api/interactions/{id}` (`invalid_value`). A route with neither parameter nor body (`GET /api/health`, `POST /api/session/reset`...) documents no 422.

## Endpoints and models

| Method and path | Request | 2xx response model | Example |
|---|---|---|---|
| `GET /api/health` | — | `Health` | `health.json` |
| `POST /api/auth` | `{token}` | 204 | — |
| `GET /api/project` | — | `ProjectInfo` (`lock: LockStatus`, `data_handling: DataHandling`) | `project.json` |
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
| `GET /api/runs/{id}` | — | `RunDetail` (`RunRecord` + `result_text`; `steps`, `notices`, `models_seen`, `usage_partial`, `chained`, `steps[].handoff`...) | `run-detail.json` |
| `GET /api/runs/{id}/events` | — | `RunEventList` (`events[]: RunEvent`, open) | `run-events.json` |
| `POST /api/runs/{id}/cancel` | — | `CancelAccepted` (202) | `run-cancel.json` |
| `GET /api/events?since=` | — | SSE (`text/event-stream`), not modelled | — |
| `GET /api/awaiting-input` | — | `AwaitingInput` (`batch: AwaitingBatch \| null`) | `awaiting-input.json` |
| `POST /api/awaiting-input` | `RulingsBody` | `RunAccepted` (202) | `run-accepted.json` |
| `GET /api/interactions` | — | `InteractionList` (`pending[]: Interaction`; `choices` only on select/checkbox) | `interactions.json` |
| `POST /api/interactions/{id}` | `AnswerBody` | 204 | — |
| `GET /api/models` | — | `ModelCatalog` (`models[]: ModelInfo`, `default: ConsoleDefault`) | `models.json` |
| `GET /api/agents` | — | `AgentList` | `agents.json` |
| `POST /api/session/reset` | — | `SessionReset` | `session-reset.json` |
| any (`4XX`/`5XX`) | — | `ApiError` (`{error, detail, ...}`, open), attached to every operation; 422 `InvalidRequest` (or `InvalidRequest \| ApiError`, see the versioning policy) | `error.json`, `invalid-request.json` |

e2 endpoints (§4.2 of the build plan) add their models to `contract.py` and their examples to `tests/fixtures/api/` in the PR that adds the route.

## Leniency on the SPA side

`types.ts` and `runTypes.ts` take every field's type from `schema.d.ts`. Where SPA code deliberately tolerates a field being absent, and a test covers that, the alias marks only that field optional with `Optional<T, K>`:

- `RunRecord` / `RunDetailRecord`: the fields added after e1 (`steps`, `chained`, `notices`, `models_seen`, `usage_partial`...). Run detail still renders a record without them.
- `Summary`: the server's field names are optional and the Slice A brief's spellings (`overall_pct`, `current_milestone`, `next_milestone`) are accepted extras (`normalizeSummary`, `planWeight`).
- `DataHandling.pinned`, `LockStatus.held`, `ModelInfo.available`: a missing value reads as pinned, held and available.

The `Wire*` types `normalize.ts` reads stay hand-written because they accept both the brief's and build plan §4.2's spellings and bare arrays. `WireShapesAcceptServer` in `runTypes.ts` fails the typecheck if a canonical server response stops fitting them, and `MilestoneStatusMatchesServer` / `RunStatusMatchesServer` fail it if the server's enums diverge from the SPA's runtime lists.

A playbook input's `question` and `default` are raw YAML, so `PromptInputField.label` and `.default` are any JSON value (`JsonValue`). The route JSON-encodes them as e1 did (a YAML date becomes its ISO string; lists, mappings and numbers stay as they are). Typing them as a scalar union in the first B1.0 draft made a list, mapping or date default, or a numeric `question`, a server 500 for the whole `GET /api/prompts`, not only a TypeScript gap; fixed in the review follow-up (`tests/test_api_contract_e2.py::test_prompts_with_non_string_input_defaults_are_200`). `WirePromptInput` takes them as `unknown`, `normalizePrompt` renders text, and `PromptList` is in `WireShapesAcceptServer`. `ApiErrorMatchesServer` (`types.ts`) fails the typecheck if the server's `ApiError` stops fitting the SPA's `ApiErrorBody`.

`RunEvent.event` and `.run_id` are optional: a valid-JSON ndjson line without them is served as written (`GET /api/runs/{id}/events` excludes unset keys), not a 500.
