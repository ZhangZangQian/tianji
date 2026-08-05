from tianji_ops_agent.domain.states import (
    ApprovalRequested,
    DomainEvent,
    ModelFinished,
    ModelStarted,
    MutationStarted,
    OperationClosed,
    OperationOutcome,
    OperationSnapshot,
    OperationStatus,
    OperationToolCalled,
    RunCancelled,
    RunCreated,
    RunFailed,
    RunResumed,
    RunSnapshot,
    RunStatus,
    VerificationInvalidated,
    VerificationStarted,
)


class InvalidTransition(ValueError):
    """Raised when an event cannot be applied to a run snapshot."""


def reduce_run(state: RunSnapshot, event: DomainEvent) -> RunSnapshot:
    """Return the immutable next snapshot for a valid run-domain event."""
    if isinstance(event, RunCreated):
        _require(state.status is RunStatus.QUEUED, state, event)
        return state
    if isinstance(event, ModelStarted):
        _require(state.status is RunStatus.QUEUED, state, event)
        return state.model_copy(update={"status": RunStatus.RUNNING})
    if isinstance(event, ApprovalRequested):
        _require(state.status is RunStatus.RUNNING, state, event)
        return state.model_copy(
            update={
                "status": RunStatus.WAITING,
                "operation": _with_operation_status(
                    state.operation, OperationStatus.WAITING_APPROVAL
                ),
            }
        )
    if isinstance(event, RunResumed):
        _require(state.status is RunStatus.WAITING, state, event)
        return state.model_copy(update={"status": RunStatus.RUNNING})
    if isinstance(event, ModelFinished):
        _require(state.status is RunStatus.RUNNING, state, event)
        return state.model_copy(update={"status": RunStatus.FINISHED, "outcome": event.outcome})
    if isinstance(event, RunFailed):
        _require(state.status in _ACTIVE_RUN_STATUSES, state, event)
        return state.model_copy(update={"status": RunStatus.FAILED})
    if isinstance(event, RunCancelled):
        _require(state.status in _ACTIVE_RUN_STATUSES, state, event)
        return state.model_copy(update={"status": RunStatus.CANCELLED})
    if isinstance(event, OperationToolCalled):
        _require(state.status is RunStatus.RUNNING and state.operation is None, state, event)
        new_operation = OperationSnapshot(
            tool_name=event.tool_name, status=OperationStatus.INVESTIGATING
        )
        return state.model_copy(update={"operation": new_operation})
    if isinstance(event, MutationStarted):
        _require(
            state.status is RunStatus.RUNNING
            and state.operation is not None
            and state.operation.status in _MUTATION_READY_OPERATION_STATUSES,
            state,
            event,
        )
        operation_snapshot = state.operation
        assert operation_snapshot is not None
        return state.model_copy(
            update={
                "operation": operation_snapshot.model_copy(
                    update={
                        "status": OperationStatus.EXECUTING,
                        "expected_verification_call_id": None,
                    }
                )
            }
        )
    if isinstance(event, VerificationStarted):
        _require(
            state.status is RunStatus.RUNNING
            and state.operation is not None
            and state.operation.status
            in {OperationStatus.EXECUTING, OperationStatus.VERIFYING},
            state,
            event,
        )
        operation_snapshot = state.operation
        assert operation_snapshot is not None
        return state.model_copy(
            update={
                "operation": operation_snapshot.model_copy(
                    update={
                        "status": OperationStatus.VERIFYING,
                        "expected_verification_call_id": event.call_id,
                    }
                )
            }
        )
    if isinstance(event, VerificationInvalidated):
        _require(
            state.status is RunStatus.RUNNING
            and state.operation is not None
            and state.operation.status is OperationStatus.VERIFYING,
            state,
            event,
        )
        operation_snapshot = state.operation
        assert operation_snapshot is not None
        return state.model_copy(
            update={
                "operation": operation_snapshot.model_copy(
                    update={"expected_verification_call_id": None}
                )
            }
        )
    if isinstance(event, OperationClosed):
        _require(
            state.status is RunStatus.RUNNING
            and state.operation is not None
            and state.operation.status is not OperationStatus.CLOSED,
            state,
            event,
        )
        operation_snapshot = state.operation
        assert operation_snapshot is not None
        _require(
            event.outcome is not OperationOutcome.VERIFIED
            or (
                operation_snapshot.status is OperationStatus.VERIFYING
                and bool(event.evidence_references)
            ),
            state,
            event,
        )
        return state.model_copy(
            update={
                "operation": operation_snapshot.model_copy(
                    update={
                        "status": OperationStatus.CLOSED,
                        "outcome": event.outcome,
                        "evidence_references": event.evidence_references,
                        "expected_verification_call_id": None,
                    }
                )
            }
        )
    raise InvalidTransition(f"Unsupported event: {type(event).__name__}")


_ACTIVE_RUN_STATUSES = frozenset({RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING})
_MUTATION_READY_OPERATION_STATUSES = frozenset(
    {
        OperationStatus.INVESTIGATING,
        OperationStatus.WAITING_APPROVAL,
        OperationStatus.VERIFYING,
    }
)


def _with_operation_status(
    operation: OperationSnapshot | None, status: OperationStatus
) -> OperationSnapshot | None:
    if operation is None:
        return None
    return operation.model_copy(update={"status": status})


def _require(condition: bool, state: RunSnapshot, event: DomainEvent) -> None:
    if not condition:
        raise InvalidTransition(
            f"Cannot apply {type(event).__name__} to run {state.id} in {state.status.value} state"
        )
