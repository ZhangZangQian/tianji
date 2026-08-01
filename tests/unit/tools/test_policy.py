import pytest
from pydantic import BaseModel

from tianji_ops_agent.domain.models import Actor, RiskLevel, Scope, ToolCall
from tianji_ops_agent.tools.policy import (
    DefaultImpactCalculator,
    DefaultPolicyEngine,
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
    impact = DefaultImpactCalculator().calculate(spec, call, validated)
    return PolicyContext(spec=spec, call=call, arguments=validated, impact=impact)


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


def test_classified_mutating_shell_requires_approval() -> None:
    decision = DefaultPolicyEngine().decide(
        _policy_context("shell_run", {"classification": "mutation"}, "dev")
    )

    assert decision.action.value == "approval"
    assert decision.risk is RiskLevel.MEDIUM


def test_unclassified_change_is_denied_instead_of_defaulting_low_risk() -> None:
    decision = DefaultPolicyEngine().decide(
        _policy_context("resource_change", {"operation": "custom"}, "dev")
    )

    assert decision.action.value == "deny"
    assert decision.risk is RiskLevel.UNKNOWN
