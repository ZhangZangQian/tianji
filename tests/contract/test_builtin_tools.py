from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import yaml

from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    ImpactAssessment,
    PolicyDenied,
    RiskLevel,
    Scope,
    ToolCall,
    ToolResult,
)
from tianji_ops_agent.tools.builtins import BuiltInToolSet, ShellClassification
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.policy import DefaultPolicyEngine
from tianji_ops_agent.tools.registry import ToolRegistry


class FakeCatalog:
    def __init__(self) -> None:
        self.calls: list[tuple[Actor, Scope]] = []

    async def discover(self, *, actor: Actor, scope: Scope) -> ToolResult:
        self.calls.append((actor, scope))
        return ToolResult.succeeded(summary="capabilities", data={"clusters": ["cluster-a"]})


class FakeClusterGateway:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ToolCall]] = []

    async def execute(self, cluster_id: str, call: ToolCall) -> ToolResult:
        self.calls.append((cluster_id, call))
        return ToolResult.succeeded(summary=f"cluster:{call.name}")


class FakeTelemetryAdapter:
    def __init__(self, source: str) -> None:
        self.source = source
        self.calls: list[dict[str, str]] = []

    async def query(self, *, expression: str, start: str, end: str) -> ToolResult:
        self.calls.append({"expression": expression, "start": start, "end": end})
        return ToolResult.succeeded(summary=self.source)


class FakeChangeEvidence:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def search(self, **arguments: object) -> ToolResult:
        self.calls.append(arguments)
        return ToolResult.succeeded(summary="changes")


class FakeClassifier:
    def __init__(self, classification: ShellClassification) -> None:
        self.classification = classification

    def classify(
        self, *, command: tuple[str, ...], script_sha256: str | None
    ) -> ShellClassification:
        return self.classification


class MemoryAuditSink:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def append(self, event: object) -> None:
        self.events.append(event)


def _tool_set(
    *,
    classifier: ShellClassification = ShellClassification.READ_ONLY,
) -> tuple[
    BuiltInToolSet,
    FakeCatalog,
    FakeClusterGateway,
    FakeTelemetryAdapter,
    FakeTelemetryAdapter,
    FakeChangeEvidence,
]:
    catalog = FakeCatalog()
    cluster = FakeClusterGateway()
    prometheus = FakeTelemetryAdapter("prometheus")
    loki = FakeTelemetryAdapter("loki")
    changes = FakeChangeEvidence()
    builtins = BuiltInToolSet(
        capability_catalog=catalog,
        cluster_gateway=cluster,
        prometheus=prometheus,
        loki=loki,
        change_evidence=changes,
        shell_classifier=FakeClassifier(classifier),
    )
    return builtins, catalog, cluster, prometheus, loki, changes


def _call(name: str, arguments: Mapping[str, object]) -> ToolCall:
    return ToolCall(
        id=f"call-{name}",
        name=name,
        arguments=arguments,
        actor=Actor(
            id="operator-1",
            organization_id="org-1",
            roles=frozenset(
                {
                    "operator",
                    "environment:staging",
                    "cluster:cluster-a",
                    "namespace:payments",
                }
            ),
        ),
        scope=Scope(
            organization_id="org-1",
            environment="staging",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )


def test_builtin_tool_names_are_stable() -> None:
    """Would fail if the general Agent contract gained ad-hoc scenario-specific tools."""
    builtins, *_ = _tool_set()

    assert builtins.names() == {
        "discover",
        "resource_query",
        "telemetry_query",
        "change_query",
        "resource_change",
        "shell_run",
    }


async def test_builtin_registration_routes_thinly_to_the_correct_dependencies() -> None:
    """Would fail if a built-in bypassed its adapter or rebuilt provider logic itself."""
    builtins, catalog, cluster, prometheus, loki, changes = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)

    calls = (
        _call("discover", {}),
        _call("resource_query", {"operation": "get", "kind": "Pod", "name": "api"}),
        _call(
            "telemetry_query",
            {"source": "prometheus", "expression": "up", "start": "0", "end": "1"},
        ),
        _call(
            "telemetry_query",
            {"source": "loki", "expression": '{job="api"}', "start": "0", "end": "1"},
        ),
        _call(
            "change_query",
            {"workload": "api", "start": "2026-08-01T00:00:00Z", "end": "2026-08-01T01:00:00Z"},
        ),
        _call(
            "resource_change",
            {"operation": "scale", "kind": "Deployment", "name": "api", "replicas": 4},
        ),
        _call(
            "shell_run",
            {"command": ["kubectl", "get", "pods"], "classification": "read_only"},
        ),
    )
    for call in calls:
        registered = registry.lookup(call.name)
        assert registered is not None
        validated = registered.spec.input_model.model_validate(call.arguments)
        assert registered.contextual_implementation is not None
        await registered.contextual_implementation(validated, call)

    assert len(catalog.calls) == 1
    assert [item[1].name for item in cluster.calls] == [
        "resource_query",
        "resource_change",
        "shell_run",
    ]
    assert prometheus.calls == [{"expression": "up", "start": "0", "end": "1"}]
    assert loki.calls == [{"expression": '{job="api"}', "start": "0", "end": "1"}]
    assert changes.calls == [
        {
            "cluster": "cluster-a",
            "workload": "api",
            "start": "2026-08-01T00:00:00Z",
            "end": "2026-08-01T01:00:00Z",
        }
    ]


async def test_shell_trusted_mutation_cannot_be_lowered_by_model_classification() -> None:
    """Would fail if the model could label a mutating command read-only and skip approval."""
    builtins, _, cluster, *_ = _tool_set(classifier=ShellClassification.MUTATION)
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "shell_run",
            {"command": ["kubectl", "delete", "pod", "api"], "classification": "read_only"},
        )
    )

    assert isinstance(result, ApprovalRequest)
    assert result.decision.risk is RiskLevel.MEDIUM
    assert cluster.calls == []


async def test_unclassified_shell_is_denied_before_cluster_dispatch() -> None:
    """Would fail if a command absent from administrator policy defaulted to executable."""
    builtins, _, cluster, *_ = _tool_set(classifier=ShellClassification.UNKNOWN)
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call("shell_run", {"command": ["custom-tool", "inspect"], "classification": "read_only"})
    )

    assert isinstance(result, PolicyDenied)
    assert result.risk is RiskLevel.UNKNOWN
    assert cluster.calls == []


async def test_trusted_read_only_shell_can_route_through_tool_and_cluster_gateways() -> None:
    """Would fail if safe shell calls bypassed governance or could not reach the Executor."""
    builtins, _, cluster, *_ = _tool_set(classifier=ShellClassification.READ_ONLY)
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())
    call = _call(
        "shell_run",
        {"command": ["kubectl", "get", "pods"], "classification": "read_only"},
    )

    result = await gateway.execute(call)

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert len(cluster.calls) == 1
    cluster_id, routed = cluster.calls[0]
    assert cluster_id == "cluster-a"
    assert routed.id == call.id
    assert routed.arguments == {
        "command": ("kubectl", "get", "pods"),
        "namespace": "payments",
        "classification": "read_only",
    }


async def test_shell_requires_explicit_namespace_when_scope_has_multiple_choices() -> None:
    """Would fail if the Executor guessed a target namespace for a shell process."""
    builtins, _, cluster, *_ = _tool_set(classifier=ShellClassification.READ_ONLY)
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())
    call = ToolCall(
        id="call-shell-multi-namespace",
        name="shell_run",
        arguments={"command": ["kubectl", "get", "pods"], "classification": "read_only"},
        scope=Scope(
            organization_id="org-1",
            environment="staging",
            cluster="cluster-a",
            namespaces=("payments", "platform"),
        ),
        actor=Actor(
            id="operator-1",
            organization_id="org-1",
            roles=frozenset(
                {
                    "operator",
                    "environment:staging",
                    "cluster:cluster-a",
                    "namespace:payments",
                    "namespace:platform",
                }
            ),
        ),
    )

    result = await gateway.execute(call)

    assert isinstance(result, ToolResult)
    assert result.error_code == "tool_namespace_scope_required"
    assert cluster.calls == []


async def test_single_resource_change_with_verified_preview_can_follow_low_risk_policy() -> None:
    """Would fail if every structured staging change was hard-coded to require approval."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())
    call = _call(
        "resource_change",
        {
            "phase": "apply",
            "operation": "scale",
            "kind": "Deployment",
            "namespace": "payments",
            "name": "api",
            "replicas": 4,
            "dry_run_result_hash": "a" * 64,
        },
    )

    result = await gateway.execute(call)

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert len(cluster.calls) == 1


async def test_resource_change_apply_without_preview_evidence_is_denied() -> None:
    """Would fail if an apply could bypass the mandatory preview/diff evidence seam."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "resource_change",
            {
                "phase": "apply",
                "operation": "scale",
                "kind": "Deployment",
                "namespace": "payments",
                "name": "api",
                "replicas": 4,
            },
        )
    )

    assert isinstance(result, PolicyDenied)
    assert result.risk is RiskLevel.UNKNOWN
    assert cluster.calls == []


def test_builtin_input_schemas_are_strict_and_shell_rejects_string_commands() -> None:
    """Would fail if Agent-visible schemas silently accepted undeclared or raw command fields."""
    builtins, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)

    for spec in registry.specs():
        assert spec.input_model.model_config.get("extra") == "forbid"

    shell_spec = registry.lookup("shell_run")
    assert shell_spec is not None
    invalid = shell_spec.spec.input_model.model_validate_json
    try:
        invalid('{"command":"kubectl get pods","classification":"read_only"}')
    except ValueError:
        pass
    else:
        raise AssertionError("shell command string was accepted")


def test_shell_impact_analyzer_uses_only_trusted_classifier_output() -> None:
    """Would fail if trusted impact were copied from the model's classification field."""
    builtins, *_ = _tool_set(classifier=ShellClassification.MUTATION)
    registry = ToolRegistry()
    builtins.register(registry)
    registered = registry.lookup("shell_run")
    assert registered is not None
    assert registered.impact_analyzer is not None
    call = _call(
        "shell_run",
        {"command": ["kubectl", "delete", "pod", "api"], "classification": "read_only"},
    )
    validated = registered.spec.input_model.model_validate(call.arguments)

    impact = registered.impact_analyzer(
        registered.spec,
        call,
        validated.model_dump(mode="json"),
    )

    assert impact == ImpactAssessment(
        risk=RiskLevel.MEDIUM,
        target_count=1,
        reasons=("administrator classified shell command as mutation-capable",),
    )


def test_sandbox_network_policy_defaults_to_deny_and_allows_only_scoped_dns() -> None:
    """Would fail if the shipped sandbox policy permitted arbitrary namespace or IP egress."""
    path = Path("deploy/executor/sandbox-network-policy.yaml")
    documents = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))

    assert len(documents) == 2
    default_deny, dns = documents
    assert default_deny["spec"]["policyTypes"] == ["Egress"]
    assert default_deny["spec"]["egress"] == []
    assert default_deny["spec"]["podSelector"]["matchLabels"] == {
        "app.kubernetes.io/name": "tianji-shell-sandbox"
    }
    rules = dns["spec"]["egress"]
    assert rules == [
        {
            "to": [
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
                    },
                    "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                }
            ],
            "ports": [
                {"protocol": "UDP", "port": 53},
                {"protocol": "TCP", "port": 53},
            ],
        }
    ]
