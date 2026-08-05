import re
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import Enum
from types import MappingProxyType
from typing import Literal, Self, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    field_serializer,
    field_validator,
)

_JSON_OBJECT_ADAPTER = TypeAdapter(dict[str, JsonValue])
MAX_EVIDENCE_URI_BYTES = 128
MAX_REDACTION_VERSION_BYTES = 64
_EVIDENCE_URI_PATTERN = re.compile(
    r"evidence://[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)+"
)
_REDACTION_VERSION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class DomainModel(BaseModel):
    """Base type for immutable domain values."""

    model_config = ConfigDict(frozen=True)


class SnapshotModel(DomainModel):
    """Frozen domain value whose validated copies cannot bypass nested freezing."""

    def model_copy(
        self,
        *,
        update: Mapping[str, object] | None = None,
        deep: bool = False,
    ) -> Self:
        if update is None and not deep:
            return super().model_copy()
        values = {name: getattr(self, name) for name in type(self).model_fields}
        if update is not None:
            values.update(update)
        return type(self).model_validate(values)


class Actor(DomainModel):
    id: str
    organization_id: str
    roles: frozenset[str] = frozenset()


class Scope(DomainModel):
    organization_id: str
    environment: str | None = None
    cluster: str | None = None
    namespaces: tuple[str, ...] = ()

    @field_validator("environment", "cluster", mode="after")
    @classmethod
    def normalize_optional_dimension(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("scope dimensions must not be blank")
        return normalized

    @field_validator("namespaces", mode="after")
    @classmethod
    def normalize_namespaces(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(namespace.strip() for namespace in value)
        if any(not namespace for namespace in normalized):
            raise ValueError("scope namespaces must not be blank")
        return normalized


class RiskLevel(str, Enum):
    """Policy risk assigned after the target impact is known."""

    READ = "read"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    UNKNOWN = "unknown"


class PolicyAction(str, Enum):
    """Deterministic action selected by a policy rule."""

    ALLOW = "allow"
    APPROVAL = "approval"
    DENY = "deny"


class ToolCall(SnapshotModel):
    """One structured request entering the governed tool boundary."""

    id: str
    name: str
    arguments: Mapping[str, object]
    actor: Actor
    scope: Scope
    source: Literal["interactive", "automation", "skill"] = "interactive"
    policy_profile: str = "default"

    @field_validator("arguments", mode="after")
    @classmethod
    def freeze_arguments(cls, value: Mapping[str, object]) -> Mapping[str, object]:
        return freeze_json_mapping(value)

    @field_serializer("arguments")
    def serialize_arguments(self, value: Mapping[str, object]) -> dict[str, object]:
        return cast(dict[str, object], thaw_json_value(value))


class EvidenceRef(SnapshotModel):
    """Stable reference to evidence retained outside the model context."""

    uri: str
    source: Literal["kubernetes", "prometheus", "loki", "change"]
    captured_at: datetime
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    redaction_version: str = Field(min_length=1)

    @field_validator("uri", mode="after")
    @classmethod
    def bound_uri(cls, value: str) -> str:
        return validate_evidence_uri(value)

    @field_validator("redaction_version", mode="after")
    @classmethod
    def bound_redaction_version(cls, value: str) -> str:
        return validate_redaction_version(value)


class ToolResult(SnapshotModel):
    """Provider-independent result returned by every tool implementation."""

    status: Literal["success", "partial", "denied", "waiting_approval", "failed"]
    summary: str
    data: Mapping[str, object] = Field(default_factory=dict)
    evidence_refs: tuple[EvidenceRef, ...] = ()
    warnings: tuple[str, ...] = ()
    retryable: bool = False
    error_code: str | None = None

    @field_validator("data", mode="after")
    @classmethod
    def freeze_data(cls, value: Mapping[str, object]) -> Mapping[str, object]:
        return freeze_json_mapping(value)

    @field_serializer("data")
    def serialize_data(self, value: Mapping[str, object]) -> dict[str, object]:
        return cast(dict[str, object], thaw_json_value(value))

    @classmethod
    def succeeded(
        cls,
        *,
        summary: str,
        data: Mapping[str, object] | None = None,
        evidence_refs: tuple[EvidenceRef, ...] = (),
        warnings: tuple[str, ...] = (),
    ) -> Self:
        return cls(
            status="success",
            summary=summary,
            data=data or {},
            evidence_refs=evidence_refs,
            warnings=warnings,
        )

    @classmethod
    def failed(
        cls,
        *,
        error_code: str,
        retryable: bool,
        summary: str = "Tool execution failed.",
        data: Mapping[str, object] | None = None,
        warnings: tuple[str, ...] = (),
    ) -> Self:
        return cls(
            status="failed",
            summary=summary,
            data=data or {},
            warnings=warnings,
            retryable=retryable,
            error_code=error_code,
        )


class PolicyDecision(SnapshotModel):
    """Explainable result of one deterministic policy evaluation."""

    action: PolicyAction
    risk: RiskLevel
    rule_id: str
    reason: str


class ImpactAssessment(SnapshotModel):
    """Trusted dynamic impact facts calculated before policy evaluation."""

    risk: RiskLevel
    target_count: int | None = None
    reasons: tuple[str, ...] = ()


class ApprovalRequest(SnapshotModel):
    """Immutable approval snapshot returned instead of invoking a tool."""

    id: str
    call: ToolCall
    decision: PolicyDecision


class PolicyDenied(SnapshotModel):
    """Structured denial that the Agent can safely explain."""

    call_id: str
    tool_name: str
    rule_id: str
    reason: str
    risk: RiskLevel


AuditOutcome = Literal[
    "unknown_tool",
    "validation_failed",
    "authorization_denied",
    "denied",
    "waiting_approval",
    "completed",
]


class AuditEvent(SnapshotModel):
    """Append-only record of one terminal gateway outcome."""

    call: ToolCall
    outcome: AuditOutcome
    decision: PolicyDecision | None = None
    result: ToolResult | ApprovalRequest | PolicyDenied
    attempts: int = 0
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def freeze_json_mapping(value: Mapping[str, object]) -> Mapping[str, object]:
    # Thaw first: Pydantic tool adapters coerce tuple-typed arguments (e.g.
    # ShellRunInput.command) before a ToolCall is built, and JsonValue treats
    # tuples as non-JSON. Normalizing to list-equivalents keeps the JSON-safety
    # check honest while accepting already-frozen argument values.
    validated = _JSON_OBJECT_ADAPTER.validate_python(thaw_json_value(value))
    return MappingProxyType({key: _deep_freeze(item) for key, item in validated.items()})


def _deep_freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _deep_freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(_deep_freeze(item) for item in value)
    return value


def validate_evidence_uri(value: str) -> str:
    """Validate a canonical evidence URI whose JSON representation needs no escaping."""
    if _EVIDENCE_URI_PATTERN.fullmatch(value) is None:
        raise ValueError("evidence URI must use canonical unreserved ASCII characters")
    if len(value) > MAX_EVIDENCE_URI_BYTES:
        raise ValueError("evidence URI is too large")
    return value


def validate_redaction_version(value: str) -> str:
    """Validate a canonical ASCII version identifier safe for bounded JSON envelopes."""
    if _REDACTION_VERSION_PATTERN.fullmatch(value) is None:
        raise ValueError("redaction version must be a canonical ASCII identifier")
    if len(value) > MAX_REDACTION_VERSION_BYTES:
        raise ValueError("redaction version is too large")
    return value


def thaw_json_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): thaw_json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_json_value(item) for item in value]
    return value
