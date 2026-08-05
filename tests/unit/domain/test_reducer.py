import pytest

from tianji_ops_agent.domain.reducer import InvalidTransition, reduce_run
from tianji_ops_agent.domain.states import (
    ApprovalRequested,
    ModelFinished,
    ModelStarted,
    MutationStarted,
    OperationClosed,
    OperationStatus,
    OperationToolCalled,
    RunCancelled,
    RunCreated,
    RunFailed,
    RunResumed,
    RunSnapshot,
    RunStatus,
    VerificationStarted,
)


def test_plain_chat_finishes_without_operation() -> None:
    state = RunSnapshot.new("run-1")
    state = reduce_run(state, ModelStarted())
    state = reduce_run(state, ModelFinished(outcome="responded"))

    assert state.status is RunStatus.FINISHED
    assert state.operation is None


def test_first_operations_tool_creates_operation() -> None:
    state = reduce_run(RunSnapshot.new("run-2"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="telemetry_query"))

    assert state.operation is not None
    assert state.operation.status is OperationStatus.INVESTIGATING


def test_approval_pauses_then_resumes_run() -> None:
    state = reduce_run(RunSnapshot.new("run-3"), ModelStarted())
    waiting = reduce_run(state, ApprovalRequested())
    resumed = reduce_run(waiting, RunResumed())

    assert waiting.status is RunStatus.WAITING
    assert resumed.status is RunStatus.RUNNING
    assert state.status is RunStatus.RUNNING


def test_operation_progresses_to_closed_with_outcome() -> None:
    state = reduce_run(RunSnapshot.new("run-4"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="change_apply"))
    state = reduce_run(state, MutationStarted())
    state = reduce_run(state, VerificationStarted(call_id="call-verify"))
    state = reduce_run(
        state,
        OperationClosed(outcome="verified", evidence_references=("evidence://after-change",)),
    )

    assert state.operation is not None
    assert state.operation.status is OperationStatus.CLOSED
    assert state.operation.outcome is not None
    assert state.operation.outcome.value == "verified"
    assert state.operation.evidence_references == ("evidence://after-change",)


def test_terminal_run_cannot_restart() -> None:
    state = reduce_run(RunSnapshot.new("run-5"), ModelStarted())
    state = reduce_run(state, ModelFinished(outcome="responded"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, ModelStarted())


def test_closed_operation_cannot_execute_again() -> None:
    state = reduce_run(RunSnapshot.new("run-6"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="change_apply"))
    state = reduce_run(state, MutationStarted())
    state = reduce_run(state, VerificationStarted(call_id="call-verify"))
    state = reduce_run(
        state,
        OperationClosed(outcome="verified", evidence_references=("evidence://after-change",)),
    )

    with pytest.raises(InvalidTransition):
        reduce_run(state, MutationStarted())


def test_terminal_run_cannot_close_an_operation() -> None:
    state = reduce_run(RunSnapshot.new("run-7"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="telemetry_query"))
    state = reduce_run(state, ModelFinished(outcome="completed"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, OperationClosed(outcome="investigated"))


def test_run_created_keeps_a_new_run_queued() -> None:
    state = reduce_run(RunSnapshot.new("run-8"), RunCreated())

    assert state.status is RunStatus.QUEUED


def test_run_created_rejects_a_running_run() -> None:
    state = reduce_run(RunSnapshot.new("run-9"), ModelStarted())

    with pytest.raises(InvalidTransition):
        reduce_run(state, RunCreated())


def test_run_failed_marks_an_active_run_failed() -> None:
    state = reduce_run(RunSnapshot.new("run-10"), ModelStarted())
    failed = reduce_run(state, RunFailed())

    assert failed.status is RunStatus.FAILED


def test_run_failed_rejects_a_terminal_run() -> None:
    state = reduce_run(RunSnapshot.new("run-11"), ModelStarted())
    state = reduce_run(state, ModelFinished(outcome="responded"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, RunFailed())


def test_run_cancelled_marks_an_active_run_cancelled() -> None:
    state = reduce_run(RunSnapshot.new("run-12"), ModelStarted())
    cancelled = reduce_run(state, RunCancelled())

    assert cancelled.status is RunStatus.CANCELLED


def test_run_cancelled_rejects_a_terminal_run() -> None:
    state = reduce_run(RunSnapshot.new("run-13"), ModelStarted())
    state = reduce_run(state, ModelFinished(outcome="responded"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, RunCancelled())


def test_verified_close_requires_a_verifying_operation() -> None:
    state = reduce_run(RunSnapshot.new("run-14"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="telemetry_query"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, OperationClosed(outcome="verified"))


def test_verified_close_requires_evidence_references() -> None:
    state = reduce_run(RunSnapshot.new("run-15"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="change_apply"))
    state = reduce_run(state, MutationStarted())
    state = reduce_run(state, VerificationStarted(call_id="call-verify"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, OperationClosed(outcome="verified"))


def test_verification_call_id_survives_snapshot_serialization_and_corrective_mutation() -> None:
    """Would fail if a stale verification completion lacked durable call-ID correlation."""
    state = reduce_run(RunSnapshot.new("run-verification-id"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="resource_change"))
    state = reduce_run(state, MutationStarted())
    state = reduce_run(state, VerificationStarted(call_id="call-verify-first"))

    assert state.operation is not None
    assert getattr(state.operation, "expected_verification_call_id", None) == "call-verify-first"
    restored = RunSnapshot.model_validate(state.model_dump(mode="json"))
    assert restored.operation is not None
    assert getattr(restored.operation, "expected_verification_call_id", None) == "call-verify-first"

    corrected = reduce_run(restored, MutationStarted())

    assert corrected.operation is not None
    assert getattr(corrected.operation, "expected_verification_call_id", None) is None
