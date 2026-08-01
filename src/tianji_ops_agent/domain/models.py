from datetime import UTC, datetime
from enum import Enum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field


class DomainModel(BaseModel):
    """Base type for immutable domain values."""

    model_config = ConfigDict(frozen=True)


class Actor(DomainModel):
    id: str
    organization_id: str
    roles: frozenset[str] = frozenset()


class Scope(DomainModel):
    organization_id: str
    environment: str | None = None
    cluster: str | None = None
    namespaces: tuple[str, ...] = ()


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


class ToolCall(DomainModel):
    """One structured request entering the governed tool boundary."""

    id: str
    name: str
    arguments: dict[str, object]
    actor: Actor
    scope: Scope
    source: Literal["interactive", "automation", "skill"] = "interactive"
    policy_profile: str = "default"


class ToolResult(DomainModel):
    """Provider-independent result returned by every tool implementation."""

    status: Literal["success", "partial", "denied", "waiting_approval", "failed"]
    summary: str
    data: dict[str, object] = Field(default_factory=dict)
    evidence_refs: tuple[object, ...] = ()
    warnings: tuple[str, ...] = ()
    retryable: bool = False
    error_code: str | None = None

    @classmethod
    def succeeded(
        cls,
        *,
        summary: str,
        data: dict[str, object] | None = None,
        evidence_refs: tuple[object, ...] = (),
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
        data: dict[str, object] | None = None,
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


class PolicyDecision(DomainModel):
    """Explainable result of one deterministic policy evaluation."""

    action: PolicyAction
    risk: RiskLevel
    rule_id: str
    reason: str


class ApprovalRequest(DomainModel):
    """Immutable approval snapshot returned instead of invoking a tool."""

    id: str
    call: ToolCall
    decision: PolicyDecision


class PolicyDenied(DomainModel):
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


class AuditEvent(DomainModel):
    """Append-only record of one terminal gateway outcome."""

    call: ToolCall
    outcome: AuditOutcome
    decision: PolicyDecision | None = None
    result: ToolResult | ApprovalRequest | PolicyDenied
    attempts: int = 0
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
