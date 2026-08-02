"""Deep Agents middleware kept inside the framework integration package."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar, Token
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
)
from langchain_core.messages import AnyMessage, SystemMessage, ToolMessage
from langgraph.types import Command, Interrupt, interrupt

from tianji_ops_agent.agent.budget import BudgetTracker
from tianji_ops_agent.approvals.service import (
    ApprovalBindingMismatch,
    ApprovalDecision,
    ApprovalGrant,
    ApprovalInterruption,
    ApprovalService,
    CheckpointBinding,
    PreparedApproval,
    checkpoint_namespace_path,
)
from tianji_ops_agent.domain.models import ApprovalRequest
from tianji_ops_agent.evidence.redaction import Redactor

_APPROVAL_GRANT: ContextVar[ApprovalGrant | None] = ContextVar(
    "tianji_approval_grant",
    default=None,
)


def current_approval_grant() -> ApprovalGrant | None:
    """Return the in-memory grant scoped to the current approved handler call."""
    return _APPROVAL_GRANT.get()


class ApprovalMiddleware(AgentMiddleware[Any, Any]):
    """Interrupt on gateway approval results and revalidate before execution."""

    name = "tianji_approval"

    def __init__(
        self,
        approvals: ApprovalService,
        *,
        run_id: str,
        operation_id: str | None,
    ) -> None:
        self._approvals = approvals
        self._run_id = run_id
        self._operation_id = operation_id

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        result = await handler(request)
        pending = _approval_request_from_result(result)
        while pending is not None:
            prepared = self._approvals.prepare(pending)
            resumed = ApprovalDecision.model_validate(interrupt(prepared.model_dump(mode="json")))
            checkpoint = CheckpointBinding(
                thread_id=resumed.checkpoint_thread_id,
                checkpoint_namespace=resumed.checkpoint_namespace,
                interrupt_id=resumed.interrupt_id,
            )
            if resumed.approved:
                try:
                    grant = await self._approvals.grant_for(
                        resumed,
                        pending,
                        prepared=prepared,
                        expected_run_id=self._run_id,
                        expected_operation_id=self._operation_id,
                        checkpoint=checkpoint,
                    )
                except ApprovalBindingMismatch:
                    # The call/policy context changed while paused. The next interrupt
                    # creates a new immutable request rather than reusing the old grant.
                    continue
                token = _APPROVAL_GRANT.set(grant)
                try:
                    result = await handler(request)
                finally:
                    _reset_approval_grant(token)
                pending = _approval_request_from_result(result)
                continue
            denied = await self._approvals.denied_result(
                resumed,
                pending,
                expected_run_id=self._run_id,
                expected_operation_id=self._operation_id,
                checkpoint=checkpoint,
            )
            return ToolMessage(
                content=denied.model_dump_json(),
                name=pending.call.name,
                tool_call_id=pending.call.id,
                status="error",
            )
        return result


class DeepAgentCheckpointResumer:
    """Agent-boundary adapter for interrupt-ID keyed async LangGraph resume."""

    def __init__(self, graph_provider: Callable[[CheckpointBinding], Any]) -> None:
        self._graph_provider = graph_provider

    async def resume(
        self,
        binding: CheckpointBinding,
        decisions: Mapping[str, ApprovalDecision],
    ) -> tuple[ApprovalInterruption, ...]:
        graph = self._graph_provider(binding)
        configurable: dict[str, object] = {"thread_id": binding.thread_id}
        namespace_path = checkpoint_namespace_path(binding.checkpoint_namespace)
        if namespace_path:
            configurable["checkpoint_ns"] = "|".join(namespace_path)
        result = await graph.ainvoke(
            Command(
                resume={
                    interrupt_id: decision.model_dump(mode="json")
                    for interrupt_id, decision in decisions.items()
                }
            ),
            config={"configurable": configurable},
        )
        return _approval_interruptions(result, binding)


def _approval_request_from_result(
    result: ToolMessage | Command[Any],
) -> ApprovalRequest | None:
    if not isinstance(result, ToolMessage):
        return None
    content = result.content
    if not isinstance(content, str):
        return None
    try:
        return ApprovalRequest.model_validate_json(content)
    except ValueError:
        return None


def _approval_interruptions(
    result: object,
    binding: CheckpointBinding,
) -> tuple[ApprovalInterruption, ...]:
    if not isinstance(result, Mapping):
        return ()
    raw_interrupts = result.get("__interrupt__")
    candidates: tuple[Interrupt, ...]
    if isinstance(raw_interrupts, Interrupt):
        candidates = (raw_interrupts,)
    elif isinstance(raw_interrupts, list | tuple):
        candidates = tuple(item for item in raw_interrupts if isinstance(item, Interrupt))
    else:
        return ()
    interruptions: list[ApprovalInterruption] = []
    for item in candidates:
        try:
            prepared = PreparedApproval.model_validate(item.value)
        except ValueError:
            continue
        interruptions.append(
            ApprovalInterruption(
                checkpoint=CheckpointBinding(
                    thread_id=binding.thread_id,
                    checkpoint_namespace=binding.checkpoint_namespace,
                    interrupt_id=item.id,
                ),
                prepared=prepared,
            )
        )
    return tuple(interruptions)


def _reset_approval_grant(token: Token[ApprovalGrant | None]) -> None:
    _APPROVAL_GRANT.reset(token)


class RedactingModelMiddleware(AgentMiddleware[Any, Any]):
    """Redact the final assembled request immediately before each Provider call."""

    name = "tianji_redacting_model"

    def __init__(
        self,
        redactor: Redactor,
        budget: BudgetTracker,
        *,
        estimated_cost: float = 0.0,
    ) -> None:
        self._redactor = redactor
        self._budget = budget
        self._estimated_cost = estimated_cost

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        self._budget.check()
        self._budget.record_model_turn(estimated_cost=self._estimated_cost)
        redacted_messages: list[AnyMessage] = [
            self._redact_message(message) for message in request.messages
        ]
        redacted_system = (
            self._redact_message(request.system_message)
            if request.system_message is not None
            else None
        )
        if redacted_system is not None and not isinstance(redacted_system, SystemMessage):
            raise TypeError("redacted system message changed type")
        return await handler(
            request.override(messages=redacted_messages, system_message=redacted_system)
        )

    def _redact_message(self, message: AnyMessage) -> AnyMessage:
        update: dict[str, object] = {
            "content": self._redact_value(message.content),
            "additional_kwargs": self._redact_value(message.additional_kwargs),
            "response_metadata": self._redact_value(message.response_metadata),
        }
        if isinstance(message, ToolMessage):
            update["artifact"] = self._redact_value(message.artifact)
        tool_calls = getattr(message, "tool_calls", None)
        if tool_calls:
            update["tool_calls"] = self._redact_value(tool_calls)
        return message.model_copy(update=update)

    def _redact_value(self, value: object) -> object:
        return json.loads(self._redactor.redact(value).text)
