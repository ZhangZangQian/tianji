"""Governed Kubernetes queries and mutations executed inside a Cluster Executor."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import Any, Literal, Protocol, cast

from kubernetes_asyncio import client as kubernetes_client
from kubernetes_asyncio import config as kubernetes_config
from kubernetes_asyncio.client.rest import ApiException
from kubernetes_asyncio.dynamic import DynamicClient
from kubernetes_asyncio.dynamic.exceptions import (
    ResourceNotFoundError,
    ResourceNotUniqueError,
)
from kubernetes_asyncio.dynamic.resource import Resource, ResourceList
from pydantic import ConfigDict

from tianji_ops_agent.adapters._safe_results import (
    MIN_TOOL_RESULT_BYTES,
    result_too_large_failure,
    tool_result_json_size,
)
from tianji_ops_agent.domain.models import SnapshotModel, ToolResult, thaw_json_value
from tianji_ops_agent.evidence.bounds import JsonBounder, JsonBounds, bound_text, fit_json_bytes
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.executor.protocol import ExecutorAuthorization
from tianji_ops_agent.executor.sandbox import ShellExecutionOutput

QueryOperation = Literal["discover", "get", "list", "events", "diff"]
ChangeOperation = Literal["patch", "scale", "rollout_restart", "delete"]

_MERGE_PATCH_CONTENT_TYPE = "application/merge-patch+json"
_DEFAULT_LIMIT = 100
_DEFAULT_RESULT_BYTES = 65_536
_DEFAULT_STRING_BYTES = 4_096
_DEFAULT_TOTAL_ITEMS = 2_000
_DEFAULT_MAPPING_ITEMS = 500
_DEFAULT_DEPTH = 12
_DEFAULT_JOB_POLL_INTERVAL_SECONDS = 0.25


class ResourceDescriptor(SnapshotModel):
    """The discovery facts needed to enforce namespace and operation semantics."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_version: str
    kind: str
    plural: str
    namespaced: bool


class KubernetesApiError(RuntimeError):
    """Stable Kubernetes API error shape used by injected test and production facades."""

    def __init__(
        self,
        *,
        status: int | None,
        reason: str | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(reason or "Kubernetes API request failed")
        self.status = status
        self.reason = reason
        self.error_code = error_code


class KubernetesFacade(Protocol):
    """Small async seam around discovery and dynamic Kubernetes API calls."""

    async def discover(self) -> tuple[ResourceDescriptor, ...]: ...

    async def resolve(
        self,
        kind: str,
        *,
        api_version: str | None = None,
    ) -> ResourceDescriptor: ...

    async def get(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
    ) -> Mapping[str, object]: ...

    async def list(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        label_selector: str | None,
        field_selector: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]: ...

    async def events_for(
        self,
        *,
        namespace: str,
        kind: str | None,
        name: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]: ...

    async def patch(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
        patch: Mapping[str, object],
        dry_run: bool,
        subresource: str | None,
    ) -> Mapping[str, object]: ...

    async def delete(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
        expected_resource_version: str,
        dry_run: bool,
    ) -> Mapping[str, object]: ...


class InClusterKubernetesFacade:
    """Production facade created only by the per-cluster Executor process."""

    def __init__(
        self,
        *,
        api_client: kubernetes_client.ApiClient,
        dynamic_client: DynamicClient,
        batch_api: kubernetes_client.BatchV1Api | None = None,
        core_api: kubernetes_client.CoreV1Api | None = None,
        job_poll_interval_seconds: float = _DEFAULT_JOB_POLL_INTERVAL_SECONDS,
    ) -> None:
        if job_poll_interval_seconds < 0:
            raise ValueError("Job poll interval cannot be negative")
        self._api_client = api_client
        self._dynamic = dynamic_client
        self._batch = batch_api or kubernetes_client.BatchV1Api(api_client)
        self._core = core_api or kubernetes_client.CoreV1Api(api_client)
        self._job_poll_interval_seconds = job_poll_interval_seconds

    @classmethod
    async def create(cls) -> InClusterKubernetesFacade:
        """Load the pod ServiceAccount configuration and initialize dynamic discovery."""
        load_incluster_config = cast(
            Callable[[], None],
            kubernetes_config.load_incluster_config,
        )
        load_incluster_config()
        api_client = kubernetes_client.ApiClient()
        try:
            dynamic_client = await DynamicClient(api_client)
        except BaseException:
            await api_client.close()
            raise
        return cls(api_client=api_client, dynamic_client=dynamic_client)

    async def close(self) -> None:
        await self._api_client.close()

    async def create_config_map(
        self,
        namespace: str,
        config_map: kubernetes_client.V1ConfigMap,
    ) -> None:
        try:
            await self._core.create_namespaced_config_map(
                namespace,
                config_map,
                field_manager="tianji-ops-agent",
                field_validation="Strict",
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc

    async def create_job(
        self,
        namespace: str,
        job: kubernetes_client.V1Job,
    ) -> None:
        try:
            await self._batch.create_namespaced_job(
                namespace,
                job,
                field_manager="tianji-ops-agent",
                field_validation="Strict",
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc

    async def wait_for_job(
        self,
        namespace: str,
        name: str,
        *,
        timeout_seconds: int,
        max_output_bytes: int,
    ) -> ShellExecutionOutput:
        if timeout_seconds <= 0:
            raise ValueError("Job timeout must be positive")
        if max_output_bytes < 2:
            raise ValueError("Job output budget must be at least two bytes")
        async with asyncio.timeout(timeout_seconds):
            while True:
                try:
                    job = await self._batch.read_namespaced_job_status(
                        name,
                        namespace,
                        _request_timeout=timeout_seconds,
                    )
                except ApiException as exc:
                    raise _facade_api_error(exc) from exc
                if _terminal_job_condition(job) is not None:
                    return await self._read_shell_output(
                        namespace,
                        name,
                        timeout_seconds=timeout_seconds,
                        max_output_bytes=max_output_bytes,
                    )
                await asyncio.sleep(self._job_poll_interval_seconds)

    async def delete_config_map(self, namespace: str, name: str) -> None:
        try:
            await self._core.delete_namespaced_config_map(
                name,
                namespace,
                body=kubernetes_client.V1DeleteOptions(grace_period_seconds=0),
                grace_period_seconds=0,
            )
        except ApiException as exc:
            if exc.status == 404:
                return
            raise _facade_api_error(exc) from exc

    async def delete_job(self, namespace: str, name: str) -> None:
        try:
            await self._batch.delete_namespaced_job(
                name,
                namespace,
                body=kubernetes_client.V1DeleteOptions(
                    grace_period_seconds=0,
                    propagation_policy="Foreground",
                ),
                grace_period_seconds=0,
                propagation_policy="Foreground",
            )
        except ApiException as exc:
            if exc.status == 404:
                return
            raise _facade_api_error(exc) from exc

    async def _read_shell_output(
        self,
        namespace: str,
        job_name: str,
        *,
        timeout_seconds: int,
        max_output_bytes: int,
    ) -> ShellExecutionOutput:
        try:
            pod_list = await self._core.list_namespaced_pod(
                namespace,
                label_selector=f"job-name={job_name}",
                limit=2,
                watch=False,
                _request_timeout=timeout_seconds,
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc
        items = getattr(pod_list, "items", None)
        if not isinstance(items, Sequence) or not items:
            raise KubernetesApiError(status=None, reason="shell Job produced no Pod")
        pod = items[0]
        pod_name = getattr(getattr(pod, "metadata", None), "name", None)
        if not isinstance(pod_name, str) or not pod_name:
            raise KubernetesApiError(status=None, reason="shell Job Pod has no name")
        exit_code = _shell_exit_code(pod)
        stdout_budget = max_output_bytes // 2
        stderr_budget = max_output_bytes - stdout_budget
        try:
            stdout = await self._read_pod_log(
                pod_name,
                namespace,
                stream="Stdout",
                max_bytes=stdout_budget,
                timeout_seconds=timeout_seconds,
            )
            stderr = await self._read_pod_log(
                pod_name,
                namespace,
                stream="Stderr",
                max_bytes=stderr_budget,
                timeout_seconds=timeout_seconds,
            )
        except KubernetesApiError as exc:
            if exc.status != 400:
                raise
            stdout = await self._read_combined_pod_log(
                pod_name,
                namespace,
                max_bytes=max_output_bytes,
                timeout_seconds=timeout_seconds,
            )
            stderr = ""
        return ShellExecutionOutput(exit_code=exit_code, stdout=stdout, stderr=stderr)

    async def _read_pod_log(
        self,
        pod_name: str,
        namespace: str,
        *,
        stream: Literal["Stdout", "Stderr"],
        max_bytes: int,
        timeout_seconds: int,
    ) -> str:
        try:
            output = await self._core.read_namespaced_pod_log(
                pod_name,
                namespace,
                container="shell",
                follow=False,
                limit_bytes=max_bytes,
                stream=stream,
                timestamps=False,
                _request_timeout=timeout_seconds,
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc
        bounded, _ = bound_text(str(output), max_bytes=max_bytes)
        return bounded

    async def _read_combined_pod_log(
        self,
        pod_name: str,
        namespace: str,
        *,
        max_bytes: int,
        timeout_seconds: int,
    ) -> str:
        try:
            output = await self._core.read_namespaced_pod_log(
                pod_name,
                namespace,
                container="shell",
                follow=False,
                limit_bytes=max_bytes,
                timestamps=False,
                _request_timeout=timeout_seconds,
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc
        bounded, _ = bound_text(str(output), max_bytes=max_bytes)
        return bounded

    async def discover(self) -> tuple[ResourceDescriptor, ...]:
        try:
            resources = await self._dynamic.resources.search()
        except (ApiException, ResourceNotFoundError, ResourceNotUniqueError) as exc:
            raise _discovery_error(exc) from exc
        descriptors: dict[tuple[str, str, str], ResourceDescriptor] = {}
        for resource in resources:
            descriptor = _descriptor_or_none(resource)
            if descriptor is None:
                continue
            key = (descriptor.api_version, descriptor.kind, descriptor.plural)
            descriptors[key] = descriptor
        return tuple(descriptors[key] for key in sorted(descriptors))

    async def resolve(
        self,
        kind: str,
        *,
        api_version: str | None = None,
    ) -> ResourceDescriptor:
        resource = await self._resolve_dynamic(kind, api_version=api_version)
        return _descriptor(resource)

    async def get(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
    ) -> Mapping[str, object]:
        dynamic_resource = await self._resolve_dynamic(
            resource.kind,
            api_version=resource.api_version,
        )
        try:
            response = await self._dynamic.get(
                dynamic_resource,
                name=name,
                namespace=namespace,
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc
        return _mapping_response(response)

    async def list(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        label_selector: str | None,
        field_selector: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]:
        dynamic_resource = await self._resolve_dynamic(
            resource.kind,
            api_version=resource.api_version,
        )
        try:
            response = await self._dynamic.get(
                dynamic_resource,
                namespace=namespace,
                label_selector=label_selector,
                field_selector=field_selector,
                limit=limit,
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc
        payload = _mapping_response(response)
        items = payload.get("items", ())
        if not isinstance(items, Sequence) or isinstance(items, str | bytes | bytearray):
            raise KubernetesApiError(status=None, reason="invalid Kubernetes list response")
        return tuple(_mapping_response(item) for item in items)

    async def events_for(
        self,
        *,
        namespace: str,
        kind: str | None,
        name: str | None,
        limit: int,
    ) -> tuple[Mapping[str, object], ...]:
        field_parts: list[str] = []
        if kind:
            field_parts.append(f"involvedObject.kind={kind}")
        if name:
            field_parts.append(f"involvedObject.name={name}")
        event = await self.resolve("Event", api_version="v1")
        return await self.list(
            event,
            namespace=namespace,
            label_selector=None,
            field_selector=",".join(field_parts) or None,
            limit=limit,
        )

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
        dynamic_resource = await self._resolve_dynamic(
            resource.kind,
            api_version=resource.api_version,
        )
        if subresource is not None:
            subresources = cast(Mapping[str, object], dynamic_resource.subresources)
            dynamic_resource = subresources.get(subresource)
            if dynamic_resource is None:
                raise KubernetesApiError(
                    status=404,
                    reason=f"Kubernetes resource has no {subresource} subresource",
                )
        try:
            patch_body = cast(dict[str, object], thaw_json_value(patch))
            response = await self._dynamic.patch(
                dynamic_resource,
                body=patch_body,
                name=name,
                namespace=namespace,
                content_type=_MERGE_PATCH_CONTENT_TYPE,
                dry_run="All" if dry_run else None,
                field_manager="tianji-ops-agent",
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc
        return _mapping_response(response)

    async def delete(
        self,
        resource: ResourceDescriptor,
        *,
        namespace: str | None,
        name: str,
        expected_resource_version: str,
        dry_run: bool,
    ) -> Mapping[str, object]:
        dynamic_resource = await self._resolve_dynamic(
            resource.kind,
            api_version=resource.api_version,
        )
        body = {"preconditions": {"resourceVersion": expected_resource_version}}
        try:
            response = await self._dynamic.delete(
                dynamic_resource,
                name=name,
                namespace=namespace,
                body=body,
                dry_run="All" if dry_run else None,
            )
        except ApiException as exc:
            raise _facade_api_error(exc) from exc
        return _mapping_response(response)

    async def _resolve_dynamic(self, kind: str, *, api_version: str | None) -> Any:
        kwargs: dict[str, str] = {"kind": kind}
        if api_version is not None:
            kwargs["api_version"] = api_version
        try:
            return await self._dynamic.resources.get(**kwargs)
        except (
            ApiException,
            ResourceNotFoundError,
            ResourceNotUniqueError,
            ValueError,
        ) as exc:
            if isinstance(exc, ApiException):
                raise _facade_api_error(exc) from exc
            if isinstance(exc, ResourceNotFoundError):
                raise KubernetesApiError(
                    status=404,
                    reason="Kubernetes resource type was not found",
                    error_code="kubernetes_resource_not_found",
                ) from exc
            if isinstance(exc, ResourceNotUniqueError):
                raise KubernetesApiError(
                    status=None,
                    reason="Kubernetes resource type was ambiguous; specify api_version",
                    error_code="kubernetes_resource_ambiguous",
                ) from exc
            raise KubernetesApiError(
                status=404, reason="Kubernetes resource was not found"
            ) from exc


def _terminal_job_condition(job: object) -> Literal["Complete", "Failed"] | None:
    status = getattr(job, "status", None)
    conditions = getattr(status, "conditions", None) or ()
    for condition in conditions:
        condition_type = getattr(condition, "type", None)
        condition_status = getattr(condition, "status", None)
        if condition_type in {"Complete", "Failed"} and condition_status in {True, "True"}:
            return cast(Literal["Complete", "Failed"], condition_type)
    return None


def _shell_exit_code(pod: object) -> int:
    status = getattr(pod, "status", None)
    container_statuses = getattr(status, "container_statuses", None) or ()
    for container_status in container_statuses:
        if getattr(container_status, "name", None) != "shell":
            continue
        state = getattr(container_status, "state", None)
        terminated = getattr(state, "terminated", None)
        exit_code = getattr(terminated, "exit_code", None)
        if isinstance(exit_code, int) and not isinstance(exit_code, bool):
            return exit_code
    raise KubernetesApiError(
        status=None,
        reason="shell Job Pod has no terminated shell container",
    )


class KubernetesExecutor:
    """Perform bounded reads and fail-closed, preview-bound Kubernetes mutations."""

    def __init__(
        self,
        facade: KubernetesFacade,
        *,
        clock: Callable[[], datetime] | None = None,
        redactor: Redactor | None = None,
        max_result_bytes: int = _DEFAULT_RESULT_BYTES,
        max_string_bytes: int = _DEFAULT_STRING_BYTES,
        max_total_items: int = _DEFAULT_TOTAL_ITEMS,
        max_mapping_items: int = _DEFAULT_MAPPING_ITEMS,
        max_depth: int = _DEFAULT_DEPTH,
        max_query_limit: int = _DEFAULT_LIMIT,
    ) -> None:
        if max_result_bytes < MIN_TOOL_RESULT_BYTES:
            raise ValueError("maximum Kubernetes result size is too small")
        if max_query_limit <= 0:
            raise ValueError("maximum Kubernetes query limit must be positive")
        self._facade = facade
        self._clock = clock or (lambda: datetime.now(UTC))
        self._redactor = redactor or Redactor()
        self._max_result_bytes = max_result_bytes
        self._max_query_limit = max_query_limit
        self._json_bounds = JsonBounds(
            max_total_items=max_total_items,
            max_mapping_items=max_mapping_items,
            max_depth=max_depth,
            max_string_bytes=max_string_bytes,
        )

    async def query(
        self,
        *,
        operation: QueryOperation | str,
        kind: str | None = None,
        api_version: str | None = None,
        namespace: str | None = None,
        name: str | None = None,
        label_selector: str | None = None,
        field_selector: str | None = None,
        limit: int = _DEFAULT_LIMIT,
        baseline: Mapping[str, object] | None = None,
    ) -> ToolResult:
        """Run discovery, resource reads, event lookup, or a snapshot diff."""
        if isinstance(limit, bool) or limit <= 0 or limit > self._max_query_limit:
            return _failure(
                "invalid_input",
                f"Kubernetes query limit must be between 1 and {self._max_query_limit}.",
            )
        try:
            if operation == "discover":
                resources = await self._facade.discover()
                data = {"resources": [resource.model_dump(mode="json") for resource in resources]}
                return self._success("Kubernetes discovery completed.", data)
            if operation == "events":
                if not namespace:
                    return _failure(
                        "namespace_required",
                        "Namespace is required for Kubernetes Events.",
                    )
                events = await self._facade.events_for(
                    namespace=namespace,
                    kind=kind,
                    name=name,
                    limit=limit,
                )
                return self._success(
                    f"Kubernetes returned {len(events)} events.",
                    {"events": list(events), "count": len(events)},
                )
            if operation not in {"get", "list", "diff"}:
                return _failure(
                    "unsupported_query_operation",
                    "Kubernetes query operation is not supported.",
                )
            if not kind:
                return _failure("kind_required", "Kubernetes resource kind is required.")
            try:
                resource = await self._facade.resolve(kind, api_version=api_version)
            except KubernetesApiError as exc:
                if exc.error_code != "kubernetes_resource_not_found":
                    raise
                return await self._resource_kind_not_found(
                    kind,
                    api_version=api_version,
                    original=exc,
                )
            namespace_failure = _namespace_failure(resource, namespace)
            if namespace_failure is not None:
                return namespace_failure
            if operation == "list":
                items = await self._facade.list(
                    resource,
                    namespace=namespace,
                    label_selector=label_selector,
                    field_selector=field_selector,
                    limit=limit,
                )
                return self._success(
                    f"Kubernetes returned {len(items)} resources.",
                    {"items": list(items), "count": len(items)},
                )
            if not name:
                return _failure("name_required", "Kubernetes resource name is required.")
            current = await self._facade.get(
                resource,
                namespace=namespace,
                name=name,
            )
            if operation == "get":
                return self._success("Kubernetes resource retrieved.", {"resource": current})
            if baseline is None:
                return _failure(
                    "baseline_required",
                    "A baseline snapshot is required for Kubernetes diff.",
                )
            changed_paths = _changed_paths(baseline, current)
            return self._success(
                f"Kubernetes diff found {len(changed_paths)} changed paths.",
                {
                    "before": baseline,
                    "after": current,
                    "changed_paths": changed_paths,
                },
            )
        except Exception as exc:  # noqa: BLE001 - Kubernetes boundary normalization
            return _api_failure(exc, mutation=False)

    async def _resource_kind_not_found(
        self,
        requested_kind: str,
        *,
        api_version: str | None,
        original: KubernetesApiError,
    ) -> ToolResult:
        try:
            resources = await self._facade.discover()
        except Exception:  # noqa: BLE001 - suggestion lookup is best-effort only
            return _api_failure(original, mutation=False)
        suggested_kind = _suggest_resource_kind(
            requested_kind,
            api_version,
            resources,
        )
        data: dict[str, object] = {"requested_kind": requested_kind}
        if suggested_kind is not None:
            data["suggested_kind"] = suggested_kind
            summary = (
                f"Kubernetes resource kind '{requested_kind}' was not found. "
                f"Do you mean '{suggested_kind}'?"
            )
        else:
            summary = (
                f"Kubernetes resource kind '{requested_kind}' was not found. "
                "Use resource_query with operation='discover' to list available kinds."
            )
        return ToolResult.failed(
            error_code="kubernetes_resource_not_found",
            retryable=False,
            summary=summary,
            data=data,
        )

    async def preview_change(
        self,
        *,
        operation: ChangeOperation | str,
        kind: str,
        namespace: str | None,
        name: str,
        expected_resource_version: str | None,
        idempotency_key: str | None,
        deadline: datetime | None,
        authorized_scope: ExecutorAuthorization | None,
        cluster_id: str,
        call_id: str,
        patch: Mapping[str, object] | None = None,
        replicas: int | None = None,
        restart_at: datetime | str | None = None,
        api_version: str | None = None,
        allow_missing_resource_version: bool = False,
    ) -> ToolResult:
        """Run a server-side dry run and return its deterministic result hash."""
        guard_failure = _base_mutation_guard_failure(
            idempotency_key=idempotency_key,
            expected_resource_version=expected_resource_version,
            allow_missing_resource_version=allow_missing_resource_version,
            deadline=deadline,
            authorized_scope=authorized_scope,
            now=self._now(),
        )
        if guard_failure is not None:
            return guard_failure
        assert expected_resource_version is not None
        assert deadline is not None
        assert authorized_scope is not None
        try:
            resolved_restart_at = _resolve_restart_at(
                operation,
                restart_at=None,
                default=self._now(),
                required=False,
            )
            if isinstance(resolved_restart_at, ToolResult):
                return resolved_restart_at
            prepared = await self._prepare_change(
                operation=operation,
                kind=kind,
                api_version=api_version,
                namespace=namespace,
                name=name,
                patch=patch,
                replicas=replicas,
                expected_resource_version=expected_resource_version,
                restart_at=resolved_restart_at,
                authorized_scope=authorized_scope,
                cluster_id=cluster_id,
                call_id=call_id,
            )
            if isinstance(prepared, ToolResult):
                return prepared
            resource, prepared_patch = prepared
            dry_run = await self._execute_change(
                operation=operation,
                resource=resource,
                namespace=namespace,
                name=name,
                patch=prepared_patch,
                expected_resource_version=expected_resource_version,
                dry_run=True,
            )
            target = _target(resource, namespace=namespace, name=name)
            result_hash = _preview_hash(
                operation=operation,
                target=target,
                patch=prepared_patch,
                response=dry_run,
            )
            return self._preview_success(
                operation=operation,
                target=target,
                dry_run=dry_run,
                dry_run_result_hash=result_hash,
                restart_at=resolved_restart_at,
            )
        except Exception as exc:  # noqa: BLE001 - Kubernetes boundary normalization
            return _api_failure(exc, mutation=True)

    async def apply_change(
        self,
        *,
        operation: ChangeOperation | str,
        kind: str,
        namespace: str | None,
        name: str,
        expected_resource_version: str | None,
        idempotency_key: str | None,
        dry_run_result_hash: str | None,
        deadline: datetime | None,
        authorized_scope: ExecutorAuthorization | None,
        cluster_id: str,
        call_id: str,
        patch: Mapping[str, object] | None = None,
        replicas: int | None = None,
        restart_at: datetime | str | None = None,
        api_version: str | None = None,
        allow_missing_resource_version: bool = False,
    ) -> ToolResult:
        """Re-run the preview and apply only the exact authorized, current change."""
        guard_failure = _base_mutation_guard_failure(
            idempotency_key=idempotency_key,
            expected_resource_version=expected_resource_version,
            allow_missing_resource_version=allow_missing_resource_version,
            deadline=deadline,
            authorized_scope=authorized_scope,
            now=self._now(),
        )
        if guard_failure is not None:
            return guard_failure
        if not dry_run_result_hash:
            return _failure(
                "dry_run_hash_required",
                "A dry-run result hash is required for Kubernetes mutation.",
            )
        if not _is_sha256(dry_run_result_hash):
            return _failure(
                "invalid_dry_run_hash",
                "The Kubernetes dry-run result hash is invalid.",
            )
        assert expected_resource_version is not None
        assert deadline is not None
        assert authorized_scope is not None
        try:
            resolved_restart_at = _resolve_restart_at(
                operation,
                restart_at=restart_at,
                default=self._now(),
                required=True,
            )
            if isinstance(resolved_restart_at, ToolResult):
                return resolved_restart_at
            prepared = await self._prepare_change(
                operation=operation,
                kind=kind,
                api_version=api_version,
                namespace=namespace,
                name=name,
                patch=patch,
                replicas=replicas,
                expected_resource_version=expected_resource_version,
                restart_at=resolved_restart_at,
                authorized_scope=authorized_scope,
                cluster_id=cluster_id,
                call_id=call_id,
            )
            if isinstance(prepared, ToolResult):
                return prepared
            resource, prepared_patch = prepared
            fresh_preview = await self._execute_change(
                operation=operation,
                resource=resource,
                namespace=namespace,
                name=name,
                patch=prepared_patch,
                expected_resource_version=expected_resource_version,
                dry_run=True,
            )
            target = _target(resource, namespace=namespace, name=name)
            fresh_hash = _preview_hash(
                operation=operation,
                target=target,
                patch=prepared_patch,
                response=fresh_preview,
            )
            if not _constant_time_equal(fresh_hash, dry_run_result_hash):
                return _failure(
                    "dry_run_hash_mismatch",
                    "Fresh Kubernetes dry run did not match the authorized preview.",
                )
            if self._now() >= deadline:
                return _failure(
                    "deadline_expired",
                    "Kubernetes mutation authorization deadline expired.",
                )
            applied = await self._execute_change(
                operation=operation,
                resource=resource,
                namespace=namespace,
                name=name,
                patch=prepared_patch,
                expected_resource_version=expected_resource_version,
                dry_run=False,
            )
            return self._success(
                "Kubernetes mutation completed.",
                {
                    "operation": operation,
                    "target": target,
                    "resource": applied,
                    "dry_run_result_hash": dry_run_result_hash,
                },
            )
        except Exception as exc:  # noqa: BLE001 - mutation failures must be structured
            return _api_failure(exc, mutation=True)

    async def _prepare_change(
        self,
        *,
        operation: ChangeOperation | str,
        kind: str,
        api_version: str | None,
        namespace: str | None,
        name: str,
        patch: Mapping[str, object] | None,
        replicas: int | None,
        expected_resource_version: str,
        restart_at: datetime | None,
        authorized_scope: ExecutorAuthorization,
        cluster_id: str,
        call_id: str,
    ) -> tuple[ResourceDescriptor, Mapping[str, object] | None] | ToolResult:
        if operation not in {"patch", "scale", "rollout_restart", "delete"}:
            return _failure(
                "unsupported_change_operation",
                "Kubernetes change operation is not supported.",
            )
        resource = await self._facade.resolve(kind, api_version=api_version)
        namespace_failure = _namespace_failure(resource, namespace)
        if namespace_failure is not None:
            return namespace_failure
        scope_failure = _scope_failure(
            resource,
            namespace=namespace,
            authorized_scope=authorized_scope,
            cluster_id=cluster_id,
            call_id=call_id,
            now=self._now(),
        )
        if scope_failure is not None:
            return scope_failure
        current = await self._facade.get(resource, namespace=namespace, name=name)
        current_resource_version = _resource_version(current)
        if current_resource_version != expected_resource_version:
            return _failure(
                "stale_resource",
                "Kubernetes resourceVersion changed after observation.",
            )
        prepared_patch = _change_patch(
            operation,
            patch=patch,
            replicas=replicas,
            expected_resource_version=expected_resource_version,
            restart_at=restart_at,
        )
        if isinstance(prepared_patch, ToolResult):
            return prepared_patch
        return resource, prepared_patch

    async def _execute_change(
        self,
        *,
        operation: ChangeOperation | str,
        resource: ResourceDescriptor,
        namespace: str | None,
        name: str,
        patch: Mapping[str, object] | None,
        expected_resource_version: str,
        dry_run: bool,
    ) -> Mapping[str, object]:
        if operation == "delete":
            return await self._facade.delete(
                resource,
                namespace=namespace,
                name=name,
                expected_resource_version=expected_resource_version,
                dry_run=dry_run,
            )
        assert patch is not None
        return await self._facade.patch(
            resource,
            namespace=namespace,
            name=name,
            patch=patch,
            dry_run=dry_run,
            subresource="scale" if operation == "scale" else None,
        )

    def _success(self, summary: str, data: Mapping[str, object]) -> ToolResult:
        redacted = self._redactor.redact(data)
        parsed = json.loads(redacted.text)
        bounder = JsonBounder(self._json_bounds)
        bounded = bounder.bound(parsed)
        if not isinstance(bounded, Mapping):
            return _failure("invalid_kubernetes_result", "Kubernetes returned invalid data.")
        warnings: tuple[str, ...] = ()
        if redacted.findings:
            warnings += ("redacted",)
        if bounder.truncated:
            warnings += ("truncated",)
        result = ToolResult.succeeded(
            summary=summary,
            data=cast(Mapping[str, object], bounded),
            warnings=warnings,
        )
        if tool_result_json_size(result) <= self._max_result_bytes:
            return result
        fixed_overhead = tool_result_json_size(
            ToolResult.succeeded(
                summary=summary, warnings=tuple(dict.fromkeys((*warnings, "truncated")))
            )
        )
        fitted, _ = fit_json_bytes(
            bounded,
            max_bytes=max(2, self._max_result_bytes - fixed_overhead - 16),
        )
        if not isinstance(fitted, Mapping):
            fitted = {}
        result = ToolResult.succeeded(
            summary=summary,
            data=cast(Mapping[str, object], fitted),
            warnings=tuple(dict.fromkeys((*warnings, "truncated"))),
        )
        if tool_result_json_size(result) <= self._max_result_bytes:
            return result
        return result_too_large_failure(
            error_code="kubernetes_result_too_large",
            max_bytes=self._max_result_bytes,
        )

    def _preview_success(
        self,
        *,
        operation: ChangeOperation | str,
        target: Mapping[str, object],
        dry_run: Mapping[str, object],
        dry_run_result_hash: str,
        restart_at: datetime | None,
    ) -> ToolResult:
        safe_dry_run, safe_warnings = self._safe_value(dry_run)
        protected: dict[str, object] = {
            "operation": operation,
            "target": target,
            "dry_run_result_hash": dry_run_result_hash,
        }
        if restart_at is not None:
            protected["restart_at"] = _utc_text(restart_at)
        minimum = ToolResult.succeeded(
            summary="Kubernetes server-side dry run completed.",
            data={**protected, "dry_run": {}},
            warnings=tuple(dict.fromkeys((*safe_warnings, "truncated"))),
        )
        if tool_result_json_size(minimum) > self._max_result_bytes:
            return result_too_large_failure(
                error_code="kubernetes_preview_result_too_large",
                max_bytes=self._max_result_bytes,
            )

        candidate = ToolResult.succeeded(
            summary="Kubernetes server-side dry run completed.",
            data={**protected, "dry_run": safe_dry_run},
            warnings=safe_warnings,
        )
        if tool_result_json_size(candidate) <= self._max_result_bytes:
            return candidate

        budget = max(2, self._max_result_bytes - tool_result_json_size(minimum) + 2)
        fitted, _ = fit_json_bytes(safe_dry_run, max_bytes=budget)
        candidate = ToolResult.succeeded(
            summary="Kubernetes server-side dry run completed.",
            data={**protected, "dry_run": fitted},
            warnings=tuple(dict.fromkeys((*safe_warnings, "truncated"))),
        )
        size = tool_result_json_size(candidate)
        if size <= self._max_result_bytes:
            return candidate
        fitted, _ = fit_json_bytes(
            safe_dry_run,
            max_bytes=max(2, budget - (size - self._max_result_bytes)),
        )
        candidate = ToolResult.succeeded(
            summary="Kubernetes server-side dry run completed.",
            data={**protected, "dry_run": fitted},
            warnings=tuple(dict.fromkeys((*safe_warnings, "truncated"))),
        )
        if tool_result_json_size(candidate) <= self._max_result_bytes:
            return candidate
        return result_too_large_failure(
            error_code="kubernetes_preview_result_too_large",
            max_bytes=self._max_result_bytes,
        )

    def _safe_value(self, value: object) -> tuple[object, tuple[str, ...]]:
        redacted = self._redactor.redact(value)
        parsed = json.loads(redacted.text)
        bounder = JsonBounder(self._json_bounds)
        bounded = bounder.bound(parsed)
        warnings: tuple[str, ...] = ()
        if redacted.findings:
            warnings += ("redacted",)
        if bounder.truncated:
            warnings += ("truncated",)
        return bounded, warnings

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Kubernetes Executor clock must be timezone-aware")
        return now.astimezone(UTC)


def _base_mutation_guard_failure(
    *,
    idempotency_key: str | None,
    expected_resource_version: str | None,
    allow_missing_resource_version: bool,
    deadline: datetime | None,
    authorized_scope: ExecutorAuthorization | None,
    now: datetime,
) -> ToolResult | None:
    if not idempotency_key or not idempotency_key.strip():
        return _failure(
            "idempotency_key_required",
            "An idempotency key is required for Kubernetes mutation.",
        )
    if deadline is None:
        return _failure("deadline_required", "A deadline is required for Kubernetes mutation.")
    if deadline.tzinfo is None or deadline.utcoffset() is None:
        return _failure(
            "invalid_deadline",
            "Kubernetes mutation deadline must include a timezone.",
        )
    if now >= deadline.astimezone(UTC):
        return _failure(
            "deadline_expired",
            "Kubernetes mutation authorization deadline expired.",
        )
    if authorized_scope is None:
        return _failure(
            "authorized_scope_required",
            "Authorized target scope is required for Kubernetes mutation.",
        )
    if expected_resource_version is None or not expected_resource_version.strip():
        if allow_missing_resource_version:
            return _failure(
                "unsafe_missing_resource_version",
                "This mutation does not support bypassing optimistic concurrency.",
            )
        return _failure(
            "resource_version_required",
            "Expected resourceVersion is required for Kubernetes mutation.",
        )
    return None


def _scope_failure(
    resource: ResourceDescriptor,
    *,
    namespace: str | None,
    authorized_scope: ExecutorAuthorization,
    cluster_id: str,
    call_id: str,
    now: datetime,
) -> ToolResult | None:
    if resource.namespaced:
        if namespace not in authorized_scope.namespaces:
            return _failure(
                "target_scope_denied",
                "Authorized scope does not include the Kubernetes namespace.",
            )
        return None
    grant = authorized_scope.cluster_wide_mutation_grant
    if grant is None:
        return _failure(
            "cluster_wide_mutation_grant_required",
            "Cluster-wide Kubernetes mutation requires an explicit Policy grant.",
        )
    valid = (
        grant.grant_version == "1"
        and grant.organization_id == authorized_scope.organization_id
        and grant.cluster_id == cluster_id
        and grant.call_id == call_id
        and grant.issued_at <= now < grant.expires_at
    )
    if not valid:
        return _failure(
            "invalid_cluster_wide_mutation_grant",
            "Cluster-wide mutation grant did not match the authorized request.",
        )
    return None


def _namespace_failure(
    resource: ResourceDescriptor,
    namespace: str | None,
) -> ToolResult | None:
    if resource.namespaced and (namespace is None or not namespace.strip()):
        return _failure(
            "namespace_required",
            "Namespace is required for this Kubernetes resource.",
        )
    return None


def _change_patch(
    operation: ChangeOperation | str,
    *,
    patch: Mapping[str, object] | None,
    replicas: int | None,
    expected_resource_version: str,
    restart_at: datetime | None,
) -> Mapping[str, object] | None | ToolResult:
    metadata = {"resourceVersion": expected_resource_version}
    if operation == "delete":
        return None
    if operation == "patch":
        if patch is None or not patch:
            return _failure("patch_required", "A JSON merge patch is required.")
        prepared = cast(dict[str, object], thaw_json_value(patch))
        supplied_metadata = prepared.get("metadata")
        if supplied_metadata is not None and not isinstance(supplied_metadata, Mapping):
            return _failure("invalid_patch", "Kubernetes patch metadata must be an object.")
        merged_metadata = dict(cast(Mapping[str, object], supplied_metadata or {}))
        supplied_version = merged_metadata.get("resourceVersion")
        if supplied_version not in {None, expected_resource_version}:
            return _failure(
                "resource_version_conflict",
                "Patch resourceVersion conflicts with the authorized observation.",
            )
        merged_metadata.update(metadata)
        prepared["metadata"] = merged_metadata
        return prepared
    if operation == "scale":
        if replicas is None or isinstance(replicas, bool) or replicas < 0:
            return _failure("invalid_replicas", "Scale replicas must be a non-negative integer.")
        return {"metadata": metadata, "spec": {"replicas": replicas}}
    if operation == "rollout_restart":
        if restart_at is None:
            return _failure(
                "restart_timestamp_required",
                "Rollout restart requires the preview-bound execution timestamp.",
            )
        return {
            "metadata": metadata,
            "spec": {
                "template": {
                    "metadata": {
                        "annotations": {"kubectl.kubernetes.io/restartedAt": _utc_text(restart_at)}
                    }
                }
            },
        }
    return _failure(
        "unsupported_change_operation",
        "Kubernetes change operation is not supported.",
    )


def _resource_version(resource: Mapping[str, object]) -> str | None:
    metadata = resource.get("metadata")
    if not isinstance(metadata, Mapping):
        return None
    value = metadata.get("resourceVersion")
    return value if isinstance(value, str) and value else None


def _target(
    resource: ResourceDescriptor,
    *,
    namespace: str | None,
    name: str,
) -> Mapping[str, object]:
    return {
        "api_version": resource.api_version,
        "kind": resource.kind,
        "namespace": namespace,
        "name": name,
    }


def _changed_paths(
    before: Mapping[str, object],
    after: Mapping[str, object],
    *,
    prefix: str = "",
) -> tuple[str, ...]:
    paths: list[str] = []
    keys = sorted(set(before) | set(after))
    for key in keys:
        path = f"{prefix}.{key}" if prefix else key
        left = before.get(key)
        right = after.get(key)
        if isinstance(left, Mapping) and isinstance(right, Mapping):
            paths.extend(_changed_paths(left, right, prefix=path))
        elif left != right:
            paths.append(path)
    return tuple(paths)


def _suggest_resource_kind(
    requested_kind: str,
    api_version: str | None,
    resources: Sequence[ResourceDescriptor],
) -> str | None:
    normalized = requested_kind.casefold()
    aliases_by_kind: dict[str, set[str]] = {}
    for resource in resources:
        if api_version is not None and resource.api_version != api_version:
            continue
        aliases_by_kind.setdefault(resource.kind, set()).update(
            {resource.kind.casefold(), resource.plural.casefold()}
        )

    exact = sorted(
        kind for kind, aliases in aliases_by_kind.items() if normalized in aliases
    )
    if len(exact) == 1:
        return exact[0] if exact[0] != requested_kind else None
    if exact:
        return None

    scores = sorted(
        (
            max(
                SequenceMatcher(None, normalized, alias).ratio()
                for alias in aliases
            ),
            kind,
        )
        for kind, aliases in aliases_by_kind.items()
        if aliases
    )
    if not scores:
        return None
    best_score, best_kind = scores[-1]
    if best_score < 0.75:
        return None
    if len(scores) > 1 and best_score - scores[-2][0] <= 0.10:
        return None
    return best_kind


def _canonical_hash(value: Mapping[str, object]) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _preview_hash(
    *,
    operation: ChangeOperation | str,
    target: Mapping[str, object],
    patch: Mapping[str, object] | None,
    response: Mapping[str, object],
) -> str:
    return _canonical_hash(
        {
            "operation": operation,
            "target": target,
            "patch": patch,
            "response": response,
        }
    )


def _is_sha256(value: str) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)


def _constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left, right)


def _api_failure(exc: Exception, *, mutation: bool) -> ToolResult:
    explicit_code = getattr(exc, "error_code", None)
    if isinstance(explicit_code, str):
        return _failure(explicit_code, "Kubernetes resource discovery failed.")
    status = getattr(exc, "status", None)
    if status == 403:
        return _failure("kubernetes_forbidden", "Kubernetes API denied the request.")
    if status == 404:
        return _failure("kubernetes_not_found", "Kubernetes resource was not found.")
    if status == 409:
        return _failure("stale_resource", "Kubernetes resource version conflicted.")
    if status in {429, 500, 502, 503, 504}:
        return ToolResult.failed(
            error_code="kubernetes_api_unavailable",
            retryable=not mutation,
            summary="Kubernetes API was temporarily unavailable.",
        )
    return ToolResult.failed(
        error_code="kubernetes_api_error",
        retryable=False,
        summary="Kubernetes API request failed.",
    )


def _failure(error_code: str, summary: str) -> ToolResult:
    return ToolResult.failed(error_code=error_code, retryable=False, summary=summary)


def _descriptor_or_none(resource: object) -> ResourceDescriptor | None:
    if isinstance(resource, ResourceList) or not isinstance(resource, Resource):
        return None
    plural = resource.name
    kind = resource.kind
    group_version = resource.group_version
    namespaced = resource.namespaced
    if (
        not isinstance(plural, str)
        or not isinstance(kind, str)
        or not isinstance(group_version, str)
        or not isinstance(namespaced, bool)
    ):
        return None
    return ResourceDescriptor(
        api_version=group_version,
        kind=kind,
        plural=plural,
        namespaced=namespaced,
    )


def _descriptor(resource: object) -> ResourceDescriptor:
    descriptor = _descriptor_or_none(resource)
    if descriptor is None:
        raise KubernetesApiError(status=None, reason="invalid Kubernetes discovery response")
    return descriptor


def _mapping_response(value: object) -> Mapping[str, object]:
    if isinstance(value, Mapping):
        return cast(Mapping[str, object], value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        serialized = to_dict()
        if isinstance(serialized, Mapping):
            return cast(Mapping[str, object], serialized)
    raise KubernetesApiError(status=None, reason="invalid Kubernetes API response")


def _facade_api_error(exc: ApiException) -> KubernetesApiError:
    return KubernetesApiError(status=exc.status, reason=exc.reason)


def _discovery_error(
    exc: ApiException | ResourceNotFoundError | ResourceNotUniqueError,
) -> KubernetesApiError:
    if isinstance(exc, ApiException):
        return _facade_api_error(exc)
    if isinstance(exc, ResourceNotFoundError):
        return KubernetesApiError(
            status=404,
            reason="Kubernetes resource type was not found",
            error_code="kubernetes_resource_not_found",
        )
    return KubernetesApiError(
        status=None,
        reason="Kubernetes resource type was ambiguous; specify api_version",
        error_code="kubernetes_resource_ambiguous",
    )


def _resolve_restart_at(
    operation: ChangeOperation | str,
    *,
    restart_at: datetime | str | None,
    default: datetime,
    required: bool,
) -> datetime | None | ToolResult:
    if operation != "rollout_restart":
        return None
    if restart_at is None:
        if required:
            return _failure(
                "restart_timestamp_required",
                "Apply requires the timestamp returned by the rollout restart preview.",
            )
        return default
    if isinstance(restart_at, str):
        try:
            restart_at = datetime.fromisoformat(restart_at)
        except ValueError:
            return _failure(
                "invalid_restart_timestamp",
                "Rollout restart timestamp must be an ISO-8601 time.",
            )
    if restart_at.tzinfo is None or restart_at.utcoffset() is None:
        return _failure(
            "invalid_restart_timestamp",
            "Rollout restart timestamp must include a timezone.",
        )
    return restart_at.astimezone(UTC)


def _utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
