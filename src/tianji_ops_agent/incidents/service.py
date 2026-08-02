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
        verifier = credential or _DUMMY_CREDENTIAL
        verified = await asyncio.to_thread(verifier.verify_secret, secret)
        if credential is None or credential.status != "active" or not verified:
            raise WebhookAuthenticationError("unauthorized")
        return credential.organization_id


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
        results: list[IncidentEventResult] = []
        async with self._repositories.transaction() as repositories:
            for alert in normalized:
                results.append(await self._ingest_alert(repositories, alert))
        return results

    async def _normalize_batch(self, alert_batch: AlertBatch) -> tuple[_NormalizedAlert, ...]:
        if not alert_batch.organization_id.strip():
            raise AlertValidationError("organization identity is required")
        payload = alert_batch.payload
        if payload.get("version") != "4":
            raise AlertValidationError("Alertmanager webhook version must be 4")
        top_level_status = payload.get("status")
        if not isinstance(top_level_status, str) or top_level_status not in _ALERT_STATUSES:
            raise AlertValidationError("Alertmanager batch status is invalid")
        raw_alerts = payload.get("alerts")
        if not isinstance(raw_alerts, Sequence) or isinstance(raw_alerts, (str, bytes, bytearray)):
            raise AlertValidationError("alerts must be an array")
        if not raw_alerts:
            raise AlertValidationError("alerts must not be empty")
        if len(raw_alerts) > _MAX_ALERTS_PER_BATCH:
            raise AlertValidationError("alert batch exceeds the alert limit")
        normalized: list[_NormalizedAlert] = []
        for index, raw_alert in enumerate(raw_alerts):
            if not isinstance(raw_alert, Mapping):
                raise AlertValidationError(f"alert {index} must be an object")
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
            raise AlertValidationError(f"alert {index} status is invalid")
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
            raise AlertValidationError(f"alert {index} references an unknown cluster")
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
        annotations = raw_alert.get("annotations", {})
        if not isinstance(annotations, Mapping):
            raise AlertValidationError(f"alert {index} annotations must be an object")
        safe_payload = self._safe_alert_payload(
            {
                "source": "alertmanager",
                "version": "4",
                "status": status,
                "alert_name": alert_name,
                "cluster_id": cluster.id,
                "cluster_external_id": cluster.external_id,
                "labels": labels,
                "annotations": {str(key): value for key, value in annotations.items()},
                "starts_at": starts_at.isoformat(),
                "ends_at": ends_at.isoformat(),
                "generator_url": raw_alert.get("generatorURL", ""),
                "receiver": batch_payload.get("receiver", ""),
                "group_key": batch_payload.get("groupKey", ""),
                "notification_reason": batch_payload.get("notification_reason", ""),
            }
        )
        return _NormalizedAlert(
            organization_id=organization_id,
            cluster=cluster,
            alert_name=alert_name,
            status=status,
            fingerprint=fingerprint,
            payload=safe_payload,
        )

    def _safe_alert_payload(self, payload: Mapping[str, object]) -> Mapping[str, object]:
        _validate_finite_json_numbers(payload)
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
            incident = active or await repositories.incidents.find_latest_by_fingerprint(
                alert.organization_id, alert.fingerprint
            )
            if incident is None:
                raise AlertValidationError("resolved alert has no matching incident")
            updated = incident.with_payload(alert.payload, status="resolved")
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
            updated = active.with_payload(alert.payload, status="active")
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
            updated = winner.with_payload(alert.payload, status="active")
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
        raise AlertValidationError(f"alert {index} labels must be an object")
    if len(value) > _MAX_LABELS:
        raise AlertValidationError(f"alert {index} has too many labels")
    labels: dict[str, str] = {}
    for raw_key, raw_value in value.items():
        if not isinstance(raw_key, str) or not isinstance(raw_value, str):
            raise AlertValidationError(f"alert {index} labels must contain strings")
        key = raw_key.strip()
        label_value = raw_value.strip()
        if not key or not label_value:
            raise AlertValidationError(f"alert {index} labels must not be blank")
        if len(key.encode("utf-8")) > _MAX_LABEL_KEY_BYTES:
            raise AlertValidationError(f"alert {index} label key is too large")
        if len(label_value.encode("utf-8")) > _MAX_LABEL_VALUE_BYTES:
            raise AlertValidationError(f"alert {index} label value is too large")
        if key in labels:
            raise AlertValidationError(f"alert {index} has a duplicate normalized label key")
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
    if value is None:
        raise AlertValidationError(f"alert {index} is missing {description}")
    if len(value.encode("utf-8")) > max_bytes:
        raise AlertValidationError(f"alert {index} {description} is too large")
    return value


def _cluster_label_value(
    labels: Mapping[str, str], cluster_label_keys: tuple[str, ...], *, index: int
) -> str:
    values = {labels[key] for key in cluster_label_keys if key in labels}
    if not values:
        raise AlertValidationError(f"alert {index} is missing cluster identity")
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


def _safe_title(redactor: Redactor, alert_name: str, cluster_external_id: str) -> str:
    redacted = json.loads(redactor.redact(f"{alert_name} on {cluster_external_id}").text)
    if not isinstance(redacted, str):
        raise TypeError("redacted incident title must remain a string")
    return bound_text(redacted, max_bytes=1_024)[0]


def _validate_finite_json_numbers(value: object) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise AlertValidationError("alert payload must contain finite JSON numbers")
    if isinstance(value, Mapping):
        for item in value.values():
            _validate_finite_json_numbers(item)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for item in value:
            _validate_finite_json_numbers(item)
