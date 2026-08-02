# Task 12 implementation report

## Status

DONE

## Required commit

`feat: pause and resume approved operations`

## What was implemented

- Added immutable SHA-256 approval snapshots over the canonical tool name, complete arguments,
  target `Scope`, `Actor` with sorted roles, policy rule ID, and UTC expiry.
- Persisted only the binding hash and bounded/redacted public metadata. Raw tool arguments are not
  stored in the approval request payload.
- Added organization- and role-scoped approval authorization with pending, approved, rejected,
  expired, and resumed lifecycle handling.
- Bound approvals to the exact run, operation, checkpoint thread, checkpoint namespace, and
  LangGraph interrupt ID. Changed tool calls require a new approval even if LangGraph reuses an
  interrupt ID.
- Added PostgreSQL row locking and replay serialization for concurrent approval requests and
  decisions. A partial unique index permits only one pending approval generation per checkpoint
  interrupt while allowing later terminal generations.
- Added durable checkpoint-resume serialization using a separate bounded PostgreSQL advisory-lock
  pool. `pg_try_advisory_lock` polling returns unsuccessful waiter connections to that pool before
  sleeping; successful holders retain only a lock-pool connection, leaving the repository and
  checkpointer pool available. Both pool usage and PostgreSQL sessions remain bounded.
- Committed a decision before mutation/checkpoint execution so cancellation cannot roll an
  executed authorization back to pending. A same terminal decision with `resumed_at IS NULL` may
  retry checkpoint recovery; conflicting or already-resumed decisions fail closed.
- Added Deep Agents approval middleware, ContextVar-scoped in-memory `ApprovalGrant`, exact
  ToolGateway revalidation, structured rejection `ToolResult`, `ApprovalNeeded` events, and
  checkpointer resume through the original interrupt binding.
- Added `POST /v1/approvals/{id}/decision`. The route uses the authenticated actor supplied by the
  resolver and does not trust an actor embedded in the request body.
- Added real official PostgreSQL checkpointer restart/resume tests, including changed-call
  reapproval persistence, multiple parallel approvals, cancellation recovery, and concurrent
  resume serialization.
- Added migration `006_approval_checkpoint_binding.sql`. Legacy approvals are backfilled as
  expired, the pending-only checkpoint index is restored, and the environment-to-organization
  foreign key remains present on fresh schemas.

## Documentation findings

Current documentation was fetched with Context7 before using library-specific APIs:

- Deep Agents/LangGraph interruption and resume behavior requires preserving the exact checkpoint
  thread, namespace, and interrupt identifier and resuming through the checkpointer rather than
  replaying the tool call outside the graph.
- Psycopg 3 documents `AsyncConnectionPool` as a bounded pool whose callers wait when `max_size`
  is reached, recommends explicit `open=False` plus async open/close lifecycle management, and
  supports async connection context managers.
- Those Psycopg semantics informed the final two-pool design: one pool for repositories and the
  official checkpointer, and one bounded pool only for session-scoped advisory resume locks.

## TDD and debugging evidence

### Required approval-binding RED -> GREEN

The Task 12 unit and integration tests were written before the approval modules. The initial
focused run failed because `tianji_ops_agent.approvals` and the approval route did not exist.
After the immutable snapshot, authorization, route, middleware, and resume implementation, the
focused cases passed for approve, reject, expiry, changed calls, unauthorized actors, duplicate
decisions, exact checkpoint binding, and restart/resume.

### Review-driven concurrency RED -> GREEN

Independent review findings were reproduced with focused regressions before each fix:

- A decision committed in the same transaction as resume was invisible to resumed middleware.
- Concurrent identical `request()` calls raced into a unique violation instead of replaying one
  approval.
- One decision could resume a run while another approval remained pending.
- Concurrent decisions could both observe the other approval as pending.
- Cancellation could roll a completed authorization back to pending or strand a terminal decision
  without a recovery path.
- A changed call using the same LangGraph interrupt ID could be discarded or create an invalid
  duplicate terminal approval.
- Official PostgreSQL saver resumes for one run could overlap.
- A lock waiter could retain the last shared-pool connection and deadlock the active holder.
- Successful lock holders for different runs could consume every shared-pool connection.
- Unpooled lock waiters could bypass configured bounds and exhaust PostgreSQL `max_connections`.

The three final resource regressions showed the failure modes directly:

```text
same-run waiter/shared pool: TimeoutError
different-run holders/shared pool: TimeoutError
unpooled same-run contention: assert 8 <= 4
```

After the bounded lock-pool plus nonblocking acquisition design:

```text
uv run pytest \
  tests/unit/approvals/test_service.py::test_resume_cancellation_keeps_decision_and_allows_same_decision_recovery \
  tests/integration/api/test_approval_resume.py::test_concurrent_parallel_decisions_resume_run_after_last_pending_approval \
  tests/integration/api/test_approval_resume.py::test_official_postgres_checkpoint_serializes_parallel_approval_decisions \
  tests/integration/api/test_approval_resume.py::test_resume_lock_waiter_does_not_exhaust_two_connection_pool \
  tests/integration/api/test_approval_resume.py::test_distinct_resume_lock_holders_do_not_exhaust_two_connection_pool \
  tests/integration/api/test_approval_resume.py::test_resume_lock_connections_are_bounded_under_same_run_contention -vv
6 passed in 0.90s
```

## Final verification

The final formatted tree was verified with:

```text
uv run pytest \
  tests/unit/approvals/test_service.py \
  tests/unit/agent/test_approval_middleware.py \
  tests/unit/agent/test_runtime_chat.py \
  tests/unit/tools/test_gateway_approval.py \
  tests/integration/api/test_approval_resume.py -q
52 passed

uv run pytest \
  tests/unit/agent \
  tests/unit/approvals \
  tests/unit/sessions \
  tests/unit/tools \
  tests/integration/api \
  tests/integration/test_postgres_repositories.py -q
183 passed

uv run pytest -q
559 passed, 3 skipped

uv run mypy src
Success: no issues found in 51 source files

uv run mypy <15 Task 12 source/test paths>
Success: no issues found in 15 source files

uv run ruff check .
All checks passed!

uv run python -m compileall -q src tests
exit 0

uv lock --check
Resolved 96 packages

docker compose config -q
exit 0

git diff --check
exit 0
```

Temporary-database migration verification also passed:

```text
fresh migrations: pass
migration reapply: pass
legacy upgrade/backfill: pass
```

The legacy probe applied migrations 001-005 from base SHA
`faf3ead3fd0cd494b448e2189e034a8aab35d6fe`, inserted a legacy pending approval, applied migration
006, and verified expired backfill, organization/checkpoint binding, the pending-only unique index,
and the environment organization foreign key.

## Independent review

The independent reviewer repeatedly inspected the implementation and supplied the concurrency,
migration, cancellation, replay, and resource-bound findings above. Each Critical/Important
finding was reproduced and fixed test-first. The final re-review reported:

```text
No remaining Critical or Important findings.
```

## Files changed

- `.superpowers/sdd/2026-08-01-intelligent-operations-agent-mvp/task-12-report.md`
- `migrations/001_initial.sql`
- `migrations/006_approval_checkpoint_binding.sql`
- `src/tianji_ops_agent/agent/events.py`
- `src/tianji_ops_agent/agent/middleware.py`
- `src/tianji_ops_agent/agent/runtime.py`
- `src/tianji_ops_agent/agent/tool_adapters.py`
- `src/tianji_ops_agent/api/app.py`
- `src/tianji_ops_agent/api/routes_approvals.py`
- `src/tianji_ops_agent/approvals/__init__.py`
- `src/tianji_ops_agent/approvals/service.py`
- `src/tianji_ops_agent/sessions/service.py`
- `src/tianji_ops_agent/storage/postgres.py`
- `src/tianji_ops_agent/storage/repositories.py`
- `src/tianji_ops_agent/tools/gateway.py`
- `tests/integration/api/test_approval_resume.py`
- `tests/unit/agent/test_approval_middleware.py`
- `tests/unit/agent/test_runtime_chat.py`
- `tests/unit/approvals/__init__.py`
- `tests/unit/approvals/test_service.py`
- `tests/unit/tools/test_gateway_approval.py`

## Concerns

No Task 12 blocker remains. `uv run mypy src tests` still reports the pre-existing repository
baseline of 133 errors across 17 test files; `mypy src` and the Task 12-targeted 15-file check are
clean. `.idea/` remains pre-existing, untracked, untouched, and excluded from the commit.
