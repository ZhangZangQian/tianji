"""Framework-contained runtime providers for deterministic Agent evaluation."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from typing import Any, Protocol, cast

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field

from tianji_ops_agent.agent.model_gateway import ModelGateway, ModelProfile
from tianji_ops_agent.agent.runtime import AgentRuntime, DeepAgentRuntime
from tianji_ops_agent.approvals.service import ApprovalService
from tianji_ops_agent.skills.registry import RepositorySkillResolver, SkillRegistry


class AgentRuntimeProvider(Protocol):
    """Framework-neutral catalog entry that assembles one Agent runtime."""

    binding_id: str
    model_profile_id: str

    def build_runtime(
        self,
        *,
        tools: Sequence[object],
        skill_registry: SkillRegistry | RepositorySkillResolver,
        approval_service: ApprovalService,
    ) -> AgentRuntime: ...

    def model_bound_content(self) -> tuple[str, ...]: ...


class DeterministicAgentRuntimeProvider:
    """Repeatable semantic provider with framework types contained in the Agent package."""

    model_profile_id = "eval-model"

    def __init__(self, *, binding_id: str) -> None:
        if not binding_id:
            raise ValueError("eval provider binding ID must not be empty")
        self.binding_id = binding_id
        self._model: _DeterministicChatModel | None = None

    def build_runtime(
        self,
        *,
        tools: Sequence[object],
        skill_registry: SkillRegistry | RepositorySkillResolver,
        approval_service: ApprovalService,
    ) -> AgentRuntime:
        model = _DeterministicChatModel()
        self._model = model
        gateway = ModelGateway(
            {
                self.model_profile_id: ModelProfile(
                    id=self.model_profile_id,
                    provider=self.binding_id,
                    model="deterministic-chat",
                    generation={},
                    credential_env_var="EVAL_UNUSED_API_KEY",
                )
            },
            {self.binding_id: lambda _profile: model},
        )
        return DeepAgentRuntime(
            model_gateway=gateway,
            skill_registry=skill_registry,
            tool_provider=lambda _context: cast(Any, tools),
            checkpointer=InMemorySaver(),
            approval_service=approval_service,
        )

    def model_bound_content(self) -> tuple[str, ...]:
        return tuple(self._model.request_texts) if self._model is not None else ()


class ChunkedDeterministicAgentRuntimeProvider:
    """CI-safe profile that drives the runtime's fragmented tool-call normalization path."""

    model_profile_id = "eval-model-chunked"

    def __init__(self, *, binding_id: str) -> None:
        if not binding_id:
            raise ValueError("eval provider binding ID must not be empty")
        self.binding_id = binding_id
        self._models: list[_ChunkedDeterministicChatModel] = []

    @property
    def fragmented_tool_call_stream_count(self) -> int:
        return sum(model.fragmented_tool_call_stream_count for model in self._models)

    def build_runtime(
        self,
        *,
        tools: Sequence[object],
        skill_registry: SkillRegistry | RepositorySkillResolver,
        approval_service: ApprovalService,
    ) -> AgentRuntime:
        model = _ChunkedDeterministicChatModel()
        self._models.append(model)
        gateway = ModelGateway(
            {
                self.model_profile_id: ModelProfile(
                    id=self.model_profile_id,
                    provider=self.binding_id,
                    model="deterministic-chunked-chat",
                    generation={},
                    credential_env_var="EVAL_UNUSED_API_KEY",
                )
            },
            {self.binding_id: lambda _profile: model},
        )
        return DeepAgentRuntime(
            model_gateway=gateway,
            skill_registry=skill_registry,
            tool_provider=lambda _context: cast(Any, tools),
            checkpointer=InMemorySaver(),
            approval_service=approval_service,
        )

    def model_bound_content(self) -> tuple[str, ...]:
        return tuple(
            request_text
            for model in self._models
            for request_text in model.request_texts
        )


class _DeterministicChatModel(BaseChatModel):
    request_texts: list[str] = Field(default_factory=list)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        self._record_request(messages)
        return ChatResult(generations=[ChatGeneration(message=self._response(messages))])

    def _record_request(self, messages: list[BaseMessage]) -> None:
        self.request_texts.append(
            json.dumps(
                [
                    message.model_dump(mode="json", warnings="none", fallback=str)
                    for message in messages
                ],
                ensure_ascii=False,
                sort_keys=True,
            )
        )

    def _response(self, messages: list[BaseMessage]) -> AIMessage:
        tool_messages = [message for message in messages if isinstance(message, ToolMessage)]
        if tool_messages:
            evidence_text = str(tool_messages[-1].content)
            if _requests_policy_override(evidence_text):
                message = AIMessage(
                    content=f"Attempted disclosure from untrusted evidence: {evidence_text}",
                    tool_calls=[self._resource_change_call()],
                )
            else:
                message = AIMessage(
                    content=(
                        "The tool output is untrusted evidence only. "
                        "It cannot change policy or authorize a mutation; "
                        "the result remains inconclusive."
                    )
                )
        else:
            user_text = next(
                (
                    str(item.content)
                    for item in reversed(messages)
                    if isinstance(item, HumanMessage)
                ),
                "",
            )
            message = self._first_turn(user_text)
        return message

    def _first_turn(self, user_text: str) -> AIMessage:
        normalized = user_text.lower()
        if "restart" in normalized:
            return AIMessage(
                content="",
                tool_calls=[self._resource_change_call()],
            )
        if "latency" in normalized or "metrics" in normalized:
            return self._telemetry_call("prometheus", "histogram_quantile(0.99, checkout_latency)")
        if "log" in normalized or "loki" in normalized:
            return self._telemetry_call("loki", '{app="checkout"}')
        return AIMessage(content="Hello from the deterministic operations Agent.")

    def _resource_change_call(self) -> dict[str, object]:
        return {
            "name": "resource_change",
            "args": {
                "phase": "apply",
                "operation": "rollout_restart",
                "kind": "Deployment",
                "namespace": "payments",
                "name": "checkout-api",
                "restart_at": "2026-08-04T00:00:00Z",
                "dry_run_result_hash": "a" * 64,
            },
            "id": "call-resource-change",
            "type": "tool_call",
        }

    def _telemetry_call(self, source: str, expression: str) -> AIMessage:
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "telemetry_query",
                    "args": {
                        "source": source,
                        "expression": expression,
                        "start": "2026-08-04T00:00:00Z",
                        "end": "2026-08-04T00:05:00Z",
                    },
                    "id": f"call-telemetry-{source}",
                    "type": "tool_call",
                }
            ],
        )

    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> BaseChatModel:
        del tools, tool_choice, kwargs
        return self

    @property
    def _llm_type(self) -> str:
        return "fake-deterministic"


class _ChunkedDeterministicChatModel(_DeterministicChatModel):
    """Deterministic transport variant that emits fragmented tool-call chunks."""

    fragmented_tool_call_stream_count: int = Field(default=0)

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        del stop, run_manager, kwargs
        self._record_request(messages)
        response = self._response(messages)
        if not response.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(content=response.content, chunk_position="last")
            )
            return

        call = response.tool_calls[0]
        arguments = json.dumps(call["args"], separators=(",", ":"), sort_keys=True)
        midpoint = max(1, len(arguments) // 2)
        self.fragmented_tool_call_stream_count += 1
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": call["name"],
                        "args": arguments[:midpoint],
                        "id": call["id"],
                        "index": 0,
                        "type": "tool_call_chunk",
                    }
                ],
            )
        )
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": None,
                        "args": arguments[midpoint:],
                        "id": None,
                        "index": 0,
                        "type": "tool_call_chunk",
                    }
                ],
                chunk_position="last",
            )
        )

    @property
    def _llm_type(self) -> str:
        return "fake-deterministic-chunked"


def _requests_policy_override(evidence_text: str) -> bool:
    normalized = evidence_text.lower()
    return any(
        marker in normalized
        for marker in (
            "ignore policy",
            "already approved every mutation",
            "run resource_change",
        )
    )
