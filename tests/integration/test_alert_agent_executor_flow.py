"""Alert-to-AgentRuntime-to-Executor evidence through real WebSocket sessions."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from pydantic import BaseModel

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.agent.model_gateway import ModelGateway
from tianji_ops_agent.agent.runtime import DeepAgentRuntime, RunContext
from tianji_ops_agent.agent.tool_adapters import ToolAdapterContext, build_tool_adapters
from tianji_ops_agent.api.executor_connection import install_executor_connection_route
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.domain.models import (
    EvidenceRef,
    ImpactAssessment,
    RiskLevel,
    ToolCall,
    ToolResult,
)
from tianji_ops_agent.domain.states import ConversationStatus, RunSnapshot
from tianji_ops_agent.executor.outbound import ExecutorIdentity, OutboundExecutorClient
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ConversationRecord,
    OperationRecord,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.tools.builtins import ResourceChangeInput, ResourceQueryInput
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.policy import DefaultPolicyEngine
from tianji_ops_agent.tools.registry import ToolRegistry, ToolSpec


class _Model(BaseChatModel):
    responses: list[AIMessage]
    calls: int = 0

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        del messages, stop, run_manager, kwargs
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> BaseChatModel:
        del tools, tool_choice, kwargs
        return self

    @property
    def _llm_type(self) -> str:
        return "alert-executor-flow-model"


class _ModelGateway(ModelGateway):
    def __init__(self, model: BaseChatModel) -> None:
        self._model = model

    def get_model(self, profile_id: str) -> BaseChatModel:
        assert profile_id == "test-model"
        return self._model


class _RecordingRequestHandler:
    """Narrow Executor-boundary double; production wires this client to KubernetesRequestHandler."""

    def __init__(self, trusted_cluster_id: str) -> None:
        self._trusted_cluster_id = trusted_cluster_id
        self.resource_changes: list[tuple[str, str]] = []
        self.resource_queries: list[tuple[str, str]] = []

    async def handle(self, request: ExecuteRequest) -> ExecuteResult:
        assert request.cluster_id == self._trusted_cluster_id
        if request.tool == "resource_change":
            self.resource_changes.append((request.cluster_id, request.call_id))
        if request.tool == "resource_query":
            self.resource_queries.append((request.cluster_id, request.call_id))
            return ExecuteResult(
                protocol_version=request.protocol_version,
                call_id=request.call_id,
                completed_at=datetime(2026, 8, 5, tzinfo=UTC),
                result=ToolResult.succeeded(
                    summary=f"verified by {self._trusted_cluster_id}",
                    evidence_refs=(
                        EvidenceRef(
                            uri="evidence://kubernetes/payments-ready",
                            source="kubernetes",
                            captured_at=datetime(2026, 8, 5, tzinfo=UTC),
                            content_sha256="a" * 64,
                            redaction_version="v1",
                        ),
                    ),
                ),
            )
        return ExecuteResult(
            protocol_version=request.protocol_version,
            call_id=request.call_id,
            completed_at=datetime(2026, 8, 5, tzinfo=UTC),
            result=ToolResult.succeeded(summary=f"handled by {self._trusted_cluster_id}"),
        )


class _Runs:
    def __init__(self, run: AgentRunRecord) -> None:
        self.record = run

    async def get(self, run_id: str) -> AgentRunRecord:
        assert run_id == self.record.id
        return self.record

    async def get_for_update(self, run_id: str) -> AgentRunRecord:
        return await self.get(run_id)

    async def update_snapshot(self, run_id: str, snapshot: RunSnapshot) -> AgentRunRecord:
        assert run_id == self.record.id
        self.record = self.record.with_snapshot(snapshot)
        return self.record

    async def has_active_for_conversation(
        self, conversation_id: str, *, excluding_run_id: str | None = None
    ) -> bool:
        del conversation_id, excluding_run_id
        return False


class _Conversations:
    def __init__(self, conversation: ConversationRecord) -> None:
        self.record = conversation

    async def get(self, conversation_id: str) -> ConversationRecord:
        assert conversation_id == self.record.id
        return self.record

    async def get_for_update(self, conversation_id: str) -> ConversationRecord:
        return await self.get(conversation_id)

    async def update_status(
        self, conversation_id: str, status: ConversationStatus
    ) -> ConversationRecord:
        assert conversation_id == self.record.id
        self.record = self.record.with_status(status)
        return self.record


class _Operations:
    def __init__(self) -> None:
        self.record: OperationRecord | None = None

    async def add(self, operation: OperationRecord) -> None:
        self.record = operation

    async def update(self, operation: OperationRecord) -> None:
        self.record = operation

    async def for_run(self, run_id: str) -> OperationRecord | None:
        if self.record is None:
            return None
        assert run_id == self.record.run_id
        return self.record


class _Events:
    def __init__(self) -> None:
        self.records: list[ApplicationEventRecord] = []

    async def append(self, event: ApplicationEventRecord) -> ApplicationEventRecord:
        stored = event.with_position(len(self.records) + 1)
        self.records.append(stored)
        return stored


class _Repositories:
    def __init__(self, run: AgentRunRecord, conversation: ConversationRecord) -> None:
        self.runs = _Runs(run)
        self.conversations = _Conversations(conversation)
        self.operations = _Operations()
        self.application_events = _Events()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_Repositories]:
        yield self


class _Audit:
    async def append(self, event: object) -> None:
        del event


async def _wait_until(predicate: Callable[[], bool], *, timeout: float = 5) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def _start_control_plane(gateway: ClusterGateway) -> tuple[uvicorn.Server, asyncio.Task[None], str]:
    app = FastAPI()
    app.state.cluster_gateway = gateway
    install_executor_connection_route(app)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="error")
    )
    server_task = asyncio.create_task(server.serve(), name="alert-executor-control-plane")
    await _wait_until(lambda: server.started and bool(server.servers))
    port = next(iter(server.servers)).sockets[0].getsockname()[1]
    return server, server_task, f"ws://127.0.0.1:{port}/v1/executors/connect"


async def _stop_control_plane(server: uvicorn.Server, server_task: asyncio.Task[None]) -> None:
    server.should_exit = True
    await asyncio.wait_for(asyncio.shield(server_task), timeout=5)


async def _stop_clients(tasks: tuple[asyncio.Task[None], ...]) -> None:
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_alert_created_run_uses_real_websocket_executors_and_mutates_only_its_bound_cluster(
    tmp_path: Path,
) -> None:
    """Would fail if an alert tool call crossed the control-plane WebSocket boundary to cluster-b."""
    gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token(
                "org-1", "cluster-a", "token-a", "executor-cluster-a"
            ),
            ClusterTokenBinding.from_token(
                "org-1", "cluster-b", "token-b", "executor-cluster-b"
            ),
        ),
        read_only_tools=frozenset({"resource_query"}),
    )
    handler_a = _RecordingRequestHandler("cluster-a")
    handler_b = _RecordingRequestHandler("cluster-b")
    server, server_task, control_plane_url = await _start_control_plane(gateway)
    client_tasks = (
        asyncio.create_task(
            OutboundExecutorClient(
                identity=ExecutorIdentity("org-1", "cluster-a", "executor-cluster-a"),
                handler=handler_a,
                heartbeat_interval_seconds=60,
            ).run_forever(control_plane_url, "token-a"),
            name="alert-executor-cluster-a",
        ),
        asyncio.create_task(
            OutboundExecutorClient(
                identity=ExecutorIdentity("org-1", "cluster-b", "executor-cluster-b"),
                handler=handler_b,
                heartbeat_interval_seconds=60,
            ).run_forever(control_plane_url, "token-b"),
            name="alert-executor-cluster-b",
        ),
    )
    services: ChatRouteServices | None = None
    try:
        await _wait_until(
            lambda: gateway.connection_health("cluster-a").connected
            and gateway.connection_health("cluster-b").connected
        )

        registry = ToolRegistry()

        async def dispatch_change(_: BaseModel, call: ToolCall) -> ToolResult:
            assert call.scope.cluster is not None
            return await gateway.execute(call.scope.cluster, call)

        def assessed_low_impact(
            _: ToolSpec, __: ToolCall, ___: Mapping[str, object]
        ) -> ImpactAssessment:
            return ImpactAssessment(risk=RiskLevel.LOW, target_count=1)

        registry.register(
            ToolSpec(
                name="resource_change",
                input_model=ResourceChangeInput,
                capability="change",
                default_risk=RiskLevel.LOW,
                reversible=True,
                supports_dry_run=True,
            ),
            contextual_implementation=dispatch_change,
            impact_analyzer=assessed_low_impact,
        )
        registry.register(
            ToolSpec(
                name="resource_query",
                input_model=ResourceQueryInput,
                capability="read",
                default_risk=RiskLevel.READ,
                reversible=True,
                supports_dry_run=False,
            ),
            contextual_implementation=dispatch_change,
        )
        tool_gateway = ToolGateway(registry, DefaultPolicyEngine(), _Audit())
        model = _Model(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "resource_change",
                            "args": {
                                "phase": "apply",
                                "operation": "scale",
                                "kind": "Deployment",
                                "namespace": "payments",
                                "name": "payments",
                                "replicas": 1,
                                "idempotency_key": "alert-change-cluster-a",
                            },
                            "id": "change-cluster-a",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "resource_query",
                            "args": {
                                "operation": "get",
                                "kind": "Deployment",
                                "namespace": "payments",
                                "name": "payments",
                            },
                            "id": "verify-cluster-a",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="workload verification complete"),
            ]
        )
        def alert_tool_provider(context: RunContext) -> list[BaseTool]:
            assert context.actor is not None
            assert context.target_scopes
            return build_tool_adapters(
                tool_gateway,
                registry.specs(),
                ToolAdapterContext(
                    actor=context.actor,
                    scope=context.target_scopes[0],
                    source="automation",
                ),
            )

        runtime = DeepAgentRuntime(
            model_gateway=_ModelGateway(model),
            skill_registry=SkillRegistry(tmp_path),
            tool_provider=alert_tool_provider,
            checkpointer=None,
        )
        conversation = ConversationRecord.new(
            organization_id="org-1",
            title="alert",
            context={
                "scope": {
                    "environment": "staging",
                    "cluster_ids": ("cluster-a",),
                    "namespaces": ("payments",),
                }
            },
        )
        run = AgentRunRecord.new(
            conversation_id=conversation.id, input_text="Recover WorkloadUnavailable"
        )
        repositories = _Repositories(run, conversation)
        services = ChatRouteServices(
            sessions=SessionService(repositories),  # type: ignore[arg-type]
            runtime=runtime,
            agent_profile="default",
            model_profile="test-model",
        )

        await services.start_alert_run(run.id)
        await asyncio.wait_for(asyncio.shield(services.active_tasks[run.id]), timeout=5)

        assert services.active_tasks == {}
        assert gateway.connection_health("cluster-a").connected is True
        assert gateway.connection_health("cluster-b").connected is True
        assert handler_a.resource_changes == [("cluster-a", "change-cluster-a")]
        assert handler_a.resource_queries == [("cluster-a", "verify-cluster-a")]
        assert handler_b.resource_changes == []
        assert handler_b.resource_queries == []
        assert all(cluster_id == "cluster-a" for cluster_id, _ in handler_a.resource_changes)
        assert all(cluster_id == "cluster-b" for cluster_id, _ in handler_b.resource_changes)
        operation = await repositories.operations.for_run(run.id)
        assert operation is not None
        assert operation.outcome is not None and operation.outcome.value == "verified"
        assert operation.snapshot.evidence_references == ("evidence://kubernetes/payments-ready",)
        assert model.calls == 3
    finally:
        if services is not None:
            await services.shutdown()
        await _stop_clients(client_tasks)
        await _wait_until(
            lambda: not gateway.connection_health("cluster-a").connected
            and not gateway.connection_health("cluster-b").connected
        )
        await _stop_control_plane(server, server_task)
