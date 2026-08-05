from __future__ import annotations

import ast
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.domain.models import Actor, Scope, ToolCall
from tianji_ops_agent.executor.client import KubernetesRequestHandler
from tianji_ops_agent.executor.kubernetes import KubernetesExecutor, ResourceDescriptor
from tianji_ops_agent.executor.protocol import (
    ExecuteRequest,
    ExecuteResult,
    ExecutorAuthorization,
    ExecutorHello,
)


class ContractFacade:
    def __init__(self) -> None:
        self.resource = ResourceDescriptor(
            api_version="apps/v1",
            kind="Deployment",
            plural="deployments",
            namespaced=True,
        )
        self.current: Mapping[str, object] = {
            "metadata": {
                "name": "api",
                "namespace": "payments",
                "resourceVersion": "42",
            },
            "spec": {"replicas": 3},
        }
        self.patch_calls = 0

    async def discover(self) -> tuple[ResourceDescriptor, ...]:
        return (self.resource,)

    async def resolve(self, kind: str, *, api_version: str | None = None) -> ResourceDescriptor:
        return self.resource

    async def get(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
    ) -> Mapping[str, object]:
        return self.current

    async def list(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        label_selector: str | None,
        field_selector: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]:
        return (self.current,)

    async def events_for(
        self,
        *,
        namespace: str,
        kind: str | None,
        name: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]:
        return ()

    async def patch(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
        patch: Mapping[str, object],
        dry_run: bool,
        subresource: str | None,
    ) -> Mapping[str, object]:
        self.patch_calls += 1
        return {**self.current, "spec": {"replicas": 4}}

    async def delete(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
        expected_resource_version: str,
        dry_run: bool,
    ) -> Mapping[str, object]:
        return {"status": "Success"}


class HandlerTransport:
    def __init__(self, handler: KubernetesRequestHandler) -> None:
        self._handler = handler
        self.requests: list[ExecuteRequest] = []

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        self.requests.append(request)
        return await self._handler.handle(request)


def _authorization() -> ExecutorAuthorization:
    return ExecutorAuthorization(
        organization_id="org-1",
        actor_id="operator-1",
        environment="staging",
        namespaces=("payments",),
        roles=("operator",),
    )


async def test_request_handler_dispatches_query_and_preserves_wire_correlation() -> None:
    """Would fail if the Executor protocol stopped dispatching resource_query safely."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    facade = ContractFacade()
    handler = KubernetesRequestHandler(
        KubernetesExecutor(facade, clock=lambda: now),
        clock=lambda: now,
    )
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-1",
        cluster_id="cluster-a",
        organization_id="org-1",
        tool="resource_query",
        arguments={
            "operation": "get",
            "kind": "Deployment",
            "namespace": "payments",
            "name": "api",
        },
        deadline=now + timedelta(minutes=1),
        idempotency_key="call-1",
        operation_kind="read",
        authorized_scope=_authorization(),
        locale="en-US",
    )

    envelope = await handler.handle(request)

    assert envelope.call_id == "call-1"
    assert envelope.protocol_version == "1"
    assert envelope.result.status == "success"
    assert envelope.result.data["resource"]["metadata"]["name"] == "api"


async def test_request_handler_dispatches_preview_then_apply_with_required_claims() -> None:
    """Would fail if wire claims were dropped before governed mutation execution."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    facade = ContractFacade()
    handler = KubernetesRequestHandler(
        KubernetesExecutor(facade, clock=lambda: now),
        clock=lambda: now,
    )
    common = {
        "operation": "scale",
        "kind": "Deployment",
        "namespace": "payments",
        "name": "api",
        "replicas": 4,
        "expected_resource_version": "42",
    }
    preview_request = ExecuteRequest(
        protocol_version="1",
        call_id="call-preview",
        cluster_id="cluster-a",
        organization_id="org-1",
        tool="resource_change",
        arguments={"phase": "preview", **common},
        deadline=now + timedelta(minutes=1),
        idempotency_key="run-1:change",
        operation_kind="mutation",
        authorized_scope=_authorization(),
        locale="en-US",
    )
    preview = await handler.handle(preview_request)
    apply_request = ExecuteRequest(
        protocol_version="1",
        call_id="call-apply",
        cluster_id="cluster-a",
        organization_id="org-1",
        tool="resource_change",
        arguments={
            "phase": "apply",
            **common,
            "dry_run_result_hash": preview.result.data["dry_run_result_hash"],
        },
        deadline=now + timedelta(minutes=1),
        idempotency_key="run-1:change",
        operation_kind="mutation",
        authorized_scope=_authorization(),
        locale="en-US",
    )

    applied = await handler.handle(apply_request)

    assert preview.result.status == "success"
    assert applied.result.status == "success"
    assert facade.patch_calls == 3


async def test_gateway_preview_then_apply_uses_phase_aware_idempotency_and_replays_apply() -> None:
    """Would fail if preview/apply shared one replay fingerprint or duplicate apply re-executed."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    facade = ContractFacade()
    handler = KubernetesRequestHandler(
        KubernetesExecutor(facade, clock=lambda: now),
        clock=lambda: now,
    )
    transport = HandlerTransport(handler)
    gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a", "executor-1"),
        ),
        clock=lambda: now,
    )
    gateway.connect(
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
    common = {
        "operation": "scale",
        "kind": "Deployment",
        "namespace": "payments",
        "name": "api",
        "replicas": 4,
        "expected_resource_version": "42",
        "idempotency_key": "run-1:scale-api",
    }
    preview_call = _tool_call("call-preview", {"phase": "preview", **common})

    preview = await gateway.execute("cluster-a", preview_call)
    apply_call = _tool_call(
        "call-apply",
        {
            "phase": "apply",
            **common,
            "dry_run_result_hash": preview.data["dry_run_result_hash"],
        },
    )
    applied = await gateway.execute("cluster-a", apply_call)
    duplicate = await gateway.execute("cluster-a", apply_call)
    conflicting = await gateway.execute(
        "cluster-a",
        _tool_call(
            "call-apply-conflict",
            {
                "phase": "apply",
                **common,
                "dry_run_result_hash": "0" * 64,
            },
        ),
    )

    assert preview.status == "success"
    assert applied.status == "success"
    assert duplicate == applied
    assert conflicting.error_code == "idempotency_key_conflict"
    assert conflicting.retryable is False
    assert [request.idempotency_key for request in transport.requests] == [
        "run-1:scale-api:preview",
        "run-1:scale-api:apply",
    ]
    assert facade.patch_calls == 3


async def test_gateway_localizes_unavailable_connection_summary() -> None:
    """Would fail if the zh-CN locale did not translate gateway failure summaries."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    gateway = ClusterGateway(token_bindings=(), clock=lambda: now)

    result = await gateway.execute(
        "cluster-a",
        _tool_call("call-localized", {"operation": "scale", "kind": "Deployment", "name": "api"}),
        locale="zh-CN",
    )

    assert result.status == "failed"
    assert result.error_code == "executor_unavailable"
    assert "没有可用的已认证 Executor 连接" in result.summary


async def test_request_handler_rejects_unknown_tool_and_expired_request() -> None:
    """Would fail if Executor dispatch accepted arbitrary tools or stale authorization."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    handler = KubernetesRequestHandler(
        KubernetesExecutor(ContractFacade(), clock=lambda: now),
        clock=lambda: now,
    )
    unknown = ExecuteRequest(
        protocol_version="1",
        call_id="call-unknown",
        cluster_id="cluster-a",
        tool="database_admin",
        arguments={},
        deadline=now + timedelta(minutes=1),
        operation_kind="read",
        locale="en-US",
    )
    expired = unknown.model_copy(
        update={
            "call_id": "call-expired",
            "tool": "resource_query",
            "deadline": now - timedelta(seconds=1),
        }
    )

    unknown_result = await handler.handle(unknown)
    expired_result = await handler.handle(expired)

    assert unknown_result.result.error_code == "unsupported_executor_tool"
    assert expired_result.result.error_code == "deadline_expired"


def test_control_plane_never_loads_kubernetes_credentials() -> None:
    """Would fail if control-plane code began loading kubeconfig or in-cluster credentials."""
    package_root = Path(__file__).parents[2] / "src" / "tianji_ops_agent"
    forbidden = {"load_kube_config", "load_incluster_config", "load_config"}
    violations: list[str] = []
    executor_loaders: list[str] = []

    for path in package_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _called_name(node.func)
            if name not in forbidden:
                continue
            relative = path.relative_to(package_root).as_posix()
            if relative.startswith("executor/"):
                executor_loaders.append(f"{relative}:{node.lineno}:{name}")
            else:
                violations.append(f"{relative}:{node.lineno}:{name}")

    assert violations == []
    assert len(executor_loaders) == 1
    assert executor_loaders[0].startswith("executor/kubernetes.py:")
    assert executor_loaders[0].endswith(":load_incluster_config")


def _called_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _tool_call(call_id: str, arguments: dict[str, object]) -> ToolCall:
    return ToolCall(
        id=call_id,
        name="resource_change",
        arguments=arguments,
        actor=Actor(
            id="operator-1",
            organization_id="org-1",
            roles=frozenset({"operator"}),
        ),
        scope=Scope(
            organization_id="org-1",
            environment="staging",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )
