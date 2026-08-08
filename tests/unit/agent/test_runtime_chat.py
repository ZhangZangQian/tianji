import json
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from langgraph.types import Interrupt
from pydantic import Field

from tianji_ops_agent.agent.budget import RunBudget
from tianji_ops_agent.agent.events import ApprovalNeeded
from tianji_ops_agent.agent.model_gateway import ModelGateway
from tianji_ops_agent.agent.prompts import build_system_prompt
from tianji_ops_agent.agent.runtime import DeepAgentRuntime, RunContext, TextInput
from tianji_ops_agent.approvals.service import (
    ApprovalInterruption,
    CheckpointBinding,
    PreparedApproval,
)
from tianji_ops_agent.domain.states import OperationSnapshot, OperationStatus
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.storage.repositories import ApprovalRecord


class CapturingChatModel(BaseChatModel):
    responses: Iterator[str | AIMessage]
    request_texts: list[str] = Field(default_factory=list)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        self.request_texts.append("\n".join(str(message.content) for message in messages))
        response = next(self.responses)
        message = AIMessage(content=response) if isinstance(response, str) else response
        return ChatResult(generations=[ChatGeneration(message=message)])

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
        return "capturing-fake"


class FragmentedToolCallChatModel(CapturingChatModel):
    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        del stop, run_manager, kwargs
        self.request_texts.append("\n".join(str(message.content) for message in messages))
        if any(isinstance(message, ToolMessage) for message in messages):
            yield ChatGenerationChunk(
                message=AIMessageChunk(content="Fragment handled", chunk_position="last")
            )
            return
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": "resource_query",
                        "args": '{"kind":',
                        "id": "call-fragmented",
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
                        "args": '"Pod"}',
                        "id": None,
                        "index": None,
                        "type": "tool_call_chunk",
                    }
                ],
                chunk_position="last",
            )
        )


class ToolCallChunkSequenceChatModel(CapturingChatModel):
    chunks: tuple[AIMessageChunk, ...]

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        del stop, run_manager, kwargs
        self.request_texts.append("\n".join(str(message.content) for message in messages))
        if any(isinstance(message, ToolMessage) for message in messages):
            yield ChatGenerationChunk(
                message=AIMessageChunk(content="Tool handled", chunk_position="last")
            )
            return
        for chunk in self.chunks:
            yield ChatGenerationChunk(message=chunk)


class MultipleUnindexedToolCallsChatModel(CapturingChatModel):
    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        del stop, run_manager, kwargs
        self.request_texts.append("\n".join(str(message.content) for message in messages))
        if sum(isinstance(message, ToolMessage) for message in messages) >= 2:
            yield ChatGenerationChunk(
                message=AIMessageChunk(content="Both handled", chunk_position="last")
            )
            return
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": "resource_query",
                        "args": '{"kind":',
                        "id": "call-pod",
                        "index": None,
                        "type": "tool_call_chunk",
                    },
                    {
                        "name": "resource_query",
                        "args": '{"kind":',
                        "id": "call-service",
                        "index": None,
                        "type": "tool_call_chunk",
                    },
                ],
            )
        )
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": None,
                        "args": '"Pod"}',
                        "id": None,
                        "index": None,
                        "type": "tool_call_chunk",
                    },
                    {
                        "name": None,
                        "args": '"Service"}',
                        "id": None,
                        "index": None,
                        "type": "tool_call_chunk",
                    },
                ],
                chunk_position="last",
            )
        )


class FakeModelGateway(ModelGateway):
    def __init__(self, model: BaseChatModel) -> None:
        self._model = model

    def get_model(self, profile_id: str) -> BaseChatModel:
        assert profile_id == "test-model"
        return self._model


def _run_context(run_id: str, operation: OperationSnapshot | None = None) -> RunContext:
    return RunContext(
        run_id=run_id,
        org_id="org-1",
        agent_profile="triage",
        model_profile="test-model",
        operation=operation,
    )


def _runtime(
    model: CapturingChatModel,
    tmp_path: Path,
    *,
    tools: Sequence[Any] = (),
    model_turn_cost_estimator: Any = None,
) -> DeepAgentRuntime:
    return DeepAgentRuntime(
        model_gateway=FakeModelGateway(model),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: tools,
        checkpointer=None,
        model_turn_cost_estimator=model_turn_cost_estimator,
    )


async def test_plain_chat_streams_response_without_operation(tmp_path: Path) -> None:
    """Would fail if ordinary chat created an Operation or leaked framework stream types."""
    model = CapturingChatModel(responses=iter(("Hello back",)))
    events = [
        event
        async for event in _runtime(model, tmp_path).run(
            _run_context("run-1"), TextInput(text="hello")
        )
    ]

    assert [event.type for event in events] == [
        "run_started",
        "message_delta",
        "run_finished",
    ]
    assert events[1].model_dump() == {"type": "message_delta", "text": "Hello back"}
    assert not any(event.type == "operation_created" for event in events)


async def test_reasoning_and_text_blocks_emit_in_presentation_order(tmp_path: Path) -> None:
    """Would fail if explicit reasoning were dropped, reordered, or leaked metadata."""
    model = CapturingChatModel(
        responses=iter(
            (
                AIMessage(
                    content=[
                        {
                            "type": "reasoning",
                            "reasoning": "Check cluster health.",
                            "extras": {"signature": "must-not-leak"},
                        },
                        {"type": "text", "text": "Both clusters are healthy."},
                    ]
                ),
            )
        )
    )

    events = [
        event
        async for event in _runtime(model, tmp_path).run(
            _run_context("run-reasoning"), TextInput(text="check clusters")
        )
    ]

    assert [event.type for event in events] == [
        "run_started",
        "reasoning_delta",
        "message_delta",
        "run_finished",
    ]
    assert events[1].model_dump() == {
        "type": "reasoning_delta",
        "text": "Check cluster health.",
    }
    assert "must-not-leak" not in json.dumps(events[1].model_dump())


async def test_model_middleware_redacts_user_evidence_before_provider_call(
    tmp_path: Path,
) -> None:
    """Would fail if a credential-shaped value reached the Provider request boundary."""
    model = CapturingChatModel(responses=iter(("Safe response",)))

    _ = [
        event
        async for event in _runtime(model, tmp_path).run(
            _run_context("run-2"), TextInput(text="token=secret-value")
        )
    ]

    assert model.request_texts
    assert "secret-value" not in model.request_texts[-1]
    assert "[REDACTED]" in model.request_texts[-1]


async def test_runtime_discovers_skills_from_the_enabled_administrator_root(
    tmp_path: Path,
) -> None:
    """Would fail if Deep Agents could not read an assigned administrator Skill root."""
    skill = tmp_path / "pod-health"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: pod-health\ndescription: Inspect sentinel-workload health.\n---\n",
        encoding="utf-8",
    )
    model = CapturingChatModel(responses=iter(("Skill found",)))

    _ = [
        event
        async for event in _runtime(model, tmp_path).run(
            _run_context("run-skills"), TextInput(text="inspect workloads")
        )
    ]

    assert "sentinel-workload" in model.request_texts[-1]


async def test_model_middleware_redacts_tool_result_before_the_next_provider_call(
    tmp_path: Path,
) -> None:
    """Would fail if sensitive ToolResult evidence entered the next Provider request."""

    @tool
    def collect_evidence() -> dict[str, str]:
        """Return captured diagnostic evidence."""
        return {"token": "tool-secret-value", "status": "ready"}

    model = CapturingChatModel(
        responses=iter(
            (
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "collect_evidence",
                            "args": {},
                            "id": "call-1",
                            "type": "tool_call",
                        }
                    ],
                ),
                "Evidence reviewed",
            )
        )
    )

    events = [
        event
        async for event in _runtime(model, tmp_path, tools=(collect_evidence,)).run(
            _run_context("run-tool-redaction"), TextInput(text="collect evidence")
        )
    ]

    assert [event.type for event in events] == [
        "run_started",
        "tool_call_proposed",
        "tool_call_completed",
        "message_delta",
        "run_finished",
    ]
    assert len(model.request_texts) == 2
    assert "tool-secret-value" not in model.request_texts[-1]
    assert "[REDACTED]" in model.request_texts[-1]


async def test_model_middleware_redacts_compound_tool_result_keys_without_false_positives(
    tmp_path: Path,
) -> None:
    """Would fail if serialized compound credential keys bypassed Provider redaction."""

    @tool
    def collect_compound_evidence() -> dict[str, str]:
        """Return diagnostic evidence with sensitive and safe compound keys."""
        return {
            "access_token": "access-value",
            "client_secret": "client-value",
            "db_password": "database-value",
            "session_cookie": "session-value",
            "tokenizer": "safe-tokenizer",
            "secretary": "safe-secretary",
            "passwordless": "safe-passwordless",
        }

    model = CapturingChatModel(
        responses=iter(
            (
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "collect_compound_evidence",
                            "args": {},
                            "id": "call-compound",
                            "type": "tool_call",
                        }
                    ],
                ),
                "Evidence reviewed",
            )
        )
    )

    _ = [
        event
        async for event in _runtime(model, tmp_path, tools=(collect_compound_evidence,)).run(
            _run_context("run-compound"), TextInput(text="collect evidence")
        )
    ]

    provider_request = model.request_texts[-1]
    assert all(
        secret not in provider_request
        for secret in ("access-value", "client-value", "database-value", "session-value")
    )
    assert all(
        safe in provider_request
        for safe in ("safe-tokenizer", "safe-secretary", "safe-passwordless")
    )


async def test_fragmented_tool_arguments_emit_one_complete_proposal(tmp_path: Path) -> None:
    """Would fail if partial AIMessageChunk arguments were reserved as complete calls."""

    @tool
    def resource_query(kind: str) -> str:
        """Query one resource kind."""
        return f"queried {kind}"

    model = FragmentedToolCallChatModel(responses=iter(()))

    events = [
        event
        async for event in _runtime(model, tmp_path, tools=(resource_query,)).run(
            _run_context("run-fragmented"), TextInput(text="query pods")
        )
    ]

    proposals = [event for event in events if event.type == "tool_call_proposed"]
    assert len(proposals) == 1
    assert proposals[0].arguments == {"kind": "Pod"}
    assert [event.type for event in events].count("tool_call_completed") == 1


async def test_repeated_complete_tool_arguments_use_terminal_json(tmp_path: Path) -> None:
    """Would fail if repeated complete chunks were concatenated instead of recovered."""

    @tool
    def resource_query(kind: str) -> str:
        """Query one resource kind."""
        return f"queried {kind}"

    chunks = (
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": "resource_query",
                    "args": '{"kind":"Pod"}',
                    "id": "call-repeated",
                    "index": 0,
                    "type": "tool_call_chunk",
                }
            ],
        ),
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": None,
                    "args": '{"kind":"Pod"}',
                    "id": None,
                    "index": 0,
                    "type": "tool_call_chunk",
                }
            ],
            chunk_position="last",
        ),
    )

    events = [
        event
        async for event in _runtime(
            ToolCallChunkSequenceChatModel(responses=iter(()), chunks=chunks),
            tmp_path,
            tools=(resource_query,),
        ).run(_run_context("run-repeated"), TextInput(text="query pods"))
    ]

    proposals = [event for event in events if event.type == "tool_call_proposed"]
    assert not any(event.type == "run_failed" for event in events)
    assert len(proposals) == 1
    assert proposals[0].arguments == {"kind": "Pod"}
    assert [event.type for event in events].count("tool_call_completed") == 1


async def test_cumulative_complete_tool_arguments_use_terminal_json(tmp_path: Path) -> None:
    """Would fail if a complete terminal chunk were appended to its partial prefix."""

    @tool
    def resource_query(kind: str) -> str:
        """Query one resource kind."""
        return f"queried {kind}"

    chunks = (
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": "resource_query",
                    "args": '{"kind":',
                    "id": "call-cumulative",
                    "index": 0,
                    "type": "tool_call_chunk",
                }
            ],
        ),
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": None,
                    "args": '{"kind":"Pod"}',
                    "id": None,
                    "index": 0,
                    "type": "tool_call_chunk",
                }
            ],
            chunk_position="last",
        ),
    )

    events = [
        event
        async for event in _runtime(
            ToolCallChunkSequenceChatModel(responses=iter(()), chunks=chunks),
            tmp_path,
            tools=(resource_query,),
        ).run(_run_context("run-cumulative"), TextInput(text="query pods"))
    ]

    proposals = [event for event in events if event.type == "tool_call_proposed"]
    assert not any(event.type == "run_failed" for event in events)
    assert len(proposals) == 1
    assert proposals[0].arguments == {"kind": "Pod"}
    assert [event.type for event in events].count("tool_call_completed") == 1


async def test_deepseek_empty_tool_arguments_use_terminal_json(tmp_path: Path) -> None:
    """Would fail if an empty first chunk lost its lane metadata or terminal arguments."""

    @tool
    def discover() -> str:
        """Discover available resources."""
        return "discovered"

    chunks = (
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": "discover",
                    "args": "",
                    "id": "call-deepseek-empty",
                    "index": 0,
                    "type": "tool_call_chunk",
                }
            ],
        ),
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": None,
                    "args": "{}",
                    "id": None,
                    "index": 0,
                    "type": "tool_call_chunk",
                }
            ],
            chunk_position="last",
        ),
    )

    events = [
        event
        async for event in _runtime(
            ToolCallChunkSequenceChatModel(responses=iter(()), chunks=chunks),
            tmp_path,
            tools=(discover,),
        ).run(_run_context("run-deepseek-empty"), TextInput(text="discover resources"))
    ]

    proposals = [event for event in events if event.type == "tool_call_proposed"]
    assert not any(event.type == "run_failed" for event in events)
    assert len(proposals) == 1
    assert proposals[0].tool_name == "discover"
    assert proposals[0].arguments == {}
    assert [event.type for event in events].count("tool_call_completed") == 1


async def test_truncated_tool_arguments_are_recovered(tmp_path: Path) -> None:
    """Would fail if terminal truncated JSON remained a hard stream failure."""

    @tool
    def resource_query(kind: str) -> str:
        """Query one resource kind."""
        return f"queried {kind}"

    chunks = (
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": "resource_query",
                    "args": '{"kind":"Pod"',
                    "id": "call-truncated",
                    "index": 0,
                    "type": "tool_call_chunk",
                }
            ],
            chunk_position="last",
        ),
    )

    events = [
        event
        async for event in _runtime(
            ToolCallChunkSequenceChatModel(responses=iter(()), chunks=chunks),
            tmp_path,
            tools=(resource_query,),
        ).run(_run_context("run-truncated"), TextInput(text="query pods"))
    ]

    proposals = [event for event in events if event.type == "tool_call_proposed"]
    assert not any(event.type == "run_failed" for event in events)
    assert len(proposals) == 1
    assert proposals[0].arguments == {"kind": "Pod"}
    assert [event.type for event in events].count("tool_call_completed") == 1


async def test_malformed_tool_arguments_remain_irrecoverable(tmp_path: Path) -> None:
    """Would fail if a mismatched closer were proposed or failed the whole run."""

    @tool
    def resource_query(kind: str) -> str:
        """Query one resource kind."""
        return f"queried {kind}"

    chunks = (
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": "resource_query",
                    "args": '{"kind":"Pod"]',
                    "id": "call-malformed",
                    "index": 0,
                    "type": "tool_call_chunk",
                }
            ],
            chunk_position="last",
        ),
    )

    events = [
        event
        async for event in _runtime(
            ToolCallChunkSequenceChatModel(responses=iter(()), chunks=chunks),
            tmp_path,
            tools=(resource_query,),
        ).run(_run_context("run-malformed"), TextInput(text="query pods"))
    ]

    assert not any(event.type == "tool_call_proposed" for event in events)
    assert not any(event.type == "run_failed" for event in events)


async def test_malformed_tool_call_preserves_valid_sibling(tmp_path: Path) -> None:
    """Would fail if one malformed tool-call lane aborted its valid sibling."""

    @tool
    def discover() -> str:
        """Discover available resources."""
        return "discovered"

    chunks = (
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "name": "discover",
                    "args": "{}",
                    "id": "call-valid",
                    "index": 0,
                    "type": "tool_call_chunk",
                },
                {
                    "name": "resource_query",
                    "args": '{"kind":"Pod"]',
                    "id": "call-invalid",
                    "index": 1,
                    "type": "tool_call_chunk",
                },
            ],
            chunk_position="last",
        ),
    )

    events = [
        event
        async for event in _runtime(
            ToolCallChunkSequenceChatModel(responses=iter(()), chunks=chunks),
            tmp_path,
            tools=(discover,),
        ).run(_run_context("run-malformed-sibling"), TextInput(text="discover resources"))
    ]

    proposals = [event for event in events if event.type == "tool_call_proposed"]
    completions = [event for event in events if event.type == "tool_call_completed"]
    assert [proposal.call_id for proposal in proposals] == ["call-valid"]
    assert [completion.call_id for completion in completions] == ["call-valid"]
    assert "call-invalid" not in [proposal.call_id for proposal in proposals]
    assert not any(event.type == "run_failed" for event in events)


async def test_multiple_complete_unindexed_tool_calls_remain_distinct(tmp_path: Path) -> None:
    """Would fail if independent index-less calls were concatenated into invalid JSON."""

    @tool
    def resource_query(kind: str) -> str:
        """Query one resource kind."""
        return f"queried {kind}"

    model = MultipleUnindexedToolCallsChatModel(responses=iter(()))

    events = [
        event
        async for event in _runtime(model, tmp_path, tools=(resource_query,)).run(
            _run_context("run-unindexed"), TextInput(text="query pods and services")
        )
    ]

    proposals = [event for event in events if event.type == "tool_call_proposed"]
    assert [proposal.call_id for proposal in proposals] == ["call-pod", "call-service"]
    assert [proposal.arguments for proposal in proposals] == [
        {"kind": "Pod"},
        {"kind": "Service"},
    ]
    assert [event.type for event in events].count("tool_call_completed") == 2


async def test_budget_breach_finishes_inconclusively_with_usage_and_evidence(
    tmp_path: Path,
) -> None:
    """Would fail if a budget stop lost the evidence and consumption gathered so far."""

    @tool
    def collect_status() -> str:
        """Return one evidence record."""
        return "pod is pending"

    model = CapturingChatModel(
        responses=iter(
            (
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "collect_status",
                            "args": {},
                            "id": "call-budget",
                            "type": "tool_call",
                        }
                    ],
                ),
            )
        )
    )
    context = replace(_run_context("run-budget"), budget=RunBudget(max_model_turns=1))

    events = [
        event
        async for event in _runtime(model, tmp_path, tools=(collect_status,)).run(
            context, TextInput(text="inspect status")
        )
    ]

    finished = events[-1]
    assert finished.type == "run_finished"
    assert finished.outcome == "inconclusive"
    assert finished.consumed_budget.model_turns == 1
    assert finished.consumed_budget.tool_calls == 1
    assert finished.evidence == ("pod is pending",)


async def test_estimated_model_cost_stops_provider_call_at_runtime_boundary(
    tmp_path: Path,
) -> None:
    """Would fail if the runtime ignored configured per-turn cost estimates."""
    model = CapturingChatModel(responses=iter(("must not be called",)))
    context = replace(
        _run_context("run-cost-budget"),
        budget=RunBudget(max_estimated_model_cost=0.1),
    )

    events = [
        event
        async for event in _runtime(
            model,
            tmp_path,
            model_turn_cost_estimator=lambda _: 0.2,
        ).run(context, TextInput(text="hello"))
    ]

    assert model.request_texts == []
    assert [event.type for event in events] == ["run_started", "run_finished"]
    assert events[-1].outcome == "inconclusive"
    assert events[-1].consumed_budget.model_turns == 0


def test_operation_prompt_requires_evidence_based_final_contract() -> None:
    """Would fail if an operational answer could omit evidence, verification, or residual risk."""
    prompt = build_system_prompt(
        OperationSnapshot(tool_name="resource_query", status=OperationStatus.INVESTIGATING)
    )

    required_sections: Sequence[str] = (
        "impact",
        "evidence timeline",
        "confirmed facts",
        "root-cause hypotheses",
        "confidence",
        "actions",
        "verification",
        "remaining risk",
    )
    assert all(section in prompt.lower() for section in required_sections)
    assert "toolresult" in prompt.lower()


class _InterruptingAgent:
    def __init__(
        self,
        prepared: PreparedApproval,
        *,
        namespace: tuple[str, ...] = (),
    ) -> None:
        self.prepared = prepared
        self.namespace = namespace

    async def astream(self, *args: object, **kwargs: object) -> AsyncIterator[object]:
        del args, kwargs
        yield (
            self.namespace,
            "updates",
            {
                "__interrupt__": (
                    Interrupt(
                        self.prepared.model_dump(mode="json"),
                        id="interrupt-runtime",
                    ),
                )
            },
        )


class _ParallelInterruptingAgent:
    def __init__(
        self,
        prepared: PreparedApproval,
        *,
        namespace: tuple[str, ...],
    ) -> None:
        self.prepared = prepared
        self.namespace = namespace
        self.stream_completed = False

    async def astream(self, *args: object, **kwargs: object) -> AsyncIterator[object]:
        del args, kwargs
        for interrupt_id in ("interrupt-parallel-1", "interrupt-parallel-2"):
            yield (
                self.namespace,
                "updates",
                {
                    "__interrupt__": (
                        Interrupt(
                            self.prepared.model_dump(mode="json"),
                            id=interrupt_id,
                        ),
                    )
                },
            )
        self.stream_completed = True


class _SequencedInterruptingAgent:
    def __init__(
        self,
        interruptions: Sequence[tuple[str, PreparedApproval]],
        *,
        namespace: tuple[str, ...],
    ) -> None:
        self.interruptions = interruptions
        self.namespace = namespace

    async def astream(self, *args: object, **kwargs: object) -> AsyncIterator[object]:
        del args, kwargs
        for interrupt_id, prepared in self.interruptions:
            yield (
                self.namespace,
                "updates",
                {
                    "__interrupt__": (
                        Interrupt(
                            prepared.model_dump(mode="json"),
                            id=interrupt_id,
                        ),
                    )
                },
            )


class _RuntimeApprovalService:
    def __init__(self, prepared: PreparedApproval) -> None:
        self.prepared = prepared
        self.calls: list[tuple[str, str | None, CheckpointBinding]] = []
        self.batch_calls: list[tuple[ApprovalInterruption, ...]] = []

    def prepare(self, request: object) -> PreparedApproval:
        del request
        return self.prepared

    async def request_batch(
        self,
        interruptions: Sequence[ApprovalInterruption],
        *,
        run_id: str,
        operation_id: str | None,
        **kwargs: object,
    ) -> tuple[ApprovalRecord, ...]:
        del kwargs
        self.batch_calls.append(tuple(interruptions))
        records: list[ApprovalRecord] = []
        for index, interruption in enumerate(interruptions):
            assert interruption.prepared == self.prepared
            checkpoint = interruption.checkpoint
            self.calls.append((run_id, operation_id, checkpoint))
            records.append(
                ApprovalRecord.new(
                    approval_id=f"00000000-0000-0000-0000-{40 + index:012d}",
                    run_id=run_id,
                    operation_id=operation_id,
                    organization_id=self.prepared.organization_id,
                    request_hash=self.prepared.request_hash,
                    request_payload=self.prepared.public_payload,
                    expires_at=self.prepared.expires_at,
                    checkpoint_thread_id=checkpoint.thread_id,
                    checkpoint_namespace=checkpoint.checkpoint_namespace,
                    interrupt_id=checkpoint.interrupt_id,
                )
            )
        return tuple(records)


async def test_runtime_persists_parallel_update_interrupts_as_one_complete_batch(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Would fail if an unordered partial update chunk created a resumable generation early."""
    prepared = PreparedApproval(
        request_hash="a" * 64,
        organization_id="org-1",
        expires_at=datetime(2026, 8, 2, 12, 10, tzinfo=UTC),
        public_payload={
            "call_id": "call-parallel",
            "tool_name": "resource_change",
            "rule_id": "test.require_approval",
        },
    )
    namespace = ("parent|node:task-1", "子图:并行|2")
    agent = _ParallelInterruptingAgent(prepared, namespace=namespace)

    class _CompleteBatchApprovalService(_RuntimeApprovalService):
        async def request_batch(
            self,
            interruptions: Sequence[ApprovalInterruption],
            *,
            run_id: str,
            operation_id: str | None,
            **kwargs: object,
        ) -> tuple[ApprovalRecord, ...]:
            assert agent.stream_completed
            return await super().request_batch(
                interruptions,
                run_id=run_id,
                operation_id=operation_id,
                **kwargs,
            )

    approvals = _CompleteBatchApprovalService(prepared)
    monkeypatch.setattr(
        "tianji_ops_agent.agent.runtime.create_deep_agent",
        lambda **_: agent,
    )
    runtime = DeepAgentRuntime(
        model_gateway=FakeModelGateway(CapturingChatModel(responses=iter(()))),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: (),
        checkpointer=True,
        approval_service=cast(Any, approvals),
    )
    context = replace(
        _run_context("00000000-0000-0000-0000-000000000020"),
        operation=OperationSnapshot(
            tool_name="resource_change",
            status=OperationStatus.INVESTIGATING,
        ),
        operation_id="00000000-0000-0000-0000-000000000030",
    )

    events = [event async for event in runtime.run(context, TextInput(text="delete two APIs"))]

    assert [event.type for event in events] == [
        "run_started",
        "approval_needed",
        "approval_needed",
    ]
    assert len(approvals.batch_calls) == 1
    persisted_batch = approvals.batch_calls[0]
    assert [item.checkpoint.interrupt_id for item in persisted_batch] == [
        "interrupt-parallel-1",
        "interrupt-parallel-2",
    ]
    expected_namespace = json.dumps(
        {"path": list(namespace), "version": 1},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    assert {
        item.checkpoint.checkpoint_namespace for item in persisted_batch
    } == {expected_namespace}


async def test_runtime_coalesces_exact_repeated_interrupt_updates(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Would fail if replayed update chunks duplicated one checkpoint interruption."""
    prepared = PreparedApproval(
        request_hash="a" * 64,
        organization_id="org-1",
        expires_at=datetime(2026, 8, 2, 12, 10, tzinfo=UTC),
        public_payload={"call_id": "call-repeated", "tool_name": "resource_change"},
    )
    namespace = ("parallel",)
    agent = _SequencedInterruptingAgent(
        (
            ("interrupt-repeated", prepared),
            ("interrupt-repeated", prepared),
        ),
        namespace=namespace,
    )
    approvals = _RuntimeApprovalService(prepared)
    monkeypatch.setattr(
        "tianji_ops_agent.agent.runtime.create_deep_agent",
        lambda **_: agent,
    )
    runtime = DeepAgentRuntime(
        model_gateway=FakeModelGateway(CapturingChatModel(responses=iter(()))),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: (),
        checkpointer=True,
        approval_service=cast(Any, approvals),
    )

    events = [
        event
        async for event in runtime.run(
            _run_context("00000000-0000-0000-0000-000000000020"),
            TextInput(text="delete one API"),
        )
    ]

    assert [event.type for event in events] == ["run_started", "approval_needed"]
    assert len(approvals.batch_calls) == 1
    assert len(approvals.batch_calls[0]) == 1


async def test_runtime_rejects_conflicting_repeated_checkpoint_interrupt(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Would fail if one checkpoint identity could persist two different requests."""
    first = PreparedApproval(
        request_hash="a" * 64,
        organization_id="org-1",
        expires_at=datetime(2026, 8, 2, 12, 10, tzinfo=UTC),
        public_payload={"call_id": "call-first", "tool_name": "resource_change"},
    )
    conflicting = first.model_copy(
        update={
            "request_hash": "b" * 64,
            "public_payload": {"call_id": "call-conflict", "tool_name": "resource_change"},
        }
    )
    agent = _SequencedInterruptingAgent(
        (
            ("interrupt-conflict", first),
            ("interrupt-conflict", conflicting),
        ),
        namespace=("parallel",),
    )
    approvals = _RuntimeApprovalService(first)
    monkeypatch.setattr(
        "tianji_ops_agent.agent.runtime.create_deep_agent",
        lambda **_: agent,
    )
    runtime = DeepAgentRuntime(
        model_gateway=FakeModelGateway(CapturingChatModel(responses=iter(()))),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: (),
        checkpointer=True,
        approval_service=cast(Any, approvals),
    )

    events = [
        event
        async for event in runtime.run(
            _run_context("00000000-0000-0000-0000-000000000020"),
            TextInput(text="delete one API"),
        )
    ]

    assert [event.type for event in events] == ["run_started", "run_failed"]
    assert approvals.batch_calls == []


async def test_runtime_without_approval_service_emits_interrupt_immediately(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Would fail if non-persisting callers had to wait for the full update stream."""
    prepared = PreparedApproval(
        request_hash="a" * 64,
        organization_id="org-1",
        expires_at=datetime(2026, 8, 2, 12, 10, tzinfo=UTC),
        public_payload={"call_id": "call-immediate", "tool_name": "resource_change"},
    )
    agent = _ParallelInterruptingAgent(prepared, namespace=("parallel",))
    monkeypatch.setattr(
        "tianji_ops_agent.agent.runtime.create_deep_agent",
        lambda **_: agent,
    )
    runtime = DeepAgentRuntime(
        model_gateway=FakeModelGateway(CapturingChatModel(responses=iter(()))),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: (),
        checkpointer=True,
    )
    events = runtime.run(
        _run_context("00000000-0000-0000-0000-000000000020"),
        TextInput(text="delete one API"),
    )

    assert (await anext(events)).type == "run_started"
    assert (await anext(events)).type == "approval_needed"
    assert agent.stream_completed is False
    await events.aclose()


async def test_runtime_persists_exact_interrupt_binding_and_stops_without_finish(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Would fail if ApprovalNeeded lacked its interrupt ID or an interrupted run finished."""
    prepared = PreparedApproval(
        request_hash="a" * 64,
        organization_id="org-1",
        expires_at=datetime(2026, 8, 2, 12, 10, tzinfo=UTC),
        public_payload={
            "call_id": "call-1",
            "tool_name": "resource_change",
            "rule_id": "test.require_approval",
        },
    )
    approvals = _RuntimeApprovalService(prepared)
    captured_middleware: list[object] = []

    def fake_create_deep_agent(**kwargs: object) -> _InterruptingAgent:
        middleware = kwargs["middleware"]
        assert isinstance(middleware, Sequence)
        captured_middleware.extend(middleware)
        return _InterruptingAgent(prepared)

    monkeypatch.setattr(
        "tianji_ops_agent.agent.runtime.create_deep_agent",
        fake_create_deep_agent,
    )
    runtime = DeepAgentRuntime(
        model_gateway=FakeModelGateway(CapturingChatModel(responses=iter(()))),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: (),
        checkpointer=True,
        approval_service=cast(Any, approvals),
    )
    context = replace(
        _run_context("00000000-0000-0000-0000-000000000020"),
        operation=OperationSnapshot(
            tool_name="resource_change",
            status=OperationStatus.INVESTIGATING,
        ),
        operation_id="00000000-0000-0000-0000-000000000030",
    )

    events = [event async for event in runtime.run(context, TextInput(text="delete api"))]

    assert [event.type for event in events] == ["run_started", "approval_needed"]
    assert approvals.calls == [
        (
            context.run_id,
            context.operation_id,
            CheckpointBinding(
                thread_id=context.run_id,
                checkpoint_namespace="",
                interrupt_id="interrupt-runtime",
            ),
        )
    ]
    approval_event = cast(ApprovalNeeded, events[-1])
    public_request = cast(Mapping[str, object], approval_event.request)
    assert public_request["approval_id"] == "00000000-0000-0000-0000-000000000040"
    assert any(getattr(item, "name", None) == "tianji_approval" for item in captured_middleware)


async def test_runtime_persists_lossless_nested_checkpoint_namespace(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Would fail if nested, Unicode, or delimiter-bearing namespace segments were discarded."""
    prepared = PreparedApproval(
        request_hash="a" * 64,
        organization_id="org-1",
        expires_at=datetime(2026, 8, 2, 12, 10, tzinfo=UTC),
        public_payload={
            "call_id": "call-1",
            "tool_name": "resource_change",
            "rule_id": "test.require_approval",
        },
    )
    approvals = _RuntimeApprovalService(prepared)
    namespace = ("parent|node:task-1", "子图:任务|2")

    monkeypatch.setattr(
        "tianji_ops_agent.agent.runtime.create_deep_agent",
        lambda **_: _InterruptingAgent(prepared, namespace=namespace),
    )
    runtime = DeepAgentRuntime(
        model_gateway=FakeModelGateway(CapturingChatModel(responses=iter(()))),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: (),
        checkpointer=True,
        approval_service=cast(Any, approvals),
    )
    context = replace(
        _run_context("00000000-0000-0000-0000-000000000020"),
        operation=OperationSnapshot(
            tool_name="resource_change",
            status=OperationStatus.INVESTIGATING,
        ),
        operation_id="00000000-0000-0000-0000-000000000030",
    )

    events = [event async for event in runtime.run(context, TextInput(text="delete api"))]

    assert [event.type for event in events] == ["run_started", "approval_needed"]
    expected_namespace = json.dumps(
        {"path": list(namespace), "version": 1},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    assert approvals.calls[0][2].checkpoint_namespace == expected_namespace
