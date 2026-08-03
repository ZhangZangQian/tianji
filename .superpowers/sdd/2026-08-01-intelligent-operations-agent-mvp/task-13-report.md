# Task 13 Report: Chat API, SSE Stream, and Web Workbench

## Status

DONE

## Summary

Implemented the authenticated conversation and run API, persisted SSE event replay, run cancellation, operation lookup, read-only administrator catalogs, and a production-shaped React operations workbench foundation.

The API preserves the global session invariant: submitting ordinary chat creates an `AgentRun`, while an `Operation` is created only when the runtime emits a recognized operations tool call. Authenticated Actor identity and explicit environment/cluster/namespace scope claims are carried into `RunContext` so future production tool-provider wiring can bind governed adapters to the request identity without reconstructing authorization from untrusted text.

## Delivered behavior

- `POST /v1/conversations` creates an organization-owned conversation and validates requested environment, cluster, and namespace scope against explicit Actor role claims.
- `POST /v1/conversations/{id}/messages` persists the user input, creates a queued run, and dispatches the injected `AgentRuntime` asynchronously.
- `GET /v1/runs/{id}/events` streams persisted application events as SSE, uses persisted positions as event IDs, honors `Last-Event-ID`, supports bearer authentication, and terminates after a terminal run event.
- `POST /v1/runs/{id}/cancel` cancels the local runtime task when present and atomically persists the cancelled run state; an open Operation is closed as inconclusive.
- `GET /v1/operations/{id}` returns the tenant-authorized Operation snapshot and outcome.
- `GET /v1/admin/clusters`, `/models`, and `/skills` require the `admin` role and return read-only metadata. Model credential environment-variable names and generation settings are not exposed.
- `JwtActorResolver` validates signature, configured algorithms, issuer, audience, expiry, `sub`, `org_id`, and `roles`. It has no unauthenticated development fallback.
- The approval boundary accepts the same trusted `Actor` resolver output and retains explicit scope role claims through `ApprovalPrincipal.from_actor`.
- The Vite workbench uses React 19, TypeScript, Ant Design 6, React Router 7, TanStack Query, and memory-only Zustand state with Feature-Sliced module boundaries.
- The workbench keeps its bearer token only in memory, streams with authenticated `fetch`, reconnects with validated `Last-Event-ID`, deduplicates replay, stops on terminal or 401/403 responses, and aborts on Run/token replacement or cleanup.
- The balanced workspace shows messages, Run state, bounded tool results, evidence, approvals, and Operation outcome, with a desktop context rail and compact Drawer behavior.
- Browser rendering uses React text children for untrusted content and never uses `dangerouslySetInnerHTML`; only the `evidence:` scheme is active, and approval/run identifiers are URL-encoded.
- FastAPI serves generated Vite assets under `/assets` and the SPA index only for recognized client routes. Unknown `/v1/*` routes and missing assets never fall through to HTML.

## TDD evidence

Initial RED command:

```text
uv run pytest tests/integration/api/test_chat_api.py tests/integration/api/test_sse.py -v
```

Initial RED result:

```text
collected 0 items / 2 errors
ModuleNotFoundError: No module named 'tianji_ops_agent.api.dependencies'
```

The failure was caused by the missing Task 13 authentication/routes, not by a test syntax error. Subsequent focused cycles covered route wiring, tenant scope, JWT validation, cancellation, SSE replay, bearer-authenticated streaming, DOM-safe output, runtime Actor/scope binding, and administrator authorization.

Final focused result:

```text
20 passed in 0.49s
```

### Frontend replacement and backend fix-round evidence

The frontend foundation first failed before the Vite project existed:

```text
npm --prefix web run test -- --run web/src/app/App.test.tsx
ENOENT: web/package.json
```

Transport RED failed on the absent auth, API, and Run stream modules. Workspace RED failed on the absent reducer and presentation components. Asset-boundary RED collected seven tests and failed six because `create_app()` did not yet accept or serve a Vite distribution.

The corresponding GREEN results were:

```text
transport: 3 files, 11 tests passed
router/shell: 3 files, 12 tests passed
workspace/reducer/security: 5 files, 21 tests passed
FastAPI asset boundary: 7 passed
complete frontend: 9 files, 36 tests passed
focused Task 13 API/SSE/assets: 29 passed
```

## Verification evidence

All commands were run from `/Users/zhangyong/code/5/tianji/.worktrees/intelligent-operations-agent-mvp` after the final self-review changes and a clean `npm ci`.

```text
npm --prefix web run test -- --run
9 test files, 36 tests passed

npm --prefix web run typecheck
exit 0

npm --prefix web run lint
exit 0

npm --prefix web run build
exit 0

node --check (every generated assets/*.js file)
exit 0

uv run pytest tests/integration/api/test_chat_api.py tests/integration/api/test_sse.py tests/integration/api/test_workbench_assets.py -v
29 passed in 0.74s

uv run pytest -q
601 passed, 3 skipped in 9.28s

uv run mypy src
Success: no issues found in 54 source files

uv run ruff check .
All checks passed!

uv run python -m compileall -q src tests
exit 0

uv lock --check
Resolved 94 packages in 2ms

docker compose config -q
exit 0

node --check src/tianji_ops_agent/web/static/app.js
exit 0

git diff --check
exit 0
```

## Self-review

- Re-read every Task 13 requirement and verified endpoint, authentication, streaming, UI, and test coverage.
- Confirmed pure chat has no Operation record and that recognized tool events remain the sole Operation creation trigger in `SessionService`.
- Confirmed tenant ownership is checked before run SSE, cancellation, and Operation reads.
- Confirmed `Last-Event-ID` filters using persisted application-event positions rather than an in-memory stream offset.
- Confirmed invalid issuer, audience, expiry, signature, missing `sub`/`org_id`/`roles`, and malformed roles all fail with HTTP 401.
- Confirmed environment/cluster/namespace role claims are preserved on the Actor and passed into the runtime target scopes.
- Confirmed workbench tool/log rendering has no `dangerouslySetInnerHTML`, bearer streaming does not use `EventSource`, and token storage does not use browser persistence APIs.
- Confirmed split SSE chunks, multi-event chunks, replay deduplication, terminal stop, authorization stop, replacement abort, malformed input handling, and bounded backoff are covered by frontend tests.
- Confirmed generated `dist`, `node_modules`, coverage, `.idea/`, and unrelated SDD ledger files are not staged.

## Files changed

- Added `src/tianji_ops_agent/api/dependencies.py`
- Added `src/tianji_ops_agent/api/routes_chat.py`
- Added `src/tianji_ops_agent/api/routes_admin.py`
- Added the typed Vite application under `web/` with application shell, lazy routes, transport, Workspace entities/features, and Vitest/RTL tests.
- Removed the provisional Jinja2 template and hand-written static JavaScript/CSS.
- Modified `src/tianji_ops_agent/api/app.py`
- Modified `src/tianji_ops_agent/api/routes_approvals.py`
- Modified `src/tianji_ops_agent/agent/runtime.py`
- Modified `src/tianji_ops_agent/sessions/service.py`
- Modified `src/tianji_ops_agent/storage/repositories.py`
- Added `tests/integration/api/__init__.py`
- Added `tests/integration/api/test_chat_api.py`
- Added `tests/integration/api/test_sse.py`
- Added `tests/integration/api/test_workbench_assets.py`
- Modified `.gitignore`, `pyproject.toml`, and `uv.lock` to exclude generated frontend artifacts and remove the unused Jinja2 dependency.

## Concerns

Runtime task cancellation is intentionally process-local for the pilot, while the cancelled run state itself is persisted atomically for reconnecting clients.

`npm audit` reports GHSA-qwww-vcr4-c8h2 against React Router 7.18.2. The advisory concerns RSC/server-action handling; this workbench is a client-only SPA and does not enable those paths. The binding design requires React Router 7, while the audit fix is React Router 8.3.0, so the selected version remains pinned and an upgrade should be scheduled when the approved architecture moves to Router 8 or a patched Router 7 release becomes available.

## Task 13 fix round 2

### Summary

- Explicit Run cancellation now clears the selected Run before awaiting the cancellation mutation, immediately aborting the authenticated SSE subscription. A failed mutation leaves the Run safely deselected and surfaces the safe request error.
- Conversation, Run/SSE, Run cancel, and Operation reads map PostgreSQL UUID parsing failures to 404 at the API boundary. The regression explicitly exercises the production `_uuid()` parser seam.
- The Workspace now presents target environment/scope, a visible activity/phase timeline, budget and elapsed summary, and terminal/auth/offline connection states. The responsive Drawer behavior remains covered.
- Administration loads administrator-authorized clusters, models, and Skills in-app through `apiRequest` and TanStack Query; no bearer token is persisted or included in a URL.
- Invalid SSE event IDs now stop with a safe terminal protocol error; genuine transport/server failures retain reconnect behavior.

### TDD evidence

RED cycles observed before their matching implementation changes:

```text
npm --prefix web run test -- --run src/pages/workspace/WorkspacePage.test.tsx
FAIL: expected active stream signal to be aborted before the hung cancellation request resolved; received false.

uv run pytest tests/integration/api/test_chat_api.py -k malformed_production_uuid -vv
FAILED: ValueError("invalid input syntax for type uuid") escaped the conversation API boundary.

npm --prefix web run test -- --run src/features/run-stream/api/RunStreamClient.test.ts
The malformed-ID regression retried indefinitely rather than reaching a terminal stream error; process was stopped after the expected terminal state did not arrive.

npm --prefix web run test -- --run src/pages/admin/AdminPage.test.tsx
FAILED: Unable to find catalog entry "Payments" because AdminPage only rendered plain API links.

npm --prefix web run test -- --run src/pages/workspace/WorkspacePage.test.tsx
FAILED: Unable to find "Phase timeline" in the desktop Run context rail.
```

GREEN results after each focused implementation cycle:

```text
WorkspacePage cancellation/unmount: 6 passed
production malformed UUID API boundary: 1 passed
RunStreamClient malformed-ID protocol handling: 7 passed
AdminPage authenticated catalog: 1 passed
Workspace context/activity/budget/connection presentation: 9 passed
```

### Final verification

All commands were run from `/Users/zhangyong/code/5/tianji/.worktrees/intelligent-operations-agent-mvp` after a clean `npm ci`.

```text
npm --prefix web ci
exit 0; 380 packages added and audit completed (the pre-existing React Router advisory remains noted above)

npm --prefix web run typecheck
exit 0

npm --prefix web run lint
exit 0

npm --prefix web run test -- --run
10 test files, 43 tests passed

npm --prefix web run build
exit 0

uv run pytest tests/integration/api/test_chat_api.py tests/integration/api/test_sse.py tests/integration/api/test_workbench_assets.py -v
30 passed in 0.75s

uv run pytest -q
602 passed, 3 skipped in 9.27s

uv run mypy src
Success: no issues found in 54 source files

uv run ruff check .
All checks passed!

uv run python -m compileall -q src tests
exit 0

uv lock --check
Resolved 94 packages in 3ms

docker compose config -q
exit 0

git diff --check
exit 0
```

### Self-review

- Confirmed stream cleanup is triggered by immediate `runId` clearing on cancel and by the existing effect cleanup on unmount.
- Confirmed the cancellation failure path keeps the Run deselected and renders only the safe `ApiError` detail.
- Confirmed malformed conversation, run event, run cancel, and Operation IDs all map to 404 before PostgreSQL parser errors can escape.
- Rechecked existing cross-tenant/cross-scope message, SSE, cancel, Operation lookup, missing-ID, and safe admin serialization coverage in the focused API suite.
- Confirmed the bearer token remains memory-only: catalog requests use the API Authorization header, and no raw catalog links or token-bearing URLs remain.
- Confirmed malformed SSE IDs and parser failures are terminal, while non-OK 5xx/network paths still use bounded reconnection.
- Confirmed `.idea/`, `node_modules`, generated `dist`, and coverage outputs are not staged.

### Files changed

- Modified `src/tianji_ops_agent/api/routes_chat.py`
- Modified `tests/integration/api/test_chat_api.py`
- Modified Workspace state, SSE transport, conversation typing, header/banner/context rail, router test, and Administration page under `web/src/`
- Added `web/src/pages/admin/AdminPage.test.tsx`

### Concerns

`npm ci` continues to report the existing React Router advisory documented above. No new implementation concern remains; runtime Run cancellation remains process-local by pilot design.

## Task 13 fix round 3

### Summary

- Auth changes now synchronously clear the shared TanStack Query client before exposing a replacement or cleared bearer token. Catalog queries keep stable domain keys; bearer tokens are never placed in query keys, URLs, logs, or persistence.
- Cancellation now has a distinct `cancellation-requested` presentation state. It still aborts SSE immediately, but marks a Run cancelled only after the server confirms the mutation. If cancellation fails, the Run selection and authenticated stream are restored, the prior cancellable status is recovered, and a safe error leaves retry available.
- Moved the shared QueryClient into the `shared` layer and retained the `app/query-client` export as a compatibility boundary, preserving Feature-Sliced dependency direction.

### TDD evidence

RED cycles observed before the corresponding implementation changes:

```text
npm --prefix web run test -- --run src/pages/admin/AdminPage.test.tsx src/pages/workspace/WorkspacePage.test.tsx

Admin replacement regression failed:
expected actor B pending response handlers to have length 3, received 0.
The static fresh catalog queries neither cleared actor A data nor issued actor B requests.

Cancellation pending regression failed:
Unable to find "Cancellation Requested"; the UI rendered "Cancelled" before server confirmation.

Cancellation recovery regression failed:
expected restored stream signals to have length 2, received 1.
The failed mutation did not restore a selected Run or reconnect SSE.
```

GREEN result:

```text
npm --prefix web run test -- --run src/pages/admin/AdminPage.test.tsx src/pages/workspace/WorkspacePage.test.tsx
2 test files, 12 tests passed

npm --prefix web run typecheck
exit 0

npm --prefix web run lint
exit 0
```

### Final verification

All commands were run from `/Users/zhangyong/code/5/tianji/.worktrees/intelligent-operations-agent-mvp` after a clean `npm ci`.

```text
npm --prefix web ci
exit 0; 380 packages added and audit completed (the existing React Router advisory remains documented above)

npm --prefix web run typecheck
exit 0

npm --prefix web run lint
exit 0

npm --prefix web run test -- --run
10 test files, 45 tests passed

npm --prefix web run build
exit 0

uv run pytest tests/integration/api/test_chat_api.py tests/integration/api/test_sse.py tests/integration/api/test_workbench_assets.py -v
30 passed in 0.74s

uv run pytest -q
602 passed, 3 skipped in 9.25s

uv run mypy src
Success: no issues found in 54 source files

uv run ruff check .
All checks passed!

uv run python -m compileall -q src tests
exit 0

uv lock --check
Resolved 94 packages in 3ms

docker compose config -q
exit 0

git diff --check
exit 0
```

### Self-review

- Confirmed QueryClient clearing is synchronous within the Zustand auth state actions and precedes observer renders for a replacement/cleared token.
- Confirmed catalog query keys remain token-free, while actor B receives fresh authenticated catalog requests after actor A data is cleared.
- Confirmed pending cancellation disables conflicting UI and exposes `Cancellation Requested` rather than a false terminal state.
- Confirmed successful cancellation alone reaches `Cancelled`; a failed mutation reselects the Run, reconnects SSE, preserves a nonterminal status, renders a safe error, and permits retry.
- Confirmed generated `dist`, `node_modules`, coverage outputs, and `.idea/` are not staged.

### Files changed

- Added `web/src/shared/api/query-client.ts`
- Modified the app query-client export, auth store, Workspace state/reducer/page, and admin/workspace frontend regressions.

### Concerns

`npm ci` continues to report the existing React Router advisory documented above. Runtime Run cancellation remains process-local by pilot design.
