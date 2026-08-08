import json
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, ValidationError

from tianji_ops_agent.agent.tool_adapters import ToolAdapterContext, build_tool_adapters
from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    AuditEvent,
    EvidenceRef,
    PolicyAction,
    PolicyDecision,
    PolicyDenied,
    RiskLevel,
    Scope,
    ToolCall,
    ToolResult,
)
from tianji_ops_agent.tools.gateway import OrganizationAuthorizer, ToolGateway
from tianji_ops_agent.tools.policy import (
    DefaultImpactCalculator,
    DefaultPolicyEngine,
    ImpactAssessment,
    PolicyContext,
)
from tianji_ops_agent.tools.registry import ToolRegistry, ToolSpec


class QueryInput(BaseModel):
    kind: str


class CoercingQueryInput(BaseModel):
    limit: int


class ChangeInput(BaseModel):
    operation: str
    replicas: int | None = None
    name: str | None = None


class ShellInput(BaseModel):
    classification: str


class RecordingAuditSink:
    def __init__(self, trace: list[str] | None = None) -> None:
        self.events: list[AuditEvent] = []
        self._trace = trace

    async def append(self, event: AuditEvent) -> None:
        if self._trace is not None:
            self._trace.append("audit")
        self.events.append(event)


def _actor(organization_id: str = "org-1") -> Actor:
    return Actor(
        id="operator-1",
        organization_id=organization_id,
        roles=frozenset(
            {
                "operator",
                "environment:dev",
                "environment:prod",
                "cluster:cluster-a",
                "namespace:payments",
            }
        ),
    )


def _call(
    name: str,
    arguments: dict[str, object],
    *,
    actor: Actor | None = None,
    environment: str = "prod",
) -> ToolCall:
    return ToolCall(
        id="call-1",
        name=name,
        arguments=arguments,
        actor=actor or _actor(),
        scope=Scope(
            organization_id="org-1",
            environment=environment,
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )


def test_scope_rejects_blank_or_whitespace_dimensions() -> None:
    invalid_scopes = (
        {"environment": ""},
        {"environment": "   "},
        {"cluster": ""},
        {"cluster": "\t"},
        {"namespaces": ("",)},
        {"namespaces": ("payments", "  ")},
    )

    for values in invalid_scopes:
        with pytest.raises(ValidationError):
            Scope(organization_id="org-1", **values)


def test_scope_canonicalizes_valid_dimension_whitespace() -> None:
    scope = Scope(
        organization_id="org-1",
        environment=" dev ",
        cluster=" cluster-a ",
        namespaces=(" payments ",),
    )

    assert scope.environment == "dev"
    assert scope.cluster == "cluster-a"
    assert scope.namespaces == ("payments",)


def _spec(
    name: str,
    input_model: type[BaseModel],
    capability: str,
    risk: RiskLevel,
) -> ToolSpec:
    return ToolSpec(
        name=name,
        input_model=input_model,
        capability=capability,
        default_risk=risk,
        reversible=capability != "shell",
        supports_dry_run=capability == "change",
    )


def _registry(
    spec: ToolSpec,
    implementation: Callable[[BaseModel], Awaitable[ToolResult]],
    *,
    trusted_impact: ImpactAssessment | None = None,
) -> ToolRegistry:
    registry = ToolRegistry()
    if trusted_impact is None and spec.capability == "change":
        trusted_impact = ImpactAssessment(risk=spec.default_risk, target_count=1)
    analyzer = None
    if trusted_impact is not None:
        analyzer = lambda _spec, _call, _arguments: trusted_impact
    registry.register(spec, implementation, impact_analyzer=analyzer)
    return registry


async def test_gateway_never_blindly_retries_mutation() -> None:
    calls = 0
    audit = RecordingAuditSink()

    async def mutation_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.failed(error_code="unknown_result", retryable=True)

    spec = _spec("resource_change", ChangeInput, "change", RiskLevel.LOW)
    gateway = ToolGateway(
        _registry(spec, mutation_implementation),
        DefaultPolicyEngine(),
        audit,
        retry_budget=3,
    )

    result = await gateway.execute(
        _call(
            "resource_change",
            {"operation": "scale", "replicas": 4},
            environment="dev",
        )
    )

    assert calls == 1
    assert isinstance(result, ToolResult)
    assert audit.events[-1].attempts == 1


async def test_gateway_denial_never_invokes_implementation() -> None:
    calls = 0

    async def shell_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    audit = RecordingAuditSink()
    spec = _spec("shell_run", ShellInput, "shell", RiskLevel.UNKNOWN)
    gateway = ToolGateway(
        _registry(spec, shell_implementation), DefaultPolicyEngine(), audit
    )

    result = await gateway.execute(
        _call("shell_run", {"classification": "unknown"})
    )

    assert isinstance(result, PolicyDenied)
    assert calls == 0
    assert audit.events[-1].outcome == "denied"


async def test_gateway_returns_approval_without_invoking_implementation() -> None:
    calls = 0

    async def mutation_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    audit = RecordingAuditSink()
    spec = _spec("resource_change", ChangeInput, "change", RiskLevel.LOW)
    gateway = ToolGateway(
        _registry(spec, mutation_implementation), DefaultPolicyEngine(), audit
    )

    result = await gateway.execute(
        _call("resource_change", {"operation": "delete", "name": "api"})
    )

    assert isinstance(result, ApprovalRequest)
    assert calls == 0
    assert audit.events[-1].outcome == "waiting_approval"


async def test_gateway_retries_only_explicitly_retryable_read_result() -> None:
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ToolResult.failed(error_code="timeout", retryable=True)
        return ToolResult.succeeded(summary="pods listed")

    audit = RecordingAuditSink()
    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation),
        DefaultPolicyEngine(),
        audit,
        retry_budget=1,
    )

    result = await gateway.execute(_call("resource_query", {"kind": "Pod"}))

    assert calls == 2
    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert audit.events[-1].attempts == 2


async def test_gateway_never_retries_stale_resource() -> None:
    calls = 0
    audit = RecordingAuditSink()

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.failed(error_code="stale_resource", retryable=True)

    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation),
        DefaultPolicyEngine(),
        audit,
        retry_budget=2,
    )

    result = await gateway.execute(_call("resource_query", {"kind": "Pod"}))

    assert calls == 1
    assert isinstance(result, ToolResult)
    assert audit.events[-1].attempts == 1


async def test_gateway_never_retries_unknown_shell_result() -> None:
    calls = 0
    audit = RecordingAuditSink()

    async def shell_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.failed(error_code="unknown_result", retryable=True)

    spec = _spec("shell_run", ShellInput, "shell", RiskLevel.UNKNOWN)
    gateway = ToolGateway(
        _registry(
            spec,
            shell_implementation,
            trusted_impact=ImpactAssessment(risk=RiskLevel.READ, target_count=1),
        ),
        DefaultPolicyEngine(),
        audit,
        retry_budget=2,
    )

    result = await gateway.execute(
        _call("shell_run", {"classification": "read_only"})
    )

    assert calls == 1
    assert isinstance(result, ToolResult)
    assert result.error_code == "unknown_result"
    assert audit.events[-1].attempts == 1


async def test_gateway_validates_before_authorization_and_policy() -> None:
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    audit = RecordingAuditSink()
    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation), DefaultPolicyEngine(), audit
    )

    result = await gateway.execute(_call("resource_query", {"unknown": "value"}))

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert result.retryable is False
    assert calls == 0
    assert audit.events[-1].outcome == "validation_failed"
    assert audit.events[-1].call.arguments == {}


async def test_gateway_validation_summary_localized() -> None:
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    audit = RecordingAuditSink()
    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation), DefaultPolicyEngine(), audit
    )

    result = await gateway.execute(
        _call("resource_query", {"unknown": "value"}),
        locale="zh-CN",
    )

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert "匹配" in result.summary
    assert calls == 0
    assert audit.events[-1].outcome == "validation_failed"


async def test_tool_adapter_locale_threads_into_gateway_summary() -> None:
    registry = ToolRegistry()

    async def implementation(_: BaseModel, call: ToolCall) -> ToolResult:
        return {"status": "bogus", "summary": "unrecognized"}

    registry.register(
        _spec("resource_query", QueryInput, "read", RiskLevel.READ),
        contextual_implementation=implementation,
    )
    audit = RecordingAuditSink()
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)
    context = ToolAdapterContext(
        actor=_actor(),
        target_scopes=(
            Scope(
                organization_id="org-1",
                environment="prod",
                cluster="cluster-a",
                namespaces=("payments",),
            ),
        ),
        locale="zh-CN",
    )

    tool = build_tool_adapters(gateway, registry.specs(), context)[0]
    result = await tool.ainvoke(
        {
            "type": "tool_call",
            "id": "langchain-call-zh",
            "name": "resource_query",
            "args": {"kind": "Pod"},
        }
    )

    content = json.loads(result.content)
    assert content["status"] == "failed"
    assert content["error_code"] == "unknown_result"
    assert "无法识别" in content["summary"]


async def test_contextual_implementation_policy_and_audit_share_canonical_arguments() -> None:
    """Would fail if policy/audit saw strings while the implementation saw coerced integers."""
    audit = RecordingAuditSink()
    received: list[ToolCall] = []
    registry = ToolRegistry()

    async def implementation(_: BaseModel, call: ToolCall) -> ToolResult:
        received.append(call)
        return ToolResult.succeeded(summary="ok")

    registry.register(
        _spec("coercing_query", CoercingQueryInput, "read", RiskLevel.READ),
        contextual_implementation=implementation,
    )
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)

    result = await gateway.execute(_call("coercing_query", {"limit": "5"}))

    assert isinstance(result, ToolResult)
    assert received[0].arguments == {"limit": 5}
    assert audit.events[-1].call == received[0]


async def test_gateway_rejects_model_fields_ignored_by_permissive_pydantic_models() -> None:
    """Would fail if an ignored extra could survive in audit or contextual ToolCall state."""
    audit = RecordingAuditSink()
    received: list[ToolCall] = []
    registry = ToolRegistry()

    async def implementation(_: BaseModel, call: ToolCall) -> ToolResult:
        received.append(call)
        return ToolResult.succeeded(summary="unexpected")

    registry.register(
        _spec("coercing_query", CoercingQueryInput, "read", RiskLevel.READ),
        contextual_implementation=implementation,
    )
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)
    result = await gateway.execute(
        _call("coercing_query", {"limit": 5, "ignored": "password=super-secret"})
    )

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert received == []
    assert audit.events[-1].call.arguments == {}
    assert "super-secret" not in audit.events[-1].model_dump_json()


async def test_gateway_rejects_actor_outside_scope_before_impact_or_policy() -> None:
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    audit = RecordingAuditSink()
    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation), DefaultPolicyEngine(), audit
    )

    result = await gateway.execute(
        _call("resource_query", {"kind": "Pod"}, actor=_actor("org-2"))
    )

    assert isinstance(result, PolicyDenied)
    assert result.rule_id == "authorization.organization_scope"
    assert calls == 0


async def test_gateway_default_rbac_denies_roleless_same_org_mutation() -> None:
    calls = 0

    async def mutation_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    roleless = Actor(id="user-1", organization_id="org-1")
    spec = _spec("resource_change", ChangeInput, "change", RiskLevel.LOW)
    gateway = ToolGateway(
        _registry(spec, mutation_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )

    result = await gateway.execute(
        _call(
            "resource_change",
            {"operation": "scale", "replicas": 4},
            actor=roleless,
            environment="dev",
        )
    )

    assert isinstance(result, PolicyDenied)
    assert result.rule_id == "authorization.rbac_scope"
    assert calls == 0


async def test_gateway_default_rbac_denies_namespace_outside_actor_scope() -> None:
    calls = 0

    async def mutation_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    spec = _spec("resource_change", ChangeInput, "change", RiskLevel.LOW)
    gateway = ToolGateway(
        _registry(spec, mutation_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )
    call = _call(
        "resource_change",
        {"operation": "scale", "replicas": 4},
        environment="dev",
    ).model_copy(
        update={
            "scope": Scope(
                organization_id="org-1",
                environment="dev",
                cluster="cluster-a",
                namespaces=("platform",),
            )
        }
    )

    result = await gateway.execute(call)

    assert isinstance(result, PolicyDenied)
    assert result.rule_id == "authorization.rbac_scope"
    assert calls == 0


async def test_gateway_default_rbac_denies_read_environment_or_cluster_omission() -> None:
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )
    incomplete_scopes = (
        Scope(organization_id="org-1", cluster="cluster-a", namespaces=("payments",)),
        Scope(organization_id="org-1", environment="prod", namespaces=("payments",)),
    )

    for index, scope in enumerate(incomplete_scopes):
        result = await gateway.execute(
            ToolCall(
                id=f"call-incomplete-{index}",
                name="resource_query",
                arguments={"kind": "Pod"},
                actor=_actor(),
                scope=scope,
            )
        )
        assert isinstance(result, PolicyDenied)
        assert result.rule_id == "authorization.rbac_scope"

    assert calls == 0


async def test_gateway_default_rbac_allows_explicit_read_scope_claims() -> None:
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="authorized")

    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )

    result = await gateway.execute(_call("resource_query", {"kind": "Pod"}))

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert calls == 1


async def test_gateway_default_rbac_allows_wildcards_to_authorize_read_omission() -> None:
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="authorized")

    wildcard_actor = Actor(
        id="viewer-1",
        organization_id="org-1",
        roles=frozenset(
            {"viewer", "environment:*", "cluster:*", "namespace:*"}
        ),
    )
    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )

    result = await gateway.execute(
        ToolCall(
            id="call-wildcard-read",
            name="resource_query",
            arguments={"kind": "Pod"},
            actor=wildcard_actor,
            scope=Scope(organization_id="org-1"),
        )
    )

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert calls == 1


async def test_gateway_default_rbac_allows_exact_namespace_claim_for_cluster_wide_read() -> None:
    """Would fail if an empty namespace selection required namespace:* for read tools."""
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="authorized")

    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )

    result = await gateway.execute(
        ToolCall(
            id="call-exact-namespace-cluster-wide-read",
            name="resource_query",
            arguments={"kind": "Pod"},
            actor=_actor(),
            scope=Scope(
                organization_id="org-1",
                environment="prod",
                cluster="cluster-a",
                namespaces=(),
            ),
        )
    )

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert calls == 1


async def test_gateway_default_rbac_requires_explicit_namespace_for_mutation() -> None:
    """Would fail if cluster-wide read semantics also widened mutating tools."""
    calls = 0

    async def change_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    spec = _spec("resource_change", ChangeInput, "change", RiskLevel.MEDIUM)
    gateway = ToolGateway(
        _registry(spec, change_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )

    result = await gateway.execute(
        ToolCall(
            id="call-cluster-wide-mutation",
            name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
            actor=_actor(),
            scope=Scope(
                organization_id="org-1",
                environment="prod",
                cluster="cluster-a",
                namespaces=(),
            ),
        )
    )

    assert isinstance(result, PolicyDenied)
    assert result.rule_id == "authorization.rbac_scope"
    assert calls == 0


async def test_gateway_default_rbac_rejects_malformed_empty_value_claims() -> None:
    calls = 0

    async def query_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    malformed_actor = Actor(
        id="viewer-malformed",
        organization_id="org-1",
        roles=frozenset({"viewer", "environment:", "cluster:", "namespace:"}),
    )
    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    gateway = ToolGateway(
        _registry(spec, query_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )

    result = await gateway.execute(
        ToolCall(
            id="call-malformed-claims",
            name="resource_query",
            arguments={"kind": "Pod"},
            actor=malformed_actor,
            scope=Scope(organization_id="org-1"),
        )
    )

    assert isinstance(result, PolicyDenied)
    assert result.rule_id == "authorization.rbac_scope"
    assert calls == 0


async def test_gateway_admin_scope_bypass_is_unchanged() -> None:
    calls = 0

    async def mutation_implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="admin authorized")

    admin = Actor(
        id="admin-1",
        organization_id="org-1",
        roles=frozenset({"admin"}),
    )
    spec = _spec("resource_change", ChangeInput, "change", RiskLevel.LOW)
    gateway = ToolGateway(
        _registry(spec, mutation_implementation),
        DefaultPolicyEngine(),
        RecordingAuditSink(),
    )

    result = await gateway.execute(
        ToolCall(
            id="call-admin",
            name="resource_change",
            arguments={"operation": "scale", "replicas": 4},
            actor=admin,
            scope=Scope(organization_id="org-1"),
        )
    )

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert calls == 1


async def test_gateway_executes_the_governance_stages_in_order() -> None:
    trace: list[str] = []

    class RecordingRegistry(ToolRegistry):
        def lookup(self, name: str):  # type: ignore[no-untyped-def]
            trace.append("lookup")
            return super().lookup(name)

    class ValidatedInput(BaseModel):
        value: int

        def model_post_init(self, __context: object, /) -> None:
            trace.append("validate")

    class RecordingAuthorizer(OrganizationAuthorizer):
        def authorize(self, actor, scope, spec):  # type: ignore[no-untyped-def]
            trace.append("authorize")
            return super().authorize(actor, scope, spec)

    class RecordingImpactCalculator(DefaultImpactCalculator):
        def calculate(  # type: ignore[no-untyped-def]
            self, spec, call, arguments, *, trusted_impact
        ):
            trace.append("impact")
            return ImpactAssessment(risk=RiskLevel.READ, target_count=1)

    class RecordingPolicy(DefaultPolicyEngine):
        def decide(self, context: PolicyContext):
            trace.append("policy")
            return super().decide(context)

    async def implementation(_: BaseModel) -> ToolResult:
        trace.append("invoke")
        return ToolResult.succeeded(summary="ok")

    registry = RecordingRegistry()
    registry.register(_spec("ordered", ValidatedInput, "read", RiskLevel.READ), implementation)
    gateway = ToolGateway(
        registry,
        RecordingPolicy(),
        RecordingAuditSink(trace),
        authorizer=RecordingAuthorizer(),
        impact_calculator=RecordingImpactCalculator(),
    )

    result = await gateway.execute(_call("ordered", {"value": 1}))

    assert isinstance(result, ToolResult)
    assert trace == ["lookup", "validate", "authorize", "impact", "policy", "invoke", "audit"]


async def test_langchain_tool_adapter_is_thin_and_returns_gateway_result() -> None:
    async def query_implementation(arguments: BaseModel) -> ToolResult:
        assert arguments == QueryInput(kind="Pod")
        return ToolResult.succeeded(summary="one pod")

    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    registry = _registry(spec, query_implementation)
    audit = RecordingAuditSink()
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)
    context = ToolAdapterContext(
        actor=_actor(),
        scope=Scope(
            organization_id="org-1",
            environment="prod",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )

    tools = build_tool_adapters(gateway, registry.specs(), context)
    result = await tools[0].ainvoke(
        {
            "type": "tool_call",
            "id": "langchain-call-7",
            "name": "resource_query",
            "args": {"kind": "Pod"},
        }
    )

    assert result.tool_call_id == "langchain-call-7"
    assert audit.events[-1].call.id == "langchain-call-7"
    content = json.loads(result.content)
    assert content["status"] == "success"
    assert content["summary"] == "one pod"


async def test_multi_cluster_tool_adapter_requires_selector_and_dispatches_selected_scope() -> None:
    """Would fail if multi-cluster tools disappeared or silently used the first scope."""
    received: list[ToolCall] = []
    registry = ToolRegistry()

    async def implementation(_: BaseModel, call: ToolCall) -> ToolResult:
        received.append(call)
        return ToolResult.succeeded(summary=f"selected {call.scope.cluster}")

    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    registry.register(spec, contextual_implementation=implementation)
    audit = RecordingAuditSink()
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)
    actor = _actor().model_copy(
        update={"roles": frozenset((*_actor().roles, "cluster:cluster-b"))}
    )
    context = ToolAdapterContext(
        actor=actor,
        target_scopes=(
            Scope(
                organization_id="org-1",
                environment="prod",
                cluster="cluster-a",
                namespaces=("payments",),
            ),
            Scope(
                organization_id="org-1",
                environment="prod",
                cluster="cluster-b",
                namespaces=("payments",),
            ),
        ),
    )

    tool = build_tool_adapters(gateway, registry.specs(), context)[0]
    schema = tool.args_schema.model_json_schema()
    result = await tool.ainvoke(
        {
            "type": "tool_call",
            "id": "langchain-call-cluster-b",
            "name": "resource_query",
            "args": {"cluster_id": "cluster-b", "kind": "Pod"},
        }
    )

    assert schema["required"] == ["kind", "tool_call_id", "cluster_id"]
    assert schema["properties"]["cluster_id"]["enum"] == ["cluster-a", "cluster-b"]
    assert received[0].scope.cluster == "cluster-b"
    assert received[0].arguments == {"kind": "Pod"}
    assert audit.events[-1].call.scope.cluster == "cluster-b"
    assert "selected cluster-b" in result.content


@pytest.mark.parametrize("arguments", [{"kind": "Pod"}, {"cluster_id": "cluster-c", "kind": "Pod"}])
async def test_multi_cluster_tool_adapter_rejects_missing_or_unauthorized_selector_before_gateway(
    arguments: dict[str, object],
) -> None:
    """Would fail if an invalid selector could reach ToolGateway or an implementation."""
    calls = 0

    async def implementation(_: BaseModel) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.succeeded(summary="unexpected")

    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    registry = _registry(spec, implementation)
    audit = RecordingAuditSink()
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)
    context = ToolAdapterContext(
        actor=_actor(),
        target_scopes=(
            Scope(
                organization_id="org-1",
                environment="prod",
                cluster="cluster-a",
                namespaces=("payments",),
            ),
            Scope(
                organization_id="org-1",
                environment="prod",
                cluster="cluster-b",
                namespaces=("payments",),
            ),
        ),
    )
    tool = build_tool_adapters(gateway, registry.specs(), context)[0]

    with pytest.raises(ValidationError):
        await tool.ainvoke(
            {
                "type": "tool_call",
                "id": "langchain-call-invalid-cluster",
                "name": "resource_query",
                "args": arguments,
            }
        )

    assert calls == 0
    assert audit.events == []


def test_single_cluster_tool_adapter_keeps_selector_free_schema() -> None:
    """Would fail if the multi-cluster selector became a single-cluster compatibility break."""

    async def implementation(_: BaseModel) -> ToolResult:
        return ToolResult.succeeded(summary="ok")

    spec = _spec("resource_query", QueryInput, "read", RiskLevel.READ)
    registry = _registry(spec, implementation)
    context = ToolAdapterContext(
        actor=_actor(),
        target_scopes=(
            Scope(
                organization_id="org-1",
                environment="prod",
                cluster="cluster-a",
                namespaces=("payments",),
            ),
        ),
    )

    tool = build_tool_adapters(
        ToolGateway(registry, DefaultPolicyEngine(), RecordingAuditSink()),
        registry.specs(),
        context,
    )[0]

    assert "cluster_id" not in tool.args_schema.model_json_schema()["properties"]


def test_tool_approval_and_audit_snapshots_are_deeply_immutable() -> None:
    raw_arguments = {"patch": {"spec": {"replicas": 4}}, "targets": ["api"]}
    raw_data = {"snapshot": {"replicas": 4}}
    call = ToolCall(
        id="call-immutable",
        name="resource_change",
        arguments=raw_arguments,
        actor=_actor(),
        scope=Scope(
            organization_id="org-1",
            environment="dev",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )
    decision = PolicyDecision(
        action=PolicyAction.APPROVAL,
        risk=RiskLevel.MEDIUM,
        rule_id="test.approval",
        reason="approval required",
    )
    approval = ApprovalRequest(id="approval:call-immutable", call=call, decision=decision)
    result = ToolResult.succeeded(summary="preview", data=raw_data)
    audit = AuditEvent(
        call=call,
        outcome="waiting_approval",
        decision=decision,
        result=approval,
    )

    raw_arguments["patch"]["spec"]["replicas"] = 99
    raw_arguments["targets"].append("worker")
    raw_data["snapshot"]["replicas"] = 99

    patch = call.arguments["patch"]
    assert isinstance(patch, Mapping)
    spec = patch["spec"]
    assert isinstance(spec, Mapping)
    assert spec["replicas"] == 4
    assert call.arguments["targets"] == ("api",)
    assert approval.call.arguments == call.arguments
    assert audit.call.arguments == call.arguments
    assert result.data["snapshot"]["replicas"] == 4

    with pytest.raises(TypeError):
        call.arguments["patch"] = {}
    with pytest.raises(TypeError):
        spec["replicas"] = 10

    assert ToolCall.model_validate_json(call.model_dump_json()) == call
    assert ApprovalRequest.model_validate_json(approval.model_dump_json()) == approval
    assert AuditEvent.model_validate_json(audit.model_dump_json()) == audit

    copied = call.model_copy(
        update={"arguments": {"patch": {"spec": {"replicas": 8}}}},
        deep=True,
    )
    with pytest.raises(TypeError):
        copied.arguments["patch"] = {}


def test_evidence_references_are_typed_immutable_and_json_serializable() -> None:
    captured_at = datetime(2026, 8, 1, tzinfo=UTC)
    raw_reference = {
        "uri": "evidence://prometheus/query-1",
        "source": "prometheus",
        "captured_at": captured_at,
        "content_sha256": "a" * 64,
        "redaction_version": "v1",
    }
    result = ToolResult.succeeded(
        summary="query complete",
        evidence_refs=(raw_reference,),
    )
    raw_reference["uri"] = "evidence://mutated"

    reference = result.evidence_refs[0]
    assert isinstance(reference, EvidenceRef)
    assert reference.uri == "evidence://prometheus/query-1"
    with pytest.raises(ValidationError, match="frozen"):
        reference.uri = "evidence://mutated-again"

    audit = AuditEvent(
        call=_call("resource_query", {"kind": "Pod"}),
        outcome="completed",
        result=result,
        attempts=1,
    )
    encoded = audit.model_dump_json()
    restored = AuditEvent.model_validate_json(encoded)

    assert "evidence://prometheus/query-1" in encoded
    assert restored == audit
    assert isinstance(restored.result, ToolResult)
    assert isinstance(restored.result.evidence_refs[0], EvidenceRef)


def test_tool_result_rejects_arbitrary_evidence_reference_objects() -> None:
    with pytest.raises(ValidationError):
        ToolResult.succeeded(
            summary="invalid evidence",
            evidence_refs=(object(),),
        )
