"""CI-safe two-cluster pilot exercising the governed Executor boundary end to end."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Self, cast
from uuid import uuid4

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.domain.models import Actor, Scope, ToolCall, ToolResult, thaw_json_value
from tianji_ops_agent.domain.reducer import reduce_run
from tianji_ops_agent.domain.states import (
    ModelStarted,
    MutationStarted,
    OperationClosed,
    OperationOutcome,
    OperationToolCalled,
    RunSnapshot,
    VerificationStarted,
)
from tianji_ops_agent.executor.client import KubernetesRequestHandler
from tianji_ops_agent.executor.kubernetes import KubernetesExecutor, ResourceDescriptor
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult, ExecutorHello
from tianji_ops_agent.tools.builtins import BuiltInToolSet, ShellClassification
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.policy import DefaultPolicyEngine
from tianji_ops_agent.tools.registry import ToolRegistry

_ORGANIZATION_ID = "pilot-org"
_NAMESPACE = "payments"
_WORKLOAD = "payments"


@dataclass(frozen=True)
class WorkloadSnapshot:
    replicas: int
    ready_replicas: int
    resource_version: str


@dataclass(frozen=True)
class Incident:
    id: str
    cluster_id: str
    alert: str


@dataclass(frozen=True)
class VerificationEvidence:
    source: str
    ready_replicas: int
    resource_version: str
    captured_at: datetime


@dataclass(frozen=True)
class PilotOperation:
    id: str
    incident_id: str
    cluster_id: str
    outcome: str
    transitions: tuple[str, ...]
    mutation_completed_at: datetime
    verification_evidence: VerificationEvidence


class _Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 8, 1, tzinfo=UTC)

    def now(self) -> datetime:
        return self.value

    def advance(self, delta: timedelta = timedelta(seconds=1)) -> datetime:
        self.value += delta
        return self.value


class _ClusterFacade:
    def __init__(self, cluster_id: str) -> None:
        self.cluster_id = cluster_id
        self.resource = ResourceDescriptor(
            api_version="apps/v1",
            kind="Deployment",
            plural="deployments",
            namespaced=True,
        )
        self._snapshot = WorkloadSnapshot(replicas=0, ready_replicas=0, resource_version="1")
        self._mutations = 0

    async def discover(self) -> tuple[ResourceDescriptor, ...]:
        return (self.resource,)

    async def resolve(self, kind: str, *, api_version: str | None = None) -> ResourceDescriptor:
        if kind.lower() != "deployment" or api_version not in {None, "apps/v1"}:
            raise LookupError(f"unknown pilot resource: {api_version or '*'} {kind}")
        return self.resource

    async def get(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
    ) -> Mapping[str, object]:
        self._require_target(resource, namespace=namespace, name=name)
        return self._resource_payload(self._snapshot)

    async def list(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        label_selector: str | None,
        field_selector: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]:
        del label_selector, field_selector, limit
        self._require_target(resource, namespace=namespace, name=_WORKLOAD)
        return (self._resource_payload(self._snapshot),)

    async def events_for(
        self,
        *,
        namespace: str,
        kind: str | None,
        name: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]:
        del namespace, kind, name, limit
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
        self._require_target(resource, namespace=namespace, name=name)
        if subresource != "scale":
            raise ValueError("pilot only permits the governed scale operation")
        spec = patch.get("spec")
        if not isinstance(spec, Mapping) or not isinstance(spec.get("replicas"), int):
            raise TypeError("pilot scale patch requires integer replicas")
        replicas = cast(int, spec["replicas"])
        candidate = WorkloadSnapshot(
            replicas=replicas,
            ready_replicas=replicas,
            resource_version=(
                self._snapshot.resource_version
                if dry_run
                else str(int(self._snapshot.resource_version) + 1)
            ),
        )
        if not dry_run:
            self._snapshot = candidate
            self._mutations += 1
        return self._resource_payload(candidate)

    async def delete(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
        expected_resource_version: str,
        dry_run: bool,
    ) -> Mapping[str, object]:
        del resource, namespace, name, expected_resource_version, dry_run
        raise ValueError("delete is outside the pilot policy")

    async def workload(self, name: str) -> WorkloadSnapshot:
        if name != _WORKLOAD:
            raise LookupError(name)
        return self._snapshot

    async def mutation_count(self) -> int:
        return self._mutations

    def _require_target(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
    ) -> None:
        if resource != self.resource or namespace != _NAMESPACE or name != _WORKLOAD:
            raise LookupError(f"unknown pilot target: {namespace}/{name}")

    def _resource_payload(self, snapshot: WorkloadSnapshot) -> Mapping[str, object]:
        return {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": _WORKLOAD,
                "namespace": _NAMESPACE,
                "resourceVersion": snapshot.resource_version,
                "labels": {"pilot.tianji.dev/cluster": self.cluster_id},
            },
            "spec": {"replicas": snapshot.replicas},
            "status": {"readyReplicas": snapshot.ready_replicas},
        }


class _HandlerTransport:
    def __init__(self, handler: KubernetesRequestHandler) -> None:
        self._handler = handler

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        return await self._handler.handle(request)


class _AuditSink:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def append(self, event: object) -> None:
        self.events.append(event)


class _UnusedCatalog:
    async def discover(self, *, actor: Actor, scope: Scope) -> ToolResult:
        del actor, scope
        return ToolResult.succeeded(summary="Pilot clusters registered.")


class _UnusedTelemetry:
    async def query(self, *, expression: str, start: str, end: str) -> ToolResult:
        del expression, start, end
        return ToolResult.succeeded(summary="No pilot telemetry fixture requested.")


class _UnusedChanges:
    async def search(
        self, *, cluster: str, workload: str, start: str, end: str
    ) -> ToolResult:
        del cluster, workload, start, end
        return ToolResult.succeeded(summary="No pilot change fixture requested.")


class _DenyShell:
    def classify(
        self, *, command: tuple[str, ...], script_sha256: str | None
    ) -> ShellClassification:
        del command, script_sha256
        return ShellClassification.UNKNOWN


class PilotHarness:
    """Drive deterministic alerts across two isolated Executor-backed cluster states."""

    def __init__(self) -> None:
        self._clock = _Clock()
        self._clusters = {
            cluster_id: _ClusterFacade(cluster_id) for cluster_id in ("cluster-a", "cluster-b")
        }
        bindings = tuple(
            ClusterTokenBinding.from_token(
                _ORGANIZATION_ID, cluster_id, f"pilot-{cluster_id}", f"executor-{cluster_id}"
            )
            for cluster_id in self._clusters
        )
        cluster_gateway = ClusterGateway(
            token_bindings=bindings,
            read_only_tools=frozenset({"resource_query"}),
            clock=self._clock.now,
        )
        for cluster_id, facade in self._clusters.items():
            handler = KubernetesRequestHandler(
                KubernetesExecutor(facade, clock=self._clock.now),
                clock=self._clock.now,
            )
            cluster_gateway.connect(
                ExecutorHello(
                    protocol_version="1",
                    organization_id=_ORGANIZATION_ID,
                    cluster_id=cluster_id,
                    executor_id=f"executor-{cluster_id}",
                    started_at=self._clock.now(),
                    capabilities=("resource_query", "resource_change"),
                ),
                bearer_token=f"pilot-{cluster_id}",
                transport=_HandlerTransport(handler),
            )
        registry = ToolRegistry()
        BuiltInToolSet(
            capability_catalog=_UnusedCatalog(),
            cluster_gateway=cluster_gateway,
            prometheus=_UnusedTelemetry(),
            loki=_UnusedTelemetry(),
            change_evidence=_UnusedChanges(),
            shell_classifier=_DenyShell(),
        ).register(registry)
        self._gateway = ToolGateway(registry, DefaultPolicyEngine(), _AuditSink())
        self._alerts: asyncio.Queue[Incident | None] = asyncio.Queue()
        self._operation_futures: dict[str, asyncio.Future[PilotOperation]] = {}
        self._worker: asyncio.Task[None] | None = None

    @classmethod
    def two_cluster(cls) -> Self:
        return cls()

    async def __aenter__(self) -> Self:
        self._worker = asyncio.create_task(self._run(), name="tianji-pilot-worker")
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self._alerts.put(None)
        if self._worker is not None:
            await self._worker

    def cluster(self, cluster_id: str) -> _ClusterFacade:
        try:
            return self._clusters[cluster_id]
        except KeyError as exc:
            raise LookupError(cluster_id) from exc

    async def fire_alert(self, *, cluster: str, alert: str) -> Incident:
        if cluster not in self._clusters:
            raise LookupError(cluster)
        incident = Incident(id=f"incident-{uuid4()}", cluster_id=cluster, alert=alert)
        self._operation_futures[incident.id] = asyncio.get_running_loop().create_future()
        await self._alerts.put(incident)
        return incident

    async def wait_for_operation(self, incident_id: str) -> PilotOperation:
        future = self._operation_futures.get(incident_id)
        if future is None:
            raise LookupError(incident_id)
        return await asyncio.wait_for(asyncio.shield(future), timeout=5)

    async def _run(self) -> None:
        while True:
            incident = await self._alerts.get()
            if incident is None:
                return
            future = self._operation_futures[incident.id]
            try:
                future.set_result(await self._handle_alert(incident))
            except (AssertionError, LookupError, RuntimeError, TypeError, ValueError) as exc:
                future.set_exception(exc)

    async def _handle_alert(self, incident: Incident) -> PilotOperation:
        if incident.alert != "WorkloadUnavailable":
            raise ValueError(f"unsupported pilot alert: {incident.alert}")
        run = reduce_run(RunSnapshot.new(f"run-{uuid4()}"), ModelStarted())
        run = reduce_run(run, OperationToolCalled(tool_name="resource_change"))
        transitions = ["investigating"]

        observed = await self._execute(
            incident,
            call_id=f"{incident.id}-observe",
            name="resource_query",
            arguments={
                "operation": "get",
                "kind": "Deployment",
                "namespace": _NAMESPACE,
                "name": _WORKLOAD,
            },
        )
        observed_resource = _resource(observed)
        metadata = cast(Mapping[str, object], observed_resource["metadata"])
        resource_version = cast(str, metadata["resourceVersion"])
        common: dict[str, object] = {
            "operation": "scale",
            "kind": "Deployment",
            "namespace": _NAMESPACE,
            "name": _WORKLOAD,
            "replicas": 1,
            "expected_resource_version": resource_version,
            "idempotency_key": f"{incident.id}-scale",
        }
        preview = await self._execute(
            incident,
            call_id=f"{incident.id}-preview",
            name="resource_change",
            arguments={"phase": "preview", **common},
        )
        preview_data = cast(dict[str, object], thaw_json_value(preview.data))
        dry_run_hash = cast(str, preview_data["dry_run_result_hash"])

        run = reduce_run(run, MutationStarted())
        transitions.append("executing")
        applied = await self._execute(
            incident,
            call_id=f"{incident.id}-apply",
            name="resource_change",
            arguments={"phase": "apply", "dry_run_result_hash": dry_run_hash, **common},
        )
        if applied.status != "success":
            raise RuntimeError(applied.summary)
        mutation_completed_at = self._clock.now()

        self._clock.advance()
        run = reduce_run(run, VerificationStarted(call_id=f"{incident.id}-verify"))
        transitions.append("verifying")
        verified = await self._execute(
            incident,
            call_id=f"{incident.id}-verify",
            name="resource_query",
            arguments={
                "operation": "get",
                "kind": "Deployment",
                "namespace": _NAMESPACE,
                "name": _WORKLOAD,
            },
        )
        verified_resource = _resource(verified)
        verified_metadata = cast(Mapping[str, object], verified_resource["metadata"])
        verified_status = cast(Mapping[str, object], verified_resource["status"])
        ready_replicas = cast(int, verified_status.get("readyReplicas", 0))
        if ready_replicas != 1:
            raise RuntimeError("post-action resource query did not verify readiness")
        evidence = VerificationEvidence(
            source="resource_query",
            ready_replicas=ready_replicas,
            resource_version=cast(str, verified_metadata["resourceVersion"]),
            captured_at=self._clock.now(),
        )
        evidence_uri = (
            f"evidence://pilot/{incident.cluster_id}/{evidence.resource_version}/ready-replicas"
        )
        run = reduce_run(
            run,
            OperationClosed(
                outcome=OperationOutcome.VERIFIED,
                evidence_references=(evidence_uri,),
            ),
        )
        transitions.append("verified")
        assert run.operation is not None and run.operation.outcome is not None
        return PilotOperation(
            id=f"operation-{uuid4()}",
            incident_id=incident.id,
            cluster_id=incident.cluster_id,
            outcome=run.operation.outcome.value,
            transitions=tuple(transitions),
            mutation_completed_at=mutation_completed_at,
            verification_evidence=evidence,
        )

    async def _execute(
        self,
        incident: Incident,
        *,
        call_id: str,
        name: str,
        arguments: Mapping[str, object],
    ) -> ToolResult:
        cluster_id = incident.cluster_id
        result = await self._gateway.execute(
            ToolCall(
                id=call_id,
                name=name,
                arguments=arguments,
                actor=Actor(
                    id="pilot-operator",
                    organization_id=_ORGANIZATION_ID,
                    roles=frozenset(
                        {
                            "operator",
                            "environment:staging",
                            f"cluster:{cluster_id}",
                            f"namespace:{_NAMESPACE}",
                        }
                    ),
                ),
                scope=Scope(
                    organization_id=_ORGANIZATION_ID,
                    environment="staging",
                    cluster=cluster_id,
                    namespaces=(_NAMESPACE,),
                ),
                source="automation",
            )
        )
        if not isinstance(result, ToolResult):
            raise TypeError(f"pilot tool call was blocked: {result}")
        if result.status != "success":
            raise RuntimeError(result.summary)
        return result


def _resource(result: ToolResult) -> Mapping[str, object]:
    data = cast(dict[str, object], thaw_json_value(result.data))
    resource = data.get("resource")
    if not isinstance(resource, Mapping):
        raise TypeError("resource query returned no resource")
    return resource
