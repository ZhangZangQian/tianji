"""Text-only Deep Agents runtime and framework-neutral stream translation."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents.middleware.filesystem import FilesystemPermission
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver

from tianji_ops_agent.agent.budget import BudgetExceeded, BudgetTracker, RunBudget
from tianji_ops_agent.agent.events import (
    AgentEvent,
    ApprovalNeeded,
    MessageDelta,
    RunFailed,
    RunFinished,
    RunStarted,
    ToolCallCompleted,
    ToolCallProposed,
)
from tianji_ops_agent.agent.middleware import RedactingModelMiddleware
from tianji_ops_agent.agent.model_gateway import ModelGateway
from tianji_ops_agent.agent.prompts import build_system_prompt
from tianji_ops_agent.domain.states import OperationSnapshot
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.skills.registry import SkillRegistry


@dataclass(frozen=True)
class RunContext:
    """Framework-neutral inputs required to assemble one Agent run."""

    run_id: str
    org_id: str
    agent_profile: str
    model_profile: str
    operation: OperationSnapshot | None = None
    budget: RunBudget = field(default_factory=RunBudget)


@dataclass(frozen=True)
class TextInput:
    """A text-only input accepted without requiring an Operation."""

    text: str


class AgentRuntime(Protocol):
    """Framework-neutral runtime interface consumed by session/API layers."""

    def run(self, context: RunContext, input: TextInput) -> AsyncIterator[AgentEvent]: ...


ToolProvider = Callable[[RunContext], Sequence[BaseTool | Callable[..., object] | dict[str, Any]]]
WorkspaceFactory = Callable[[RunContext], BackendProtocol | None]
MiddlewareFactory = Callable[[RunContext, BudgetTracker], Sequence[RedactingModelMiddleware]]


class DeepAgentRuntime:
    """Construct and execute Deep Agents entirely inside the integration boundary."""

    def __init__(
        self,
        *,
        model_gateway: ModelGateway,
        skill_registry: SkillRegistry,
        tool_provider: ToolProvider,
        checkpointer: BaseCheckpointSaver[Any] | bool | None,
        workspace_factory: WorkspaceFactory | None = None,
        middleware_factory: MiddlewareFactory | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        self._model_gateway = model_gateway
        self._skill_registry = skill_registry
        self._tool_provider = tool_provider
        self._checkpointer = checkpointer
        self._workspace_factory = workspace_factory or (lambda _: None)
        self._redactor = redactor or Redactor()
        self._middleware_factory = middleware_factory or self._default_middleware

    async def run(self, context: RunContext, input: TextInput) -> AsyncIterator[AgentEvent]:
        """Run one text input and yield only stable application events."""
        tracker = BudgetTracker(context.budget)
        evidence: list[object] = []
        yield RunStarted(run_id=context.run_id)
        try:
            skill_roots = self._skill_registry.enabled_roots(context.org_id, context.agent_profile)
            backend = self._workspace_factory(context)
            if backend is None and skill_roots:
                backend = _skill_backend(skill_roots)
            agent = create_deep_agent(
                model=self._model_gateway.get_model(context.model_profile),
                tools=self._tool_provider(context),
                system_prompt=build_system_prompt(context.operation),
                skills=[str(path) for path in skill_roots] or None,
                middleware=self._middleware_factory(context, tracker),
                backend=backend,
                permissions=_skill_permissions(skill_roots),
                checkpointer=self._checkpointer,
                subagents=[],
            )
            proposed_calls: set[str] = set()
            stream_input = {"messages": [HumanMessage(content=input.text)]}
            config = {"configurable": {"thread_id": context.run_id}}
            streaming_agent = cast(Any, agent)
            async for chunk in streaming_agent.astream(
                stream_input,
                stream_mode=["messages", "updates", "custom"],
                subgraphs=True,
                config=config,
            ):
                for event in self._translate_chunk(chunk, tracker, proposed_calls, evidence):
                    yield event
            tracker.check()
            yield RunFinished(
                outcome="responded" if context.operation is None else "completed",
                consumed_budget=tracker.usage(),
                evidence=tuple(evidence),
            )
        except BudgetExceeded as exc:
            yield RunFinished(
                outcome=exc.outcome,
                consumed_budget=exc.usage,
                evidence=tuple(evidence),
            )
        except Exception as exc:  # noqa: BLE001 - runtime boundary translates framework failures
            yield RunFailed(
                error=str(exc),
                consumed_budget=tracker.usage(),
                evidence=tuple(evidence),
            )

    def _default_middleware(
        self, context: RunContext, tracker: BudgetTracker
    ) -> Sequence[RedactingModelMiddleware]:
        del context
        return (RedactingModelMiddleware(self._redactor, tracker),)

    def _translate_chunk(
        self,
        chunk: object,
        tracker: BudgetTracker,
        proposed_calls: set[str],
        evidence: list[object],
    ) -> list[AgentEvent]:
        if not isinstance(chunk, tuple) or len(chunk) != 3:
            return []
        _, stream_mode, data = chunk
        if stream_mode == "messages":
            return self._translate_message_data(data, tracker, proposed_calls, evidence)
        if stream_mode == "updates" and isinstance(data, Mapping) and "__interrupt__" in data:
            return [ApprovalNeeded(request=data["__interrupt__"])]
        return []

    def _translate_message_data(
        self,
        data: object,
        tracker: BudgetTracker,
        proposed_calls: set[str],
        evidence: list[object],
    ) -> list[AgentEvent]:
        if not isinstance(data, tuple) or len(data) != 2:
            return []
        message, _ = data
        if isinstance(message, AIMessage):
            events: list[AgentEvent] = []
            text = _message_text(message)
            if text:
                events.append(MessageDelta(text=text))
            for call in message.tool_calls:
                call_id = str(call.get("id") or f"tool-call-{len(proposed_calls) + 1}")
                if call_id in proposed_calls:
                    continue
                arguments = call.get("args", {})
                normalized_arguments = (
                    arguments if isinstance(arguments, dict) else {"value": arguments}
                )
                tool_name = str(call.get("name", "unknown"))
                tracker.begin_tool_call(call_id, tool_name, normalized_arguments)
                proposed_calls.add(call_id)
                events.append(
                    ToolCallProposed(
                        call_id=call_id,
                        tool_name=tool_name,
                        arguments=normalized_arguments,
                    )
                )
            return events
        if isinstance(message, ToolMessage):
            call_id = message.tool_call_id
            if call_id in proposed_calls:
                tracker.end_tool_call(call_id)
            result = message.content
            evidence.append(result)
            return [
                ToolCallCompleted(
                    call_id=call_id,
                    tool_name=message.name,
                    result=result,
                )
            ]
        return []


def _message_text(message: BaseMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    text_parts: list[str] = []
    for block in message.content:
        if isinstance(block, str):
            text_parts.append(block)
        elif isinstance(block, Mapping) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                text_parts.append(text)
    return "".join(text_parts)


def _skill_backend(skill_roots: Sequence[Path]) -> BackendProtocol:
    routes: dict[str, BackendProtocol] = {
        f"{root.as_posix().rstrip('/')}/": FilesystemBackend(root_dir=root, virtual_mode=True)
        for root in skill_roots
    }
    return CompositeBackend(default=StateBackend(), routes=routes)


def _skill_permissions(skill_roots: Sequence[Path]) -> list[FilesystemPermission]:
    return [
        FilesystemPermission(
            operations=["write"],
            paths=[f"{root.as_posix().rstrip('/')}/**"],
            mode="deny",
        )
        for root in skill_roots
    ]
