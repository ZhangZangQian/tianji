# Task 13 Report: Chat API, SSE Stream, and Web Workbench

## Status

DONE

## Summary

Implemented the authenticated conversation and run API, persisted SSE event replay, run cancellation, operation lookup, read-only administrator catalogs, and a minimal Jinja2/vanilla-JavaScript operations workbench.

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
- The workbench keeps its bearer token only in JavaScript memory, streams with authenticated `fetch`, shows messages/run state/tool calls/evidence/approvals/operation outcome, and provides cancellation and approval actions.
- Browser rendering uses `textContent` for untrusted message, tool, approval, and outcome text. It never uses `innerHTML`; evidence links accept only the validated `evidence://` scheme, and approval IDs are URL-encoded.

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

## Verification evidence

All commands were run from `/Users/zhangyong/code/5/tianji/.worktrees/intelligent-operations-agent-mvp` after the final self-review changes.

```text
uv run pytest -q
592 passed, 3 skipped in 9.09s

uv run mypy src
Success: no issues found in 54 source files

uv run ruff check .
All checks passed!

uv run python -m compileall -q src tests
exit 0

uv lock --check
Resolved 96 packages in 12ms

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
- Confirmed workbench tool/log rendering has no `innerHTML`, bearer streaming does not use `EventSource`, and token storage does not use browser persistence APIs.
- Confirmed `.idea/` and the SDD ledger were not modified or staged.

## Files changed

- Added `src/tianji_ops_agent/api/dependencies.py`
- Added `src/tianji_ops_agent/api/routes_chat.py`
- Added `src/tianji_ops_agent/api/routes_admin.py`
- Added `src/tianji_ops_agent/web/templates/index.html`
- Added `src/tianji_ops_agent/web/static/app.js`
- Added `src/tianji_ops_agent/web/static/app.css`
- Modified `src/tianji_ops_agent/api/app.py`
- Modified `src/tianji_ops_agent/api/routes_approvals.py`
- Modified `src/tianji_ops_agent/agent/runtime.py`
- Modified `src/tianji_ops_agent/sessions/service.py`
- Modified `src/tianji_ops_agent/storage/repositories.py`
- Added `tests/integration/api/__init__.py`
- Added `tests/integration/api/test_chat_api.py`
- Added `tests/integration/api/test_sse.py`

## Concerns

None blocking. Runtime task cancellation is intentionally process-local for the pilot, while the cancelled run state itself is persisted atomically for reconnecting clients.
