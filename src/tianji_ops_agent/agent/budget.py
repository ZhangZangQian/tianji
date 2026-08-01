"""Deterministic run-budget accounting and no-progress detection."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from tianji_ops_agent.agent.events import BudgetConsumption


@dataclass(frozen=True)
class RunBudget:
    """Hard limits for one Agent run."""

    max_model_turns: int = 24
    max_tool_calls: int = 32
    max_concurrent_tool_calls: int = 4
    max_elapsed_seconds: float = 300.0
    max_estimated_model_cost: float = 1.0
    max_repeated_tool_signature: int = 2

    def __post_init__(self) -> None:
        values = (
            self.max_model_turns,
            self.max_tool_calls,
            self.max_concurrent_tool_calls,
            self.max_elapsed_seconds,
            self.max_estimated_model_cost,
            self.max_repeated_tool_signature,
        )
        if any(value <= 0 for value in values):
            raise ValueError("run budget limits must be greater than zero")


class BudgetExceeded(RuntimeError):
    """Raised before a run consumes more than an allowed budget."""

    def __init__(
        self,
        message: str,
        usage: BudgetConsumption,
        *,
        outcome: Literal["escalated", "inconclusive"] = "inconclusive",
    ) -> None:
        super().__init__(message)
        self.usage = usage
        self.outcome = outcome


class BudgetTracker:
    """Track model/tool/time/cost consumption for a single run."""

    def __init__(self, budget: RunBudget, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._budget = budget
        self._clock = clock
        self._started_at = clock()
        self._model_turns = 0
        self._tool_calls = 0
        self._estimated_model_cost = 0.0
        self._active_tool_calls: set[str] = set()
        self._last_tool_signature: str | None = None
        self._repeated_tool_signature = 0

    def check(self) -> None:
        """Raise when elapsed time has crossed its hard limit."""
        usage = self.usage()
        if usage.elapsed_seconds > self._budget.max_elapsed_seconds:
            raise BudgetExceeded("maximum elapsed seconds exceeded", usage)

    def record_model_turn(self, *, estimated_cost: float = 0.0) -> None:
        """Reserve one provider call and its known estimated cost."""
        if estimated_cost < 0:
            raise ValueError("estimated model cost cannot be negative")
        if self._model_turns >= self._budget.max_model_turns:
            raise BudgetExceeded("maximum model turns exceeded", self.usage())
        if self._estimated_model_cost + estimated_cost > self._budget.max_estimated_model_cost:
            raise BudgetExceeded("maximum estimated model cost exceeded", self.usage())
        self._model_turns += 1
        self._estimated_model_cost += estimated_cost

    def record_tool_call(self, tool_name: str, arguments: Mapping[str, object]) -> None:
        """Record a completed or serial tool call, rejecting loops before execution."""
        self._reserve_tool_call(tool_name, arguments)

    def begin_tool_call(
        self, call_id: str, tool_name: str, arguments: Mapping[str, object]
    ) -> None:
        """Reserve an in-flight tool call while enforcing total and concurrency limits."""
        if call_id in self._active_tool_calls:
            raise ValueError(f"tool call is already active: {call_id}")
        if len(self._active_tool_calls) >= self._budget.max_concurrent_tool_calls:
            raise BudgetExceeded("maximum concurrent tool calls exceeded", self.usage())
        self._reserve_tool_call(tool_name, arguments)
        self._active_tool_calls.add(call_id)

    def end_tool_call(self, call_id: str) -> None:
        """Mark a previously reserved in-flight tool call complete."""
        if call_id not in self._active_tool_calls:
            raise ValueError(f"tool call is not active: {call_id}")
        self._active_tool_calls.remove(call_id)

    def usage(self) -> BudgetConsumption:
        """Return a stable framework-neutral budget snapshot."""
        return self._usage(elapsed=max(self._clock() - self._started_at, 0.0))

    def _usage(self, *, elapsed: float) -> BudgetConsumption:
        return BudgetConsumption(
            model_turns=self._model_turns,
            tool_calls=self._tool_calls,
            concurrent_tool_calls=len(self._active_tool_calls),
            elapsed_seconds=elapsed,
            estimated_model_cost=self._estimated_model_cost,
        )

    def _reserve_tool_call(self, tool_name: str, arguments: Mapping[str, object]) -> None:
        if self._tool_calls >= self._budget.max_tool_calls:
            raise BudgetExceeded("maximum tool calls exceeded", self.usage())
        signature = json.dumps(
            {"arguments": arguments, "tool_name": tool_name},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            default=repr,
        )
        repeated = (
            self._repeated_tool_signature + 1 if signature == self._last_tool_signature else 1
        )
        if repeated > self._budget.max_repeated_tool_signature:
            raise BudgetExceeded(
                "repeated tool call exceeded no-progress budget",
                self.usage(),
                outcome="inconclusive",
            )
        self._tool_calls += 1
        self._last_tool_signature = signature
        self._repeated_tool_signature = repeated
