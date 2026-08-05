import pytest
from pydantic import BaseModel

from tianji_ops_agent.domain.models import Actor, RiskLevel, Scope, ToolCall
from tianji_ops_agent.tools.policy import (
    DefaultImpactCalculator,
    DefaultPolicyEngine,
    ImpactAssessment,
    PolicyContext,
)
from tianji_ops_agent.tools.registry import ToolSpec


class ToolInput(BaseModel):
    kind: str | None = None
    operation: str | None = None
    replicas: int | None = None
    name: str | None = None
    classification: str | None = None
    target_count: int | None = None


def _policy_context(
    tool_name: str,
    arguments: dict[str, object],
    environment: str,
) -> PolicyContext:
    capability = {
        "resource_query": "read",
        "resource_change": "change",
        "shell_run": "shell",
    }[tool_name]
    default_risk = {
        "read": RiskLevel.READ,
        "change": RiskLevel.LOW,
        "shell": RiskLevel.UNKNOWN,
    }[capability]
    call = ToolCall(
        id="call-1",
        name=tool_name,
        arguments=arguments,
        actor=Actor(id="operator-1", organization_id="org-1"),
        scope=Scope(organization_id="org-1", environment=environment),
    )
    spec = ToolSpec(
        name=tool_name,
        input_model=ToolInput,
        capability=capability,
        default_risk=default_risk,
        reversible=capability != "shell",
        supports_dry_run=capability == "change",
    )
    validated = ToolInput.model_validate(arguments)
    trusted_impact = {
        "resource_query": ImpactAssessment(risk=RiskLevel.READ),
        "resource_change": ImpactAssessment(risk=RiskLevel.LOW, target_count=1),
        "shell_run": None,
    }[tool_name]
    impact = DefaultImpactCalculator().calculate(
        spec,
        call,
        validated.model_dump(mode="json"),
        trusted_impact=trusted_impact,
    )
    return PolicyContext(
        spec=spec,
        call=call,
        arguments=validated.model_dump(mode="json"),
        impact=impact,
    )


@pytest.mark.parametrize(
    ("tool_name", "arguments", "environment", "expected"),
    [
        ("resource_query", {"kind": "Pod"}, "prod", "allow"),
        ("resource_change", {"operation": "scale", "replicas": 4}, "dev", "allow"),
        ("resource_change", {"operation": "delete", "name": "api"}, "prod", "approval"),
        ("shell_run", {"classification": "unknown"}, "prod", "deny"),
    ],
)
def test_default_policy_matrix(
    tool_name: str,
    arguments: dict[str, object],
    environment: str,
    expected: str,
) -> None:
    decision = DefaultPolicyEngine().decide(
        _policy_context(tool_name, arguments, environment)
    )

    assert decision.action.value == expected


def test_unknown_high_impact_change_is_denied() -> None:
    context = _policy_context(
        "resource_change",
        {"operation": "scale", "replicas": 4, "target_count": 100},
        "dev",
    )

    decision = DefaultPolicyEngine().decide(context)

    assert decision.action.value == "deny"
    assert decision.risk is RiskLevel.HIGH


def test_large_read_only_query_remains_automatically_allowed() -> None:
    context = _policy_context(
        "resource_query",
        {"kind": "Pod", "target_count": 100},
        "prod",
    )

    decision = DefaultPolicyEngine().decide(context)

    assert decision.action.value == "allow"
    assert decision.risk is RiskLevel.READ


def test_model_shell_classification_cannot_raise_trusted_read_only_impact() -> None:
    """Would fail if the model could override the administrator's exact-match rule."""
    context = _policy_context("shell_run", {"classification": "mutation"}, "dev")
    impact = DefaultImpactCalculator().calculate(
        context.spec,
        context.call,
        context.arguments,
        trusted_impact=ImpactAssessment(risk=RiskLevel.READ, target_count=1),
    )
    decision = DefaultPolicyEngine().decide(context.model_copy(update={"impact": impact}))

    assert decision.action.value == "allow"
    assert decision.risk is RiskLevel.READ


def test_model_shell_classification_cannot_lower_trusted_mutation_impact() -> None:
    """Would fail if a model read-only claim bypassed administrator-required approval."""
    context = _policy_context("shell_run", {"classification": "read_only"}, "dev")
    impact = DefaultImpactCalculator().calculate(
        context.spec,
        context.call,
        context.arguments,
        trusted_impact=ImpactAssessment(risk=RiskLevel.MEDIUM, target_count=1),
    )
    decision = DefaultPolicyEngine().decide(context.model_copy(update={"impact": impact}))

    assert decision.action.value == "approval"
    assert decision.risk is RiskLevel.MEDIUM


def test_unclassified_change_is_denied_instead_of_defaulting_low_risk() -> None:
    decision = DefaultPolicyEngine().decide(
        _policy_context("resource_change", {"operation": "custom"}, "dev")
    )

    assert decision.action.value == "deny"
    assert decision.risk is RiskLevel.UNKNOWN


@pytest.mark.parametrize("operation", ["rollout_restart", "restart"])
def test_restart_operations_use_canonical_change_policy(operation: str) -> None:
    """Would fail if the built-in rollout name became unknown risk before policy routing."""
    development = DefaultPolicyEngine().decide(
        _policy_context("resource_change", {"operation": operation}, "dev")
    )
    production = DefaultPolicyEngine().decide(
        _policy_context("resource_change", {"operation": operation}, "prod")
    )

    assert development.action.value == "allow"
    assert production.action.value == "approval"


def test_caller_shell_classification_cannot_lower_trusted_risk() -> None:
    context = _policy_context("shell_run", {"classification": "read_only"}, "dev")
    trusted = ImpactAssessment(risk=RiskLevel.HIGH, target_count=1)
    impact = DefaultImpactCalculator().calculate(
        context.spec,
        context.call,
        context.arguments,
        trusted_impact=trusted,
    )

    assert impact.risk is RiskLevel.HIGH


def test_caller_claims_can_raise_but_never_lower_target_impact() -> None:
    low_claim = _policy_context(
        "resource_change",
        {"operation": "scale", "replicas": 4, "target_count": 1},
        "dev",
    )
    actual_high = ImpactAssessment(risk=RiskLevel.HIGH, target_count=100)
    low_claim_impact = DefaultImpactCalculator().calculate(
        low_claim.spec,
        low_claim.call,
        low_claim.arguments,
        trusted_impact=actual_high,
    )

    high_claim = _policy_context(
        "resource_change",
        {"operation": "scale", "replicas": 4, "target_count": 100},
        "dev",
    )
    actual_low = ImpactAssessment(risk=RiskLevel.LOW, target_count=1)
    high_claim_impact = DefaultImpactCalculator().calculate(
        high_claim.spec,
        high_claim.call,
        high_claim.arguments,
        trusted_impact=actual_low,
    )

    assert low_claim_impact.risk is RiskLevel.HIGH
    assert low_claim_impact.target_count == 100
    assert high_claim_impact.risk is RiskLevel.HIGH
    assert high_claim_impact.target_count == 1


def test_side_effect_capability_without_trusted_analyzer_fails_closed() -> None:
    context = _policy_context(
        "resource_change",
        {"operation": "scale", "replicas": 4},
        "dev",
    )
    impact = DefaultImpactCalculator().calculate(
        context.spec,
        context.call,
        context.arguments,
        trusted_impact=None,
    )

    assert impact.risk is RiskLevel.UNKNOWN
