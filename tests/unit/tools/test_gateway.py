from collections.abc import Awaitable, Callable

from pydantic import BaseModel

from tianji_ops_agent.agent.tool_adapters import ToolAdapterContext, build_tool_adapters
from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    AuditEvent,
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
    return Actor(id="operator-1", organization_id=organization_id, roles=frozenset({"operator"}))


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
        scope=Scope(organization_id="org-1", environment=environment, cluster="cluster-a"),
    )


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
) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(spec, implementation)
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
        _registry(spec, shell_implementation),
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
        def authorize(self, actor, scope):  # type: ignore[no-untyped-def]
            trace.append("authorize")
            return super().authorize(actor, scope)

    class RecordingImpactCalculator(DefaultImpactCalculator):
        def calculate(self, spec, call, arguments):  # type: ignore[no-untyped-def]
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
    gateway = ToolGateway(registry, DefaultPolicyEngine(), RecordingAuditSink())
    context = ToolAdapterContext(
        actor=_actor(),
        scope=Scope(organization_id="org-1", environment="prod", cluster="cluster-a"),
    )

    tools = build_tool_adapters(gateway, registry.specs(), context)
    result = await tools[0].ainvoke({"kind": "Pod"})

    assert result["status"] == "success"
    assert result["summary"] == "one pod"
