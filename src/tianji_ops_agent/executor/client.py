"""Transport and local dispatch seams for Executor-initiated connections."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Protocol, cast

from tianji_ops_agent.domain.models import ToolResult, thaw_json_value
from tianji_ops_agent.executor.kubernetes import KubernetesExecutor
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult


class ExecutorDisconnected(ConnectionError):
    """The outbound Executor connection closed before a correlated result arrived."""


class ExecutorTransport(Protocol):
    """Connection-neutral request transport; TLS WebSockets remain an adapter detail."""

    async def send(self, request: ExecuteRequest) -> ExecuteResult: ...


class KubernetesRequestHandler:
    """Dispatch validated wire requests to the Kubernetes Executor implementation."""

    def __init__(
        self,
        kubernetes: KubernetesExecutor,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._kubernetes = kubernetes
        self._clock = clock or (lambda: datetime.now(UTC))

    async def handle(self, request: ExecuteRequest) -> ExecuteResult:
        now = self._now()
        result = await self._dispatch(request, now=now)
        return ExecuteResult(
            protocol_version=request.protocol_version,
            call_id=request.call_id,
            completed_at=self._now(),
            result=result,
        )

    async def _dispatch(self, request: ExecuteRequest, *, now: datetime) -> ToolResult:
        if request.deadline <= now:
            return ToolResult.failed(
                error_code="deadline_expired",
                retryable=False,
                summary="Executor request deadline expired.",
            )
        arguments = cast(dict[str, object], thaw_json_value(request.arguments))
        if request.tool == "resource_query":
            return await self._query(arguments)
        if request.tool == "discover":
            return await self._kubernetes.query(operation="discover")
        if request.tool == "resource_change":
            return await self._change(request, arguments)
        return ToolResult.failed(
            error_code="unsupported_executor_tool",
            retryable=False,
            summary="Executor tool is not supported.",
        )

    async def _query(self, arguments: Mapping[str, object]) -> ToolResult:
        baseline = arguments.get("baseline")
        return await self._kubernetes.query(
            operation=str(arguments.get("operation") or "get"),
            kind=_optional_text(arguments.get("kind")),
            api_version=_optional_text(arguments.get("api_version")),
            namespace=_optional_text(arguments.get("namespace")),
            name=_optional_text(arguments.get("name")),
            label_selector=_optional_text(arguments.get("label_selector")),
            field_selector=_optional_text(arguments.get("field_selector")),
            limit=_integer(arguments.get("limit"), default=100),
            baseline=(
                cast(Mapping[str, object], baseline) if isinstance(baseline, Mapping) else None
            ),
        )

    async def _change(
        self,
        request: ExecuteRequest,
        arguments: Mapping[str, object],
    ) -> ToolResult:
        if request.operation_kind != "mutation":
            return ToolResult.failed(
                error_code="operation_kind_mismatch",
                retryable=False,
                summary="Kubernetes change requires a mutation request.",
            )
        patch = arguments.get("patch")
        common: dict[str, object] = {
            "operation": str(arguments.get("operation") or ""),
            "kind": str(arguments.get("kind") or ""),
            "api_version": _optional_text(arguments.get("api_version")),
            "namespace": _optional_text(arguments.get("namespace")),
            "name": str(arguments.get("name") or ""),
            "patch": cast(Mapping[str, object], patch) if isinstance(patch, Mapping) else None,
            "replicas": _optional_integer(arguments.get("replicas")),
            "restart_at": _optional_text(arguments.get("restart_at")),
            "expected_resource_version": _optional_text(arguments.get("expected_resource_version")),
            "allow_missing_resource_version": arguments.get("allow_missing_resource_version")
            is True,
            "idempotency_key": request.idempotency_key,
            "deadline": request.deadline,
            "authorized_scope": request.authorized_scope,
            "cluster_id": request.cluster_id,
            "call_id": request.call_id,
        }
        phase = arguments.get("phase")
        if phase == "preview":
            return await self._kubernetes.preview_change(**common)  # type: ignore[arg-type]
        if phase == "apply":
            common["dry_run_result_hash"] = _optional_text(arguments.get("dry_run_result_hash"))
            return await self._kubernetes.apply_change(**common)  # type: ignore[arg-type]
        return ToolResult.failed(
            error_code="change_phase_required",
            retryable=False,
            summary="Kubernetes change phase must be preview or apply.",
        )

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Executor request-handler clock must be timezone-aware")
        return value.astimezone(UTC)


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _integer(value: object, *, default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _optional_integer(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
