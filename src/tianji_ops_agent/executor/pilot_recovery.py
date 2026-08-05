"""Governed in-cluster recovery used by the reproducible Kind pilot."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import cast

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.domain.models import (
    Actor,
    ImpactAssessment,
    RiskLevel,
    Scope,
    SnapshotModel,
    ToolCall,
    ToolResult,
    thaw_json_value,
)
from tianji_ops_agent.executor.client import KubernetesRequestHandler
from tianji_ops_agent.executor.kubernetes import (
    InClusterKubernetesFacade,
    KubernetesExecutor,
    KubernetesFacade,
)
from tianji_ops_agent.executor.outbound import ExecutorIdentity
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult, ExecutorHello
from tianji_ops_agent.executor.runtime import ExecutorSettings
from tianji_ops_agent.tools.builtins import ResourceChangeInput, ResourceQueryInput
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.policy import DefaultPolicyEngine
from tianji_ops_agent.tools.registry import ToolRegistry, ToolSpec

_ORGANIZATION_ID = "pilot-org"
_ENVIRONMENT = "staging"


class RecoveryReport(SnapshotModel):
    cluster_id: str
    outcome: str
    ready_replicas: int
    resource_version: str
    evidence_source: str


class _Transport:
    def __init__(self, handler: KubernetesRequestHandler) -> None:
        self._handler = handler

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        return await self._handler.handle(request)


class _AuditSink:
    async def append(self, event: object) -> None:
        del event


class _ClusterTools:
    def __init__(self, cluster_gateway: ClusterGateway) -> None:
        self._cluster_gateway = cluster_gateway

    async def query(self, arguments: object, call: ToolCall) -> ToolResult:
        del arguments
        return await self._cluster_gateway.execute(cast(str, call.scope.cluster), call)

    async def change(self, arguments: object, call: ToolCall) -> ToolResult:
        del arguments
        return await self._cluster_gateway.execute(cast(str, call.scope.cluster), call)

    def impact(
        self,
        spec: ToolSpec,
        call: ToolCall,
        arguments: Mapping[str, object],
    ) -> ImpactAssessment:
        del spec, call
        if arguments.get("phase") == "apply" and not arguments.get("dry_run_result_hash"):
            return ImpactAssessment(
                risk=RiskLevel.UNKNOWN,
                reasons=("resource change apply has no verified preview hash",),
            )
        return ImpactAssessment(
            risk=RiskLevel.LOW,
            target_count=1,
            reasons=("pilot recovery is bound to one named staging deployment",),
        )


async def recover_workload(
    *,
    cluster_id: str,
    namespace: str,
    deployment: str,
    facade: KubernetesFacade,
    clock: Callable[[], datetime] | None = None,
    verification_attempts: int = 60,
) -> RecoveryReport:
    """Scale one deployment through ToolGateway, then verify it with a fresh read."""
    if verification_attempts <= 0:
        raise ValueError("verification attempts must be positive")
    now = clock or (lambda: datetime.now(UTC))
    token = "kind-pilot-local-transport-token"
    handler = KubernetesRequestHandler(
        KubernetesExecutor(facade, clock=now),
        clock=now,
    )
    cluster_gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token(
                _ORGANIZATION_ID, cluster_id, token, f"executor-{cluster_id}"
            ),
        ),
        read_only_tools=frozenset({"resource_query"}),
        clock=now,
    )
    cluster_gateway.connect(
        ExecutorHello(
            protocol_version="1",
            organization_id=_ORGANIZATION_ID,
            cluster_id=cluster_id,
            executor_id=f"executor-{cluster_id}",
            started_at=now(),
            capabilities=("resource_change", "resource_query"),
        ),
        bearer_token=token,
        transport=_Transport(handler),
    )
    tools = _ClusterTools(cluster_gateway)
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="resource_query",
            input_model=ResourceQueryInput,
            capability="read",
            default_risk=RiskLevel.READ,
            reversible=True,
            supports_dry_run=False,
        ),
        contextual_implementation=tools.query,
    )
    registry.register(
        ToolSpec(
            name="resource_change",
            input_model=ResourceChangeInput,
            capability="change",
            default_risk=RiskLevel.LOW,
            reversible=True,
            supports_dry_run=True,
        ),
        contextual_implementation=tools.change,
        impact_analyzer=tools.impact,
    )
    gateway = ToolGateway(registry, DefaultPolicyEngine(), _AuditSink())

    observed = await _execute(
        gateway,
        cluster_id=cluster_id,
        namespace=namespace,
        call_id="pilot-observe",
        name="resource_query",
        arguments={
            "operation": "get",
            "kind": "Deployment",
            "namespace": namespace,
            "name": deployment,
        },
    )
    observed_resource = _resource(observed)
    observed_metadata = cast(Mapping[str, object], observed_resource["metadata"])
    resource_version = cast(str, observed_metadata["resourceVersion"])
    common: dict[str, object] = {
        "operation": "scale",
        "kind": "Deployment",
        "namespace": namespace,
        "name": deployment,
        "replicas": 1,
        "expected_resource_version": resource_version,
        "idempotency_key": f"pilot-{cluster_id}-{namespace}-{deployment}",
    }
    preview = await _execute(
        gateway,
        cluster_id=cluster_id,
        namespace=namespace,
        call_id="pilot-preview",
        name="resource_change",
        arguments={"phase": "preview", **common},
    )
    preview_data = cast(dict[str, object], thaw_json_value(preview.data))
    await _execute(
        gateway,
        cluster_id=cluster_id,
        namespace=namespace,
        call_id="pilot-apply",
        name="resource_change",
        arguments={
            "phase": "apply",
            "dry_run_result_hash": cast(str, preview_data["dry_run_result_hash"]),
            **common,
        },
    )

    for attempt in range(verification_attempts):
        verified = await _execute(
            gateway,
            cluster_id=cluster_id,
            namespace=namespace,
            call_id=f"pilot-verify-{attempt}",
            name="resource_query",
            arguments={
                "operation": "get",
                "kind": "Deployment",
                "namespace": namespace,
                "name": deployment,
            },
        )
        verified_resource = _resource(verified)
        status = cast(Mapping[str, object], verified_resource.get("status", {}))
        ready_replicas = status.get("readyReplicas", 0)
        if ready_replicas == 1:
            metadata = cast(Mapping[str, object], verified_resource["metadata"])
            return RecoveryReport(
                cluster_id=cluster_id,
                outcome="verified",
                ready_replicas=1,
                resource_version=cast(str, metadata["resourceVersion"]),
                evidence_source="resource_query",
            )
        if attempt + 1 < verification_attempts:
            await asyncio.sleep(1)
    raise RuntimeError("post-action resource query did not observe one ready replica")


async def _execute(
    gateway: ToolGateway,
    *,
    cluster_id: str,
    namespace: str,
    call_id: str,
    name: str,
    arguments: Mapping[str, object],
) -> ToolResult:
    result = await gateway.execute(
        ToolCall(
            id=call_id,
            name=name,
            arguments=arguments,
            actor=Actor(
                id="kind-pilot-operator",
                organization_id=_ORGANIZATION_ID,
                roles=frozenset(
                    {
                        "operator",
                        f"environment:{_ENVIRONMENT}",
                        f"cluster:{cluster_id}",
                        f"namespace:{namespace}",
                    }
                ),
            ),
            scope=Scope(
                organization_id=_ORGANIZATION_ID,
                environment=_ENVIRONMENT,
                cluster=cluster_id,
                namespaces=(namespace,),
            ),
            source="automation",
        )
    )
    if not isinstance(result, ToolResult):
        raise TypeError(f"pilot recovery was blocked: {result}")
    if result.status != "success":
        raise RuntimeError(result.summary)
    return result


def _resource(result: ToolResult) -> Mapping[str, object]:
    data = cast(dict[str, object], thaw_json_value(result.data))
    resource = data.get("resource")
    if not isinstance(resource, Mapping):
        raise TypeError("resource query returned no resource")
    return resource


async def _main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cluster-id", required=True)
    parser.add_argument("--namespace", default="payments")
    parser.add_argument("--deployment", default="payments")
    options = parser.parse_args(arguments)
    settings = ExecutorSettings()  # type: ignore[call-arg]
    ExecutorIdentity(
        settings.organization_id,
        settings.cluster_id,
        settings.executor_id,
    ).require_cluster(options.cluster_id)
    facade = await InClusterKubernetesFacade.create()
    try:
        report = await recover_workload(
            cluster_id=options.cluster_id,
            namespace=options.namespace,
            deployment=options.deployment,
            facade=facade,
        )
        print(report.model_dump_json())
    finally:
        await facade.close()


if __name__ == "__main__":
    asyncio.run(_main())
