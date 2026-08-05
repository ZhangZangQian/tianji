"""Framework-neutral Alertmanager normalization and incident deduplication."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from tianji_ops_agent.domain.states import ConversationStatus
from tianji_ops_agent.evidence.bounds import (
    JsonBounder,
    JsonBounds,
    bound_text,
    fit_json_bytes,
    serialized_json_size,
)
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.sessions.repository import ApplicationEventRecord, ConversationRecord
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.repositories import (
    ClusterRecord,
    IncidentRecord,
    RepositoryBundle,
    WebhookCredentialRecord,
    WebhookCredentialRepository,
)

_ALERT_STATUSES = frozenset({"firing", "resolved"})
_TOKEN_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,64}")
_RFC3339_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")
_TOKEN_VERSION = "v1"
_MAX_TOKEN_SECRET_BYTES = 256
_MAX_ALERTS_PER_BATCH = 100
_MAX_LABELS = 128
_MAX_LABEL_KEY_BYTES = 128
_MAX_LABEL_VALUE_BYTES = 2_048
_MAX_ALERT_NAME_BYTES = 512
_MAX_CLUSTER_VALUE_BYTES = 512
_MAX_INPUT_JSON_BYTES = 1_048_576
_MAX_INPUT_JSON_DEPTH = 16
_MAX_INPUT_JSON_ITEMS = 25_000
_MAX_PERSISTED_ALERT_BYTES = 32_768
_PERSISTED_ALERT_PROTECTED_FIELDS = frozenset(
    {
        "source",
        "version",
        "status",
        "alert_name",
        "cluster_id",
        "cluster_external_id",
        "starts_at",
        "ends_at",
    }
)
_ALERT_JSON_BOUNDS = JsonBounds(
    max_total_items=256,
    max_mapping_items=128,
    max_depth=6,
    max_string_bytes=8_192,
)
_DUMMY_CREDENTIAL = WebhookCredentialRecord.from_secret(
    organization_id="00000000-0000-0000-0000-000000000000",
    token_id="dummy_token_id",
    secret="dummy-secret-value-for-constant-time-verification",
    iterations=600_000,
    credential_id="00000000-0000-0000-0000-000000000001",
    salt=b"tianji-dummy-salt",
)


class AlertValidationError(ValueError):
    """The authenticated webhook body cannot produce an unambiguous incident identity."""

    def __init__(
        self,
        message: str = "",
        *,
        message_key: str | None = None,
        message_params: Mapping[str, object] | None = None,
    ) -> None:
        self.message_key = message_key
        self.message_params = dict(message_params or {})
        super().__init__(message or message_key or "invalid alert payload")


class WebhookAuthenticationError(ValueError):
    """The webhook credential is missing, malformed, inactive, or incorrect."""


@dataclass(frozen=True)
class IncidentIngestionConfig:
    """Administrator-controlled identity labels for generic Alertmanager ingestion."""

    cluster_label_keys: tuple[str, ...] = ("cluster",)
    volatile_label_keys: frozenset[str] = frozenset()
    alert_name_label: str = "alertname"

    def __post_init__(self) -> None:
        cluster_keys = tuple(key.strip() for key in self.cluster_label_keys)
        if not cluster_keys or any(not key for key in cluster_keys):
            raise ValueError("at least one non-blank cluster label key is required")
        if len(set(cluster_keys)) != len(cluster_keys):
            raise ValueError("cluster label keys must be unique")
        alert_name_label = self.alert_name_label.strip()
        if not alert_name_label:
            raise ValueError("alert name label must not be blank")
        volatile = frozenset(key.strip() for key in self.volatile_label_keys)
        if any(not key for key in volatile):
            raise ValueError("volatile label keys must not be blank")
        object.__setattr__(self, "cluster_label_keys", cluster_keys)
        object.__setattr__(self, "alert_name_label", alert_name_label)
        object.__setattr__(self, "volatile_label_keys", volatile)


@dataclass(frozen=True)
class AlertBatch:
    organization_id: str
    payload: Mapping[str, object]


@dataclass(frozen=True)
class IncidentEventResult:
    incident_id: str
    conversation_id: str
    event_id: str
    event_position: int
    status: str
    created_new_run: bool
    run_id: str | None = None


@dataclass(frozen=True)
class _NormalizedAlert:
    organization_id: str
    cluster: ClusterRecord
    alert_name: str
    status: str
    fingerprint: str
    starts_at: str
    payload: Mapping[str, object]


class WebhookAuthenticator:
    """Verify organization-scoped webhook tokens without retaining presented secrets."""

    def __init__(self, credentials: WebhookCredentialRepository) -> None:
        self._credentials = credentials

    async def authenticate(self, presented_token: str | None) -> str:
        if presented_token is None:
            raise WebhookAuthenticationError("unauthorized")
        parsed = _parse_presented_token(presented_token)
        if parsed is None:
            await asyncio.to_thread(_DUMMY_CREDENTIAL.verify_secret, "invalid-token")
            raise WebhookAuthenticationError("unauthorized")
        token_id, secret = parsed
        credential = await self._credentials.find_by_token_id(token_id)
        valid_credential = (
            credential
            if credential is not None and credential.has_valid_v1_verifier_parameters()
            else None
        )
        verifier = valid_credential or _DUMMY_CREDENTIAL
        verified = await asyncio.to_thread(verifier.verify_secret, secret)
        if valid_credential is None or valid_credential.status != "active" or not verified:
            raise WebhookAuthenticationError("unauthorized")
        return valid_credential.organization_id


class IncidentService:
    """Normalize Alertmanager v4 alerts and persist incident history transactionally."""

    def __init__(
        self,
        repositories: RepositoryBundle,
        session_service: SessionService,
        *,
        config: IncidentIngestionConfig | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        self._repositories = repositories
        self._session_service = session_service
        self._config = config or IncidentIngestionConfig()
        self._redactor = redactor or Redactor()

    async def ingest(self, alert_batch: AlertBatch) -> list[IncidentEventResult]:
        """Validate and persist one webhook batch as a single atomic unit."""
        normalized = await self._normalize_batch(alert_batch)
        results_by_input_index: dict[int, IncidentEventResult] = {}
        lock_ordered = sorted(
            enumerate(normalized),
            key=lambda item: (
                item[1].organization_id,
                item[1].fingerprint,
                item[1].starts_at,
            ),
        )
        async with self._repositories.transaction() as repositories:
            for input_index, alert in lock_ordered:
                results_by_input_index[input_index] = await self._ingest_alert(repositories, alert)
        return [results_by_input_index[index] for index in range(len(normalized))]

    async def _normalize_batch(self, alert_batch: AlertBatch) -> tuple[_NormalizedAlert, ...]:
        if not alert_batch.organization_id.strip():
            raise AlertValidationError(
                "organization identity is required", message_key="incidents.org_identity_required"
            )
        payload = alert_batch.payload
        _validate_input_json_bounds(payload)
        if _required_string(payload, "version", description="version") != "4":
            raise AlertValidationError(
                "Alertmanager webhook version must be 4", message_key="incidents.webhook_version"
            )
        _required_string(payload, "groupKey", description="groupKey")
        truncated_alerts = payload.get("truncatedAlerts")
        if type(truncated_alerts) is not int or truncated_alerts < 0:
            raise AlertValidationError(
                "Alertmanager truncatedAlerts must be a non-negative integer"
            )
        top_level_status = _required_string(payload, "status", description="status")
        if top_level_status not in _ALERT_STATUSES:
            raise AlertValidationError(
                "Alertmanager batch status is invalid", message_key="incidents.batch_status_invalid"
            )
        _required_string(payload, "receiver", description="receiver")
        _validate_string_map(payload.get("groupLabels"), description="groupLabels")
        _validate_string_map(payload.get("commonLabels"), description="commonLabels")
        _validate_string_map(payload.get("commonAnnotations"), description="commonAnnotations")
        _required_string(payload, "externalURL", description="externalURL")
        if "notification_reason" in payload and not isinstance(payload["notification_reason"], str):
            raise AlertValidationError(
                "Alertmanager notification_reason must be a string",
                message_key="incidents.notification_reason_type",
            )
        raw_alerts = payload.get("alerts")
        if not isinstance(raw_alerts, Sequence) or isinstance(raw_alerts, (str, bytes, bytearray)):
            raise AlertValidationError(
                "alerts must be an array", message_key="incidents.alerts_array_required"
            )
        if not raw_alerts:
            raise AlertValidationError(
                "alerts must not be empty", message_key="incidents.alerts_not_empty"
            )
        if len(raw_alerts) > _MAX_ALERTS_PER_BATCH:
            raise AlertValidationError(
                "alert batch exceeds the alert limit", message_key="incidents.batch_too_large"
            )
        normalized: list[_NormalizedAlert] = []
        for index, raw_alert in enumerate(raw_alerts):
            if not isinstance(raw_alert, Mapping):
                raise AlertValidationError(
                    f"alert {index} must be an object",
                    message_key="incidents.alert_object_required",
                    message_params={"index": index},
                )
            normalized.append(
                await self._normalize_alert(
                    organization_id=alert_batch.organization_id,
                    batch_payload=payload,
                    raw_alert=cast(Mapping[str, object], raw_alert),
                    index=index,
                )
            )
        return tuple(normalized)

    async def _normalize_alert(
        self,
        *,
        organization_id: str,
        batch_payload: Mapping[str, object],
        raw_alert: Mapping[str, object],
        index: int,
    ) -> _NormalizedAlert:
        status = raw_alert.get("status")
        if not isinstance(status, str) or status not in _ALERT_STATUSES:
            raise AlertValidationError(
                f"alert {index} status is invalid",
                message_key="incidents.alert_status_invalid",
                message_params={"index": index},
            )
        labels = _validate_labels(raw_alert.get("labels"), index=index)
        alert_name = _required_label(
            labels,
            self._config.alert_name_label,
            index=index,
            description="alertname",
            max_bytes=_MAX_ALERT_NAME_BYTES,
        )
        cluster_external_id = _cluster_label_value(
            labels,
            self._config.cluster_label_keys,
            index=index,
        )
        cluster = await self._repositories.clusters.find_by_external_id(
            organization_id, cluster_external_id
        )
        if cluster is None:
            raise AlertValidationError(
                f"alert {index} references an unknown cluster",
                message_key="incidents.alert_unknown_cluster",
                message_params={"index": index},
            )
        starts_at = _rfc3339(raw_alert.get("startsAt"), field="startsAt", index=index)
        ends_at = _rfc3339(raw_alert.get("endsAt"), field="endsAt", index=index)
        remaining_labels = {
            key: value
            for key, value in labels.items()
            if key != self._config.alert_name_label
            and key not in self._config.cluster_label_keys
            and key not in self._config.volatile_label_keys
        }
        fingerprint = _fingerprint(
            organization_id=organization_id,
            cluster_id=cluster.id,
            alert_name=alert_name,
            labels=remaining_labels,
        )
        annotations = _validate_string_map(
            raw_alert.get("annotations"),
            description=f"alert {index} annotations",
        )
        generator_url = _required_string(
            raw_alert,
            "generatorURL",
            description=f"alert {index} generatorURL",
        )
        _required_string(
            raw_alert,
            "fingerprint",
            description=f"alert {index} fingerprint",
        )
        safe_payload = self._safe_alert_payload(
            {
                "source": "alertmanager",
                "version": "4",
                "status": status,
                "alert_name": alert_name,
                "cluster_id": cluster.id,
                "cluster_external_id": cluster.external_id,
                "labels": labels,
                "annotations": annotations,
                "starts_at": starts_at.isoformat(),
                "ends_at": ends_at.isoformat(),
                "generator_url": generator_url,
                "receiver": batch_payload["receiver"],
                "group_key": batch_payload["groupKey"],
                "notification_reason": batch_payload.get("notification_reason", ""),
            }
        )
        return _NormalizedAlert(
            organization_id=organization_id,
            cluster=cluster,
            alert_name=alert_name,
            status=status,
            fingerprint=fingerprint,
            starts_at=starts_at.isoformat(),
            payload=safe_payload,
        )

    def _safe_alert_payload(self, payload: Mapping[str, object]) -> Mapping[str, object]:
        redacted = json.loads(self._redactor.redact(payload).text)
        if not isinstance(redacted, Mapping):
            raise TypeError("redacted alert payload must remain an object")
        protected = {
            str(key): value
            for key, value in redacted.items()
            if str(key) in _PERSISTED_ALERT_PROTECTED_FIELDS
        }
        variable = {
            str(key): value
            for key, value in redacted.items()
            if str(key) not in _PERSISTED_ALERT_PROTECTED_FIELDS
        }
        bounded = JsonBounder(_ALERT_JSON_BOUNDS).bound(variable)
        protected_size = serialized_json_size(protected)
        budget = max(2, _MAX_PERSISTED_ALERT_BYTES - protected_size - 1)
        fitted, _ = fit_json_bytes(bounded, max_bytes=budget)
        if not isinstance(fitted, Mapping):
            raise TypeError("bounded alert payload must remain an object")
        combined = {**fitted, **protected}
        if serialized_json_size(combined) > _MAX_PERSISTED_ALERT_BYTES:
            raise ValueError("protected alert payload fields exceed the persistence limit")
        return {str(key): value for key, value in combined.items()}

    async def _ingest_alert(
        self,
        repositories: RepositoryBundle,
        alert: _NormalizedAlert,
    ) -> IncidentEventResult:
        active = await repositories.incidents.find_active_by_fingerprint_for_update(
            alert.organization_id, alert.fingerprint
        )
        if alert.status == "resolved":
            incident = active
            if incident is None or incident.payload.get("starts_at") != alert.starts_at:
                incident = (
                    await repositories.incidents.find_by_fingerprint_and_starts_at_for_update(
                        alert.organization_id,
                        alert.fingerprint,
                        alert.starts_at,
                    )
                )
            if incident is None:
                raise AlertValidationError(
                    "resolved alert has no matching incident",
                    message_key="incidents.no_matching_incident",
                )
            updated = incident.with_payload(
                alert.payload,
                status="resolved" if incident.status == "active" else incident.status,
            )
            await repositories.incidents.update(updated)
            event = await _append_incident_event(
                repositories,
                incident=updated,
                event_type="alert_resolved_received",
                alert_payload=alert.payload,
            )
            await _resume_conversation(repositories, incident=updated, incident_event=event)
            return _result(updated, event, created_new_run=False, run_id=None)

        if active is not None:
            updated = active.with_payload(
                _payload_with_lifecycle_start(active, alert.payload),
                status="active",
            )
            await repositories.incidents.update(updated)
            event = await _append_incident_event(
                repositories,
                incident=updated,
                event_type="alert_firing_received",
                alert_payload=alert.payload,
            )
            await _resume_conversation(repositories, incident=updated, incident_event=event)
            return _result(updated, event, created_new_run=False, run_id=None)

        candidate = IncidentRecord.new(
            organization_id=alert.organization_id,
            fingerprint=alert.fingerprint,
            payload=alert.payload,
        )
        created = await repositories.incidents.try_add_active(candidate)
        if not created:
            winner = await repositories.incidents.find_active_by_fingerprint_for_update(
                alert.organization_id, alert.fingerprint
            )
            if winner is None:
                raise RuntimeError("active incident conflict did not expose the winning row")
            updated = winner.with_payload(
                _payload_with_lifecycle_start(winner, alert.payload),
                status="active",
            )
            await repositories.incidents.update(updated)
            event = await _append_incident_event(
                repositories,
                incident=updated,
                event_type="alert_firing_received",
                alert_payload=alert.payload,
            )
            await _resume_conversation(repositories, incident=updated, incident_event=event)
            return _result(updated, event, created_new_run=False, run_id=None)

        conversation = ConversationRecord.new(
            organization_id=alert.organization_id,
            title=_safe_title(self._redactor, alert.alert_name, alert.cluster.external_id),
            context={
                "source": "alertmanager",
                "incident_id": candidate.id,
                "cluster_id": alert.cluster.id,
                "scope": _alert_scope(alert),
                "fingerprint": alert.fingerprint,
            },
        )
        await repositories.conversations.add(conversation)
        incident = candidate.with_payload(alert.payload).with_conversation(conversation.id)
        await repositories.incidents.update(incident)
        event = await _append_incident_event(
            repositories,
            incident=incident,
            event_type="alert_firing_received",
            alert_payload=alert.payload,
        )
        run = await self._session_service.create_run_in_transaction(
            repositories,
            conversation_id=conversation.id,
            input_text=(
                f"Investigate alert {alert.alert_name} on cluster {alert.cluster.external_id}."
            ),
        )
        return _result(incident, event, created_new_run=True, run_id=run.id)


def _alert_scope(alert: _NormalizedAlert) -> dict[str, object]:
    labels = alert.payload.get("labels")
    namespace = (
        labels.get("namespace")
        if isinstance(labels, Mapping) and isinstance(labels.get("namespace"), str)
        else None
    )
    return {
        "environment": alert.cluster.environment_id,
        "cluster_ids": (alert.cluster.external_id,),
        "namespaces": (namespace,) if namespace and namespace.strip() else (),
    }


def _parse_presented_token(presented_token: str) -> tuple[str, str] | None:
    parts = presented_token.split(".", 2)
    if len(parts) != 3 or parts[0] != _TOKEN_VERSION:
        return None
    token_id, secret = parts[1], parts[2]
    if _TOKEN_ID_PATTERN.fullmatch(token_id) is None:
        return None
    if not secret or len(secret.encode("utf-8")) > _MAX_TOKEN_SECRET_BYTES:
        return None
    return token_id, secret


def _validate_labels(value: object, *, index: int) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise AlertValidationError(
            f"alert {index} labels must be an object",
            message_key="incidents.labels_object_required",
            message_params={"index": index},
        )
    if len(value) > _MAX_LABELS:
        raise AlertValidationError(
            f"alert {index} has too many labels",
            message_key="incidents.labels_too_many",
            message_params={"index": index},
        )
    labels: dict[str, str] = {}
    for raw_key, raw_value in value.items():
        if not isinstance(raw_key, str) or not isinstance(raw_value, str):
            raise AlertValidationError(
                f"alert {index} labels must contain strings",
                message_key="incidents.labels_string_values",
                message_params={"index": index},
            )
        key = raw_key.strip()
        label_value = raw_value
        if not key:
            raise AlertValidationError(
                f"alert {index} label keys must not be blank",
                message_key="incidents.label_key_blank",
                message_params={"index": index},
            )
        if len(key.encode("utf-8")) > _MAX_LABEL_KEY_BYTES:
            raise AlertValidationError(
                f"alert {index} label key is too large",
                message_key="incidents.label_key_too_large",
                message_params={"index": index},
            )
        if len(label_value.encode("utf-8")) > _MAX_LABEL_VALUE_BYTES:
            raise AlertValidationError(
                f"alert {index} label value is too large",
                message_key="incidents.label_value_too_large",
                message_params={"index": index},
            )
        if key in labels:
            raise AlertValidationError(
                f"alert {index} has a duplicate normalized label key",
                message_key="incidents.label_key_duplicate",
                message_params={"index": index},
            )
        labels[key] = label_value
    return labels


def _required_label(
    labels: Mapping[str, str],
    key: str,
    *,
    index: int,
    description: str,
    max_bytes: int,
) -> str:
    value = labels.get(key)
    if value is None or not value.strip():
        raise AlertValidationError(f"alert {index} is missing {description}")
    if len(value.encode("utf-8")) > max_bytes:
        raise AlertValidationError(f"alert {index} {description} is too large")
    return value


def _cluster_label_value(
    labels: Mapping[str, str], cluster_label_keys: tuple[str, ...], *, index: int
) -> str:
    present_values = [labels[key] for key in cluster_label_keys if key in labels]
    if not present_values:
        raise AlertValidationError(f"alert {index} is missing cluster identity")
    if any(not value.strip() for value in present_values):
        raise AlertValidationError(f"alert {index} has a blank cluster identity")
    values = set(present_values)
    if len(values) != 1:
        raise AlertValidationError(f"alert {index} has ambiguous cluster identity")
    value = values.pop()
    if len(value.encode("utf-8")) > _MAX_CLUSTER_VALUE_BYTES:
        raise AlertValidationError(f"alert {index} cluster identity is too large")
    return value


def _rfc3339(value: object, *, field: str, index: int) -> datetime:
    if not isinstance(value, str) or _RFC3339_PATTERN.fullmatch(value) is None:
        raise AlertValidationError(f"alert {index} {field} must be an RFC3339 timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise AlertValidationError(f"alert {index} {field} must be an RFC3339 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AlertValidationError(f"alert {index} {field} must include a timezone")
    return parsed


def _fingerprint(
    *,
    organization_id: str,
    cluster_id: str,
    alert_name: str,
    labels: Mapping[str, str],
) -> str:
    canonical = json.dumps(
        {
            "alert_name": alert_name,
            "cluster_id": cluster_id,
            "labels": sorted(labels.items()),
            "organization_id": organization_id,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


async def _append_incident_event(
    repositories: RepositoryBundle,
    *,
    incident: IncidentRecord,
    event_type: str,
    alert_payload: Mapping[str, object],
) -> ApplicationEventRecord:
    return await repositories.application_events.append(
        ApplicationEventRecord.new(
            aggregate_type="incident",
            aggregate_id=incident.id,
            event_type=event_type,
            payload={
                "incident_id": incident.id,
                "conversation_id": incident.conversation_id,
                "status": incident.status,
                "alert": alert_payload,
            },
        )
    )


async def _resume_conversation(
    repositories: RepositoryBundle,
    *,
    incident: IncidentRecord,
    incident_event: ApplicationEventRecord,
) -> None:
    if incident.conversation_id is None:
        raise RuntimeError("persisted incident must be linked to a conversation")
    await repositories.conversations.get_for_update(incident.conversation_id)
    await repositories.application_events.append(
        ApplicationEventRecord.new(
            aggregate_type="conversation",
            aggregate_id=incident.conversation_id,
            event_type="incident_evidence_received",
            payload={
                "conversation_id": incident.conversation_id,
                "incident_id": incident.id,
                "incident_event_id": incident_event.id,
                "status": incident.status,
            },
        )
    )
    await repositories.conversations.update_status(
        incident.conversation_id, ConversationStatus.ACTIVE
    )


def _result(
    incident: IncidentRecord,
    event: ApplicationEventRecord,
    *,
    created_new_run: bool,
    run_id: str | None,
) -> IncidentEventResult:
    if incident.conversation_id is None:
        raise RuntimeError("persisted incident must be linked to a conversation")
    if event.position is None:
        raise RuntimeError("persisted incident event must have a position")
    return IncidentEventResult(
        incident_id=incident.id,
        conversation_id=incident.conversation_id,
        event_id=event.id,
        event_position=event.position,
        status=incident.status,
        created_new_run=created_new_run,
        run_id=run_id,
    )


def _payload_with_lifecycle_start(
    incident: IncidentRecord, alert_payload: Mapping[str, object]
) -> Mapping[str, object]:
    lifecycle_start = incident.payload.get("starts_at")
    if not isinstance(lifecycle_start, str):
        return alert_payload
    return {**alert_payload, "starts_at": lifecycle_start}


def _safe_title(redactor: Redactor, alert_name: str, cluster_external_id: str) -> str:
    redacted = json.loads(redactor.redact(f"{alert_name} on {cluster_external_id}").text)
    if not isinstance(redacted, str):
        raise TypeError("redacted incident title must remain a string")
    return bound_text(redacted, max_bytes=1_024)[0]


def _required_string(mapping: Mapping[str, object], field: str, *, description: str) -> str:
    value = mapping.get(field)
    if not isinstance(value, str):
        raise AlertValidationError(f"Alertmanager {description} must be a string")
    return value


def _validate_string_map(value: object, *, description: str) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise AlertValidationError(f"Alertmanager {description} must be an object")
    validated: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise AlertValidationError(f"Alertmanager {description} must contain strings")
        validated[key] = item
    return validated


def _validate_input_json_bounds(value: object) -> None:
    pending: list[tuple[object, int]] = [(value, 0)]
    item_count = 0
    byte_count = 0
    while pending:
        current, depth = pending.pop()
        item_count += 1
        if item_count > _MAX_INPUT_JSON_ITEMS:
            raise AlertValidationError("alert payload exceeds the item limit")
        if depth > _MAX_INPUT_JSON_DEPTH:
            raise AlertValidationError("alert payload exceeds the depth limit")
        if isinstance(current, Mapping):
            if item_count + (2 * len(current)) > _MAX_INPUT_JSON_ITEMS:
                raise AlertValidationError("alert payload exceeds the item limit")
            byte_count += 2 + max(0, len(current) - 1)
            for key, item in current.items():
                if not isinstance(key, str):
                    raise AlertValidationError("alert payload object keys must be strings")
                item_count += 1
                byte_count += _json_scalar_size(key) + 1
                pending.append((item, depth + 1))
        elif isinstance(current, Sequence) and not isinstance(current, (str, bytes, bytearray)):
            if item_count + len(current) > _MAX_INPUT_JSON_ITEMS:
                raise AlertValidationError("alert payload exceeds the item limit")
            byte_count += 2 + max(0, len(current) - 1)
            pending.extend((item, depth + 1) for item in current)
        elif isinstance(current, str) or current is None or isinstance(current, (bool, int)):
            byte_count += _json_scalar_size(current)
        elif isinstance(current, float):
            if not math.isfinite(current):
                raise AlertValidationError("alert payload must contain finite JSON numbers")
            byte_count += _json_scalar_size(current)
        else:
            raise AlertValidationError("alert payload must contain JSON-compatible values")
        if byte_count > _MAX_INPUT_JSON_BYTES:
            raise AlertValidationError("alert payload exceeds the byte limit")


def _json_scalar_size(value: str | float | bool | None) -> int:
    return len(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
            "utf-8"
        )
    )
