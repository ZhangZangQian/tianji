"""Restricted ephemeral Kubernetes Job execution for long-tail diagnostics."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Annotated, Any, Protocol, Self

from kubernetes_asyncio import client as kubernetes_client
from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic.config import ExtraValues

from tianji_ops_agent.domain.models import SnapshotModel, ToolResult
from tianji_ops_agent.evidence.bounds import bound_text
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.executor.protocol import ExecutorAuthorization
from tianji_ops_agent.tools.shell_security import (
    MAX_SHELL_SCRIPT_BYTES,
    sanitize_shell_validation_error,
    validate_shell_payload,
)

_IMAGE_DIGEST = re.compile(r"^[^\s@]+@sha256:[0-9a-f]{64}$")
_DNS_LABEL_UNSAFE = re.compile(r"[^a-z0-9-]+")
_MAX_ARGV_ITEMS = 128
_MAX_ARG_BYTES = 4_096
_DEFAULT_MAX_SCRIPT_BYTES = MAX_SHELL_SCRIPT_BYTES
_DEFAULT_MAX_OUTPUT_BYTES = 64 * 1024
_DEFAULT_JOB_TTL_SECONDS = 300
_DEFAULT_CPU_LIMIT = "500m"
_DEFAULT_MEMORY_LIMIT = "256Mi"
_DEFAULT_TIMEOUT_SECONDS = 60
_MAX_TIMEOUT_SECONDS = 900
_DEFAULT_CLEANUP_TIMEOUT_SECONDS = 10.0


class ShellExecutionOutput(SnapshotModel):
    """Untrusted process output returned by the injected Kubernetes facade."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    exit_code: int
    stdout: str = ""
    stderr: str = ""


class ShellRunRequest(SnapshotModel):
    """Credential-free, namespace-scoped argv request accepted by the Executor."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    call_id: str = Field(min_length=1, max_length=128)
    cluster_id: str = Field(min_length=1, max_length=128)
    namespace: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
    command: tuple[str, ...]
    script: str | None = None
    script_sha256: Annotated[str | None, Field(pattern=r"^[0-9a-f]{64}$")] = None
    timeout_seconds: int = Field(
        default=_DEFAULT_TIMEOUT_SECONDS,
        ge=1,
        le=_MAX_TIMEOUT_SECONDS,
    )
    authorized_scope: ExecutorAuthorization

    def __init__(self, /, **data: Any) -> None:
        sanitized_error: ValidationError | None = None
        try:
            super().__init__(**data)
        except ValidationError as error:
            sanitized_error = sanitize_shell_validation_error(
                error,
                model_name=type(self).__name__,
            )
        if sanitized_error is not None:
            raise sanitized_error

    @classmethod
    def model_validate_json(
        cls,
        json_data: str | bytes | bytearray,
        *,
        strict: bool | None = None,
        extra: ExtraValues | None = None,
        context: Any | None = None,
        by_alias: bool | None = None,
        by_name: bool | None = None,
    ) -> Self:
        sanitized_error: ValidationError | None = None
        try:
            return super().model_validate_json(
                json_data,
                strict=strict,
                extra=extra,
                context=context,
                by_alias=by_alias,
                by_name=by_name,
            )
        except ValidationError as error:
            sanitized_error = sanitize_shell_validation_error(
                error,
                model_name=cls.__name__,
                input_type="json",
            )
        if sanitized_error is not None:
            raise sanitized_error
        raise RuntimeError("unreachable shell request validation state")

    @field_validator("command", mode="before")
    @classmethod
    def require_argument_vector(cls, value: object) -> object:
        if isinstance(value, str) or not isinstance(value, list | tuple):
            raise ValueError(  # noqa: TRY004 - Pydantic wraps ValueError as ValidationError
                "shell command must be an argument vector"
            )
        return value

    @field_validator("command", mode="after")
    @classmethod
    def validate_argument_vector(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or len(value) > _MAX_ARGV_ITEMS:
            raise ValueError("shell command argument vector has an invalid size")
        for member in value:
            if not member or "\x00" in member or len(member.encode("utf-8")) > _MAX_ARG_BYTES:
                raise ValueError("shell command contains an invalid argument")
        return value

    @model_validator(mode="after")
    def validate_script_checksum(self) -> Self:
        if self.script is None:
            if self.script_sha256 is not None:
                raise ValueError("script checksum requires script content")
            validate_shell_payload(self.command, None)
            return self
        if self.script_sha256 is None:
            raise ValueError("script checksum is required")
        actual = hashlib.sha256(self.script.encode("utf-8")).hexdigest()
        if actual != self.script_sha256:
            raise ValueError("script checksum does not match script content")
        validate_shell_payload(self.command, self.script)
        return self


class ShellKubernetesFacade(Protocol):
    """Minimal Kubernetes lifecycle seam needed by the shell sandbox."""

    async def create_config_map(
        self,
        namespace: str,
        config_map: kubernetes_client.V1ConfigMap,
    ) -> None: ...

    async def create_job(self, namespace: str, job: kubernetes_client.V1Job) -> None: ...

    async def wait_for_job(
        self,
        namespace: str,
        name: str,
        *,
        timeout_seconds: int,
        max_output_bytes: int,
    ) -> ShellExecutionOutput:
        """Capture stdout plus stderr within one combined source-side byte budget."""
        ...

    async def delete_config_map(self, namespace: str, name: str) -> None: ...

    async def delete_job(self, namespace: str, name: str) -> None: ...


class ShellSandbox:
    """Build and run one tightly bounded Job using an administrator-pinned image."""

    def __init__(
        self,
        facade: ShellKubernetesFacade,
        *,
        image: str,
        max_script_bytes: int = _DEFAULT_MAX_SCRIPT_BYTES,
        max_output_bytes: int = _DEFAULT_MAX_OUTPUT_BYTES,
        job_ttl_seconds: int = _DEFAULT_JOB_TTL_SECONDS,
        cpu_limit: str = _DEFAULT_CPU_LIMIT,
        memory_limit: str = _DEFAULT_MEMORY_LIMIT,
        service_account_name: str | None = None,
        cleanup_timeout_seconds: float = _DEFAULT_CLEANUP_TIMEOUT_SECONDS,
    ) -> None:
        if _IMAGE_DIGEST.fullmatch(image) is None:
            raise ValueError("shell sandbox image must use an immutable image digest")
        if max_script_bytes <= 0:
            raise ValueError("maximum shell script size must be positive")
        if max_output_bytes < 2:
            raise ValueError("maximum shell output size must be at least two bytes")
        if job_ttl_seconds <= 0:
            raise ValueError("shell Job TTL must be positive")
        if not cpu_limit.strip() or not memory_limit.strip():
            raise ValueError("shell resource limits must not be blank")
        if service_account_name is not None:
            raise ValueError("generic shell sandbox must not mount a service account token")
        if cleanup_timeout_seconds <= 0:
            raise ValueError("shell cleanup timeout must be positive")
        self._facade = facade
        self._image = image
        self._max_script_bytes = max_script_bytes
        self._max_output_bytes = max_output_bytes
        self._job_ttl_seconds = job_ttl_seconds
        self._cpu_limit = cpu_limit
        self._memory_limit = memory_limit
        self._cleanup_timeout_seconds = cleanup_timeout_seconds
        self._redactor = Redactor()

    def build_config_map(self, request: ShellRunRequest) -> kubernetes_client.V1ConfigMap:
        """Build an immutable, checksum-labelled ConfigMap for an optional script."""
        if request.script is None or request.script_sha256 is None:
            raise ValueError("script content and checksum are required")
        if len(request.script.encode("utf-8")) > self._max_script_bytes:
            raise ValueError("script exceeds the configured maximum size")
        return kubernetes_client.V1ConfigMap(
            api_version="v1",
            kind="ConfigMap",
            immutable=True,
            metadata=kubernetes_client.V1ObjectMeta(
                name=self._config_map_name(request),
                namespace=request.namespace,
                labels=self._labels(request),
                annotations={"tianji.io/script-sha256": request.script_sha256},
            ),
            data={"script": request.script},
        )

    def build_job(self, request: ShellRunRequest) -> kubernetes_client.V1Job:
        """Build a restricted Job that cannot select its own image or security settings."""
        if (
            request.script is not None
            and len(request.script.encode("utf-8")) > self._max_script_bytes
        ):
            raise ValueError("script exceeds the configured maximum size")
        volumes = [
            kubernetes_client.V1Volume(
                name="sandbox-tmp",
                empty_dir=kubernetes_client.V1EmptyDirVolumeSource(size_limit="64Mi"),
            )
        ]
        mounts = [
            kubernetes_client.V1VolumeMount(
                name="sandbox-tmp",
                mount_path="/tmp",
                read_only=False,
            )
        ]
        if request.script is not None:
            volumes.append(
                kubernetes_client.V1Volume(
                    name="sandbox-script",
                    config_map=kubernetes_client.V1ConfigMapVolumeSource(
                        name=self._config_map_name(request),
                        default_mode=0o555,
                        items=[
                            kubernetes_client.V1KeyToPath(
                                key="script",
                                path="script",
                                mode=0o555,
                            )
                        ],
                    ),
                )
            )
            mounts.insert(
                0,
                kubernetes_client.V1VolumeMount(
                    name="sandbox-script",
                    mount_path="/tianji/script",
                    read_only=True,
                ),
            )
        labels = self._labels(request)
        security_context = kubernetes_client.V1SecurityContext(
            allow_privilege_escalation=False,
            capabilities=kubernetes_client.V1Capabilities(drop=["ALL"]),
            privileged=False,
            read_only_root_filesystem=True,
            run_as_group=65532,
            run_as_non_root=True,
            run_as_user=65532,
            seccomp_profile=kubernetes_client.V1SeccompProfile(type="RuntimeDefault"),
        )
        container = kubernetes_client.V1Container(
            name="shell",
            image=self._image,
            image_pull_policy="IfNotPresent",
            command=list(request.command),
            resources=kubernetes_client.V1ResourceRequirements(
                limits={"cpu": self._cpu_limit, "memory": self._memory_limit},
                requests={"cpu": "50m", "memory": "64Mi"},
            ),
            security_context=security_context,
            stdin=False,
            stdin_once=False,
            tty=False,
            volume_mounts=mounts,
        )
        pod_spec = kubernetes_client.V1PodSpec(
            automount_service_account_token=False,
            containers=[container],
            enable_service_links=False,
            host_ipc=False,
            host_network=False,
            host_pid=False,
            restart_policy="Never",
            service_account_name=None,
            security_context=kubernetes_client.V1PodSecurityContext(
                run_as_group=65532,
                run_as_non_root=True,
                run_as_user=65532,
                seccomp_profile=kubernetes_client.V1SeccompProfile(type="RuntimeDefault"),
            ),
            termination_grace_period_seconds=5,
            volumes=volumes,
        )
        return kubernetes_client.V1Job(
            api_version="batch/v1",
            kind="Job",
            metadata=kubernetes_client.V1ObjectMeta(
                name=self._job_name(request),
                namespace=request.namespace,
                labels=labels,
            ),
            spec=kubernetes_client.V1JobSpec(
                active_deadline_seconds=request.timeout_seconds,
                backoff_limit=0,
                template=kubernetes_client.V1PodTemplateSpec(
                    metadata=kubernetes_client.V1ObjectMeta(labels=labels),
                    spec=pod_spec,
                ),
                ttl_seconds_after_finished=self._job_ttl_seconds,
            ),
        )

    async def run(self, request: ShellRunRequest) -> ToolResult:
        """Execute a Job, bound/redact output, and deterministically clean transient objects."""
        if request.namespace not in request.authorized_scope.namespaces:
            return ToolResult.failed(
                error_code="shell_scope_denied",
                retryable=False,
                summary="Shell namespace is outside the authorized scope.",
            )

        job_name = self._job_name(request)
        try:
            job = self.build_job(request)
            config_map = self.build_config_map(request) if request.script is not None else None
        except (TypeError, ValueError):
            return ToolResult.failed(
                error_code="invalid_shell_request",
                retryable=False,
                summary="Shell request violates the configured sandbox limits.",
            )
        config_map_attempted = False
        job_attempted = False
        cancelled = False
        cleanup_job = False
        result: ToolResult | None = None
        try:
            if config_map is not None:
                config_map_attempted = True
                await self._facade.create_config_map(request.namespace, config_map)
            job_attempted = True
            await self._facade.create_job(request.namespace, job)
            async with asyncio.timeout(request.timeout_seconds):
                output = await self._facade.wait_for_job(
                    request.namespace,
                    job_name,
                    timeout_seconds=request.timeout_seconds,
                    max_output_bytes=self._max_output_bytes,
                )
            result = self._result(output)
        except asyncio.CancelledError:
            cancelled = True
            cleanup_job = job_attempted
        except TimeoutError:
            cleanup_job = job_attempted
            result = ToolResult.failed(
                error_code="shell_timeout",
                retryable=False,
                summary="Shell execution exceeded its deadline.",
            )
        except Exception:  # noqa: BLE001 - Kubernetes boundary must normalize unsafe details
            cleanup_job = job_attempted
            result = ToolResult.failed(
                error_code="shell_execution_failed",
                retryable=False,
                summary="Shell execution failed inside the restricted sandbox.",
            )

        cleanup_failed = await self._cleanup(
            request,
            delete_job=cleanup_job,
            delete_config_map=config_map_attempted,
        )
        if cancelled:
            raise asyncio.CancelledError
        if cleanup_failed:
            return ToolResult.failed(
                error_code="shell_cleanup_failed",
                retryable=False,
                summary="Shell sandbox cleanup could not be confirmed.",
            )
        if result is None:
            return ToolResult.failed(
                error_code="shell_execution_failed",
                retryable=False,
                summary="Shell execution failed inside the restricted sandbox.",
            )
        return result

    async def _cleanup(
        self,
        request: ShellRunRequest,
        *,
        delete_job: bool,
        delete_config_map: bool,
    ) -> bool:
        async def perform() -> tuple[object, ...]:
            calls = []
            if delete_job:
                calls.append(self._facade.delete_job(request.namespace, self._job_name(request)))
            if delete_config_map:
                calls.append(
                    self._facade.delete_config_map(
                        request.namespace,
                        self._config_map_name(request),
                    )
                )
            if not calls:
                return ()
            return tuple(await asyncio.gather(*calls, return_exceptions=True))

        async def bounded_perform() -> tuple[object, ...]:
            try:
                async with asyncio.timeout(self._cleanup_timeout_seconds):
                    return await perform()
            except TimeoutError as error:
                return (error,)

        outcomes = await asyncio.shield(bounded_perform())
        return any(isinstance(outcome, BaseException) for outcome in outcomes)

    def _result(self, output: ShellExecutionOutput) -> ToolResult:
        redacted = self._redactor.redact({"stdout": output.stdout, "stderr": output.stderr})
        safe = json.loads(redacted.text)
        stdout, stderr, truncated = _bound_output_pair(
            str(safe["stdout"]),
            str(safe["stderr"]),
            max_bytes=self._max_output_bytes,
        )
        warnings = []
        if redacted.findings:
            warnings.append("redacted")
        if truncated:
            warnings.append("truncated")
        data = {"exit_code": output.exit_code, "stdout": stdout, "stderr": stderr}
        if output.exit_code == 0:
            return ToolResult.succeeded(
                summary="Shell diagnostic completed in the restricted sandbox.",
                data=data,
                warnings=tuple(warnings),
            )
        return ToolResult.failed(
            error_code="shell_nonzero_exit",
            retryable=False,
            summary="Shell diagnostic exited unsuccessfully in the restricted sandbox.",
            data=data,
            warnings=tuple(warnings),
        )

    def _labels(self, request: ShellRunRequest) -> dict[str, str]:
        return {
            "app.kubernetes.io/name": "tianji-shell-sandbox",
            "app.kubernetes.io/managed-by": "tianji-ops-agent",
            "tianji.io/call-id-hash": hashlib.sha256(request.call_id.encode()).hexdigest()[:16],
        }

    def _job_name(self, request: ShellRunRequest) -> str:
        return _object_name("tianji-shell", request.call_id)

    def _config_map_name(self, request: ShellRunRequest) -> str:
        return f"{self._job_name(request)}-script"


def _object_name(prefix: str, value: str) -> str:
    normalized = _DNS_LABEL_UNSAFE.sub("-", value.lower()).strip("-")
    if not normalized:
        normalized = hashlib.sha256(value.encode()).hexdigest()[:12]
    candidate = f"{prefix}-{normalized}"
    if len(candidate) <= 56 and value == normalized:
        return candidate
    digest = hashlib.sha256(value.encode()).hexdigest()[:8]
    return f"{candidate[:47].rstrip('-')}-{digest}"


def _bound_output_pair(stdout: str, stderr: str, *, max_bytes: int) -> tuple[str, str, bool]:
    stdout_bytes = len(stdout.encode("utf-8"))
    stderr_bytes = len(stderr.encode("utf-8"))
    if stdout_bytes + stderr_bytes <= max_bytes:
        return stdout, stderr, False
    stdout_budget = max_bytes // 2
    stderr_budget = max_bytes - stdout_budget
    bounded_stdout, stdout_truncated = bound_text(stdout, max_bytes=stdout_budget)
    bounded_stderr, stderr_truncated = bound_text(stderr, max_bytes=stderr_budget)
    return bounded_stdout, bounded_stderr, stdout_truncated or stderr_truncated
