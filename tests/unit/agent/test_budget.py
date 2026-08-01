from collections.abc import Iterator

import pytest

from tianji_ops_agent.agent.budget import BudgetExceeded, BudgetTracker, RunBudget


def test_repeated_identical_calls_trip_no_progress_budget() -> None:
    """Would fail if an Agent could loop forever on the same ineffective call."""
    tracker = BudgetTracker(RunBudget(max_repeated_tool_signature=2))
    tracker.record_tool_call("resource_query", {"kind": "Pod"})
    tracker.record_tool_call("resource_query", {"kind": "Pod"})

    with pytest.raises(BudgetExceeded, match="repeated tool call"):
        tracker.record_tool_call("resource_query", {"kind": "Pod"})


def test_model_turn_budget_stops_the_next_provider_call() -> None:
    """Would fail if max_model_turns allowed one more provider request than configured."""
    tracker = BudgetTracker(RunBudget(max_model_turns=1))
    tracker.record_model_turn()

    with pytest.raises(BudgetExceeded, match="model turns"):
        tracker.record_model_turn()


def test_tool_and_concurrency_budgets_are_enforced_independently() -> None:
    """Would fail if total and in-flight tool limits were conflated or ignored."""
    tracker = BudgetTracker(RunBudget(max_tool_calls=2, max_concurrent_tool_calls=1))
    tracker.begin_tool_call("query-1", "resource_query", {"kind": "Pod"})
    with pytest.raises(BudgetExceeded, match="concurrent tool calls"):
        tracker.begin_tool_call("query-2", "resource_query", {"kind": "Deployment"})
    tracker.end_tool_call("query-1")
    tracker.record_tool_call("resource_query", {"kind": "Deployment"})

    with pytest.raises(BudgetExceeded, match="tool calls"):
        tracker.record_tool_call("resource_query", {"kind": "Service"})


def test_elapsed_time_and_estimated_cost_are_reported_in_consumption() -> None:
    """Would fail if time/cost breaches omitted the consumed budget needed for escalation."""
    times: Iterator[float] = iter((10.0, 12.5, 16.0))
    tracker = BudgetTracker(
        RunBudget(max_elapsed_seconds=5.0, max_estimated_model_cost=0.25),
        clock=lambda: next(times),
    )
    tracker.record_model_turn(estimated_cost=0.2)
    usage = tracker.usage()

    assert usage.model_turns == 1
    assert usage.estimated_model_cost == 0.2
    assert usage.elapsed_seconds == 2.5
    with pytest.raises(BudgetExceeded, match="elapsed seconds") as breach:
        tracker.check()
    assert breach.value.usage.elapsed_seconds == 6.0
