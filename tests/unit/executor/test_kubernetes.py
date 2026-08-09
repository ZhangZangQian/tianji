from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from kubernetes_asyncio import client as kubernetes_client
from kubernetes_asyncio.client.rest import ApiException
from kubernetes_asyncio.dynamic.exceptions import (
    ResourceNotFoundError,
    ResourceNotUniqueError,
)
from kubernetes_asyncio.dynamic.resource import Resource, ResourceList

from tianji_ops_agent.executor import kubernetes as kubernetes_module
from tianji_ops_agent.executor.kubernetes import (
    InClusterKubernetesFacade,
    KubernetesApiError,
    KubernetesExecutor,
    ResourceDescriptor,
)
from tianji_ops_agent.executor.protocol import (
    ClusterWideMutationGrant,
    ExecutorAuthorization,
)
from tianji_ops_agent.executor.sandbox import ShellExecutionOutput


def _invoke_kind_suggestion(
    requested_kind: str,
    api_version: str | None,
    resources: tuple[ResourceDescriptor, ...],
) -> str | None:
    suggestion_function = getattr(
        kubernetes_module,
        "_suggest_resource_kind",
        None,
    )
    assert callable(suggestion_function)
    return suggestion_function(requested_kind, api_version, resources)


@pytest.mark.parametrize(
    ("requested_kind", "expected"),
    [
        ("nodes", "Node"),
        ("node", "Node"),
        ("Ndoe", "Node"),
        ("Node", None),
        ("totally-unrelated", None),
    ],
)
def test_resource_kind_suggestions_are_conservative(
    requested_kind: str,
    expected: str | None,
) -> None:
    resources = (
        ResourceDescriptor(
            api_version="v1",
            kind="Node",
            plural="nodes",
            namespaced=False,
        ),
        ResourceDescriptor(
            api_version="v1",
            kind="Pod",
            plural="pods",
            namespaced=True,
        ),
    )

    assert _invoke_kind_suggestion(requested_kind, None, resources) == expected


def test_resource_kind_suggestion_rejects_near_equal_candidates() -> None:
    resources = (
        ResourceDescriptor(
            api_version="example.io/v1",
            kind="NodePool",
            plural="nodepools",
            namespaced=False,
        ),
        ResourceDescriptor(
            api_version="example.io/v1",
            kind="NodePoll",
            plural="nodepolls",
            namespaced=False,
        ),
    )

    assert _invoke_kind_suggestion("NodePol", None, resources) is None


def test_resource_kind_suggestion_respects_api_version() -> None:
    resources = (
        ResourceDescriptor(
            api_version="example.io/v1",
            kind="Widget",
            plural="widgets",
            namespaced=True,
        ),
        ResourceDescriptor(
            api_version="other.io/v1",
            kind="WidgetSet",
            plural="widgets",
            namespaced=True,
        ),
    )

    assert (
        _invoke_kind_suggestion("widgets", "example.io/v1", resources)
        == "Widget"
    )


class FakeKubernetesFacade:
    def __init__(self) -> None:
        self.resources = {
            "Deployment": ResourceDescriptor(
                api_version="apps/v1",
                kind="Deployment",
                plural="deployments",
                namespaced=True,
            ),
            "Namespace": ResourceDescriptor(
                api_version="v1",
                kind="Namespace",
                plural="namespaces",
                namespaced=False,
            ),
            "Event": ResourceDescriptor(
                api_version="v1",
                kind="Event",
                plural="events",
                namespaced=True,
            ),
        }
        self.current: dict[str, Any] = {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": "api",
                "namespace": "payments",
                "resourceVersion": "42",
            },
            "spec": {"replicas": 3},
        }
        self.items: list[Mapping[str, object]] = [self.current]
        self.events: list[Mapping[str, object]] = [
            {
                "metadata": {"name": "api-unhealthy"},
                "reason": "Unhealthy",
                "message": "Bearer cluster-secret",
            }
        ]
        self.dry_run_response: Mapping[str, object] = {
            **self.current,
            "spec": {"replicas": 4},
        }
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.error: KubernetesApiError | None = None
        self.resolve_error: KubernetesApiError | None = None
        self.discover_error: KubernetesApiError | None = None

    async def discover(self) -> tuple[ResourceDescriptor, ...]:
        if self.discover_error is not None:
            raise self.discover_error
        self._raise_error()
        self.calls.append(("discover", {}))
        return tuple(self.resources.values())

    async def resolve(self, kind: str, *, api_version: str | None = None) -> ResourceDescriptor:
        if self.resolve_error is not None:
            raise self.resolve_error
        self._raise_error()
        resource = self.resources[kind]
        if api_version is not None and resource.api_version != api_version:
            raise KubernetesApiError(status=404, reason="resource not found")
        return resource

    async def get(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
    ) -> Mapping[str, object]:
        self._raise_error()
        self.calls.append(("get", {"kind": resource.kind, "namespace": namespace, "name": name}))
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
        self._raise_error()
        self.calls.append(
            (
                "list",
                {
                    "kind": resource.kind,
                    "namespace": namespace,
                    "label_selector": label_selector,
                    "field_selector": field_selector,
                    "limit": limit,
                },
            )
        )
        return tuple(self.items)

    async def events_for(
        self,
        *,
        namespace: str,
        kind: str | None,
        name: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]:
        self._raise_error()
        self.calls.append(
            (
                "events",
                {"namespace": namespace, "kind": kind, "name": name, "limit": limit},
            )
        )
        return tuple(self.events)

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
        self._raise_error()
        self.calls.append(
            (
                "patch",
                {
                    "kind": resource.kind,
                    "namespace": namespace,
                    "name": name,
                    "patch": patch,
                    "dry_run": dry_run,
                    "subresource": subresource,
                },
            )
        )
        return self.dry_run_response if dry_run else {**self.dry_run_response, "applied": True}

    async def delete(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
        expected_resource_version: str,
        dry_run: bool,
    ) -> Mapping[str, object]:
        self._raise_error()
        self.calls.append(
            (
                "delete",
                {
                    "kind": resource.kind,
                    "namespace": namespace,
                    "name": name,
                    "expected_resource_version": expected_resource_version,
                    "dry_run": dry_run,
                },
            )
        )
        return {"status": "Success", "dryRun": dry_run}

    def _raise_error(self) -> None:
        if self.error is not None:
            raise self.error


class FakeDiscoverer:
    def __init__(self, resources: list[object]) -> None:
        self._resources = resources
        self.error: Exception | None = None

    async def search(self) -> list[object]:
        return self._resources

    async def get(self, **kwargs: object) -> object:
        if self.error is not None:
            raise self.error
        return self._resources[0]


class FakeDynamicClient:
    def __init__(self, resources: FakeDiscoverer) -> None:
        self.resources = resources


class FakeApiClient:
    async def close(self) -> None:
        return None


class FakeBatchApi:
    def __init__(self) -> None:
        self.created: list[tuple[str, object, dict[str, object]]] = []
        self.deleted: list[tuple[str, str, dict[str, object]]] = []
        self.statuses: list[object] = []
        self.status_reads = 0
        self.delete_error: ApiException | None = None

    async def create_namespaced_job(
        self,
        namespace: str,
        body: object,
        **kwargs: object,
    ) -> None:
        self.created.append((namespace, body, kwargs))

    async def read_namespaced_job_status(
        self,
        name: str,
        namespace: str,
        **kwargs: object,
    ) -> object:
        del name, namespace, kwargs
        index = min(self.status_reads, len(self.statuses) - 1)
        self.status_reads += 1
        return self.statuses[index]

    async def delete_namespaced_job(
        self,
        name: str,
        namespace: str,
        **kwargs: object,
    ) -> None:
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted.append((namespace, name, kwargs))


class FakeCoreApi:
    def __init__(self) -> None:
        self.created: list[tuple[str, object, dict[str, object]]] = []
        self.deleted: list[tuple[str, str, dict[str, object]]] = []
        self.pods: list[object] = []
        self.logs = {"Stdout": "", "Stderr": ""}
        self.log_calls: list[dict[str, object]] = []
        self.delete_error: ApiException | None = None

    async def create_namespaced_config_map(
        self,
        namespace: str,
        body: object,
        **kwargs: object,
    ) -> None:
        self.created.append((namespace, body, kwargs))

    async def delete_namespaced_config_map(
        self,
        name: str,
        namespace: str,
        **kwargs: object,
    ) -> None:
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted.append((namespace, name, kwargs))

    async def list_namespaced_pod(
        self,
        namespace: str,
        **kwargs: object,
    ) -> object:
        del namespace, kwargs
        return SimpleNamespace(items=self.pods)

    async def read_namespaced_pod_log(
        self,
        name: str,
        namespace: str,
        **kwargs: object,
    ) -> str:
        del name, namespace
        self.log_calls.append(kwargs)
        return self.logs[str(kwargs["stream"])]


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 8, 1, 0, 0, tzinfo=UTC)


@pytest.fixture
def facade() -> FakeKubernetesFacade:
    return FakeKubernetesFacade()


@pytest.fixture
def kubernetes_executor(facade: FakeKubernetesFacade, now: datetime) -> KubernetesExecutor:
    return KubernetesExecutor(facade, clock=lambda: now)


@pytest.fixture
def authorization() -> ExecutorAuthorization:
    return ExecutorAuthorization(
        organization_id="org-1",
        actor_id="operator-1",
        environment="staging",
        namespaces=("payments",),
        roles=("operator",),
    )


async def test_discovery_get_list_events_and_diff_return_structured_results(
    kubernetes_executor: KubernetesExecutor,
) -> None:
    """Would fail if one of the promised read operations stopped reaching Kubernetes."""
    discovered = await kubernetes_executor.query(operation="discover")
    fetched = await kubernetes_executor.query(
        operation="get", kind="Deployment", namespace="payments", name="api"
    )
    listed = await kubernetes_executor.query(
        operation="list",
        kind="Deployment",
        namespace="payments",
        label_selector="app=api",
    )
    events = await kubernetes_executor.query(
        operation="events", kind="Deployment", namespace="payments", name="api"
    )
    diffed = await kubernetes_executor.query(
        operation="diff",
        kind="Deployment",
        namespace="payments",
        name="api",
        baseline={"spec": {"replicas": 2}},
    )

    assert discovered.status == "success"
    assert discovered.data["resources"][0]["kind"] in {"Deployment", "Event", "Namespace"}
    assert fetched.data["resource"]["metadata"]["resourceVersion"] == "42"
    assert listed.data["count"] == 1
    assert events.data["events"][0]["message"] == "Bearer [REDACTED]"
    assert diffed.data["changed_paths"] == ("apiVersion", "kind", "metadata", "spec.replicas")


async def test_production_discovery_filters_resource_lists_and_preserves_group_identity() -> None:
    """Would fail if synthetic list resources or short versions corrupted discovery."""
    apps = Resource(
        prefix="apis",
        group="apps",
        api_version="v1",
        kind="Deployment",
        namespaced=True,
        name="deployments",
    )
    extensions = Resource(
        prefix="apis",
        group="extensions",
        api_version="v1beta1",
        kind="Deployment",
        namespaced=True,
        name="deployments",
    )
    synthetic = ResourceList(
        client=object(),  # type: ignore[arg-type]
        group="apps",
        api_version="v1",
        base_kind="Deployment",
    )
    discoverer = FakeDiscoverer([apps, synthetic, object(), apps, extensions])
    facade = InClusterKubernetesFacade(
        api_client=FakeApiClient(),  # type: ignore[arg-type]
        dynamic_client=FakeDynamicClient(discoverer),  # type: ignore[arg-type]
    )

    resources = await facade.discover()

    assert [(item.api_version, item.kind) for item in resources] == [
        ("apps/v1", "Deployment"),
        ("extensions/v1beta1", "Deployment"),
    ]


async def test_production_facade_creates_and_tolerantly_deletes_shell_objects() -> None:
    """Would fail if the shipped facade lacked the sandbox Job/ConfigMap lifecycle."""
    batch = FakeBatchApi()
    core = FakeCoreApi()
    facade = InClusterKubernetesFacade(
        api_client=FakeApiClient(),  # type: ignore[arg-type]
        dynamic_client=FakeDynamicClient(FakeDiscoverer([])),  # type: ignore[arg-type]
        batch_api=batch,  # type: ignore[arg-type]
        core_api=core,  # type: ignore[arg-type]
        job_poll_interval_seconds=0,
    )
    job = kubernetes_client.V1Job(metadata=kubernetes_client.V1ObjectMeta(name="job-1"))
    config_map = kubernetes_client.V1ConfigMap(
        metadata=kubernetes_client.V1ObjectMeta(name="config-1")
    )

    await facade.create_config_map("payments", config_map)
    await facade.create_job("payments", job)
    await facade.delete_config_map("payments", "config-1")
    await facade.delete_job("payments", "job-1")
    core.delete_error = ApiException(status=404, reason="Not Found")
    batch.delete_error = ApiException(status=404, reason="Not Found")
    await facade.delete_config_map("payments", "already-gone")
    await facade.delete_job("payments", "already-gone")

    assert core.created[0][2]["field_manager"] == "tianji-ops-agent"
    assert batch.created[0][2]["field_validation"] == "Strict"
    assert core.deleted[0][:2] == ("payments", "config-1")
    assert batch.deleted[0][:2] == ("payments", "job-1")
    assert batch.deleted[0][2]["propagation_policy"] == "Foreground"


@pytest.mark.parametrize(("condition", "exit_code"), [("Complete", 0), ("Failed", 7)])
async def test_production_facade_polls_terminal_condition_and_bounds_pod_logs(
    condition: str,
    exit_code: int,
) -> None:
    """Would fail if Job waiting guessed by time or returned unbounded/no-exit logs."""
    batch = FakeBatchApi()
    batch.statuses = [
        SimpleNamespace(status=SimpleNamespace(conditions=[])),
        SimpleNamespace(
            status=SimpleNamespace(
                conditions=[SimpleNamespace(type=condition, status="True")]
            )
        ),
    ]
    core = FakeCoreApi()
    core.pods = [
        SimpleNamespace(
            metadata=SimpleNamespace(name="job-1-pod"),
            status=SimpleNamespace(
                container_statuses=[
                    SimpleNamespace(
                        name="shell",
                        state=SimpleNamespace(
                            terminated=SimpleNamespace(exit_code=exit_code)
                        ),
                    )
                ]
            ),
        )
    ]
    core.logs = {"Stdout": "é" * 20, "Stderr": "failure" * 20}
    facade = InClusterKubernetesFacade(
        api_client=FakeApiClient(),  # type: ignore[arg-type]
        dynamic_client=FakeDynamicClient(FakeDiscoverer([])),  # type: ignore[arg-type]
        batch_api=batch,  # type: ignore[arg-type]
        core_api=core,  # type: ignore[arg-type]
        job_poll_interval_seconds=0,
    )

    output = await facade.wait_for_job(
        "payments",
        "job-1",
        timeout_seconds=10,
        max_output_bytes=12,
    )

    assert output == ShellExecutionOutput(
        exit_code=exit_code,
        stdout="ééé",
        stderr="failur",
    )
    assert len(output.stdout.encode()) + len(output.stderr.encode()) <= 12
    assert batch.status_reads == 2
    assert [call["stream"] for call in core.log_calls] == ["Stdout", "Stderr"]
    assert sum(int(call["limit_bytes"]) for call in core.log_calls) == 12
    assert all(call["follow"] is False for call in core.log_calls)


async def test_production_facade_falls_back_when_split_log_streams_are_disabled() -> None:
    """Would fail if default Kubernetes clusters rejected every shell result."""

    class SplitStreamsDisabledCoreApi(FakeCoreApi):
        async def read_namespaced_pod_log(
            self,
            name: str,
            namespace: str,
            **kwargs: object,
        ) -> str:
            del name, namespace
            self.log_calls.append(kwargs)
            if "stream" in kwargs:
                raise ApiException(
                    status=400,
                    reason="PodLogsQuerySplitStreams feature gate is disabled",
                )
            return self.logs["All"]

    batch = FakeBatchApi()
    batch.statuses = [
        SimpleNamespace(
            status=SimpleNamespace(
                conditions=[SimpleNamespace(type="Complete", status="True")]
            )
        )
    ]
    core = SplitStreamsDisabledCoreApi()
    core.pods = [
        SimpleNamespace(
            metadata=SimpleNamespace(name="job-1-pod"),
            status=SimpleNamespace(
                container_statuses=[
                    SimpleNamespace(
                        name="shell",
                        state=SimpleNamespace(
                            terminated=SimpleNamespace(exit_code=0)
                        ),
                    )
                ]
            ),
        )
    ]
    core.logs["All"] = "combined-output-that-must-be-bounded"
    facade = InClusterKubernetesFacade(
        api_client=FakeApiClient(),  # type: ignore[arg-type]
        dynamic_client=FakeDynamicClient(FakeDiscoverer([])),  # type: ignore[arg-type]
        batch_api=batch,  # type: ignore[arg-type]
        core_api=core,  # type: ignore[arg-type]
        job_poll_interval_seconds=0,
    )

    output = await facade.wait_for_job(
        "payments",
        "job-1",
        timeout_seconds=10,
        max_output_bytes=12,
    )

    assert output == ShellExecutionOutput(
        exit_code=0,
        stdout="combined-out",
        stderr="",
    )
    assert [call.get("stream") for call in core.log_calls] == ["Stdout", None]
    assert core.log_calls[-1]["limit_bytes"] == 12


@pytest.mark.parametrize(
    ("error", "error_code"),
    [
        (ResourceNotFoundError("missing"), "kubernetes_resource_not_found"),
        (ResourceNotUniqueError("ambiguous"), "kubernetes_resource_ambiguous"),
    ],
)
async def test_dynamic_resolution_errors_are_actionable(
    error: Exception,
    error_code: str,
) -> None:
    """Would fail if dynamic discovery ambiguity collapsed into a generic API error."""
    resource = Resource(
        prefix="apis",
        group="apps",
        api_version="v1",
        kind="Deployment",
        namespaced=True,
        name="deployments",
    )
    discoverer = FakeDiscoverer([resource])
    discoverer.error = error
    facade = InClusterKubernetesFacade(
        api_client=FakeApiClient(),  # type: ignore[arg-type]
        dynamic_client=FakeDynamicClient(discoverer),  # type: ignore[arg-type]
    )
    executor = KubernetesExecutor(facade)

    result = await executor.query(
        operation="get", kind="Deployment", namespace="payments", name="api"
    )

    assert result.error_code == error_code
    assert result.retryable is False


async def test_invalid_plural_kind_returns_canonical_suggestion(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if invalid plural kinds did not include a canonical replacement."""
    facade.resources["Node"] = ResourceDescriptor(
        api_version="v1",
        kind="Node",
        plural="nodes",
        namespaced=False,
    )
    facade.resolve_error = KubernetesApiError(
        status=404,
        reason="resource type not found",
        error_code="kubernetes_resource_not_found",
    )

    result = await kubernetes_executor.query(operation="list", kind="nodes")

    assert result.status == "failed"
    assert result.error_code == "kubernetes_resource_not_found"
    assert result.retryable is False
    assert result.summary == (
        "Kubernetes resource kind 'nodes' was not found. Do you mean 'Node'?"
    )
    assert result.data == {
        "requested_kind": "nodes",
        "suggested_kind": "Node",
    }
    assert facade.calls == [("discover", {})]


async def test_unknown_kind_prompts_resource_discovery_without_guessing(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if unknown kinds were guessed instead of guiding discovery."""
    facade.resolve_error = KubernetesApiError(
        status=404,
        reason="resource type not found",
        error_code="kubernetes_resource_not_found",
    )

    result = await kubernetes_executor.query(
        operation="list",
        kind="totally-unrelated",
    )

    assert result.summary == (
        "Kubernetes resource kind 'totally-unrelated' was not found. Use resource_query "
        "with operation='discover' to list available kinds."
    )
    assert result.data == {"requested_kind": "totally-unrelated"}


async def test_suggestion_discovery_failure_preserves_original_failure(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if best-effort suggestion lookup masked the original error code."""
    original = KubernetesApiError(
        status=404,
        reason="resource type not found",
        error_code="kubernetes_resource_not_found",
    )
    facade.resolve_error = original
    facade.discover_error = KubernetesApiError(
        status=503,
        reason="discovery unavailable",
    )

    result = await kubernetes_executor.query(operation="list", kind="nodes")

    assert result.status == "failed"
    assert result.error_code == "kubernetes_resource_not_found"
    assert result.retryable is False
    assert result.summary == "Kubernetes resource discovery failed."
    assert result.data == {}


async def test_canonical_kind_does_not_trigger_suggestion_discovery(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if successful canonical queries performed needless discovery."""
    result = await kubernetes_executor.query(
        operation="list",
        kind="Deployment",
        namespace="payments",
    )

    assert result.status == "success"
    assert ("discover", {}) not in facade.calls


async def test_namespaced_resource_requires_namespace(
    kubernetes_executor: KubernetesExecutor,
) -> None:
    """Would fail if a query could accidentally fan out across every namespace."""
    result = await kubernetes_executor.query(operation="list", kind="Deployment")

    assert result.status == "failed"
    assert result.error_code == "namespace_required"
    assert result.retryable is False


@pytest.mark.parametrize("operation", ["list", "events"])
async def test_query_rejects_excessive_limit_before_api_call(
    operation: str,
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if an attacker-controlled huge limit reached the Kubernetes API."""
    result = await kubernetes_executor.query(
        operation=operation,
        kind="Deployment",
        namespace="payments",
        limit=1_000_000_000,
    )

    assert result.error_code == "invalid_input"
    assert facade.calls == []


async def test_change_rejects_stale_resource_version(
    kubernetes_executor: KubernetesExecutor,
    authorization: ExecutorAuthorization,
    now: datetime,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if an outdated observation could authorize a blind mutation."""
    result = await kubernetes_executor.apply_change(
        operation="patch",
        kind="Deployment",
        namespace="payments",
        name="api",
        patch={"spec": {"replicas": 4}},
        expected_resource_version="41",
        idempotency_key="run-1:call-8",
        dry_run_result_hash="0" * 64,
        deadline=now + timedelta(minutes=1),
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id="call-8",
    )

    assert result.status == "failed"
    assert result.error_code == "stale_resource"
    assert result.retryable is False
    assert [call for call in facade.calls if call[0] in {"patch", "delete"}] == []


async def test_preview_change_returns_hash_and_uses_server_side_dry_run(
    kubernetes_executor: KubernetesExecutor,
    authorization: ExecutorAuthorization,
    now: datetime,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if previews were local guesses instead of API-server dry runs."""
    result = await kubernetes_executor.preview_change(
        operation="patch",
        kind="Deployment",
        namespace="payments",
        name="api",
        patch={"spec": {"replicas": 4}},
        expected_resource_version="42",
        idempotency_key="run-1:call-8",
        deadline=now + timedelta(minutes=1),
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id="call-8",
    )

    assert result.status == "success"
    assert len(result.data["dry_run_result_hash"]) == 64
    patch_call = facade.calls[-1]
    assert patch_call[0] == "patch"
    assert patch_call[1]["dry_run"] is True
    assert patch_call[1]["patch"]["metadata"]["resourceVersion"] == "42"


async def test_apply_rejects_dry_run_hash_mismatch_without_mutating(
    kubernetes_executor: KubernetesExecutor,
    authorization: ExecutorAuthorization,
    now: datetime,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if an approval could be applied to a different server-side preview."""
    result = await kubernetes_executor.apply_change(
        operation="patch",
        kind="Deployment",
        namespace="payments",
        name="api",
        patch={"spec": {"replicas": 4}},
        expected_resource_version="42",
        idempotency_key="run-1:call-8",
        dry_run_result_hash="0" * 64,
        deadline=now + timedelta(minutes=1),
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id="call-8",
    )

    assert result.status == "failed"
    assert result.error_code == "dry_run_hash_mismatch"
    assert [call[1]["dry_run"] for call in facade.calls if call[0] == "patch"] == [True]


async def test_apply_executes_only_after_matching_fresh_preview(
    kubernetes_executor: KubernetesExecutor,
    authorization: ExecutorAuthorization,
    now: datetime,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if apply skipped the fresh preview or sent the wrong merge patch."""
    preview = await kubernetes_executor.preview_change(
        operation="patch",
        kind="Deployment",
        namespace="payments",
        name="api",
        patch={"spec": {"replicas": 4}},
        expected_resource_version="42",
        idempotency_key="run-1:call-8",
        deadline=now + timedelta(minutes=1),
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id="call-8",
    )
    facade.calls.clear()

    result = await kubernetes_executor.apply_change(
        operation="patch",
        kind="Deployment",
        namespace="payments",
        name="api",
        patch={"spec": {"replicas": 4}},
        expected_resource_version="42",
        idempotency_key="run-1:call-8",
        dry_run_result_hash=str(preview.data["dry_run_result_hash"]),
        deadline=now + timedelta(minutes=1),
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id="call-8",
    )

    assert result.status == "success"
    assert [call[1]["dry_run"] for call in facade.calls if call[0] == "patch"] == [True, False]


@pytest.mark.parametrize(
    ("overrides", "error_code"),
    [
        ({"idempotency_key": None}, "idempotency_key_required"),
        ({"deadline": None}, "deadline_required"),
        ({"deadline": datetime(2025, 1, 1, tzinfo=UTC)}, "deadline_expired"),
        ({"authorized_scope": None}, "authorized_scope_required"),
        ({"dry_run_result_hash": None}, "dry_run_hash_required"),
        ({"expected_resource_version": None}, "resource_version_required"),
        (
            {"expected_resource_version": None, "allow_missing_resource_version": True},
            "unsafe_missing_resource_version",
        ),
    ],
)
async def test_apply_fails_closed_when_mutation_guard_is_missing(
    overrides: dict[str, object],
    error_code: str,
    kubernetes_executor: KubernetesExecutor,
    authorization: ExecutorAuthorization,
    now: datetime,
) -> None:
    """Would fail if any mandatory mutation guard could be omitted."""
    arguments: dict[str, object] = {
        "operation": "patch",
        "kind": "Deployment",
        "namespace": "payments",
        "name": "api",
        "patch": {"spec": {"replicas": 4}},
        "expected_resource_version": "42",
        "allow_missing_resource_version": False,
        "idempotency_key": "run-1:call-8",
        "dry_run_result_hash": "0" * 64,
        "deadline": now + timedelta(minutes=1),
        "authorized_scope": authorization,
        "cluster_id": "cluster-a",
        "call_id": "call-8",
    }
    arguments.update(overrides)

    result = await kubernetes_executor.apply_change(**arguments)  # type: ignore[arg-type]

    assert result.error_code == error_code
    assert result.retryable is False


async def test_authorized_scope_must_include_namespaced_target(
    kubernetes_executor: KubernetesExecutor,
    now: datetime,
) -> None:
    """Would fail if Executor-side enforcement trusted a namespace omitted by Policy."""
    result = await kubernetes_executor.apply_change(
        operation="patch",
        kind="Deployment",
        namespace="payments",
        name="api",
        patch={"spec": {"replicas": 4}},
        expected_resource_version="42",
        idempotency_key="run-1:call-8",
        dry_run_result_hash="0" * 64,
        deadline=now + timedelta(minutes=1),
        authorized_scope=ExecutorAuthorization(
            organization_id="org-1",
            actor_id="operator-1",
            namespaces=("other",),
        ),
        cluster_id="cluster-a",
        call_id="call-8",
    )

    assert result.error_code == "target_scope_denied"


async def test_cluster_wide_mutation_requires_exact_unexpired_admin_grant(
    kubernetes_executor: KubernetesExecutor,
    now: datetime,
) -> None:
    """Would fail if an admin role alone bypassed the Task 7 scoped grant."""
    without_grant = ExecutorAuthorization(
        organization_id="org-1", actor_id="admin-1", roles=("admin",)
    )
    denied = await kubernetes_executor.apply_change(
        operation="patch",
        kind="Namespace",
        namespace=None,
        name="payments",
        patch={"metadata": {"labels": {"owner": "payments"}}},
        expected_resource_version="42",
        idempotency_key="run-1:call-9",
        dry_run_result_hash="0" * 64,
        deadline=now + timedelta(minutes=1),
        authorized_scope=without_grant,
        cluster_id="cluster-a",
        call_id="call-9",
    )
    grant = ClusterWideMutationGrant(
        organization_id="org-1",
        cluster_id="cluster-a",
        call_id="call-9",
        policy_rule_id="admin.cluster_wide_change",
        issued_at=now,
        expires_at=now + timedelta(minutes=1),
    )
    with_grant = without_grant.model_copy(update={"cluster_wide_mutation_grant": grant})
    accepted = await kubernetes_executor.preview_change(
        operation="patch",
        kind="Namespace",
        namespace=None,
        name="payments",
        patch={"metadata": {"labels": {"owner": "payments"}}},
        expected_resource_version="42",
        idempotency_key="run-1:call-9",
        deadline=now + timedelta(minutes=1),
        authorized_scope=with_grant,
        cluster_id="cluster-a",
        call_id="call-9",
    )

    assert denied.error_code == "cluster_wide_mutation_grant_required"
    assert accepted.status == "success"


@pytest.mark.parametrize(
    ("operation", "extra", "expected_method", "expected_subresource"),
    [
        ("scale", {"replicas": 5}, "patch", "scale"),
        ("rollout_restart", {}, "patch", None),
        ("delete", {}, "delete", None),
    ],
)
async def test_structured_operations_dispatch_to_bounded_kubernetes_calls(
    operation: str,
    extra: dict[str, object],
    expected_method: str,
    expected_subresource: str | None,
    kubernetes_executor: KubernetesExecutor,
    authorization: ExecutorAuthorization,
    now: datetime,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if scale, restart, or delete silently degraded into a blind patch."""
    result = await kubernetes_executor.preview_change(
        operation=operation,
        kind="Deployment",
        namespace="payments",
        name="api",
        expected_resource_version="42",
        idempotency_key=f"run-1:{operation}",
        deadline=now + timedelta(minutes=1),
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id=f"call-{operation}",
        **extra,  # type: ignore[arg-type]
    )

    assert result.status == "success"
    assert facade.calls[-1][0] == expected_method
    if expected_method == "patch":
        assert facade.calls[-1][1]["subresource"] == expected_subresource


async def test_kubernetes_api_errors_are_structured_and_not_blindly_retried(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    """Would fail if API authorization errors leaked exceptions or became retryable mutations."""
    facade.error = KubernetesApiError(status=403, reason="Bearer forbidden-secret")

    result = await kubernetes_executor.query(
        operation="get", kind="Deployment", namespace="payments", name="api"
    )

    assert result.status == "failed"
    assert result.error_code == "kubernetes_forbidden"
    assert result.retryable is False
    assert "forbidden-secret" not in result.summary


async def test_query_result_is_redacted_and_bounded(
    facade: FakeKubernetesFacade, now: datetime
) -> None:
    """Would fail if untrusted resource data could exceed the Agent result envelope."""
    facade.current = {
        "metadata": {"name": "api", "annotations": {"token": "cluster-secret"}},
        "spec": {"message": "x" * 10_000},
    }
    executor = KubernetesExecutor(
        facade,
        clock=lambda: now,
        max_result_bytes=1_200,
        max_string_bytes=128,
    )

    result = await executor.query(
        operation="get", kind="Deployment", namespace="payments", name="api"
    )

    encoded = result.model_dump_json()
    assert len(encoded.encode("utf-8")) <= 1_200
    assert "cluster-secret" not in encoded
    assert "[REDACTED]" in encoded
    assert "truncated" in result.warnings


async def test_large_preview_preserves_complete_dry_run_hash(
    facade: FakeKubernetesFacade,
    authorization: ExecutorAuthorization,
    now: datetime,
) -> None:
    """Would fail if payload truncation could remove or shorten the approval binding hash."""
    facade.dry_run_response = {
        **facade.current,
        "metadata": {
            **facade.current["metadata"],
            "annotations": {f"key-{index}": "x" * 500 for index in range(50)},
        },
    }
    executor = KubernetesExecutor(
        facade,
        clock=lambda: now,
        max_result_bytes=900,
        max_string_bytes=128,
    )

    result = await executor.preview_change(
        operation="patch",
        kind="Deployment",
        namespace="payments",
        name="api",
        patch={"spec": {"replicas": 4}},
        expected_resource_version="42",
        idempotency_key="run-1:large-preview",
        deadline=now + timedelta(minutes=1),
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id="call-large-preview",
    )

    assert result.status == "success"
    assert len(result.data["dry_run_result_hash"]) == 64
    assert len(result.model_dump_json().encode("utf-8")) <= 900
    assert "truncated" in result.warnings


async def test_rollout_restart_uses_preview_bound_execution_time_not_deadline(
    facade: FakeKubernetesFacade,
    authorization: ExecutorAuthorization,
    now: datetime,
) -> None:
    """Would fail if restart annotations recorded authorization expiry instead of execution time."""
    executor = KubernetesExecutor(facade, clock=lambda: now)
    deadline = now + timedelta(minutes=5)

    preview = await executor.preview_change(
        operation="rollout_restart",
        kind="Deployment",
        namespace="payments",
        name="api",
        expected_resource_version="42",
        idempotency_key="run-1:restart",
        deadline=deadline,
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id="call-restart-preview",
        restart_at=deadline,
    )
    patch_call = facade.calls[-1][1]
    restart_at = patch_call["patch"]["spec"]["template"]["metadata"]["annotations"][
        "kubectl.kubernetes.io/restartedAt"
    ]

    assert restart_at == "2026-08-01T00:00:00Z"
    assert restart_at != "2026-08-01T00:05:00Z"
    assert preview.data["restart_at"] == restart_at

    facade.calls.clear()
    applied = await executor.apply_change(
        operation="rollout_restart",
        kind="Deployment",
        namespace="payments",
        name="api",
        expected_resource_version="42",
        idempotency_key="run-1:restart",
        dry_run_result_hash=str(preview.data["dry_run_result_hash"]),
        deadline=deadline,
        authorized_scope=authorization,
        cluster_id="cluster-a",
        call_id="call-restart-apply",
        restart_at=str(preview.data["restart_at"]),
    )

    assert applied.status == "success"
    assert [call[1]["patch"] for call in facade.calls if call[0] == "patch"] == [
        patch_call["patch"],
        patch_call["patch"],
    ]
