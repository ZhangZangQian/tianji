"""Text-only Deep Agents runtime and framework-neutral stream translation."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents.middleware.filesystem import FilesystemPermission
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from langchain_core.utils.json import parse_partial_json
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Interrupt

from tianji_ops_agent.agent.budget import BudgetExceeded, BudgetTracker
from tianji_ops_agent.agent.contracts import AgentRuntime, RunContext, TextInput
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
from tianji_ops_agent.agent.middleware import ApprovalMiddleware, RedactingModelMiddleware
from tianji_ops_agent.agent.model_gateway import ModelGateway
from tianji_ops_agent.agent.prompts import build_system_prompt
from tianji_ops_agent.approvals.service import (
    ApprovalBindingMismatch,
    ApprovalInterruption,
    ApprovalService,
    CheckpointBinding,
    PreparedApproval,
    canonical_checkpoint_namespace,
)
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.skills.registry import RepositorySkillResolver, SkillRegistry


@dataclass
class _PendingToolCall:
    sequence: int
    call_id: str | None = None
    tool_name: str | None = None
    argument_parts: list[str] = field(default_factory=list)


@dataclass
class _ToolCallAccumulator:
    calls: dict[str, _PendingToolCall] = field(default_factory=dict)
    lane_keys: list[str] = field(default_factory=list)
    next_sequence: int = 0
    next_anonymous: int = 0


ToolProvider = Callable[[RunContext], Sequence[BaseTool | Callable[..., object] | dict[str, Any]]]
WorkspaceFactory = Callable[[RunContext], BackendProtocol | None]
MiddlewareFactory = Callable[
    [RunContext, BudgetTracker],
    Sequence[AgentMiddleware[Any, Any]],
]
ModelTurnCostEstimator = Callable[[RunContext], float]


class DeepAgentRuntime:
    """Construct and execute Deep Agents entirely inside the integration boundary."""

    def __init__(
        self,
        *,
        model_gateway: ModelGateway,
        skill_registry: SkillRegistry | RepositorySkillResolver,
        tool_provider: ToolProvider,
        checkpointer: BaseCheckpointSaver[Any] | bool | None,
        workspace_factory: WorkspaceFactory | None = None,
        middleware_factory: MiddlewareFactory | None = None,
        model_turn_cost_estimator: ModelTurnCostEstimator | None = None,
        redactor: Redactor | None = None,
        approval_service: ApprovalService | None = None,
    ) -> None:
        self._model_gateway = model_gateway
        self._skill_registry = skill_registry
        self._tool_provider = tool_provider
        self._checkpointer = checkpointer
        self._workspace_factory = workspace_factory or (lambda _: None)
        self._redactor = redactor or Redactor()
        self._middleware_factory = middleware_factory or self._default_middleware
        self._model_turn_cost_estimator = model_turn_cost_estimator or (lambda _: 0.0)
        self._approval_service = approval_service

    async def run(self, context: RunContext, input: TextInput) -> AsyncIterator[AgentEvent]:
        """Run one text input and yield only stable application events."""
        tracker = BudgetTracker(context.budget)
        evidence: list[object] = []
        yield RunStarted(run_id=context.run_id)
        try:
            if isinstance(self._skill_registry, RepositorySkillResolver):
                skill_roots = await self._skill_registry.enabled_roots(
                    context.org_id, context.agent_profile
                )
            else:
                skill_roots = self._skill_registry.enabled_roots(context.org_id, context.agent_profile)
            workspace_backend = self._workspace_factory(context)
            skill_sources = _skill_sources(skill_roots)
            backend = (
                _skill_backend(skill_roots, default_backend=workspace_backend)
                if skill_roots
                else workspace_backend
            )
            agent = create_deep_agent(
                model=self._model_gateway.get_model(context.model_profile),
                tools=self._tool_provider(context),
                system_prompt=build_system_prompt(context.operation, locale=context.locale),
                skills=skill_sources or None,
                middleware=self._middleware_factory(context, tracker),
                backend=backend,
                permissions=_skill_permissions(skill_sources),
                checkpointer=self._checkpointer,
                subagents=[],
            )
            proposed_calls: set[str] = set()
            pending_tool_calls = _ToolCallAccumulator()
            stream_input = {"messages": [HumanMessage(content=input.text)]}
            config = {"configurable": {"thread_id": context.run_id}}
            streaming_agent = cast(Any, agent)
            interrupted = False
            approval_service = self._approval_service
            pending_interruptions: dict[tuple[str, str], ApprovalInterruption] = {}
            async for chunk in streaming_agent.astream(
                stream_input,
                stream_mode=["messages", "updates", "custom"],
                subgraphs=True,
                config=config,
            ):
                interrupt_update = _approval_interrupt_update(chunk)
                if interrupt_update is not None:
                    interrupted = True
                    namespace_path, interrupts = interrupt_update
                    if approval_service is None:
                        for item in interrupts:
                            yield ApprovalNeeded(request=item.value)
                    else:
                        checkpoint_namespace = canonical_checkpoint_namespace(namespace_path)
                        for item in interrupts:
                            interruption = ApprovalInterruption(
                                prepared=PreparedApproval.model_validate(item.value),
                                checkpoint=CheckpointBinding(
                                    thread_id=context.run_id,
                                    checkpoint_namespace=checkpoint_namespace,
                                    interrupt_id=item.id,
                                ),
                            )
                            identity = (checkpoint_namespace, item.id)
                            existing = pending_interruptions.get(identity)
                            if existing is not None and existing != interruption:
                                raise ApprovalBindingMismatch(
                                    "checkpoint interrupt repeated with conflicting approval data"
                                )
                            pending_interruptions.setdefault(identity, interruption)
                    continue
                for translated_event in self._translate_chunk(
                    chunk,
                    tracker,
                    proposed_calls,
                    pending_tool_calls,
                    evidence,
                ):
                    yield translated_event
            if approval_service is not None and pending_interruptions:
                approvals = await approval_service.request_batch(
                    tuple(pending_interruptions.values()),
                    run_id=context.run_id,
                    operation_id=context.operation_id,
                )
                for approval in approvals:
                    yield ApprovalNeeded(
                        request={
                            "approval_id": approval.id,
                            "status": approval.status,
                            **approval.request_payload,
                        },
                        persisted=True,
                    )
            if interrupted:
                return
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
    ) -> Sequence[AgentMiddleware[Any, Any]]:
        middleware: list[AgentMiddleware[Any, Any]] = [
            RedactingModelMiddleware(
                self._redactor,
                tracker,
                estimated_cost=self._model_turn_cost_estimator(context),
            )
        ]
        if self._approval_service is not None:
            middleware.append(
                ApprovalMiddleware(
                    self._approval_service,
                    run_id=context.run_id,
                    operation_id=context.operation_id,
                )
            )
        return tuple(middleware)

    def _translate_chunk(
        self,
        chunk: object,
        tracker: BudgetTracker,
        proposed_calls: set[str],
        pending_tool_calls: _ToolCallAccumulator,
        evidence: list[object],
    ) -> list[AgentEvent]:
        if not isinstance(chunk, tuple) or len(chunk) != 3:
            return []
        _, stream_mode, data = chunk
        if stream_mode == "messages":
            return self._translate_message_data(
                data,
                tracker,
                proposed_calls,
                pending_tool_calls,
                evidence,
            )
        return []

    def _translate_message_data(
        self,
        data: object,
        tracker: BudgetTracker,
        proposed_calls: set[str],
        pending_tool_calls: _ToolCallAccumulator,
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
            if isinstance(message, AIMessageChunk):
                self._accumulate_tool_call_chunks(message, pending_tool_calls)
                if message.chunk_position == "last":
                    if pending_tool_calls.calls:
                        events.extend(
                            self._finish_pending_tool_calls(
                                tracker, proposed_calls, pending_tool_calls
                            )
                        )
                    elif message.tool_calls:
                        events.extend(self._propose_tool_calls(message, tracker, proposed_calls))
            else:
                events.extend(self._propose_tool_calls(message, tracker, proposed_calls))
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

    def _accumulate_tool_call_chunks(
        self,
        message: AIMessageChunk,
        pending_tool_calls: _ToolCallAccumulator,
    ) -> None:
        for position, chunk in enumerate(message.tool_call_chunks):
            key = self._tool_call_chunk_key(pending_tool_calls, chunk, position)
            pending = pending_tool_calls.calls.get(key)
            if pending is None:
                pending = _PendingToolCall(sequence=pending_tool_calls.next_sequence)
                pending_tool_calls.next_sequence += 1
                pending_tool_calls.calls[key] = pending
            chunk_id = chunk.get("id")
            chunk_name = chunk.get("name")
            chunk_args = chunk.get("args")
            if isinstance(chunk_id, str) and chunk_id:
                pending.call_id = chunk_id
            if isinstance(chunk_name, str) and chunk_name:
                pending.tool_name = chunk_name
            if isinstance(chunk_args, str):
                pending.argument_parts.append(chunk_args)

    def _tool_call_chunk_key(
        self,
        accumulator: _ToolCallAccumulator,
        chunk: Mapping[str, object],
        position: int,
    ) -> str:
        raw_index = chunk.get("index")
        chunk_id = chunk.get("id")
        if isinstance(raw_index, int):
            key = f"index:{raw_index}"
        elif isinstance(chunk_id, str) and chunk_id:
            key = f"id:{chunk_id}"
        elif position < len(accumulator.lane_keys):
            return accumulator.lane_keys[position]
        else:
            key = f"order:{accumulator.next_anonymous}"
            accumulator.next_anonymous += 1

        if position < len(accumulator.lane_keys):
            previous_key = accumulator.lane_keys[position]
            if (
                previous_key != key
                and previous_key in accumulator.calls
                and key not in accumulator.calls
            ):
                accumulator.calls[key] = accumulator.calls.pop(previous_key)
            accumulator.lane_keys[position] = key
        else:
            accumulator.lane_keys.append(key)
        return key

    def _finish_pending_tool_calls(
        self,
        tracker: BudgetTracker,
        proposed_calls: set[str],
        pending_tool_calls: _ToolCallAccumulator,
    ) -> list[AgentEvent]:
        completed_calls: list[dict[str, object]] = []
        ordered_calls = sorted(
            pending_tool_calls.calls.values(), key=lambda pending: pending.sequence
        )
        for pending in ordered_calls:
            arguments = _parse_tool_arguments(pending.argument_parts)
            completed_calls.append(
                {
                    "id": pending.call_id or f"tool-call-{pending.sequence}",
                    "name": pending.tool_name or "unknown",
                    "args": arguments,
                }
            )
        pending_tool_calls.calls.clear()
        pending_tool_calls.lane_keys.clear()
        pending_tool_calls.next_sequence = 0
        pending_tool_calls.next_anonymous = 0
        return self._propose_calls(completed_calls, tracker, proposed_calls)

    def _propose_tool_calls(
        self,
        message: AIMessage,
        tracker: BudgetTracker,
        proposed_calls: set[str],
    ) -> list[AgentEvent]:
        return self._propose_calls(list(message.tool_calls), tracker, proposed_calls)

    def _propose_calls(
        self,
        calls: Sequence[Mapping[str, object]],
        tracker: BudgetTracker,
        proposed_calls: set[str],
    ) -> list[AgentEvent]:
        events: list[AgentEvent] = []
        for call in calls:
            call_id = str(call.get("id") or f"tool-call-{len(proposed_calls) + 1}")
            if call_id in proposed_calls:
                continue
            arguments = call.get("args", {})
            normalized_arguments = (
                dict(arguments) if isinstance(arguments, Mapping) else {"value": arguments}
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


def _normalize_tool_arguments(parsed: object) -> dict[str, object]:
    if isinstance(parsed, dict):
        return parsed
    return {"value": parsed}


def _parse_tool_arguments(argument_parts: Sequence[str]) -> dict[str, object]:
    joined = "".join(argument_parts)
    strict_candidates = (joined or "{}", *reversed(argument_parts))
    for candidate in strict_candidates:
        try:
            return _normalize_tool_arguments(json.loads(candidate))
        except json.JSONDecodeError:
            continue
    try:
        parsed = parse_partial_json(joined or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError("incomplete tool-call arguments at end of model turn") from exc
    if parsed is None:
        raise ValueError("incomplete tool-call arguments at end of model turn")
    return _normalize_tool_arguments(parsed)


def _interrupt_sequence(value: object) -> tuple[Interrupt, ...]:
    if isinstance(value, Interrupt):
        return (value,)
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        interrupts = tuple(item for item in value if isinstance(item, Interrupt))
        if len(interrupts) != len(value):
            raise TypeError("LangGraph interrupt update contained an invalid item")
        return interrupts
    raise TypeError("LangGraph interrupt update did not contain interrupts")


def _approval_interrupt_update(
    chunk: object,
) -> tuple[tuple[str, ...], tuple[Interrupt, ...]] | None:
    if not isinstance(chunk, tuple) or len(chunk) != 3:
        return None
    namespace, stream_mode, data = chunk
    if stream_mode != "updates" or not isinstance(data, Mapping) or "__interrupt__" not in data:
        return None
    namespace_path = namespace if isinstance(namespace, tuple) else ()
    return namespace_path, _interrupt_sequence(data["__interrupt__"])


_PERSISTED_SKILLS_SOURCE = "/tianji-enabled-skills/"


def _skill_mount_path(root: Path) -> str:
    """Map a Skill root onto the virtual backend path space used by Deep Agents tools.

    File tools operate on virtual paths that start with ``/`` and reject Windows
    absolute paths, so native roots (e.g. ``D:\\code\\...``) must be normalized to
    the same leading-slash, forward-slash form used as the CompositeBackend route
    prefix. Every Skill root is routed through this so sources, mount routes, and
    deny-write permission patterns stay in one consistent path space on all platforms.
    """
    return "/" + root.as_posix().lstrip("/")


def _skill_sources(skill_roots: Sequence[Path]) -> list[str]:
    """Return Deep Agents collection roots without exposing persisted version roots directly."""
    sources = [_skill_mount_path(root) for root in skill_roots if not (root / "SKILL.md").is_file()]
    if any((root / "SKILL.md").is_file() for root in skill_roots):
        sources.append(_PERSISTED_SKILLS_SOURCE)
    return sources


def _skill_backend(
    skill_roots: Sequence[Path], *, default_backend: BackendProtocol | None = None
) -> BackendProtocol:
    """Mount trusted collections and an isolated virtual collection of persisted Skill versions."""
    routes: dict[str, BackendProtocol] = {
        f"{_skill_mount_path(root).rstrip('/')}/": FilesystemBackend(root_dir=root, virtual_mode=True)
        for root in skill_roots
        if not (root / "SKILL.md").is_file()
    }
    persisted_roots = [root for root in skill_roots if (root / "SKILL.md").is_file()]
    if persisted_roots:
        mounted_names: dict[str, int] = {}
        persisted_routes: dict[str, BackendProtocol] = {}
        for root in persisted_roots:
            index = mounted_names.get(root.name, 0) + 1
            mounted_names[root.name] = index
            mounted_name = root.name if index == 1 else f"{root.name}-{index}"
            persisted_routes[f"/{mounted_name}/"] = FilesystemBackend(
                root_dir=root, virtual_mode=True
            )
        routes[_PERSISTED_SKILLS_SOURCE] = CompositeBackend(
            default=StateBackend(), routes=persisted_routes
        )
    return CompositeBackend(default=default_backend or StateBackend(), routes=routes)


def _skill_permissions(skill_sources: Sequence[str]) -> list[FilesystemPermission]:
    """Deny writes into every mounted Skill collection.

    Sources produced by `_skill_sources` are already virtual paths (leading ``/``);
    native paths are normalized defensively so a non-virtual source can never
    reach `FilesystemPermission`, which rejects patterns not starting with ``/``.
    """
    return [
        FilesystemPermission(
            operations=["write"],
            paths=[
                f"{(_skill_mount_path(Path(source)) if not source.startswith('/') else source).rstrip('/')}/**"
            ],
            mode="deny",
        )
        for source in skill_sources
    ]


__all__ = ["AgentRuntime", "DeepAgentRuntime", "RunContext", "TextInput"]
