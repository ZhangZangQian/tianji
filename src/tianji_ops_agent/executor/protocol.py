"""Strict, versioned, credential-free JSON messages for Cluster Executors."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Literal, cast

from pydantic import ConfigDict, field_serializer, field_validator, model_validator

from tianji_ops_agent.domain.models import (
    EvidenceRef,
    SnapshotModel,
    ToolResult,
    freeze_json_mapping,
    thaw_json_value,
)

PROTOCOL_VERSION = "1"
_CANONICAL_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NON_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")
_BEARER_VALUE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
_KUBECONFIG_VALUE = re.compile(r"(?is)\bapiVersion\s*:\s*v1\b.*\bclusters\s*:")
_FORBIDDEN_CREDENTIAL_KEYS = frozenset(
    {
        "apikey",
        "authorization",
        "bearertoken",
        "clientsecret",
        "credential",
        "credentials",
        "kubeconfig",
        "password",
        "passwd",
        "privatekey",
        "refreshtoken",
        "token",
        "accesstoken",
    }
)


class ExecutorWireModel(SnapshotModel):
    """Base for immutable wire objects that reject undeclared fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class VersionedMessage(ExecutorWireModel):
    protocol_version: str

    @field_validator("protocol_version", mode="after")
    @classmethod
    def validate_protocol_version(cls, value: str) -> str:
        return _canonical_identifier(value, "protocol version")


class ClusterWideMutationGrant(ExecutorWireModel):
    """Short-lived policy grant narrowly bound to one cluster-wide mutation call."""

    grant_version: str = "1"
    organization_id: str
    cluster_id: str
    call_id: str
    policy_rule_id: str
    issued_at: datetime
    expires_at: datetime

    @field_validator(
        "grant_version",
        "organization_id",
        "cluster_id",
        "call_id",
        "policy_rule_id",
        mode="after",
    )
    @classmethod
    def validate_identifiers(cls, value: str) -> str:
        return _canonical_identifier(value, "cluster-wide mutation grant identifier")

    @field_validator("issued_at", "expires_at", mode="after")
    @classmethod
    def canonicalize_times(cls, value: datetime) -> datetime:
        return _aware_utc(value, "cluster-wide mutation grant time")

    @model_validator(mode="after")
    def validate_time_window(self) -> ClusterWideMutationGrant:
        if self.expires_at <= self.issued_at:
            raise ValueError("cluster-wide mutation grant must expire after issuance")
        return self

    @field_serializer("issued_at", "expires_at")
    def serialize_times(self, value: datetime) -> str:
        return _utc_text(value)


class ExecutorAuthorization(ExecutorWireModel):
    """Credential-free authorization claims already approved by the control plane."""

    organization_id: str
    actor_id: str
    environment: str | None = None
    namespaces: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    cluster_wide_mutation_grant: ClusterWideMutationGrant | None = None

    @field_validator("organization_id", "actor_id", mode="after")
    @classmethod
    def validate_required_identifiers(cls, value: str) -> str:
        return _canonical_identifier(value, "authorization identifier")

    @field_validator("environment", mode="after")
    @classmethod
    def validate_environment(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _canonical_identifier(value, "environment")

    @field_validator("namespaces", "roles", mode="after")
    @classmethod
    def canonicalize_claims(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        canonical = (_canonical_identifier(value, "authorization claim") for value in values)
        return tuple(sorted(set(canonical)))


class ExecutorHello(VersionedMessage):
    organization_id: str
    cluster_id: str
    executor_id: str
    started_at: datetime
    capabilities: tuple[str, ...] = ()

    @field_validator("organization_id", "cluster_id", "executor_id", mode="after")
    @classmethod
    def validate_identity(cls, value: str) -> str:
        return _canonical_identifier(value, "executor identity")

    @field_validator("started_at", mode="after")
    @classmethod
    def canonicalize_started_at(cls, value: datetime) -> datetime:
        return _aware_utc(value, "executor start time")

    @field_validator("capabilities", mode="after")
    @classmethod
    def canonicalize_capabilities(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        canonical = (_canonical_identifier(value, "capability") for value in values)
        return tuple(sorted(set(canonical)))

    @field_serializer("started_at")
    def serialize_started_at(self, value: datetime) -> str:
        return _utc_text(value)


class ExecuteRequest(VersionedMessage):
    call_id: str
    cluster_id: str
    organization_id: str | None = None
    tool: str
    arguments: Mapping[str, object]
    deadline: datetime
    idempotency_key: str | None = None
    operation_kind: Literal["read", "mutation"] = "mutation"
    authorized_scope: ExecutorAuthorization | None = None
    locale: str = "en-US"

    @field_validator("call_id", "cluster_id", "tool", mode="after")
    @classmethod
    def validate_required_identifiers(cls, value: str) -> str:
        return _canonical_identifier(value, "execute request identifier")

    @field_validator("organization_id", "idempotency_key", mode="after")
    @classmethod
    def validate_optional_identifiers(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _canonical_identifier(value, "execute request identifier")

    @field_validator("arguments", mode="after")
    @classmethod
    def freeze_arguments(cls, value: Mapping[str, object]) -> Mapping[str, object]:
        _reject_credentials(value)
        return freeze_json_mapping(value)

    @field_validator("deadline", mode="after")
    @classmethod
    def canonicalize_deadline(cls, value: datetime) -> datetime:
        return _aware_utc(value, "execute deadline")

    @model_validator(mode="after")
    def validate_authorization_organization(self) -> ExecuteRequest:
        if (
            self.organization_id is not None
            and self.authorized_scope is not None
            and self.organization_id != self.authorized_scope.organization_id
        ):
            raise ValueError("request organization must match authorized scope")
        return self

    @field_serializer("arguments")
    def serialize_arguments(self, value: Mapping[str, object]) -> dict[str, object]:
        return cast(dict[str, object], thaw_json_value(value))

    @field_serializer("deadline")
    def serialize_deadline(self, value: datetime) -> str:
        return _utc_text(value)


class ExecuteResult(VersionedMessage):
    call_id: str
    completed_at: datetime
    result: ToolResult

    @field_validator("call_id", mode="after")
    @classmethod
    def validate_call_id(cls, value: str) -> str:
        return _canonical_identifier(value, "result call ID")

    @field_validator("completed_at", mode="after")
    @classmethod
    def canonicalize_completed_at(cls, value: datetime) -> datetime:
        return _aware_utc(value, "result completion time")

    @field_validator("result", mode="after")
    @classmethod
    def reject_credential_result(cls, value: ToolResult) -> ToolResult:
        _reject_credentials(value.model_dump(mode="json"))
        return value

    @field_validator("result", mode="before")
    @classmethod
    def reject_unknown_result_fields(cls, value: object) -> object:
        _reject_credentials(value)
        if isinstance(value, Mapping):
            _reject_unknown_fields(value, frozenset(ToolResult.model_fields), "tool result")
            evidence_refs = value.get("evidence_refs", ())
            if isinstance(evidence_refs, (list, tuple)):
                for evidence in evidence_refs:
                    if isinstance(evidence, Mapping):
                        _reject_unknown_fields(
                            evidence,
                            frozenset(EvidenceRef.model_fields),
                            "evidence reference",
                        )
        return value

    @field_serializer("completed_at")
    def serialize_completed_at(self, value: datetime) -> str:
        return _utc_text(value)


class ExecutorHeartbeat(VersionedMessage):
    organization_id: str
    cluster_id: str
    executor_id: str
    connection_generation: str | None = None
    sent_at: datetime
    active_call_ids: tuple[str, ...] = ()

    @field_validator("organization_id", "cluster_id", "executor_id", mode="after")
    @classmethod
    def validate_identity(cls, value: str) -> str:
        return _canonical_identifier(value, "heartbeat identity")

    @field_validator("connection_generation", mode="after")
    @classmethod
    def validate_connection_generation(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _canonical_identifier(value, "connection generation")

    @field_validator("sent_at", mode="after")
    @classmethod
    def canonicalize_sent_at(cls, value: datetime) -> datetime:
        return _aware_utc(value, "heartbeat time")

    @field_validator("active_call_ids", mode="after")
    @classmethod
    def canonicalize_active_calls(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        canonical = (_canonical_identifier(value, "active call ID") for value in values)
        return tuple(sorted(set(canonical)))

    @field_serializer("sent_at")
    def serialize_sent_at(self, value: datetime) -> str:
        return _utc_text(value)


def _canonical_identifier(value: str, label: str) -> str:
    normalized = value.strip()
    if _CANONICAL_IDENTIFIER.fullmatch(normalized) is None:
        raise ValueError(f"{label} must be a canonical identifier")
    return normalized


def _aware_utc(value: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must include a timezone")
    return value.astimezone(UTC)


def _utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _credential_key(value: object) -> str:
    separated = _CAMEL_BOUNDARY.sub("_", str(value))
    return _NON_ALPHANUMERIC.sub("", separated.lower())


def _reject_credentials(value: object) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if _credential_key(key) in _FORBIDDEN_CREDENTIAL_KEYS:
                raise ValueError("executor messages must not contain credentials")
            _reject_credentials(item)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _reject_credentials(item)
        return
    if isinstance(value, str) and (
        _BEARER_VALUE.search(value) is not None or _KUBECONFIG_VALUE.search(value) is not None
    ):
        raise ValueError("executor messages must not contain credentials")


def _reject_unknown_fields(value: Mapping[object, object], allowed: frozenset[str], label: str) -> None:
    unknown = {str(key) for key in value}.difference(allowed)
    if unknown:
        raise ValueError(f"{label} contains unknown fields")
