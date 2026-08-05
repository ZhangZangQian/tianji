from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from pydantic import ValidationError

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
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
from tianji_ops_agent.executor.client import KubernetesRequestHandler
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult, ExecutorHello
from tianji_ops_agent.executor.sandbox import ShellExecutionOutput, ShellSandbox
from tianji_ops_agent.tools.builtins import (
    BuiltInToolSet,
    ShellClassification,
    ShellRunInput,
)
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

    async def execute(
        self,
        cluster_id: str,
        call: ToolCall,
        *,
        locale: str = "en-US",
    ) -> ToolResult:
        del locale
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


class ContractShellFacade:
    def __init__(self) -> None:
        self.jobs: list[object] = []
        self.output_budgets: list[int] = []

    async def create_config_map(self, namespace: str, config_map: object) -> None:
        return None

    async def create_job(self, namespace: str, job: object) -> None:
        self.jobs.append(job)

    async def wait_for_job(
        self,
        namespace: str,
        name: str,
        *,
        timeout_seconds: int,
        max_output_bytes: int,
    ) -> ShellExecutionOutput:
        self.output_budgets.append(max_output_bytes)
        return ShellExecutionOutput(exit_code=0, stdout="one pod", stderr="")

    async def delete_config_map(self, namespace: str, name: str) -> None:
        return None

    async def delete_job(self, namespace: str, name: str) -> None:
        return None


class HandlerTransport:
    def __init__(self, handler: KubernetesRequestHandler) -> None:
        self.handler = handler
        self.requests: list[ExecuteRequest] = []

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        self.requests.append(request)
        return await self.handler.handle(request)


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


def _assert_exception_chain_omits_marker(error: ValidationError, marker: str) -> None:
    pending: list[BaseException] = [error]
    visited: set[int] = set()
    while pending:
        current = pending.pop()
        identity = id(current)
        if identity in visited:
            continue
        visited.add(identity)
        assert marker not in str(current)
        assert marker not in repr(current)
        if isinstance(current, ValidationError):
            assert marker not in repr(current.errors())
            assert marker not in current.json()
        for argument in current.args:
            assert marker not in str(argument)
            assert marker not in repr(argument)
        if current.__context__ is not None:
            pending.append(current.__context__)
        if current.__cause__ is not None:
            pending.append(current.__cause__)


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
            {
                "namespace": "payments",
                "command": ["kubectl", "get", "pods"],
                "classification": "read_only",
            },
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
            {
                "namespace": "payments",
                "command": ["kubectl", "delete", "pod", "api"],
                "classification": "read_only",
            },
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
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": ["custom-tool", "inspect"],
                "classification": "read_only",
            },
        )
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
        {
            "namespace": "payments",
            "command": ["kubectl", "get", "pods"],
            "classification": "read_only",
        },
    )

    result = await gateway.execute(call)

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert len(cluster.calls) == 1
    cluster_id, routed = cluster.calls[0]
    assert cluster_id == "cluster-a"
    assert routed.id == call.id
    assert routed.arguments["command"] == ("kubectl", "get", "pods")
    assert routed.arguments["namespace"] == "payments"
    assert routed.arguments["classification"] == "read_only"


async def test_real_cluster_gateway_round_trips_canonical_shell_argv_to_executor() -> None:
    """Would fail if frozen ToolCall tuples were not thawed for the JSON wire protocol."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    shell_facade = ContractShellFacade()
    handler = KubernetesRequestHandler(
        cast(Any, object()),
        shell_sandbox=ShellSandbox(
            shell_facade,
            image="registry.example/ops-shell@sha256:" + "a" * 64,
            max_output_bytes=128,
        ),
        clock=lambda: now,
    )
    transport = HandlerTransport(handler)
    cluster_gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a", "executor-1"),
        ),
        clock=lambda: now,
    )
    cluster_gateway.connect(
        ExecutorHello(
            protocol_version="1",
            organization_id="org-1",
            cluster_id="cluster-a",
            executor_id="executor-1",
            started_at=now,
        ),
        bearer_token="token-a",
        transport=transport,
    )
    builtins, catalog, _, prometheus, loki, changes = _tool_set()
    builtins = BuiltInToolSet(
        capability_catalog=catalog,
        cluster_gateway=cluster_gateway,
        prometheus=prometheus,
        loki=loki,
        change_evidence=changes,
        shell_classifier=FakeClassifier(ShellClassification.READ_ONLY),
    )
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": ["kubectl", "get", "pods"],
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert transport.requests[0].arguments["command"] == ("kubectl", "get", "pods")
    assert shell_facade.jobs[0].spec.template.spec.containers[0].command == [
        "kubectl",
        "get",
        "pods",
    ]
    assert shell_facade.output_budgets == [128]


@pytest.mark.parametrize(
    "arguments",
    [
        {
            "namespace": "payments",
            "command": ["curl", "-u", "operator:super-secret", "https://example"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": [
                "curl",
                "-H",
                "Authorization: Bearer super-secret",
                "https://example",
            ],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["env", "TOKEN=super-secret", "kubectl", "get", "pods"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["env", "PASSWORD=super-secret", "kubectl", "get", "pods"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["kubectl", "--kubeconfig=/tmp/admin.conf", "get", "pods"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["curl", "--oauth2-bearer", "super-secret", "https://example"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["env", "AWS_SECRET_ACCESS_KEY=super-secret", "tool"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["env", "AWS_SESSION_TOKEN=super-secret", "tool"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["env", "PGPASSWORD=super-secret", "psql"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["env", "KUBECONFIG=/tmp/admin.conf", "kubectl", "get", "pods"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["cat", "/var/run/secrets/kubernetes.io/serviceaccount/token"],
            "classification": "read_only",
        },
        {
            "namespace": "payments",
            "command": ["sh", "/tianji/script/script"],
            "classification": "read_only",
            "script": "#!/bin/sh\nAuthorization: Bearer super-secret\n",
            "script_sha256": hashlib.sha256(
                b"#!/bin/sh\nAuthorization: Bearer super-secret\n"
            ).hexdigest(),
        },
        {
            "namespace": "payments",
            "command": ["sh", "/tianji/script/script"],
            "classification": "read_only",
            "script": "apiVersion: v1\nclusters:\n- cluster:\n    server: https://example\n",
            "script_sha256": hashlib.sha256(
                b"apiVersion: v1\nclusters:\n- cluster:\n    server: https://example\n"
            ).hexdigest(),
        },
    ],
)
async def test_shell_credentials_are_rejected_before_audit_or_cluster_transport(
    arguments: dict[str, object],
) -> None:
    """Would fail if credential material survived validation into audit or transport."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    audit = MemoryAuditSink()
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)

    result = await gateway.execute(_call("shell_run", arguments))

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert cluster.calls == []
    assert len(audit.events) == 1
    assert audit.events[0].call.arguments == {}  # type: ignore[attr-defined]
    serialized = audit.events[0].model_dump_json()  # type: ignore[attr-defined]
    assert "super-secret" not in serialized


@pytest.mark.parametrize(
    "arguments",
    [
        {
            "namespace": "payments",
            "command": ["sh", "/tianji/script/script"],
            "classification": "read_only",
            "script": "x" * 32_769,
            "script_sha256": hashlib.sha256(b"x" * 32_769).hexdigest(),
        },
        {
            "namespace": "payments",
            "command": ["sh", "/tianji/script/script"],
            "classification": "read_only",
            "script": "echo safe",
            "script_sha256": "0" * 64,
        },
    ],
)
async def test_agent_visible_shell_schema_rejects_oversized_or_changed_scripts(
    arguments: dict[str, object],
) -> None:
    """Would fail if invalid scripts crossed ToolGateway and reached the Executor."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(_call("shell_run", arguments))

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert cluster.calls == []


async def test_benign_id_u_reaches_policy_without_credential_false_positive() -> None:
    """Would fail if generic `-u` handling blocked a standard read-only diagnostic."""
    builtins, _, cluster, *_ = _tool_set(classifier=ShellClassification.READ_ONLY)
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": ["id", "-u"],
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert len(cluster.calls) == 1


@pytest.mark.parametrize(
    "command",
    [
        ["sh", "-lc", "curl -uoperator:super-secret https://example"],
        ["bash", "-c", "curl --user operator:super-secret https://example"],
        ["dash", "-c", "curl -H 'Authorization: Bearer super-secret' https://example"],
        ["ash", "-c", "curl --oauth2-bearer=super-secret https://example"],
        ["bash", "--norc", "-c", "curl -uoperator:super-secret https://example"],
        ["bash", "-O", "extglob", "-c", "curl -uoperator:super-secret https://example"],
        ["bash", "+O", "extglob", "-c", "curl --user operator:super-secret https://example"],
        ["bash", "-o", "pipefail", "-c", "curl -uoperator:super-secret https://example"],
        [
            "bash",
            "--rcfile",
            "/dev/null",
            "-c",
            "curl -uoperator:super-secret https://example",
        ],
        ["bash", "-xO", "extglob", "-c", "curl -uoperator:super-secret https://example"],
        ["sh", "-O", "extglob", "-c", "curl -uoperator:super-secret https://example"],
        [
            "env",
            "TOKENIZER=enabled",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ],
        [
            "env",
            "-uTOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ],
        [
            "env",
            "-u",
            "TOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ],
        [
            "env",
            "--unset",
            "TOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ],
        [
            "env",
            "--unset=TOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ],
        ["sh", "-c", "true&&AWS_SECRET_ACCESS_KEY=super-secret tool"],
        ["sh", "-c", "false||AWS_SESSION_TOKEN=super-secret tool"],
        ["sh", "-c", "printf ok|PGPASSWORD=super-secret psql"],
        ["sh", "-c", "true\nKUBECONFIG=/tmp/admin.conf kubectl get pods"],
        ["sh", "-c", "(DEPLOY_TOKEN=super-secret tool)"],
        ["sh", "-c", "true;DEPLOY_PASSWORD=super-secret tool"],
        ["sh", "-c", "true&&export 'AWS_SECRET_ACCESS_KEY=super-secret'; tool"],
        ["sh", "-lc", "curl 'unterminated"],
    ],
)
async def test_agent_schema_rejects_credentials_inside_shell_interpreter_commands(
    command: list[str],
) -> None:
    """Would fail if Agent validation let a `-c` command bypass shared shell checks."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    audit = MemoryAuditSink()
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": command,
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert cluster.calls == []
    assert audit.events[0].call.arguments == {}  # type: ignore[attr-defined]
    assert "super-secret" not in audit.events[0].model_dump_json()  # type: ignore[attr-defined]


async def test_benign_interpreter_id_u_reaches_policy() -> None:
    """Would fail if recursive shell validation reintroduced the `id -u` false positive."""
    builtins, _, cluster, *_ = _tool_set(classifier=ShellClassification.READ_ONLY)
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": ["bash", "--norc", "-O", "extglob", "-c", "id -u"],
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert len(cluster.calls) == 1


@pytest.mark.parametrize(
    "command",
    [
        ["bash", "--unknown-option", "-c", "id -u"],
        ["bash", "--rcfile", "-c", "id -u"],
        ["bash", "-Oc", "id -u"],
    ],
)
async def test_agent_schema_fails_closed_for_ambiguous_interpreter_options(
    command: list[str],
) -> None:
    """Would fail if ambiguous shell options could desynchronize Agent parsing."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": command,
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert cluster.calls == []


@pytest.mark.parametrize(
    "command",
    [
        ["env", "-S", "/bin/bash --norc -c 'id -u'"],
        ["env", "--split-string", "/bin/bash --norc -c 'id -u'"],
        ["env", "--split-string=/bin/bash --norc -c 'id -u'"],
        ["env", "--unknown-option", "/bin/bash", "-c", "id -u"],
        ["env", "-u", "-c", "/bin/bash", "-c", "id -u"],
    ],
)
async def test_agent_schema_fails_closed_for_split_or_ambiguous_env_options(
    command: list[str],
) -> None:
    """Would fail if env option parsing could hide or shift a nested shell command."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": command,
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert cluster.calls == []


async def test_agent_schema_rejects_nested_env_credential_bypass() -> None:
    """Would fail if repeated env prefixes hid credential-bearing shell command mode."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    audit = MemoryAuditSink()
    gateway = ToolGateway(registry, DefaultPolicyEngine(), audit)

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": [
                    "env",
                    "-i",
                    "env",
                    "-uTOKENIZER",
                    "/bin/bash",
                    "-c",
                    "curl -uVALUE https://example",
                ],
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert cluster.calls == []
    assert audit.events[0].call.arguments == {}  # type: ignore[attr-defined]
    assert "curl -uVALUE" not in result.model_dump_json()
    assert "curl -uVALUE" not in audit.events[0].model_dump_json()  # type: ignore[attr-defined]


async def test_benign_nested_env_id_u_reaches_policy() -> None:
    """Would fail if nested env hardening rejected safe TOKENIZER/id diagnostics."""
    builtins, _, cluster, *_ = _tool_set(classifier=ShellClassification.READ_ONLY)
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": ["env", "-i", "env", "-uTOKENIZER", "id", "-u"],
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.status == "success"
    assert len(cluster.calls) == 1


async def test_agent_schema_rejects_excessive_nested_env_depth() -> None:
    """Would fail if Agent validation allowed unbounded env-wrapper resolution."""
    builtins, _, cluster, *_ = _tool_set()
    registry = ToolRegistry()
    builtins.register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())

    result = await gateway.execute(
        _call(
            "shell_run",
            {
                "namespace": "payments",
                "command": ["env"] * 64 + ["id", "-u"],
                "classification": "read_only",
            },
        )
    )

    assert isinstance(result, ToolResult)
    assert result.error_code == "invalid_arguments"
    assert cluster.calls == []


@pytest.mark.parametrize("entry_point", ["constructor", "model_validate", "model_validate_json"])
@pytest.mark.parametrize("payload_kind", ["command", "script"])
def test_shell_input_raw_validation_errors_never_expose_rejected_payload(
    entry_point: str,
    payload_kind: str,
) -> None:
    """Would fail if Agent schema errors serialized rejected command or script input."""
    marker = f"UNIQUE_AGENT_{entry_point}_{payload_kind}_SECRET_MARKER"
    values: dict[str, object] = {
        "namespace": "payments",
        "classification": "read_only",
        "command": ("id", "-u"),
    }
    if payload_kind == "command":
        values["command"] = (
            "env",
            "-i",
            "env",
            "-uTOKENIZER",
            "/bin/bash",
            "-c",
            f"curl -u{marker} https://example",
        )
    else:
        script = f"#!/bin/sh\npassword={marker}\n"
        values.update(
            command=("sh", "/tianji/script/script"),
            script=script,
            script_sha256=hashlib.sha256(script.encode()).hexdigest(),
        )

    with pytest.raises(ValidationError, match="prohibited") as error:
        if entry_point == "constructor":
            ShellRunInput(**values)
        elif entry_point == "model_validate":
            ShellRunInput.model_validate(values)
        else:
            ShellRunInput.model_validate_json(json.dumps(values))

    _assert_exception_chain_omits_marker(error.value, marker)


def test_shell_input_malformed_json_error_never_exposes_rejected_payload() -> None:
    """Would fail if Agent JSON parsing errors retained a rejected shell envelope."""
    marker = "UNIQUE_AGENT_MALFORMED_JSON_SECRET_MARKER"
    malformed = (
        f'{{"namespace":"payments","classification":"read_only","command":["curl","-u{marker}"]'
    )

    with pytest.raises(ValidationError) as error:
        ShellRunInput.model_validate_json(malformed)

    _assert_exception_chain_omits_marker(error.value, marker)


async def test_shell_requires_explicit_namespace_even_when_scope_has_choices() -> None:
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
    assert result.error_code == "invalid_arguments"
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
        {
            "namespace": "payments",
            "command": ["kubectl", "delete", "pod", "api"],
            "classification": "read_only",
        },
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
