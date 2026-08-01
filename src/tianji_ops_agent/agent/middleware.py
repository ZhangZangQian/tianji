"""Deep Agents middleware kept inside the framework integration package."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AnyMessage, SystemMessage, ToolMessage

from tianji_ops_agent.agent.budget import BudgetTracker
from tianji_ops_agent.evidence.redaction import Redactor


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
