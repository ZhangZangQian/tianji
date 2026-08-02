from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.errors import RaiseException, UniqueViolation

from tianji_ops_agent.agent.checkpoint import create_async_postgres_checkpointer
from tianji_ops_agent.agent.events import BudgetConsumption, RunFinished
from tianji_ops_agent.domain.models import (
    Actor,
    AuditEvent,
    EvidenceRef,
    PolicyDenied,
    RiskLevel,
    Scope,
    ToolCall,
)
from tianji_ops_agent.domain.reducer import InvalidTransition
from tianji_ops_agent.evidence.store import EncryptionMetadata, StoredEvidence
from tianji_ops_agent.sessions.repository import AgentRunRecord, ConversationRecord
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import (
    ApprovalRecord,
    ClusterRecord,
    EnvironmentRecord,
    IncidentRecord,
    InstalledSkillRecord,
    PostgresRepositories,
    SkillAssignmentRecord,
    ToolCallRecord,
)

DATABASE_URL = os.environ.get(
    "TIANJI_AGENT_TEST_DATABASE_URL",
    "postgresql://tianji@localhost:55432/tianji_ops_agent",
)
PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
async def database() -> AsyncIterator[PostgresDatabase]:
    database = PostgresDatabase.from_dsn(DATABASE_URL, min_size=1, max_size=4)
    try:
        await database.open()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL integration database is unavailable: {exc}")
    await database.apply_migrations(PROJECT_ROOT / "migrations")
    yield database
    await database.close()


@pytest.fixture
async def repositories(database: PostgresDatabase) -> AsyncIterator[PostgresRepositories]:
    repositories = PostgresRepositories(database)
    await _clear_application_data(database)
    yield repositories
    await _clear_application_data(database)


async def _clear_application_data(database: PostgresDatabase) -> None:
    await database.execute(
        """
        TRUNCATE TABLE
            audit_events,
            evidence,
            skill_assignments,
            installed_skills,
            approvals,
            incidents,
            operations,
            tool_call_records,
            agent_runs,
            conversations,
            clusters,
            environments,
            application_events,
            organizations
        RESTART IDENTITY CASCADE
        """
    )


async def _organization(repositories: PostgresRepositories) -> str:
    organization = await repositories.organizations.create(
        slug=f"org-{uuid4().hex}", name="Integration Organization"
    )
    return organization.id


async def test_migrations_create_every_application_owned_aggregate_table(
    database: PostgresDatabase,
) -> None:
    """Would fail if a persisted MVP aggregate were omitted from the schema."""
    table_names = await database.fetch_column(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public'
        """
    )

    assert {
        "organizations",
        "environments",
        "clusters",
        "conversations",
        "agent_runs",
        "operations",
        "incidents",
        "approvals",
        "installed_skills",
        "skill_assignments",
        "evidence",
        "audit_events",
        "application_events",
        "tool_call_records",
    }.issubset(set(table_names))


async def test_conversation_round_trips_uuid_and_timestamps(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if session identity or timestamp metadata were not persisted."""
    organization_id = await _organization(repositories)
    conversation = ConversationRecord.new(
        organization_id=organization_id,
        title="Production investigation",
    )

    await repositories.conversations.add(conversation)
    stored = await repositories.conversations.get(conversation.id)

    assert stored == conversation
    assert stored.created_at.tzinfo is not None
    assert stored.updated_at.tzinfo is not None


async def test_environment_and_cluster_repositories_round_trip_metadata(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if target-scope aggregates lost identifiers or JSON metadata."""
    organization_id = await _organization(repositories)
    environment = EnvironmentRecord.new(
        organization_id=organization_id,
        name="production",
        metadata={"region": "cn-east-1"},
    )
    cluster = ClusterRecord.new(
        organization_id=organization_id,
        environment_id=environment.id,
        external_id="cluster-a",
        name="payments",
        metadata={"executor": "connected"},
    )

    await repositories.environments.add(environment)
    await repositories.clusters.add(cluster)

    assert await repositories.environments.get(environment.id) == environment
    assert await repositories.clusters.get(cluster.id) == cluster


async def test_incident_fingerprint_is_unique_within_organization(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if duplicate alert deliveries could create duplicate Incidents."""
    organization_id = await _organization(repositories)
    first = IncidentRecord.new(
        organization_id=organization_id,
        fingerprint="cluster-a:PodCrashLooping:payments",
        payload={"status": "firing"},
    )
    duplicate = IncidentRecord.new(
        organization_id=organization_id,
        fingerprint=first.fingerprint,
        payload={"status": "firing"},
    )
    await repositories.incidents.add(first)

    with pytest.raises(UniqueViolation):
        await repositories.incidents.add(duplicate)


async def test_incident_repository_finds_and_updates_existing_incident(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if later alert deliveries could not resume the existing Incident."""
    organization_id = await _organization(repositories)
    incident = IncidentRecord.new(
        organization_id=organization_id,
        fingerprint="cluster-a:HighLatency:checkout",
        payload={"status": "firing"},
    )
    await repositories.incidents.add(incident)

    updated = incident.with_payload({"status": "resolved"}, status="resolved")
    await repositories.incidents.update(updated)

    stored = await repositories.incidents.find_by_fingerprint(organization_id, incident.fingerprint)
    assert stored is not None
    assert stored.status == "resolved"
    assert stored.payload == {"status": "resolved"}


async def test_tool_idempotency_key_is_unique_within_organization(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if the same mutation key could be claimed twice."""
    organization_id = await _organization(repositories)
    first = ToolCallRecord.new(
        organization_id=organization_id,
        call_id="call-1",
        tool_name="resource_change",
        idempotency_key="run-1:call-1",
        request_fingerprint="a" * 64,
        payload={"resource": "deployment/payments"},
    )
    duplicate = ToolCallRecord.new(
        organization_id=organization_id,
        call_id="call-2",
        tool_name="resource_change",
        idempotency_key=first.idempotency_key,
        request_fingerprint="b" * 64,
        payload={"resource": "deployment/payments"},
    )
    await repositories.tool_calls.add(first)

    with pytest.raises(UniqueViolation):
        await repositories.tool_calls.add(duplicate)


async def test_tool_call_repository_reads_and_updates_idempotent_result(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if a safe replay could not recover the original tool result."""
    organization_id = await _organization(repositories)
    record = ToolCallRecord.new(
        organization_id=organization_id,
        call_id="call-1",
        tool_name="resource_change",
        idempotency_key="run-2:call-1",
        request_fingerprint="d" * 64,
        payload={"resource": "deployment/checkout"},
    )
    await repositories.tool_calls.add(record)

    await repositories.tool_calls.update(record.with_result({"status": "success"}))

    stored = await repositories.tool_calls.get_by_idempotency_key(organization_id, "run-2:call-1")
    assert stored is not None
    assert stored.result_payload == {"status": "success"}


async def test_approval_and_skill_repositories_round_trip_mutable_assignments(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if approvals or administrator-managed Skill assignments lost state."""
    organization_id = await _organization(repositories)
    conversation = ConversationRecord.new(organization_id=organization_id)
    await repositories.conversations.add(conversation)
    run = AgentRunRecord.new(conversation_id=conversation.id, input_text="restart checkout")
    await repositories.runs.add(run)
    approval = ApprovalRecord.new(
        run_id=run.id,
        request_hash="e" * 64,
        request_payload={"rule_id": "change.medium"},
    )
    skill = InstalledSkillRecord.new(
        organization_id=organization_id,
        name="kubernetes-investigation",
        version="1.0.0",
        digest="f" * 64,
        content_root="/opt/tianji/skills/kubernetes-investigation",
        metadata={"description": "Kubernetes investigation workflow"},
    )
    assignment = SkillAssignmentRecord.new(
        organization_id=organization_id,
        installed_skill_id=skill.id,
        agent_profile="default",
    )

    await repositories.approvals.add(approval)
    await repositories.approvals.update(
        approval.with_decision(status="approved", decision_payload={"actor_id": "actor-1"})
    )
    await repositories.installed_skills.add(skill)
    await repositories.skill_assignments.add(assignment)
    await repositories.skill_assignments.update(assignment.with_enabled(False))

    stored_approval = await repositories.approvals.get(approval.id)
    stored_skill = await repositories.installed_skills.find_by_digest(
        organization_id, skill.name, skill.digest
    )
    stored_assignments = await repositories.skill_assignments.for_profile(
        organization_id, "default"
    )
    assert stored_approval.status == "approved"
    assert stored_approval.decision_payload == {"actor_id": "actor-1"}
    assert stored_skill == skill
    assert len(stored_assignments) == 1
    assert stored_assignments[0].enabled is False


async def test_postgres_transaction_rolls_back_append_first_invalid_transition(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if the real unit of work committed an event whose reducer rejected it."""
    organization_id = await _organization(repositories)
    conversation = ConversationRecord.new(organization_id=organization_id)
    await repositories.conversations.add(conversation)
    service = SessionService(repositories)
    run = await service.create_run(conversation_id=conversation.id, input_text="hello")
    events_before = await repositories.application_events.for_aggregate(run.id)

    with pytest.raises(InvalidTransition):
        await service.apply_agent_event(
            run.id,
            RunFinished(
                outcome="responded",
                consumed_budget=BudgetConsumption(
                    model_turns=0,
                    tool_calls=0,
                    concurrent_tool_calls=0,
                    elapsed_seconds=0.0,
                    estimated_model_cost=0.0,
                ),
            ),
        )

    stored = await repositories.runs.get(run.id)
    assert stored.status.value == "queued"
    assert await repositories.application_events.for_aggregate(run.id) == events_before


async def test_evidence_round_trips_without_plaintext_raw_content(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if evidence metadata or encrypted retention fields were lost."""
    now = datetime.now(UTC)
    record = StoredEvidence(
        ref=EvidenceRef(
            uri=f"evidence://kubernetes/{uuid4()}",
            source="kubernetes",
            captured_at=now,
            content_sha256="c" * 64,
            redaction_version="redactor-v1",
        ),
        locator="cluster-a/default/pod-a",
        query={"kind": "Pod"},
        excerpt="redacted diagnostic excerpt",
        truncated=False,
        encrypted_raw=b"ciphertext-only",
        encryption=EncryptionMetadata(key_id="retention-key-v1", nonce=b"123456789012"),
    )

    await repositories.evidence.add(record)
    stored = await repositories.evidence.get(record.ref.uri)

    assert stored == record
    assert b"diagnostic excerpt" not in (stored.encrypted_raw or b"")


async def test_audit_repository_exposes_append_only_api_and_database_enforces_it(
    repositories: PostgresRepositories, database: PostgresDatabase
) -> None:
    """Would fail if audit history could be rewritten or deleted."""
    organization_id = await _organization(repositories)
    event = AuditEvent(
        call=ToolCall(
            id="call-audit",
            name="telemetry_query",
            arguments={"query": "up"},
            actor=Actor(id="actor-1", organization_id=organization_id, roles=frozenset({"viewer"})),
            scope=Scope(organization_id=organization_id),
        ),
        outcome="denied",
        result=PolicyDenied(
            call_id="call-audit",
            tool_name="telemetry_query",
            rule_id="test.denied",
            reason="test policy denial",
            risk=RiskLevel.HIGH,
        ),
    )
    stored = await repositories.audit.append(event)

    assert not hasattr(repositories.audit, "update")
    assert not hasattr(repositories.audit, "delete")
    assert [record.id for record in await repositories.audit.for_organization(organization_id)] == [
        stored.id
    ]
    with pytest.raises(RaiseException, match="append-only"):
        await database.execute(
            "UPDATE audit_events SET event_type = 'rewritten' WHERE id = %s",
            (stored.id,),
        )


async def test_checkpoint_factory_uses_official_postgres_saver(
    database: PostgresDatabase,
) -> None:
    """Would fail if application code recreated LangGraph checkpoint persistence."""
    checkpointer = create_async_postgres_checkpointer(database.pool)

    assert isinstance(checkpointer, AsyncPostgresSaver)
    await checkpointer.setup()
    table_names = await database.fetch_column(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name LIKE 'checkpoint%'
        """
    )
    assert "checkpoints" in table_names
