"""Transport and local dispatch seams for Executor-initiated connections."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Protocol, cast

from pydantic import ValidationError

from tianji_ops_agent.domain.models import ToolResult, thaw_json_value
from tianji_ops_agent.executor.kubernetes import KubernetesExecutor
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult
from tianji_ops_agent.executor.sandbox import ShellRunRequest, ShellSandbox
from tianji_ops_agent.i18n import tr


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
        shell_sandbox: ShellSandbox | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._kubernetes = kubernetes
        self._shell_sandbox = shell_sandbox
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
                summary=tr("executor.request_deadline_expired", request.locale),
            )
        arguments = cast(dict[str, object], thaw_json_value(request.arguments))
        if request.tool == "resource_query":
            return await self._query(arguments)
        if request.tool == "discover":
            return await self._kubernetes.query(operation="discover")
        if request.tool == "resource_change":
            return await self._change(request, arguments)
        if request.tool == "shell_run":
            return await self._shell(request, arguments, now=now)
        return ToolResult.failed(
            error_code="unsupported_executor_tool",
            retryable=False,
            summary=tr("executor.tool_not_supported", request.locale),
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
                summary=tr("executor.change_requires_mutation", request.locale),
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
            summary=tr("executor.change_phase_invalid", request.locale),
        )

    async def _shell(
        self,
        request: ExecuteRequest,
        arguments: Mapping[str, object],
        *,
        now: datetime,
    ) -> ToolResult:
        if self._shell_sandbox is None:
            return ToolResult.failed(
                error_code="shell_sandbox_unavailable",
                retryable=False,
                summary=tr("executor.shell_not_configured", request.locale),
            )
        if request.authorized_scope is None:
            return ToolResult.failed(
                error_code="authorized_scope_required",
                retryable=False,
                summary=tr("executor.shell_requires_scope", request.locale),
            )
        namespace = _optional_text(arguments.get("namespace"))
        if namespace is None and len(request.authorized_scope.namespaces) == 1:
            namespace = request.authorized_scope.namespaces[0]
        remaining_seconds = max(1, int((request.deadline - now).total_seconds()))
        requested_timeout = _integer(arguments.get("timeout_seconds"), default=60)
        try:
            shell_request = ShellRunRequest.model_validate(
                {
                    "call_id": request.call_id,
                    "cluster_id": request.cluster_id,
                    "namespace": namespace or "",
                    "command": arguments.get("command"),
                    "script": arguments.get("script"),
                    "script_sha256": arguments.get("script_sha256"),
                    "timeout_seconds": min(requested_timeout, remaining_seconds, 900),
                    "authorized_scope": request.authorized_scope,
                }
            )
        except ValidationError:
            return ToolResult.failed(
                error_code="invalid_shell_request",
                retryable=False,
                summary=tr("executor.shell_schema_mismatch", request.locale),
            )
        return await self._shell_sandbox.run(shell_request)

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
