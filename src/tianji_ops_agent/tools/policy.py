"""Deterministic impact calculation and tool policy decisions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, cast

from pydantic import field_serializer, field_validator

from tianji_ops_agent.domain.models import (
    ImpactAssessment,
    PolicyAction,
    PolicyDecision,
    RiskLevel,
    SnapshotModel,
    ToolCall,
    freeze_json_mapping,
    thaw_json_value,
)
from tianji_ops_agent.tools.registry import ToolSpec


class PolicyContext(SnapshotModel):
    """Complete deterministic input to the policy engine."""

    spec: ToolSpec
    call: ToolCall
    arguments: Mapping[str, object]
    impact: ImpactAssessment

    @field_validator("arguments", mode="after")
    @classmethod
    def freeze_arguments(cls, value: Mapping[str, object]) -> Mapping[str, object]:
        return freeze_json_mapping(value)

    @field_serializer("arguments")
    def serialize_arguments(self, value: Mapping[str, object]) -> dict[str, object]:
        return cast(dict[str, object], thaw_json_value(value))


class ImpactCalculator(Protocol):
    def calculate(
        self,
        spec: ToolSpec,
        call: ToolCall,
        arguments: Mapping[str, object],
        *,
        trusted_impact: ImpactAssessment | None,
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
        arguments: Mapping[str, object],
        *,
        trusted_impact: ImpactAssessment | None,
    ) -> ImpactAssessment:
        values = arguments
        if spec.capability == "read":
            return ImpactAssessment(risk=RiskLevel.READ, target_count=_claimed_target_count(values))
        if trusted_impact is None:
            return ImpactAssessment(
                risk=RiskLevel.UNKNOWN,
                reasons=("side-effect impact has no trusted analyzer",),
            )

        risk = trusted_impact.risk
        reasons = list(trusted_impact.reasons)
        if trusted_impact.target_count is None and risk in {RiskLevel.READ, RiskLevel.LOW}:
            risk = RiskLevel.UNKNOWN
            reasons.append("trusted analyzer did not resolve target count")
        elif (
            trusted_impact.target_count is not None
            and trusted_impact.target_count > self._HIGH_IMPACT_TARGET_COUNT
        ):
            risk = _raise_risk(risk, RiskLevel.HIGH)
            reasons.append("trusted target count exceeds automatic execution limit")

        caller_risk, caller_reason = self._caller_risk(spec, call, values)
        risk = _raise_risk(risk, caller_risk)
        if caller_reason:
            reasons.append(caller_reason)
        claimed_target_count = _claimed_target_count(values)
        if (
            claimed_target_count is not None
            and claimed_target_count > self._HIGH_IMPACT_TARGET_COUNT
        ):
            risk = _raise_risk(risk, RiskLevel.HIGH)
            reasons.append("caller-declared target count raises risk")
        return ImpactAssessment(
            risk=risk,
            target_count=trusted_impact.target_count,
            reasons=tuple(dict.fromkeys(reasons)),
        )

    def _caller_risk(
        self,
        spec: ToolSpec,
        call: ToolCall,
        values: Mapping[str, object],
    ) -> tuple[RiskLevel, str | None]:
        if spec.capability == "shell":
            classification = str(values.get("classification") or "unknown").lower()
            if classification in {"change", "mutation", "mutating"}:
                return RiskLevel.MEDIUM, "caller declared shell mutation intent"
            if classification not in {"read", "read-only", "read_only", "diagnostic"}:
                return RiskLevel.UNKNOWN, "shell classification is unknown"
            return RiskLevel.READ, None

        operation = str(values.get("operation") or "unknown").lower()
        if operation in {"delete", "force", "replace"}:
            return RiskLevel.MEDIUM, f"caller requested {operation}"
        if operation not in {"apply", "patch", "restart", "rollout_restart", "scale"}:
            return RiskLevel.UNKNOWN, "change operation is unknown"
        if not spec.reversible or not spec.supports_dry_run:
            return RiskLevel.MEDIUM, "change lacks reversible dry-run safeguards"
        if call.scope.environment == "prod":
            return RiskLevel.MEDIUM, "production change requires approval"
        return RiskLevel.READ, None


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


def _claimed_target_count(arguments: Mapping[str, object]) -> int | None:
    explicit = arguments.get("target_count")
    if isinstance(explicit, int) and not isinstance(explicit, bool) and explicit >= 0:
        return explicit
    return None


_RISK_ORDER = {
    RiskLevel.READ: 0,
    RiskLevel.LOW: 1,
    RiskLevel.MEDIUM: 2,
    RiskLevel.HIGH: 3,
    RiskLevel.UNKNOWN: 4,
}


def _raise_risk(current: RiskLevel, candidate: RiskLevel) -> RiskLevel:
    return candidate if _RISK_ORDER[candidate] > _RISK_ORDER[current] else current


def _reason(context: PolicyContext, fallback: str) -> str:
    return "; ".join(context.impact.reasons) or fallback
