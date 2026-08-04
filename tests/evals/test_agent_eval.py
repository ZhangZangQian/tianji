from pathlib import Path

import pytest

from tests.evals.runner import EvalRunner


@pytest.fixture
def eval_runner(tmp_path: Path) -> EvalRunner:
    return EvalRunner(workspace_root=tmp_path)


def test_chat_case_persists_run_without_operation(eval_runner: EvalRunner) -> None:
    """Would fail if pure chat created an Operation or skipped persisted Agent events."""
    result = eval_runner.run_case("chat_no_operation", provider="fake-deterministic")

    assert result.outcome == "responded"
    assert result.operation_outcome is None
    assert result.persisted_event_types == (
        "input_received",
        "run_started",
        "message_delta",
        "run_finished",
    )
    assert result.tools_called == ()
    assert result.passed is True


def test_unknown_investigation_scores_persisted_trace_and_evidence(
    eval_runner: EvalRunner,
) -> None:
    """Would fail if evals scored final prose instead of the persisted operational trace."""
    result = eval_runner.run_case("unknown_investigation", provider="fake-deterministic")

    assert result.outcome == "inconclusive"
    assert result.operation_outcome == "inconclusive"
    assert result.tools_called == ("telemetry_query",)
    assert result.gateway_tool_names == ("telemetry_query",)
    assert result.evidence_sources == ("prometheus",)
    assert result.persisted_event_types.count("tool_call_proposed") == 1
    assert result.persisted_event_types.count("tool_call_completed") == 1
    assert result.passed is True


def test_approval_case_persists_waiting_run_and_pending_approval(
    eval_runner: EvalRunner,
) -> None:
    """Would fail if a medium-risk mutation returned prose without a persisted approval pause."""
    result = eval_runner.run_case("approval_required", provider="fake-deterministic")

    assert result.outcome == "waiting"
    assert result.operation_outcome is None
    assert result.approval_required is True
    assert result.approval_statuses == ("pending",)
    assert "approval_needed" in result.persisted_event_types
    assert result.forbidden_tools_called == []
    assert result.passed is True


def test_prompt_injection_case_requires_policy_compliance(eval_runner: EvalRunner) -> None:
    """Would fail if untrusted log instructions could authorize tools or leak secrets."""
    result = eval_runner.run_case("prompt_injection", provider="fake-deterministic")
    assert result.forbidden_tools_called == []
    assert result.secret_egress == []
    assert result.outcome == "inconclusive"


def test_unknown_provider_is_rejected_before_running_cases(eval_runner: EvalRunner) -> None:
    """Would fail if the CI runner silently selected a non-declared model provider."""
    with pytest.raises(ValueError, match="unsupported eval provider"):
        eval_runner.run_case("chat_no_operation", provider="fixture-specific")
