# Final-review verification and eval fix report

## Scope

- Verification completions are now correlated to the exact proposed verification
  call ID, including JSONB snapshot persistence and corrective mutations.
- All declarative eval cases now run against both credential-free deterministic
  profiles.  The secondary profile emits fragmented LangChain tool-call chunks,
  exercising the runtime's existing chunk normalization path.

## RED evidence

```text
uv run pytest tests/unit/domain/test_reducer.py tests/unit/sessions/test_service.py -k 'verification or corrective' -v
3 failed, 6 passed, 41 deselected
```

The failures were the intended missing expected verification ID, stale evidence
incorrectly closing the operation, and corrective mutation retaining no durable
correlation state.

```text
uv run pytest tests/integration/test_postgres_repositories.py -k verification_call_id -v
1 failed, 35 deselected
```

The PostgreSQL reload asserted `None` instead of `call-verify-current`.

```text
uv run pytest tests/evals/test_agent_eval.py -k 'every_declared' -v
ImportError: cannot import name 'ChunkedDeterministicAgentRuntimeProvider'
```

This was the intentional missing-secondary-profile regression before production
implementation.

## GREEN evidence

```text
uv run pytest tests/unit/domain/test_reducer.py tests/unit/sessions/test_service.py -k 'verification or corrective' -v
9 passed, 41 deselected

uv run pytest tests/integration/test_postgres_repositories.py -k verification_call_id -v
1 passed, 35 deselected

uv run pytest tests/evals/test_agent_eval.py -k 'every_declared' -v
1 passed, 6 deselected
```

```text
uv run pytest tests/evals/test_agent_eval.py tests/integration/security/test_secret_egress.py tests/integration/security/test_tool_injection.py -v
9 passed

uv run pytest tests/unit/domain/test_reducer.py tests/unit/sessions/test_service.py -v
50 passed

uv run pytest tests/integration/test_postgres_repositories.py -k verification_call_id -v
1 passed, 35 deselected

uv run pytest tests/unit/pilot/test_acceptance.py -v
7 passed
```

```text
uv run ruff check src/tianji_ops_agent/domain/states.py src/tianji_ops_agent/domain/reducer.py src/tianji_ops_agent/sessions/service.py src/tianji_ops_agent/pilot/harness.py src/tianji_ops_agent/agent/eval_provider.py tests/unit/domain/test_reducer.py tests/unit/sessions/test_service.py tests/integration/test_postgres_repositories.py tests/evals/test_agent_eval.py
All checks passed!

uv run mypy --strict src/tianji_ops_agent/domain/states.py src/tianji_ops_agent/domain/reducer.py src/tianji_ops_agent/sessions/service.py src/tianji_ops_agent/pilot/harness.py src/tianji_ops_agent/agent/eval_provider.py
Success: no issues found in 5 source files
```

## Changed files

- `src/tianji_ops_agent/domain/states.py`
- `src/tianji_ops_agent/domain/reducer.py`
- `src/tianji_ops_agent/sessions/service.py`
- `src/tianji_ops_agent/pilot/harness.py`
- `src/tianji_ops_agent/agent/eval_provider.py`
- `tests/unit/domain/test_reducer.py`
- `tests/unit/sessions/test_service.py`
- `tests/integration/test_postgres_repositories.py`
- `tests/evals/test_agent_eval.py`

## Commit

- `fix: correlate verification and diversify eval profiles` (this slice)

## Behavior

- A verification proposal records its call ID, and a replacement proposal while
  verifying replaces it.  A successful corrective mutation clears it; terminal
  closure clears it as well.
- Only a matching verification completion with successful canonical evidence can
  produce `verified`; stale, unrelated, malformed, failed, and replayed events
  cannot do so.
- The chunked profile uses a separate binding, model profile ID, model label, and
  streaming implementation. It accumulates fragmented `tool_call_chunks` before
  the existing runtime submits the normalized tool call. Eval scoring remains
  entirely based on persisted run/events/audit state.

## Concerns

- No database migration is required: operation snapshots are already persisted
  as Pydantic JSONB payloads and the PostgreSQL round-trip regression covers the
  added optional field.
- This report covers only the verification/eval slice; whole-branch gates and
  other final-review findings remain owned by the coordinating agent.

## Fix round 1: corrective-mutation proposal race

### Root cause

The original correlation fix cleared `expected_verification_call_id` only on a
successful corrective `ToolCallCompleted`. A `resource_change` or `shell_run`
proposal while an operation was verifying did not change state. Consequently,
the previous verification completion could still match and close the operation
between proposal and completion; a failed correction preserved the stale ID.

### RED evidence

```text
uv run pytest tests/unit/sessions/test_service.py -k corrective_mutation_proposal_invalidates -v
2 failed, 34 deselected
```

Both the success and failure variants observed `call-verify` still present
immediately after `call-corrective-change` was proposed.

### Fix and GREEN evidence

`VerificationInvalidated` is a framework-neutral reducer event. When a
corrective mutation is proposed while verifying, `SessionService` reduces it
immediately to clear only the expected verification ID; the operation remains
verifying until the mutation result arrives. This blocks the stale completion
in either interleaving while preserving the existing successful-mutation
transition to executing.

```text
uv run pytest tests/unit/sessions/test_service.py -k 'corrective_mutation_proposal_invalidates or successful_mutation_after_verification or latest_proposed_verification' -v
4 passed, 32 deselected

uv run pytest tests/unit/domain/test_reducer.py tests/unit/sessions/test_service.py -k 'verification or corrective' -v
11 passed, 41 deselected

uv run pytest tests/integration/test_postgres_repositories.py -k verification_call_id -v
1 passed, 35 deselected

uv run ruff check src/tianji_ops_agent/domain/states.py src/tianji_ops_agent/domain/reducer.py src/tianji_ops_agent/sessions/service.py tests/unit/sessions/test_service.py
All checks passed!

uv run mypy --strict src/tianji_ops_agent/domain/states.py src/tianji_ops_agent/domain/reducer.py src/tianji_ops_agent/sessions/service.py
Success: no issues found in 3 source files
```
