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
    state = reduce_run(state, VerificationStarted())
    state = reduce_run(state, OperationClosed(outcome="verified"))

    assert state.operation is not None
    assert state.operation.status is OperationStatus.CLOSED
    assert state.operation.outcome is not None
    assert state.operation.outcome.value == "verified"


def test_terminal_run_cannot_restart() -> None:
    state = reduce_run(RunSnapshot.new("run-5"), ModelStarted())
    state = reduce_run(state, ModelFinished(outcome="responded"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, ModelStarted())


def test_closed_operation_cannot_execute_again() -> None:
    state = reduce_run(RunSnapshot.new("run-6"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="change_apply"))
    state = reduce_run(state, MutationStarted())
    state = reduce_run(state, VerificationStarted())
    state = reduce_run(state, OperationClosed(outcome="verified"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, MutationStarted())


def test_terminal_run_cannot_close_an_operation() -> None:
    state = reduce_run(RunSnapshot.new("run-7"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="telemetry_query"))
    state = reduce_run(state, ModelFinished(outcome="completed"))

    with pytest.raises(InvalidTransition):
        reduce_run(state, OperationClosed(outcome="investigated"))
