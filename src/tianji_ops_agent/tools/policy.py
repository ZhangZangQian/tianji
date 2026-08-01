"""Deterministic impact calculation and tool policy decisions."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel

from tianji_ops_agent.domain.models import (
    DomainModel,
    PolicyAction,
    PolicyDecision,
    RiskLevel,
    ToolCall,
)
from tianji_ops_agent.tools.registry import ToolSpec


class ImpactAssessment(DomainModel):
    """Dynamic impact facts calculated before policy evaluation."""

    risk: RiskLevel
    target_count: int | None = None
    reasons: tuple[str, ...] = ()


class PolicyContext(DomainModel):
    """Complete deterministic input to the policy engine."""

    spec: ToolSpec
    call: ToolCall
    arguments: BaseModel
    impact: ImpactAssessment


class ImpactCalculator(Protocol):
    def calculate(
        self,
        spec: ToolSpec,
        call: ToolCall,
        arguments: BaseModel,
    ) -> ImpactAssessment: ...


class PolicyEngine(Protocol):
    def decide(self, context: PolicyContext) -> PolicyDecision: ...


class DefaultImpactCalculator:
    """Classify the MVP tool capabilities without consulting an LLM."""

    _HIGH_IMPACT_TARGET_COUNT = 20

    def calculate(
        self,
        spec: ToolSpec,
        call: ToolCall,
        arguments: BaseModel,
    ) -> ImpactAssessment:
        values = arguments.model_dump()
        target_count = _target_count(values)
        if spec.capability == "read":
            return ImpactAssessment(risk=RiskLevel.READ, target_count=target_count)
        if target_count is not None and target_count > self._HIGH_IMPACT_TARGET_COUNT:
            return ImpactAssessment(
                risk=RiskLevel.HIGH,
                target_count=target_count,
                reasons=("target count exceeds automatic execution limit",),
            )

        if spec.capability == "shell":
            return self._shell_impact(values, target_count)
        return self._change_impact(spec, call, values, target_count)

    def _shell_impact(
        self,
        values: dict[str, object],
        target_count: int | None,
    ) -> ImpactAssessment:
        classification = str(values.get("classification") or "unknown").lower()
        if classification in {"read", "read-only", "read_only", "diagnostic"}:
            return ImpactAssessment(risk=RiskLevel.READ, target_count=target_count)
        if classification in {"change", "mutation", "mutating"}:
            return ImpactAssessment(
                risk=RiskLevel.MEDIUM,
                target_count=target_count,
                reasons=("shell request has mutation intent",),
            )
        return ImpactAssessment(
            risk=RiskLevel.UNKNOWN,
            target_count=target_count,
            reasons=("shell request could not be safely classified",),
        )

    def _change_impact(
        self,
        spec: ToolSpec,
        call: ToolCall,
        values: dict[str, object],
        target_count: int | None,
    ) -> ImpactAssessment:
        operation = str(values.get("operation") or "unknown").lower()
        if operation in {"delete", "force", "replace"}:
            return ImpactAssessment(
                risk=RiskLevel.MEDIUM,
                target_count=target_count,
                reasons=(f"{operation} requires operator approval",),
            )
        if operation not in {"apply", "patch", "restart", "scale"}:
            return ImpactAssessment(
                risk=RiskLevel.UNKNOWN,
                target_count=target_count,
                reasons=("change operation could not be safely classified",),
            )
        if not spec.reversible or not spec.supports_dry_run:
            return ImpactAssessment(
                risk=RiskLevel.MEDIUM,
                target_count=target_count,
                reasons=("change lacks reversible dry-run safeguards",),
            )
        if call.scope.environment == "prod":
            return ImpactAssessment(
                risk=RiskLevel.MEDIUM,
                target_count=target_count,
                reasons=("production change requires approval",),
            )
        return ImpactAssessment(risk=spec.default_risk, target_count=target_count)


class DefaultPolicyEngine:
    """Map deterministic risk levels to the MVP execution policy."""

    def decide(self, context: PolicyContext) -> PolicyDecision:
        risk = context.impact.risk
        if risk in {RiskLevel.HIGH, RiskLevel.UNKNOWN}:
            return PolicyDecision(
                action=PolicyAction.DENY,
                risk=risk,
                rule_id="default.deny_high_or_unknown",
                reason=_reason(context, "high or unknown impact is denied"),
            )
        if risk is RiskLevel.MEDIUM:
            return PolicyDecision(
                action=PolicyAction.APPROVAL,
                risk=risk,
                rule_id="default.require_approval_medium",
                reason=_reason(context, "medium-risk action requires approval"),
            )
        return PolicyDecision(
            action=PolicyAction.ALLOW,
            risk=risk,
            rule_id="default.allow_read_or_low",
            reason=_reason(context, "read-only or low-risk action is allowed"),
        )


def _target_count(arguments: dict[str, object]) -> int | None:
    explicit = arguments.get("target_count")
    if isinstance(explicit, int) and not isinstance(explicit, bool) and explicit >= 0:
        return explicit
    targets = arguments.get("targets")
    if isinstance(targets, (list, tuple, set, frozenset)):
        return len(targets)
    if arguments.get("name"):
        return 1
    return None


def _reason(context: PolicyContext, fallback: str) -> str:
    return "; ".join(context.impact.reasons) or fallback
