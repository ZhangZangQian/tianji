"""Governed execution boundary for every Agent-visible tool call."""

from __future__ import annotations

import contextvars
from collections.abc import Mapping
from typing import Protocol, cast

from pydantic import BaseModel, ValidationError

from tianji_ops_agent.approvals.service import ApprovalGrant
from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    AuditEvent,
    AuditOutcome,
    ImpactAssessment,
    PolicyAction,
    PolicyDecision,
    PolicyDenied,
    RiskLevel,
    Scope,
    ToolCall,
    ToolResult,
    thaw_json_value,
)
from tianji_ops_agent.i18n import tr
from tianji_ops_agent.tools.policy import (
    DefaultImpactCalculator,
    ImpactCalculator,
    PolicyContext,
    PolicyEngine,
)
from tianji_ops_agent.tools.registry import RegisteredTool, ToolRegistry, ToolSpec

GatewayResult = ToolResult | ApprovalRequest | PolicyDenied

_active_tool_locale: contextvars.ContextVar[str] = contextvars.ContextVar(
    "active_tool_locale", default="en-US"
)


def active_locale() -> str:
    """Return the locale bound to the currently executing tool implementation."""
    return _active_tool_locale.get()


class AuditSink(Protocol):
    async def append(self, event: AuditEvent) -> None: ...


class Authorizer(Protocol):
    def authorize(self, actor: Actor, scope: Scope, spec: ToolSpec) -> bool: ...


class OrganizationAuthorizer:
    """Fail-closed role and target-scope authorization for the default profile."""

    def authorize(self, actor: Actor, scope: Scope, spec: ToolSpec) -> bool:
        if actor.organization_id != scope.organization_id:
            return False
        if "admin" in actor.roles:
            return True
        required_role = "viewer" if spec.capability == "read" else "operator"
        if required_role not in actor.roles and "operator" not in actor.roles:
            return False
        if spec.capability != "read" and (
            scope.environment is None or scope.cluster is None or not scope.namespaces
        ):
            return False
        return (
            _claim_allows(actor.roles, "environment", scope.environment)
            and _claim_allows(actor.roles, "cluster", scope.cluster)
            and _namespace_claims_allow(actor.roles, scope.namespaces)
        )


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

    async def execute(
        self,
        call: ToolCall,
        *,
        approval_grant: ApprovalGrant | None = None,
        locale: str = "en-US",
    ) -> GatewayResult:
        """Execute the fixed governance path, stopping safely at any failed gate."""
        registered = self._registry.lookup(call.name)
        if registered is None:
            return await self._unknown_tool(call)

        validated = self._validate(registered.spec, call, locale=locale)
        if isinstance(validated, ToolResult):
            await self._audit(
                _without_arguments(call),
                outcome="validation_failed",
                result=validated,
            )
            return validated

        canonical_call = _canonical_call(call, validated)

        if not self._authorizer.authorize(
            canonical_call.actor,
            canonical_call.scope,
            registered.spec,
        ):
            organization_mismatch = (
                canonical_call.actor.organization_id != canonical_call.scope.organization_id
            )
            denied = PolicyDenied(
                call_id=canonical_call.id,
                tool_name=canonical_call.name,
                rule_id=(
                    "authorization.organization_scope"
                    if organization_mismatch
                    else "authorization.rbac_scope"
                ),
                reason=(
                    "actor is not authorized for the target organization"
                    if organization_mismatch
                    else "actor roles do not authorize the target scope and capability"
                ),
                risk=RiskLevel.HIGH,
            )
            await self._audit(
                canonical_call,
                outcome="authorization_denied",
                result=denied,
            )
            return denied

        arguments = canonical_call.arguments
        trusted_impact = self._trusted_impact(registered, canonical_call, arguments)
        impact = self._impact_calculator.calculate(
            registered.spec,
            canonical_call,
            arguments,
            trusted_impact=trusted_impact,
        )
        policy_arguments = cast(Mapping[str, object], thaw_json_value(arguments))
        decision = self._policy_engine.decide(
            PolicyContext(
                spec=registered.spec,
                call=canonical_call,
                arguments=policy_arguments,
                impact=impact,
            )
        )
        blocked = await self._blocked_result(
            canonical_call,
            decision,
            approval_grant=approval_grant,
        )
        if blocked is not None:
            return blocked

        if (
            decision.action is PolicyAction.APPROVAL
            and approval_grant is not None
            and registered.spec.capability != "read"
            and "idempotency_key" in type(validated).model_fields
        ):
            validated = validated.model_copy(
                update={"idempotency_key": approval_grant.execution_key}
            )
            canonical_call = canonical_call.model_copy(
                update={
                    "arguments": validated.model_dump(
                        mode="json",
                        by_alias=True,
                    )
                }
            )

        result, attempts = await self._invoke(
            registered,
            validated,
            canonical_call,
            locale=locale,
        )
        await self._audit(
            canonical_call,
            outcome="completed",
            result=result,
            decision=decision,
            attempts=attempts,
        )
        return result

    def _validate(self, spec: ToolSpec, call: ToolCall, *, locale: str) -> BaseModel | ToolResult:
        accepted_fields = set(spec.input_model.model_fields)
        accepted_fields.update(
            field.alias
            for field in spec.input_model.model_fields.values()
            if isinstance(field.alias, str)
        )
        if set(call.arguments).difference(accepted_fields):
            return ToolResult.failed(
                error_code="invalid_arguments",
                retryable=False,
                summary=tr("tools.arguments_mismatch", locale),
            )
        try:
            return spec.input_model.model_validate(call.arguments)
        except ValidationError:
            return ToolResult.failed(
                error_code="invalid_arguments",
                retryable=False,
                summary=tr("tools.arguments_mismatch", locale),
            )

    async def _unknown_tool(self, call: ToolCall) -> PolicyDenied:
        denied = PolicyDenied(
            call_id=call.id,
            tool_name=call.name,
            rule_id="tool.unknown",
            reason="tool is not registered",
            risk=RiskLevel.HIGH,
        )
        await self._audit(_without_arguments(call), outcome="unknown_tool", result=denied)
        return denied

    async def _blocked_result(
        self,
        call: ToolCall,
        decision: PolicyDecision,
        *,
        approval_grant: ApprovalGrant | None,
    ) -> ApprovalRequest | PolicyDenied | None:
        if decision.action is PolicyAction.ALLOW:
            return None
        if decision.action is PolicyAction.APPROVAL:
            request = ApprovalRequest(
                id=f"approval:{call.id}",
                call=call,
                decision=decision,
            )
            if approval_grant is not None and approval_grant.request == request:
                return None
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
        call: ToolCall,
        *,
        locale: str,
    ) -> tuple[ToolResult, int]:
        token = _active_tool_locale.set(locale)
        try:
            return await self._invoke_with_locale(registered, arguments, call, locale=locale)
        finally:
            _active_tool_locale.reset(token)

    async def _invoke_with_locale(
        self,
        registered: RegisteredTool,
        arguments: BaseModel,
        call: ToolCall,
        *,
        locale: str,
    ) -> tuple[ToolResult, int]:
        attempts = 0
        while True:
            attempts += 1
            try:
                if registered.contextual_implementation is not None:
                    raw_result = await registered.contextual_implementation(arguments, call)
                elif registered.implementation is not None:
                    raw_result = await registered.implementation(arguments)
                else:
                    raise RuntimeError("registered tool has no implementation")
            except Exception:  # noqa: BLE001 - implementation boundary must normalize failures
                result = ToolResult.failed(
                    error_code="execution_error",
                    retryable=False,
                )
            else:
                result = self._normalize(raw_result, locale=locale)
            if not self._can_retry(registered.spec, result, attempts):
                return result, attempts

    def _normalize(self, result: object, *, locale: str) -> ToolResult:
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
            summary=tr("tools.unknown_result", locale),
        )

    def _trusted_impact(
        self,
        registered: RegisteredTool,
        call: ToolCall,
        arguments: Mapping[str, object],
    ) -> ImpactAssessment | None:
        if registered.impact_analyzer is None:
            return None
        try:
            return registered.impact_analyzer(registered.spec, call, arguments)
        except Exception:  # noqa: BLE001 - analyzer failure must fail closed in policy
            return None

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


def _claim_allows(roles: frozenset[str], claim: str, value: str | None) -> bool:
    if value is None:
        return f"{claim}:*" in roles
    normalized = value.strip()
    if not normalized:
        return False
    return f"{claim}:*" in roles or f"{claim}:{normalized}" in roles


def _namespace_claims_allow(roles: frozenset[str], namespaces: tuple[str, ...]) -> bool:
    if not namespaces:
        prefix = "namespace:"
        return any(
            role == "namespace:*"
            or (role.startswith(prefix) and bool(role.removeprefix(prefix).strip()))
            for role in roles
        )
    if any(not item.strip() for item in namespaces):
        return False
    return all(_claim_allows(roles, "namespace", item) for item in namespaces)


def _canonical_call(call: ToolCall, arguments: BaseModel) -> ToolCall:
    return ToolCall.model_validate(
        {
            "id": call.id,
            "name": call.name,
            "arguments": arguments.model_dump(mode="json"),
            "actor": call.actor,
            "scope": call.scope,
            "source": call.source,
            "policy_profile": call.policy_profile,
        }
    )


def _without_arguments(call: ToolCall) -> ToolCall:
    return ToolCall(
        id=call.id,
        name=call.name,
        arguments={},
        actor=call.actor,
        scope=call.scope,
        source=call.source,
        policy_profile=call.policy_profile,
    )
