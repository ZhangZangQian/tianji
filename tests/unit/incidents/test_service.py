from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime

import pytest

from tianji_ops_agent.domain.states import ConversationStatus, RunSnapshot
from tianji_ops_agent.incidents.service import (
    AlertBatch,
    AlertValidationError,
    IncidentIngestionConfig,
    IncidentService,
)
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ConversationRecord,
    OperationRecord,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.repositories import ClusterRecord, IncidentRecord


def _alert_batch(
    *,
    status: str = "firing",
    starts_at: str = "2026-08-01T00:00:00Z",
    ends_at: str = "0001-01-01T00:00:00Z",
    labels: Mapping[str, object] | None = None,
    annotations: Mapping[str, object] | None = None,
) -> AlertBatch:
    return AlertBatch(
        organization_id="org-1",
        payload={
            "version": "4",
            "groupKey": '{}:{alertname="HighLatency"}',
            "truncatedAlerts": 0,
            "status": status,
            "receiver": "tianji",
            "groupLabels": {"alertname": "HighLatency"},
            "commonLabels": {"service": "checkout"},
            "commonAnnotations": {"summary": "Checkout is slow"},
            "externalURL": "https://alertmanager.example.test",
            "notification_reason": "firing",
            "alerts": [
                {
                    "status": status,
                    "labels": dict(
                        labels
                        or {
                            "alertname": "HighLatency",
                            "cluster": "cluster-a",
                            "service": "checkout",
                            "severity": "critical",
                        }
                    ),
                    "annotations": dict(annotations or {"summary": "Checkout is slow"}),
                    "startsAt": starts_at,
                    "endsAt": ends_at,
                    "generatorURL": "https://prometheus.example.test/graph?g0.expr=up",
                    "fingerprint": "untrusted-alertmanager-fingerprint",
                    "futureField": {"ignored": True},
                }
            ],
            "futureTopLevelField": "ignored",
        },
    )


class _ClusterRepository:
    def __init__(self, records: dict[str, ClusterRecord]) -> None:
        self.records = records

    async def add(self, cluster: ClusterRecord) -> None:
        self.records[cluster.id] = cluster

    async def get(self, cluster_id: str) -> ClusterRecord:
        return self.records[cluster_id]

    async def find_by_external_id(
        self, organization_id: str, external_id: str
    ) -> ClusterRecord | None:
        return next(
            (
                record
                for record in self.records.values()
                if record.organization_id == organization_id and record.external_id == external_id
            ),
            None,
        )


class _ResolveRefireCoordinator:
    def __init__(self) -> None:
        self.unlocked_reads = 0
        self.both_unlocked_reads = asyncio.Event()
        self.resolved_written = asyncio.Event()
        self.row_lock = asyncio.Lock()
        self.row_lock_owner: asyncio.Task[object] | None = None

    async def after_unlocked_read(self) -> None:
        task = asyncio.current_task()
        if task is None or task.get_name() not in {"resolve", "refire"}:
            return
        self.unlocked_reads += 1
        if self.unlocked_reads == 2:
            self.both_unlocked_reads.set()
        await self.both_unlocked_reads.wait()

    async def acquire_row_lock(self) -> None:
        await self.row_lock.acquire()
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("row lock requires an asyncio task")
        self.row_lock_owner = task

    async def before_update(self, incident: IncidentRecord) -> None:
        task = asyncio.current_task()
        if task is not None and task.get_name() == "refire" and incident.status == "active":
            await self.resolved_written.wait()

    def after_update(self, incident: IncidentRecord) -> None:
        task = asyncio.current_task()
        if task is not None and task.get_name() == "resolve" and incident.status == "resolved":
            self.resolved_written.set()

    def release_row_lock(self) -> None:
        task = asyncio.current_task()
        if self.row_lock_owner is task:
            self.row_lock_owner = None
            self.row_lock.release()


class _IncidentRepository:
    def __init__(
        self,
        records: dict[str, IncidentRecord],
        coordinator: _ResolveRefireCoordinator | None = None,
    ) -> None:
        self.records = records
        self.coordinator = coordinator

    async def add(self, incident: IncidentRecord) -> None:
        if not await self.try_add_active(incident):
            raise RuntimeError("duplicate active incident")

    async def try_add_active(self, incident: IncidentRecord) -> bool:
        existing = next(
            (
                record
                for record in self.records.values()
                if record.organization_id == incident.organization_id
                and record.fingerprint == incident.fingerprint
                and record.status == "active"
            ),
            None,
        )
        if existing is not None:
            return False
        self.records[incident.id] = incident
        return True

    async def get(self, incident_id: str) -> IncidentRecord:
        return self.records[incident_id]

    async def find_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        return await self.find_latest_by_fingerprint(organization_id, fingerprint)

    async def find_active_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        record = next(
            (
                record
                for record in self.records.values()
                if record.organization_id == organization_id
                and record.fingerprint == fingerprint
                and record.status == "active"
            ),
            None,
        )
        if self.coordinator is not None:
            await self.coordinator.after_unlocked_read()
        return record

    async def find_active_by_fingerprint_for_update(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        if self.coordinator is not None:
            await self.coordinator.acquire_row_lock()
        return next(
            (
                record
                for record in self.records.values()
                if record.organization_id == organization_id
                and record.fingerprint == fingerprint
                and record.status == "active"
            ),
            None,
        )

    async def find_latest_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        matches = [
            record
            for record in self.records.values()
            if record.organization_id == organization_id and record.fingerprint == fingerprint
        ]
        return max(matches, key=lambda record: (record.created_at, record.id), default=None)

    async def update(self, incident: IncidentRecord) -> None:
        if self.coordinator is not None:
            await self.coordinator.before_update(incident)
        self.records[incident.id] = incident
        if self.coordinator is not None:
            self.coordinator.after_update(incident)


class _ConversationRepository:
    def __init__(self, records: dict[str, ConversationRecord]) -> None:
        self.records = records

    async def get(self, conversation_id: str) -> ConversationRecord:
        return self.records[conversation_id]

    async def get_for_update(self, conversation_id: str) -> ConversationRecord:
        return self.records[conversation_id]

    async def add(self, conversation: ConversationRecord) -> None:
        self.records[conversation.id] = conversation

    async def update_status(
        self, conversation_id: str, status: ConversationStatus
    ) -> ConversationRecord:
        updated = self.records[conversation_id].with_status(status)
        self.records[conversation_id] = updated
        return updated


class _RunRepository:
    def __init__(self, records: dict[str, AgentRunRecord]) -> None:
        self.records = records

    async def get(self, run_id: str) -> AgentRunRecord:
        return self.records[run_id]

    async def get_for_update(self, run_id: str) -> AgentRunRecord:
        return self.records[run_id]

    async def add(self, run: AgentRunRecord) -> None:
        self.records[run.id] = run

    async def update_snapshot(self, run_id: str, snapshot: RunSnapshot) -> AgentRunRecord:
        updated = self.records[run_id].with_snapshot(snapshot)
        self.records[run_id] = updated
        return updated

    async def has_active_for_conversation(
        self, conversation_id: str, *, excluding_run_id: str | None = None
    ) -> bool:
        return any(
            record.conversation_id == conversation_id
            and record.id != excluding_run_id
            and record.status.value in {"queued", "running", "waiting"}
            for record in self.records.values()
        )


class _OperationRepository:
    async def get(self, operation_id: str) -> OperationRecord:
        raise KeyError(operation_id)

    async def add(self, operation: OperationRecord) -> None:
        raise AssertionError("alert ingestion must not create an Operation")

    async def update(self, operation: OperationRecord) -> None:
        raise AssertionError("alert ingestion must not update an Operation")

    async def for_run(self, run_id: str) -> OperationRecord | None:
        return None


class _ApplicationEventRepository:
    def __init__(self, records: list[ApplicationEventRecord]) -> None:
        self.records = records

    async def append(self, event: ApplicationEventRecord) -> ApplicationEventRecord:
        stored = event.with_position(len(self.records) + 1)
        self.records.append(stored)
        return stored

    async def for_aggregate(self, aggregate_id: str) -> tuple[ApplicationEventRecord, ...]:
        return tuple(record for record in self.records if record.aggregate_id == aggregate_id)


class _MemoryRepositories:
    def __init__(self, coordinator: _ResolveRefireCoordinator | None = None) -> None:
        self._coordinator = coordinator
        self._cluster_records = {
            "cluster-1": ClusterRecord(
                id="cluster-1",
                organization_id="org-1",
                environment_id=None,
                external_id="cluster-a",
                name="Cluster A",
                metadata={},
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            ),
            "cluster-foreign": ClusterRecord(
                id="cluster-foreign",
                organization_id="org-2",
                environment_id=None,
                external_id="cluster-foreign",
                name="Foreign Cluster",
                metadata={},
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            ),
        }
        self._incident_records: dict[str, IncidentRecord] = {}
        self._conversation_records: dict[str, ConversationRecord] = {}
        self._run_records: dict[str, AgentRunRecord] = {}
        self._event_records: list[ApplicationEventRecord] = []
        self._bind()

    def _bind(self) -> None:
        self.clusters = _ClusterRepository(self._cluster_records)
        self.incidents = _IncidentRepository(self._incident_records, self._coordinator)
        self.conversations = _ConversationRepository(self._conversation_records)
        self.runs = _RunRepository(self._run_records)
        self.operations = _OperationRepository()
        self.application_events = _ApplicationEventRepository(self._event_records)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_MemoryRepositories]:
        snapshot = deepcopy(
            (
                self._cluster_records,
                self._incident_records,
                self._conversation_records,
                self._run_records,
                self._event_records,
            )
        )
        try:
            yield self
        except BaseException:
            (
                self._cluster_records,
                self._incident_records,
                self._conversation_records,
                self._run_records,
                self._event_records,
            ) = snapshot
            self._bind()
            raise
        finally:
            if self._coordinator is not None:
                self._coordinator.release_row_lock()


@pytest.fixture
def repositories() -> _MemoryRepositories:
    return _MemoryRepositories()


@pytest.fixture
def incident_service(repositories: _MemoryRepositories) -> IncidentService:
    return IncidentService(
        repositories,
        SessionService(repositories),
        config=IncidentIngestionConfig(
            cluster_label_keys=("cluster", "cluster_id"),
            volatile_label_keys=frozenset({"pod", "instance"}),
        ),
    )


async def test_new_firing_alert_creates_incident_conversation_event_and_run(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if a genuinely new active alert did not start one automation run."""
    result = await incident_service.ingest(_alert_batch())

    assert len(result) == 1
    assert result[0].created_new_run is True
    assert result[0].run_id is not None
    incident = await repositories.incidents.get(result[0].incident_id)
    assert incident.conversation_id == result[0].conversation_id
    assert incident.status == "active"
    assert len(repositories._conversation_records) == 1
    assert len(repositories._run_records) == 1
    incident_events = await repositories.application_events.for_aggregate(incident.id)
    assert [event.event_type for event in incident_events] == ["alert_firing_received"]


async def test_repeated_firing_alert_appends_to_one_incident(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if duplicate firing deliveries created another Incident or AgentRun."""
    first = await incident_service.ingest(
        _alert_batch(status="firing", starts_at="2026-08-01T00:00:00Z")
    )
    second = await incident_service.ingest(
        _alert_batch(status="firing", starts_at="2026-08-01T00:01:00Z")
    )

    assert first[0].incident_id == second[0].incident_id
    assert second[0].created_new_run is False
    assert second[0].run_id is None
    assert len(repositories._incident_records) == 1
    assert len(repositories._run_records) == 1
    events = await repositories.application_events.for_aggregate(first[0].incident_id)
    assert [event.event_type for event in events] == [
        "alert_firing_received",
        "alert_firing_received",
    ]
    assert [event.position for event in events] == sorted(
        event.position for event in events if event.position is not None
    )


async def test_resolved_alert_updates_and_appends_without_new_run(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if a resolution lost the incident history or duplicated automation."""
    firing = await incident_service.ingest(_alert_batch())

    resolved = await incident_service.ingest(
        _alert_batch(
            status="resolved",
            starts_at="2026-08-01T00:00:00Z",
            ends_at="2026-08-01T00:05:00Z",
        )
    )

    assert resolved[0].incident_id == firing[0].incident_id
    assert resolved[0].created_new_run is False
    assert len(repositories._run_records) == 1
    incident = await repositories.incidents.get(firing[0].incident_id)
    assert incident.status == "resolved"
    events = await repositories.application_events.for_aggregate(incident.id)
    assert [event.event_type for event in events] == [
        "alert_firing_received",
        "alert_resolved_received",
    ]


async def test_repeated_evidence_wakes_existing_conversation_without_duplicate_run(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if material incident evidence left an idle Conversation unwakeable."""
    first = await incident_service.ingest(_alert_batch())
    conversation = await repositories.conversations.get(first[0].conversation_id)
    repositories._conversation_records[conversation.id] = conversation.with_status(
        ConversationStatus.IDLE
    )

    repeated = await incident_service.ingest(_alert_batch(starts_at="2026-08-01T00:01:00Z"))

    assert repeated[0].created_new_run is False
    assert len(repositories._run_records) == 1
    resumed = await repositories.conversations.get(conversation.id)
    assert resumed.status is ConversationStatus.ACTIVE
    events = await repositories.application_events.for_aggregate(conversation.id)
    assert [event.event_type for event in events] == ["incident_evidence_received"]
    assert events[0].payload["incident_id"] == first[0].incident_id


async def test_excluded_volatile_labels_do_not_change_fingerprint(
    incident_service: IncidentService,
) -> None:
    """Would fail if configured pod churn fragmented one logical active incident."""
    first = await incident_service.ingest(
        _alert_batch(
            labels={
                "alertname": "HighLatency",
                "cluster": "cluster-a",
                "service": "checkout",
                "pod": "checkout-abc",
            }
        )
    )
    second = await incident_service.ingest(
        _alert_batch(
            labels={
                "pod": "checkout-def",
                "service": "checkout",
                "cluster": "cluster-a",
                "alertname": "HighLatency",
            }
        )
    )

    assert second[0].incident_id == first[0].incident_id


async def test_label_order_does_not_change_fingerprint(incident_service: IncidentService) -> None:
    """Would fail if mapping iteration order changed incident identity."""
    first = await incident_service.ingest(
        _alert_batch(
            labels={
                "alertname": "HighLatency",
                "cluster": "cluster-a",
                "service": "checkout",
                "severity": "critical",
            }
        )
    )
    second = await incident_service.ingest(
        _alert_batch(
            labels={
                "severity": "critical",
                "service": "checkout",
                "cluster": "cluster-a",
                "alertname": "HighLatency",
            }
        )
    )

    assert second[0].incident_id == first[0].incident_id


async def test_normalized_label_key_collision_is_rejected(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if ambiguous normalized labels made identity depend on input order."""
    batch = _alert_batch(
        labels={
            "alertname": "HighLatency",
            " alertname": "DifferentAlert",
            "cluster": "cluster-a",
        }
    )

    with pytest.raises(AlertValidationError, match="duplicate normalized label"):
        await incident_service.ingest(batch)

    assert repositories._incident_records == {}


@pytest.mark.parametrize(
    "batch, message",
    [
        (
            _alert_batch(labels={"cluster": "cluster-a", "service": "checkout"}),
            "alertname",
        ),
        (
            _alert_batch(labels={"alertname": "HighLatency", "service": "checkout"}),
            "cluster",
        ),
        (
            _alert_batch(
                labels={
                    "alertname": "HighLatency",
                    "cluster": "cluster-a",
                    "cluster_id": "different-cluster",
                }
            ),
            "ambiguous cluster",
        ),
        (_alert_batch(starts_at="not-a-timestamp"), "startsAt"),
        (_alert_batch(starts_at="2026-08-01 00:00:00+00:00"), "startsAt"),
        (_alert_batch(status="unknown"), "status"),
    ],
)
async def test_malformed_alert_rejects_the_whole_batch_without_persistence(
    incident_service: IncidentService,
    repositories: _MemoryRepositories,
    batch: AlertBatch,
    message: str,
) -> None:
    """Would fail if an ambiguous identity were silently hashed or partly persisted."""
    with pytest.raises(AlertValidationError, match=message):
        await incident_service.ingest(batch)

    assert repositories._incident_records == {}
    assert repositories._conversation_records == {}
    assert repositories._run_records == {}
    assert repositories._event_records == []


async def test_cross_organization_cluster_is_rejected(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if an authenticated tenant could target another tenant's cluster."""
    batch = _alert_batch(labels={"alertname": "HighLatency", "cluster": "cluster-foreign"})

    with pytest.raises(AlertValidationError, match="unknown cluster"):
        await incident_service.ingest(batch)

    assert repositories._incident_records == {}


async def test_non_finite_annotation_number_is_rejected_before_persistence(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if NaN reached JSONB persistence as an internal database error."""
    batch = _alert_batch(annotations={"value": float("nan")})

    with pytest.raises(AlertValidationError, match="finite JSON numbers"):
        await incident_service.ingest(batch)

    assert repositories._incident_records == {}


async def test_batch_rolls_back_when_a_later_alert_cannot_be_ingested(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if the API reported failure after committing earlier alerts in the batch."""
    batch = _alert_batch()
    payload = dict(batch.payload)
    alerts = payload["alerts"]
    assert isinstance(alerts, list)
    firing = dict(alerts[0])
    resolved = dict(firing)
    resolved["status"] = "resolved"
    resolved["endsAt"] = "2026-08-01T00:05:00Z"
    resolved["labels"] = {
        "alertname": "NeverFired",
        "cluster": "cluster-a",
        "service": "other",
    }
    payload["alerts"] = [firing, resolved]

    with pytest.raises(AlertValidationError, match="no matching incident"):
        await incident_service.ingest(AlertBatch(organization_id="org-1", payload=payload))

    assert repositories._incident_records == {}
    assert repositories._conversation_records == {}
    assert repositories._run_records == {}
    assert repositories._event_records == []


async def test_concurrent_resolve_then_refire_creates_fresh_active_incident_and_run() -> None:
    """Would fail if an unlocked refire could reactivate resolved history without a run."""
    coordinator = _ResolveRefireCoordinator()
    repositories = _MemoryRepositories(coordinator)
    service = IncidentService(
        repositories,
        SessionService(repositories),
        config=IncidentIngestionConfig(cluster_label_keys=("cluster",)),
    )
    first = await service.ingest(_alert_batch())

    resolved_task = asyncio.create_task(
        service.ingest(_alert_batch(status="resolved", ends_at="2026-08-01T00:05:00Z")),
        name="resolve",
    )
    refire_task = asyncio.create_task(
        service.ingest(_alert_batch(starts_at="2026-08-01T00:06:00Z")),
        name="refire",
    )
    resolved, refired = await asyncio.gather(resolved_task, refire_task)

    assert resolved[0].incident_id == first[0].incident_id
    assert refired[0].incident_id != first[0].incident_id
    assert refired[0].created_new_run is True
    assert sorted(record.status for record in repositories._incident_records.values()) == [
        "active",
        "resolved",
    ]
    assert len(repositories._run_records) == 2


async def test_persisted_alert_payloads_are_redacted_and_bounded(
    incident_service: IncidentService, repositories: _MemoryRepositories
) -> None:
    """Would fail if untrusted annotations leaked secrets or unbounded strings to storage."""
    secret = "super-secret-webhook-value"
    result = await incident_service.ingest(
        _alert_batch(
            labels={
                "alertname": "HighLatency",
                "cluster": "cluster-a",
                "service": "checkout",
                "api_key": secret,
            },
            annotations={
                "authorization": f"Bearer {secret}",
                **{f"description_{index:02d}": "x" * 20_000 for index in range(8)},
            },
        )
    )

    incident = await repositories.incidents.get(result[0].incident_id)
    events = await repositories.application_events.for_aggregate(incident.id)
    persisted = json.dumps(
        {"incident": incident.payload, "events": [event.payload for event in events]},
        sort_keys=True,
    )
    assert secret not in persisted
    assert "[REDACTED]" in persisted
    assert incident.payload["status"] == "firing"
    assert incident.payload["alert_name"] == "HighLatency"
    assert incident.payload["cluster_id"] == "cluster-1"
    persisted_payloads = [incident.payload, *(event.payload for event in events)]
    assert max(len(json.dumps(payload).encode("utf-8")) for payload in persisted_payloads) < 40_000
