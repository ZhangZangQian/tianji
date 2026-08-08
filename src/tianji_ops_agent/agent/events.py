"""Stable framework-neutral events emitted by the Agent runtime."""

from typing import Literal

from pydantic import Field

from tianji_ops_agent.domain.models import DomainModel


class AgentEvent(DomainModel):
    """Base event type consumed outside the framework integration package."""

    type: str


class RunStarted(AgentEvent):
    type: Literal["run_started"] = "run_started"
    run_id: str


class MessageDelta(AgentEvent):
    type: Literal["message_delta"] = "message_delta"
    text: str


class ReasoningDelta(AgentEvent):
    type: Literal["reasoning_delta"] = "reasoning_delta"
    text: str


class ToolCallProposed(AgentEvent):
    type: Literal["tool_call_proposed"] = "tool_call_proposed"
    call_id: str
    tool_name: str
    arguments: dict[str, object]


class ToolCallCompleted(AgentEvent):
    type: Literal["tool_call_completed"] = "tool_call_completed"
    call_id: str
    tool_name: str | None = None
    result: object


class ApprovalNeeded(AgentEvent):
    type: Literal["approval_needed"] = "approval_needed"
    request: object
    persisted: bool = Field(default=False, exclude=True)


class RunResumed(AgentEvent):
    type: Literal["run_resumed"] = "run_resumed"
    approval_id: str


class BudgetConsumption(DomainModel):
    model_turns: int
    tool_calls: int
    concurrent_tool_calls: int
    elapsed_seconds: float
    estimated_model_cost: float


class RunFinished(AgentEvent):
    type: Literal["run_finished"] = "run_finished"
    outcome: Literal["responded", "completed", "escalated", "inconclusive"]
    consumed_budget: BudgetConsumption
    evidence: tuple[object, ...] = ()


class RunFailed(AgentEvent):
    type: Literal["run_failed"] = "run_failed"
    error: str
    consumed_budget: BudgetConsumption
    evidence: tuple[object, ...] = ()
