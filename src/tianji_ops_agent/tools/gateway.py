"""Governed execution boundary for every Agent-visible tool call."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from pydantic import BaseModel, ValidationError

from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    AuditEvent,
    AuditOutcome,
    PolicyAction,
    PolicyDecision,
    PolicyDenied,
    RiskLevel,
    Scope,
    ToolCall,
    ToolResult,
)
from tianji_ops_agent.tools.policy import (
    DefaultImpactCalculator,
    ImpactCalculator,
    PolicyContext,
    PolicyEngine,
)
from tianji_ops_agent.tools.registry import RegisteredTool, ToolRegistry, ToolSpec

GatewayResult = ToolResult | ApprovalRequest | PolicyDenied


class AuditSink(Protocol):
    async def append(self, event: AuditEvent) -> None: ...


class Authorizer(Protocol):
    def authorize(self, actor: Actor, scope: Scope) -> bool: ...


class OrganizationAuthorizer:
    """Enforce the immutable organization boundary before policy evaluation."""

    def authorize(self, actor: Actor, scope: Scope) -> bool:
        return actor.organization_id == scope.organization_id


class ToolGateway:
    """Validate, authorize, classify, decide, execute, normalize, and audit."""

    def __init__(
        self,
        registry: ToolRegistry,
        policy_engine: PolicyEngine,
        audit_sink: AuditSink,
        *,
        authorizer: Authorizer | None = None,
        impact_calculator: ImpactCalculator | None = None,
        retry_budget: int = 0,
    ) -> None:
        if retry_budget < 0:
            raise ValueError("retry budget cannot be negative")
        self._registry = registry
        self._policy_engine = policy_engine
        self._audit_sink = audit_sink
        self._authorizer = authorizer or OrganizationAuthorizer()
        self._impact_calculator = impact_calculator or DefaultImpactCalculator()
        self._retry_budget = retry_budget

    async def execute(self, call: ToolCall) -> GatewayResult:
        """Execute the fixed governance path, stopping safely at any failed gate."""
        registered = self._registry.lookup(call.name)
        if registered is None:
            return await self._unknown_tool(call)

        arguments = self._validate(registered.spec, call)
        if isinstance(arguments, ToolResult):
            await self._audit(
                call,
                outcome="validation_failed",
                result=arguments,
            )
            return arguments

        if not self._authorizer.authorize(call.actor, call.scope):
            denied = PolicyDenied(
                call_id=call.id,
                tool_name=call.name,
                rule_id="authorization.organization_scope",
                reason="actor is not authorized for the target organization",
                risk=RiskLevel.HIGH,
            )
            await self._audit(
                call,
                outcome="authorization_denied",
                result=denied,
            )
            return denied

        impact = self._impact_calculator.calculate(registered.spec, call, arguments)
        decision = self._policy_engine.decide(
            PolicyContext(
                spec=registered.spec,
                call=call,
                arguments=arguments,
                impact=impact,
            )
        )
        blocked = await self._blocked_result(call, decision)
        if blocked is not None:
            return blocked

        result, attempts = await self._invoke(registered, arguments)
        await self._audit(
            call,
            outcome="completed",
            result=result,
            decision=decision,
            attempts=attempts,
        )
        return result

    def _validate(self, spec: ToolSpec, call: ToolCall) -> BaseModel | ToolResult:
        try:
            return spec.input_model.model_validate(call.arguments)
        except ValidationError:
            return ToolResult.failed(
                error_code="invalid_arguments",
                retryable=False,
                summary="Tool arguments did not match the registered schema.",
            )

    async def _unknown_tool(self, call: ToolCall) -> PolicyDenied:
        denied = PolicyDenied(
            call_id=call.id,
            tool_name=call.name,
            rule_id="tool.unknown",
            reason="tool is not registered",
            risk=RiskLevel.HIGH,
        )
        await self._audit(call, outcome="unknown_tool", result=denied)
        return denied

    async def _blocked_result(
        self,
        call: ToolCall,
        decision: PolicyDecision,
    ) -> ApprovalRequest | PolicyDenied | None:
        if decision.action is PolicyAction.ALLOW:
            return None
        if decision.action is PolicyAction.APPROVAL:
            request = ApprovalRequest(
                id=f"approval:{call.id}",
                call=call,
                decision=decision,
            )
            await self._audit(
                call,
                outcome="waiting_approval",
                result=request,
                decision=decision,
            )
            return request
        denied = PolicyDenied(
            call_id=call.id,
            tool_name=call.name,
            rule_id=decision.rule_id,
            reason=decision.reason,
            risk=decision.risk,
        )
        await self._audit(
            call,
            outcome="denied",
            result=denied,
            decision=decision,
        )
        return denied

    async def _invoke(
        self,
        registered: RegisteredTool,
        arguments: BaseModel,
    ) -> tuple[ToolResult, int]:
        attempts = 0
        while True:
            attempts += 1
            try:
                raw_result = await registered.implementation(arguments)
            except Exception:  # noqa: BLE001 - implementation boundary must normalize failures
                result = ToolResult.failed(
                    error_code="execution_error",
                    retryable=False,
                )
            else:
                result = self._normalize(raw_result)
            if not self._can_retry(registered.spec, result, attempts):
                return result, attempts

    def _normalize(self, result: object) -> ToolResult:
        if isinstance(result, ToolResult):
            return result
        if isinstance(result, Mapping):
            try:
                return ToolResult.model_validate(result)
            except ValidationError:
                pass
        return ToolResult.failed(
            error_code="unknown_result",
            retryable=False,
            summary="Tool returned an unrecognized result.",
        )

    def _can_retry(self, spec: ToolSpec, result: ToolResult, attempts: int) -> bool:
        return (
            spec.capability == "read"
            and result.status in {"failed", "partial"}
            and result.retryable
            and result.error_code != "stale_resource"
            and attempts <= self._retry_budget
        )

    async def _audit(
        self,
        call: ToolCall,
        *,
        outcome: AuditOutcome,
        result: GatewayResult,
        decision: PolicyDecision | None = None,
        attempts: int = 0,
    ) -> None:
        event = AuditEvent(
            call=call,
            outcome=outcome,
            decision=decision,
            result=result,
            attempts=attempts,
        )
        await self._audit_sink.append(event)
