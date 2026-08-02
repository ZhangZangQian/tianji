from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict

from tianji_ops_agent.approvals.service import ApprovalGrant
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
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.policy import PolicyContext
from tianji_ops_agent.tools.registry import ToolRegistry, ToolSpec


class _Input(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str


class _ApprovalPolicy:
    def decide(self, context: PolicyContext) -> PolicyDecision:
        del context
        return PolicyDecision(
            action=PolicyAction.APPROVAL,
            risk=RiskLevel.MEDIUM,
            rule_id="test.require_approval",
            reason="approval required",
        )


class _AuditSink:
    async def append(self, event: object) -> None:
        del event


def _call(*, name: str = "api") -> ToolCall:
    return ToolCall(
        id="call-1",
        name="resource_change",
        arguments={"name": name},
        actor=Actor(
            id="operator-1",
            organization_id="org-1",
            roles=frozenset({"operator", "environment:prod", "cluster:cluster-a", "namespace:*"}),
        ),
        scope=Scope(
            organization_id="org-1",
            environment="prod",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )


async def test_gateway_executes_only_with_grant_for_exact_current_approval_request() -> None:
    """Would fail if middleware could bypass policy with a stale or forged call context."""
    invocations: list[Mapping[str, object]] = []

    async def implementation(arguments: BaseModel) -> ToolResult:
        invocations.append(arguments.model_dump(mode="json"))
        return ToolResult.succeeded(summary="executed")

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="resource_change",
            input_model=_Input,
            capability="change",
            default_risk=RiskLevel.MEDIUM,
            reversible=True,
            supports_dry_run=True,
        ),
        implementation=implementation,
    )
    gateway = ToolGateway(registry, _ApprovalPolicy(), _AuditSink())
    call = _call()
    pending = await gateway.execute(call)
    assert isinstance(pending, ApprovalRequest)
    assert invocations == []

    grant = ApprovalGrant(
        approval_id="approval-1",
        request_hash="a" * 64,
        request=pending,
    )
    completed = await gateway.execute(call, approval_grant=grant)
    changed = await gateway.execute(_call(name="api-v2"), approval_grant=grant)

    assert isinstance(completed, ToolResult) and completed.status == "success"
    assert isinstance(changed, ApprovalRequest)
    assert invocations == [{"name": "api"}]
