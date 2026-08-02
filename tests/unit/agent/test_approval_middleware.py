from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from tianji_ops_agent.agent.middleware import (
    ApprovalMiddleware,
    DeepAgentCheckpointResumer,
    current_approval_grant,
)
from tianji_ops_agent.approvals.service import (
    ApprovalDecision,
    ApprovalGrant,
    CheckpointBinding,
    PreparedApproval,
)
from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    PolicyAction,
    PolicyDecision,
    RiskLevel,
    Scope,
    ToolCall,
    ToolResult,
)

RUN_ID = "00000000-0000-0000-0000-000000000020"
OPERATION_ID = "00000000-0000-0000-0000-000000000030"


def _decision_payload(
    *,
    approved: bool,
    checkpoint_namespace: str = "operations",
    interrupt_id: str = "interrupt-1",
) -> dict[str, object]:
    return {
        "approval_id": "approval-1",
        "generation_id": "generation-1",
        "generation_order": 1,
        "approved": approved,
        "reason": None,
        "request_hash": "a" * 64,
        "expires_at": "2026-08-02T12:10:00+00:00",
        "organization_id": "org-1",
        "run_id": RUN_ID,
        "operation_id": OPERATION_ID,
        "checkpoint_thread_id": RUN_ID,
        "checkpoint_namespace": checkpoint_namespace,
        "interrupt_id": interrupt_id,
        "execution_key": "approval-execution-1",
    }


def _approval_request(*, name: str = "api") -> ApprovalRequest:
    call = ToolCall(
        id="call-1",
        name="resource_change",
        arguments={"name": name},
        actor=Actor(id="operator-1", organization_id="org-1", roles=frozenset({"operator"})),
        scope=Scope(
            organization_id="org-1",
            environment="prod",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )
    return ApprovalRequest(
        id="approval:call-1",
        call=call,
        decision=PolicyDecision(
            action=PolicyAction.APPROVAL,
            risk=RiskLevel.MEDIUM,
            rule_id="test.require_approval",
            reason="approval required",
        ),
    )


def _request() -> ToolCallRequest:
    return ToolCallRequest(
        tool_call={
            "id": "call-1",
            "name": "resource_change",
            "args": {"name": "api"},
            "type": "tool_call",
        },
        tool=None,
        state={},
        runtime=cast(
            Any,
            SimpleNamespace(
                config={
                    "configurable": {
                        "thread_id": RUN_ID,
                        "checkpoint_ns": "operations",
                    }
                }
            ),
        ),
    )


class _ApprovalService:
    def __init__(self, request: ApprovalRequest) -> None:
        self.request = request
        self.grant_calls = 0

    def prepare(self, request: ApprovalRequest) -> PreparedApproval:
        assert request == self.request
        return PreparedApproval(
            request_hash="a" * 64,
            organization_id="org-1",
            expires_at=datetime(2026, 8, 2, 12, 10, tzinfo=UTC),
            public_payload={
                "call_id": "call-1",
                "tool_name": "resource_change",
                "rule_id": "test.require_approval",
            },
        )

    async def grant_for(
        self,
        decision: ApprovalDecision,
        request: ApprovalRequest,
        **kwargs: object,
    ) -> ApprovalGrant:
        assert decision.approval_id == "approval-1"
        assert request == self.request
        assert kwargs["prepared"] == self.prepare(request)
        assert kwargs["expected_run_id"] == RUN_ID
        assert kwargs["expected_operation_id"] == OPERATION_ID
        self.grant_calls += 1
        return ApprovalGrant(
            approval_id=decision.approval_id,
            request_hash="a" * 64,
            request=request,
            execution_key=decision.execution_key,
        )

    async def denied_result(
        self,
        decision: ApprovalDecision,
        request: ApprovalRequest,
        **kwargs: object,
    ) -> ToolResult:
        assert decision.approval_id == "approval-1"
        assert request == self.request
        assert kwargs["expected_run_id"] == RUN_ID
        return ToolResult(
            status="denied",
            summary="rejected",
            data={"approval_id": decision.approval_id},
            error_code="approval_rejected",
        )


async def test_middleware_approved_resume_revalidates_before_one_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if approval executed before interrupt or skipped current-call revalidation."""
    approval_request = _approval_request()
    approvals = _ApprovalService(approval_request)
    middleware = ApprovalMiddleware(
        cast(Any, approvals),
        run_id=RUN_ID,
        operation_id=OPERATION_ID,
    )
    actual_executions = 0
    handler_calls = 0

    def resume_interrupt(value: object) -> object:
        prepared = PreparedApproval.model_validate(value)
        assert prepared.request_hash == "a" * 64
        return _decision_payload(approved=True)

    monkeypatch.setattr("tianji_ops_agent.agent.middleware.interrupt", resume_interrupt)

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal actual_executions, handler_calls
        del request
        handler_calls += 1
        if current_approval_grant() is None:
            return ToolMessage(
                content=approval_request.model_dump_json(),
                name="resource_change",
                tool_call_id="call-1",
            )
        actual_executions += 1
        return ToolMessage(
            content=ToolResult.succeeded(summary="executed").model_dump_json(),
            name="resource_change",
            tool_call_id="call-1",
        )

    result = await middleware.awrap_tool_call(_request(), handler)

    assert isinstance(result, ToolMessage)
    assert actual_executions == 1
    assert handler_calls == 2
    assert approvals.grant_calls == 1
    assert current_approval_grant() is None


async def test_middleware_requires_full_current_generation_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if an older approval ID could authorize the current interrupt generation."""
    approval_request = _approval_request()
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
    checkpoint_namespace = '{"path":["operations:task|1"],"version":1}'
    grant_calls = 0

    class _EnvelopeService(_ApprovalService):
        def prepare(self, request: ApprovalRequest) -> PreparedApproval:
            assert request == approval_request
            return prepared

        async def grant_for(self, *args: object, **kwargs: object) -> ApprovalGrant:
            nonlocal grant_calls
            grant_calls += 1
            assert len(args) == 2
            decision, request = args
            assert isinstance(decision, ApprovalDecision)
            assert request == approval_request
            assert decision.approval_id == "approval-1"
            assert decision.generation_id == "generation-2"
            assert decision.generation_order == 2
            assert decision.request_hash == prepared.request_hash
            assert decision.expires_at == prepared.expires_at
            assert decision.checkpoint_namespace == checkpoint_namespace
            assert decision.execution_key == "approval-execution-2"
            assert kwargs["prepared"] == prepared
            assert kwargs["expected_run_id"] == RUN_ID
            assert kwargs["expected_operation_id"] == OPERATION_ID
            return ApprovalGrant(
                approval_id=decision.approval_id,
                request_hash=decision.request_hash,
                request=approval_request,
                execution_key=decision.execution_key,
            )

    approvals = _EnvelopeService(approval_request)
    middleware = ApprovalMiddleware(
        cast(Any, approvals),
        run_id=RUN_ID,
        operation_id=OPERATION_ID,
    )
    monkeypatch.setattr(
        "tianji_ops_agent.agent.middleware.interrupt",
        lambda _: {
            "approval_id": "approval-1",
            "generation_id": "generation-2",
            "generation_order": 2,
            "approved": True,
            "reason": None,
            "request_hash": prepared.request_hash,
            "expires_at": prepared.expires_at.isoformat(),
            "organization_id": "org-1",
            "run_id": RUN_ID,
            "operation_id": OPERATION_ID,
            "checkpoint_thread_id": RUN_ID,
            "checkpoint_namespace": checkpoint_namespace,
            "interrupt_id": "interrupt-2",
            "execution_key": "approval-execution-2",
        },
    )
    actual_executions = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal actual_executions
        del request
        if current_approval_grant() is None:
            return ToolMessage(
                content=approval_request.model_dump_json(),
                name="resource_change",
                tool_call_id="call-1",
            )
        actual_executions += 1
        return ToolMessage(
            content=ToolResult.succeeded(summary="executed").model_dump_json(),
            name="resource_change",
            tool_call_id="call-1",
        )

    await middleware.awrap_tool_call(_request(), handler)

    assert grant_calls == 1
    assert actual_executions == 1


async def test_middleware_rejection_returns_error_tool_message_without_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if rejection masqueraded as success or invoked the governed action."""
    approval_request = _approval_request()
    approvals = _ApprovalService(approval_request)
    middleware = ApprovalMiddleware(
        cast(Any, approvals),
        run_id=RUN_ID,
        operation_id=OPERATION_ID,
    )
    actual_executions = 0

    monkeypatch.setattr(
        "tianji_ops_agent.agent.middleware.interrupt",
        lambda value: _decision_payload(approved=False),
    )

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal actual_executions
        del request
        if current_approval_grant() is not None:
            actual_executions += 1
        return ToolMessage(
            content=approval_request.model_dump_json(),
            name="resource_change",
            tool_call_id="call-1",
        )

    result = await middleware.awrap_tool_call(_request(), handler)

    assert isinstance(result, ToolMessage)
    assert result.status == "error"
    denied = ToolResult.model_validate_json(cast(str, result.content))
    assert denied.status == "denied"
    assert denied.error_code == "approval_rejected"
    assert actual_executions == 0


class _Graph:
    def __init__(self, *, cancel: bool = False) -> None:
        self.cancel = cancel
        self.calls: list[tuple[object, dict[str, object]]] = []

    async def ainvoke(self, value: object, *, config: dict[str, object]) -> object:
        self.calls.append((value, config))
        if self.cancel:
            raise asyncio.CancelledError
        return {"messages": []}


async def test_checkpoint_resumer_uses_async_interrupt_keyed_command() -> None:
    """Would fail if restart trusted approval ID alone or resumed synchronously/unkeyed."""
    graph = _Graph()
    binding = CheckpointBinding(
        thread_id=RUN_ID,
        checkpoint_namespace="operations",
        interrupt_id="interrupt-1",
    )
    decision = ApprovalDecision.model_validate(_decision_payload(approved=True))
    resumer = DeepAgentCheckpointResumer(lambda _: cast(Any, graph))

    await resumer.resume(binding, {binding.interrupt_id: decision})

    assert len(graph.calls) == 1
    command, config = graph.calls[0]
    assert isinstance(command, Command)
    assert command.resume == {"interrupt-1": decision.model_dump(mode="json")}
    assert config == {
        "configurable": {
            "thread_id": RUN_ID,
            "checkpoint_ns": "operations",
        }
    }


async def test_checkpoint_resumer_propagates_cancellation() -> None:
    """Would fail if async graph cancellation were normalized into approval success."""
    graph = _Graph(cancel=True)
    resumer = DeepAgentCheckpointResumer(lambda _: cast(Any, graph))

    with pytest.raises(asyncio.CancelledError):
        await resumer.resume(
            CheckpointBinding(
                thread_id=RUN_ID,
                checkpoint_namespace="",
                interrupt_id="interrupt-1",
            ),
            {"interrupt-1": ApprovalDecision.model_validate(_decision_payload(approved=True))},
        )
