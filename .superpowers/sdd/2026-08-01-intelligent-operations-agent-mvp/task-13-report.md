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
