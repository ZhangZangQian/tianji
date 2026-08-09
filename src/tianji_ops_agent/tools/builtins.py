"""The six stable, framework-neutral meta-tools exposed to the operations Agent."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from enum import Enum
from typing import Any, Literal, Protocol, Self, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.config import ExtraValues

from tianji_ops_agent.domain.models import (
    Actor,
    ImpactAssessment,
    RiskLevel,
    Scope,
    ToolCall,
    ToolResult,
)
from tianji_ops_agent.i18n import tr
from tianji_ops_agent.tools.gateway import active_locale
from tianji_ops_agent.tools.registry import ToolRegistry, ToolSpec
from tianji_ops_agent.tools.shell_security import (
    sanitize_shell_validation_error,
    validate_shell_payload,
)

_BUILTIN_NAMES = frozenset(
    {
        "discover",
        "resource_query",
        "telemetry_query",
        "change_query",
        "resource_change",
        "shell_run",
    }
)


class StrictToolInput(BaseModel):
    """Immutable Agent-visible input that rejects undeclared fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class DiscoverInput(StrictToolInput):
    pass


class ResourceQueryInput(StrictToolInput):
    operation: Literal["discover", "get", "list", "events", "diff"] = Field(
        default="get",
        description=(
            "Kubernetes read operation: discover lists available API resource Kinds; get "
            "retrieves one named resource; list returns matching resources; events returns "
            "Kubernetes Events; diff compares a named resource with baseline."
        ),
    )
    kind: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description=(
            "Exact singular PascalCase Kubernetes Kind, for example Node, Pod, or Deployment. "
            "Do not pass kubectl-style lowercase or plural resource names such as node or nodes."
        ),
        examples=["Node", "Pod", "Deployment"],
    )
    api_version: str | None = Field(
        default=None,
        description="Kubernetes API version used to disambiguate a Kind.",
        examples=["v1", "apps/v1"],
    )
    namespace: str | None = Field(
        default=None,
        description=(
            "Namespace for namespaced resources. Omit it for cluster-scoped resources such as Node."
        ),
    )
    name: str | None = Field(
        default=None,
        description="Resource name required by get and diff operations.",
    )
    label_selector: str | None = Field(
        default=None,
        description="Kubernetes label selector used by list, for example app=api.",
    )
    field_selector: str | None = Field(
        default=None,
        description="Kubernetes field selector used by list.",
    )
    limit: int = Field(
        default=100,
        ge=1,
        le=1_000,
        description="Maximum number of list or event results to return.",
    )
    baseline: Mapping[str, object] | None = Field(
        default=None,
        description="Baseline Kubernetes resource snapshot required by diff.",
    )


class TelemetryQueryInput(StrictToolInput):
    source: Literal["prometheus", "loki"]
    expression: str = Field(min_length=1, max_length=16_384)
    start: str = Field(min_length=1, max_length=128)
    end: str = Field(min_length=1, max_length=128)


class ChangeQueryInput(StrictToolInput):
    workload: str = Field(min_length=1, max_length=253)
    start: str = Field(min_length=1, max_length=128)
    end: str = Field(min_length=1, max_length=128)


class ResourceChangeInput(StrictToolInput):
    phase: Literal["preview", "apply"] = "preview"
    operation: Literal["patch", "scale", "rollout_restart", "delete"]
    kind: str = Field(min_length=1, max_length=128)
    api_version: str | None = None
    namespace: str | None = None
    name: str = Field(min_length=1, max_length=253)
    patch: Mapping[str, object] | None = None
    replicas: int | None = Field(default=None, ge=0)
    restart_at: str | None = None
    expected_resource_version: str | None = None
    allow_missing_resource_version: bool = False
    dry_run_result_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str | None = None


class ShellClassification(str, Enum):
    READ_ONLY = "read_only"
    MUTATION = "mutation"
    UNKNOWN = "unknown"


class ShellRunInput(StrictToolInput):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    command: tuple[str, ...]
    namespace: str = Field(
        min_length=1,
        max_length=63,
        pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$",
    )
    classification: ShellClassification = ShellClassification.UNKNOWN
    script: str | None = None
    script_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    timeout_seconds: int = Field(default=60, ge=1, le=900)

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
        raise RuntimeError("unreachable shell input validation state")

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
        if not value or len(value) > 128:
            raise ValueError("shell command argument vector has an invalid size")
        if any(
            not member or "\x00" in member or len(member.encode("utf-8")) > 4_096
            for member in value
        ):
            raise ValueError("shell command contains an invalid argument")
        return value

    @model_validator(mode="after")
    def validate_script_pair(self) -> ShellRunInput:
        if (self.script is None) != (self.script_sha256 is None):
            raise ValueError("script content and checksum must be supplied together")
        if self.script is not None and self.script_sha256 is not None:
            actual = hashlib.sha256(self.script.encode("utf-8")).hexdigest()
            if actual != self.script_sha256:
                raise ValueError("script checksum does not match script content")
        validate_shell_payload(self.command, self.script)
        return self


class CapabilityCatalog(Protocol):
    async def discover(self, *, actor: Actor, scope: Scope) -> ToolResult: ...


class ClusterToolGateway(Protocol):
    async def execute(
        self,
        cluster_id: str,
        call: ToolCall,
        *,
        locale: str = "en-US",
    ) -> ToolResult: ...


class TelemetryAdapter(Protocol):
    async def query(self, *, expression: str, start: str, end: str) -> ToolResult: ...


class ChangeEvidence(Protocol):
    async def search(
        self,
        *,
        cluster: str,
        workload: str,
        start: str,
        end: str,
    ) -> ToolResult: ...


class ShellCommandClassifier(Protocol):
    """Administrator-owned classifier; model claims are never trusted as its output."""

    def classify(
        self,
        *,
        command: tuple[str, ...],
        script_sha256: str | None,
    ) -> ShellClassification: ...


class BuiltInToolSet:
    """Register exactly six thin tools while retaining ToolGateway governance."""

    def __init__(
        self,
        *,
        capability_catalog: CapabilityCatalog,
        cluster_gateway: ClusterToolGateway,
        prometheus: TelemetryAdapter,
        loki: TelemetryAdapter,
        change_evidence: ChangeEvidence,
        shell_classifier: ShellCommandClassifier,
    ) -> None:
        self._capability_catalog = capability_catalog
        self._cluster_gateway = cluster_gateway
        self._prometheus = prometheus
        self._loki = loki
        self._change_evidence = change_evidence
        self._shell_classifier = shell_classifier

    def names(self) -> set[str]:
        return set(_BUILTIN_NAMES)

    def register(self, registry: ToolRegistry) -> None:
        """Register the stable schemas and contextual implementations once."""
        registry.register(
            _spec(
                "discover",
                DiscoverInput,
                "read",
                RiskLevel.READ,
                reversible=True,
                description=(
                    "List configured Kubernetes clusters visible to the current organization. "
                    "Use this tool to answer which clusters are available."
                ),
            ),
            contextual_implementation=self._discover,
        )
        registry.register(
            _spec(
                "resource_query",
                ResourceQueryInput,
                "read",
                RiskLevel.READ,
                reversible=True,
                description=(
                    "Query Kubernetes resources inside a selected cluster. Pass kind as the exact "
                    "singular PascalCase Kubernetes Kind, for example Node rather than nodes. If the "
                    "Kind is unknown, call this tool with operation='discover' first."
                ),
            ),
            contextual_implementation=self._resource_query,
        )
        registry.register(
            _spec(
                "telemetry_query",
                TelemetryQueryInput,
                "read",
                RiskLevel.READ,
                reversible=True,
                description=(
                    "Query Prometheus metrics or Loki logs for a supplied expression and time range."
                ),
            ),
            contextual_implementation=self._telemetry_query,
        )
        registry.register(
            _spec(
                "change_query",
                ChangeQueryInput,
                "read",
                RiskLevel.READ,
                reversible=True,
                description=(
                    "Query code, configuration, build, and deployment changes for a workload "
                    "in a selected cluster and time range."
                ),
            ),
            contextual_implementation=self._change_query,
        )
        registry.register(
            _spec(
                "resource_change",
                ResourceChangeInput,
                "change",
                RiskLevel.LOW,
                reversible=True,
                supports_dry_run=True,
                description=(
                    "Preview or apply a structured change to one Kubernetes resource inside a "
                    "selected cluster."
                ),
            ),
            contextual_implementation=self._resource_change,
            impact_analyzer=_resource_change_impact,
        )
        registry.register(
            _spec(
                "shell_run",
                ShellRunInput,
                "shell",
                RiskLevel.UNKNOWN,
                description=(
                    "Run an administrator-classified diagnostic command in an isolated environment "
                    "inside a selected cluster."
                ),
            ),
            contextual_implementation=self._shell_run,
            impact_analyzer=self._shell_impact,
        )

    async def _discover(self, arguments: BaseModel, call: ToolCall) -> ToolResult:
        _expect(arguments, DiscoverInput)
        return await self._capability_catalog.discover(actor=call.actor, scope=call.scope)

    async def _resource_query(self, arguments: BaseModel, call: ToolCall) -> ToolResult:
        values = _expect(arguments, ResourceQueryInput)
        failure = _cluster_scope_failure(call, values.namespace, locale=active_locale())
        if failure is not None:
            return failure
        return await self._cluster_gateway.execute(
            cast(str, call.scope.cluster),
            call,
            locale=active_locale(),
        )

    async def _telemetry_query(self, arguments: BaseModel, call: ToolCall) -> ToolResult:
        del call
        values = _expect(arguments, TelemetryQueryInput)
        adapter = self._prometheus if values.source == "prometheus" else self._loki
        return await adapter.query(
            expression=values.expression,
            start=values.start,
            end=values.end,
        )

    async def _change_query(self, arguments: BaseModel, call: ToolCall) -> ToolResult:
        values = _expect(arguments, ChangeQueryInput)
        if call.scope.cluster is None:
            return _missing_cluster(active_locale())
        return await self._change_evidence.search(
            cluster=call.scope.cluster,
            workload=values.workload,
            start=values.start,
            end=values.end,
        )

    async def _resource_change(self, arguments: BaseModel, call: ToolCall) -> ToolResult:
        values = _expect(arguments, ResourceChangeInput)
        failure = _cluster_scope_failure(call, values.namespace, locale=active_locale())
        if failure is not None:
            return failure
        return await self._cluster_gateway.execute(
            cast(str, call.scope.cluster),
            call,
            locale=active_locale(),
        )

    async def _shell_run(self, arguments: BaseModel, call: ToolCall) -> ToolResult:
        values = _expect(arguments, ShellRunInput)
        failure = _cluster_scope_failure(call, values.namespace, locale=active_locale())
        if failure is not None:
            return failure
        return await self._cluster_gateway.execute(
            cast(str, call.scope.cluster),
            call,
            locale=active_locale(),
        )

    def _shell_impact(
        self,
        spec: ToolSpec,
        call: ToolCall,
        arguments: Mapping[str, object],
    ) -> ImpactAssessment:
        del spec, call
        command_value = arguments.get("command")
        command = (
            tuple(str(member) for member in command_value)
            if isinstance(command_value, list | tuple)
            else ()
        )
        script_sha256 = arguments.get("script_sha256")
        classification = self._shell_classifier.classify(
            command=command,
            script_sha256=script_sha256 if isinstance(script_sha256, str) else None,
        )
        if classification is ShellClassification.READ_ONLY:
            return ImpactAssessment(
                risk=RiskLevel.READ,
                target_count=1,
                reasons=("administrator classified shell command as read-only",),
            )
        if classification is ShellClassification.MUTATION:
            return ImpactAssessment(
                risk=RiskLevel.MEDIUM,
                target_count=1,
                reasons=("administrator classified shell command as mutation-capable",),
            )
        return ImpactAssessment(
            risk=RiskLevel.UNKNOWN,
            reasons=("shell command has no administrator classification",),
        )


def _spec(
    name: str,
    input_model: type[BaseModel],
    capability: Literal["read", "change", "shell"],
    default_risk: RiskLevel,
    *,
    reversible: bool = False,
    supports_dry_run: bool = False,
    description: str | None = None,
) -> ToolSpec:
    return ToolSpec(
        name=name,
        input_model=input_model,
        capability=capability,
        default_risk=default_risk,
        reversible=reversible,
        supports_dry_run=supports_dry_run,
        description=description,
    )


def _expect[T: BaseModel](arguments: BaseModel, expected: type[T]) -> T:
    if not isinstance(arguments, expected):
        raise TypeError("registered tool received the wrong validated input model")
    return arguments


def _cluster_scope_failure(
    call: ToolCall,
    namespace: str | None,
    *,
    locale: str,
) -> ToolResult | None:
    if call.scope.cluster is None:
        return _missing_cluster(locale)
    if namespace is not None and namespace not in call.scope.namespaces:
        return ToolResult.failed(
            error_code="tool_namespace_scope_denied",
            retryable=False,
            summary=tr("tools.namespace_scope_denied", locale),
        )
    return None


def _missing_cluster(locale: str) -> ToolResult:
    return ToolResult.failed(
        error_code="tool_cluster_scope_required",
        retryable=False,
        summary=tr("tools.cluster_scope_required", locale),
    )


def _resource_change_impact(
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
        reasons=("structured resource change is bound to one named resource",),
    )
