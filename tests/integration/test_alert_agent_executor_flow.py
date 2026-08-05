"""Alert-to-AgentRuntime-to-Executor transport evidence without the fixed pilot recovery helper."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.agent.model_gateway import ModelGateway
from tianji_ops_agent.agent.runtime import DeepAgentRuntime
from tianji_ops_agent.agent.tool_adapters import ToolAdapterContext, build_tool_adapters
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.domain.models import ImpactAssessment, RiskLevel, ToolCall, ToolResult
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult, ExecutorHello
from tianji_ops_agent.sessions.repository import AgentRunRecord, ConversationRecord
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.tools.builtins import ResourceChangeInput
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


class _ExecutorTransport:
    def __init__(self, cluster_id: str) -> None:
        self.cluster_id = cluster_id
        self.mutations = 0

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        assert request.cluster_id == self.cluster_id
        if request.tool == "resource_change":
            self.mutations += 1
        return ExecuteResult(
            protocol_version=request.protocol_version,
            call_id=request.call_id,
            completed_at=datetime(2026, 8, 5, tzinfo=UTC),
            result=ToolResult.succeeded(summary=f"handled by {self.cluster_id}"),
        )


class _Runs:
    def __init__(self, run: AgentRunRecord) -> None:
        self._run = run

    async def get(self, run_id: str) -> AgentRunRecord:
        assert run_id == self._run.id
        return self._run


class _Conversations:
    def __init__(self, conversation: ConversationRecord) -> None:
        self._conversation = conversation

    async def get(self, conversation_id: str) -> ConversationRecord:
        assert conversation_id == self._conversation.id
        return self._conversation


class _Operations:
    async def for_run(self, run_id: str) -> None:
        del run_id


class _Repositories:
    def __init__(self, run: AgentRunRecord, conversation: ConversationRecord) -> None:
        self.runs = _Runs(run)
        self.conversations = _Conversations(conversation)
        self.operations = _Operations()


class _Sessions:
    def __init__(self, repositories: _Repositories) -> None:
        self.repositories = repositories
        self.events: list[object] = []

    async def apply_agent_event(self, run_id: str, event: object) -> None:
        assert run_id == self.repositories.runs._run.id
        self.events.append(event)

    async def cancel_run(self, run_id: str) -> AgentRunRecord:
        return await self.repositories.runs.get(run_id)


class _Audit:
    async def append(self, event: object) -> None:
        del event


@pytest.mark.asyncio
async def test_alert_created_run_uses_general_agent_tools_and_mutates_only_its_bound_cluster(
    tmp_path: Path,
) -> None:
    """Would fail if alert execution bypassed DeepAgentRuntime or routed a model tool call to cluster-b."""
    gateway = ClusterGateway(
        token_bindings=(
                ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a", "executor-a"),
                ClusterTokenBinding.from_token("org-1", "cluster-b", "token-b", "executor-b"),
        ),
        read_only_tools=frozenset({"resource_query"}),
    )
    executor_a, executor_b = _ExecutorTransport("cluster-a"), _ExecutorTransport("cluster-b")
    for cluster_id, token, executor_id, transport in (
        ("cluster-a", "token-a", "executor-a", executor_a),
        ("cluster-b", "token-b", "executor-b", executor_b),
    ):
        gateway.connect(
            ExecutorHello(
                protocol_version="1",
                organization_id="org-1",
                cluster_id=cluster_id,
                executor_id=executor_id,
                started_at=datetime(2026, 8, 5, tzinfo=UTC),
                capabilities=("resource_change",),
            ),
            bearer_token=token,
            transport=transport,
        )

    registry = ToolRegistry()

    async def dispatch_change(_: ResourceChangeInput, call: ToolCall) -> ToolResult:
        assert call.scope.cluster is not None
        return await gateway.execute(call.scope.cluster, call)

    def assessed_low_impact(
        _: ToolSpec, __: ToolCall, ___: dict[str, object]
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
                            "idempotency_key": "alert-scale-cluster-a",
                        },
                        "id": "scale-cluster-a",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="workload recovered"),
        ]
    )
    runtime = DeepAgentRuntime(
        model_gateway=_ModelGateway(model),
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda context: build_tool_adapters(
            tool_gateway,
            registry.specs(),
            ToolAdapterContext(
                actor=context.actor,
                scope=context.target_scopes[0],
                source="automation",
            ),
        ),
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
    run = AgentRunRecord.new(conversation_id=conversation.id, input_text="Recover WorkloadUnavailable")
    sessions = _Sessions(_Repositories(run, conversation))
    services = ChatRouteServices(
        sessions=sessions,  # type: ignore[arg-type]
        runtime=runtime,
        agent_profile="default",
        model_profile="test-model",
    )

    await services.start_alert_run(run.id)
    task = services.active_tasks[run.id]
    await asyncio.wait_for(asyncio.shield(task), timeout=5)

    assert services.active_tasks == {}
    assert gateway.connection_health("cluster-a").connected is True
    assert gateway.connection_health("cluster-b").connected is True
    assert executor_a.mutations == 1
    assert executor_b.mutations == 0
    assert model.calls == 2
