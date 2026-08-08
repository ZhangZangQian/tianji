from __future__ import annotations

import asyncio
import io
import json
import os
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import sql
from psycopg.errors import CheckViolation, ForeignKeyViolation, RaiseException, UniqueViolation

from tianji_ops_agent.adapters.change_evidence import ChangeEvidenceAdapter
from tianji_ops_agent.agent.checkpoint import create_async_postgres_checkpointer
from tianji_ops_agent.agent.events import (
    ApprovalNeeded,
    BudgetConsumption,
    RunFinished,
    RunStarted,
    ToolCallCompleted,
    ToolCallProposed,
)
from tianji_ops_agent.agent.events import RunFailed as AgentRunFailed
from tianji_ops_agent.domain.models import (
    Actor,
    AuditEvent,
    EvidenceRef,
    PolicyDenied,
    RiskLevel,
    Scope,
    ToolCall,
    ToolResult,
)
from tianji_ops_agent.domain.reducer import InvalidTransition
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.evidence.store import (
    AsyncEvidenceStore,
    EncryptionMetadata,
    StoredEvidence,
)
from tianji_ops_agent.sessions.repository import AgentRunRecord, ConversationRecord
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.skills.service import SkillService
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


def _skill_archive(version: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(
            "safe/SKILL.md",
            f"---\nname: safe\ndescription: Use when safe.\n---\n# {version}\n".encode(),
        )
    return output.getvalue()


@pytest.fixture(scope="session")
async def database() -> AsyncIterator[PostgresDatabase]:
    database = PostgresDatabase.from_dsn(DATABASE_URL, min_size=4, max_size=4)
    try:
        await database.open()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL integration database is unavailable: {exc}")
    await database.apply_migrations(PROJECT_ROOT / "migrations")
    yield database
    await database.close()


@pytest.fixture
async def repositories(database: PostgresDatabase) -> AsyncIterator[PostgresRepositories]:
    yield PostgresRepositories(database)


async def _organization(repositories: PostgresRepositories) -> str:
    organization = await repositories.organizations.create(
        slug=f"org-{uuid4().hex}", name="Integration Organization"
    )
    return organization.id


async def _cluster(repositories: PostgresRepositories, organization_id: str) -> str:
    cluster = ClusterRecord.new(
        organization_id=organization_id,
        external_id=f"cluster-{uuid4()}",
        name="integration-cluster",
    )
    await repositories.clusters.add(cluster)
    return cluster.id


class _FailUpgradeAudit:
    def __init__(self, inner: object) -> None:
        self._inner = inner

    async def append(self, event: AuditEvent) -> object:
        if event.call.arguments.get("skill_action") == "upgrade":
            raise RuntimeError("forced upgrade audit failure")
        return await self._inner.append(event)  # type: ignore[attr-defined]


class _FailUpgradeAuditRepositories:
    """Production repository adapter wrapper that faults only the final upgrade audit append."""

    def __init__(self, inner: PostgresRepositories) -> None:
        self._inner = inner
        self.installed_skills = inner.installed_skills
        self.skill_assignments = inner.skill_assignments
        self.audit = _FailUpgradeAudit(inner.audit)

    async def transaction_lock(self, key: str) -> None:
        await self._inner.transaction_lock(key)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_FailUpgradeAuditRepositories]:
        async with self._inner.transaction() as transaction:
            yield _FailUpgradeAuditRepositories(transaction)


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
        "approval_resume_generations",
        "approvals",
        "installed_skills",
        "skill_assignments",
        "evidence",
        "audit_events",
        "application_events",
        "tool_call_records",
        "webhook_credentials",
    }.issubset(set(table_names))


class _RollbackFreshMigration(Exception):
    pass


async def test_migrations_reapply_from_the_database_ledger_and_leave_repositories_usable(
    database: PostgresDatabase,
) -> None:
    """Would fail if a second control-plane startup replayed non-idempotent migration DDL."""
    await database.apply_migrations(PROJECT_ROOT / "migrations")
    await database.apply_migrations(PROJECT_ROOT / "migrations")

    rows = await database.fetch_all("SELECT name FROM tianji_schema_migrations ORDER BY name")
    assert [row["name"] for row in rows] == [
        path.name for path in sorted((PROJECT_ROOT / "migrations").glob("*.sql"))
    ]
    repositories = PostgresRepositories(database)
    organization = await repositories.organizations.create(
        slug=f"migration-ledger-{uuid4().hex}", name="Migration ledger verification"
    )
    assert organization.id


async def test_migrations_apply_to_a_fresh_schema(database: PostgresDatabase) -> None:
    """Would fail if fresh-install DDL diverged from the idempotent upgrade migration."""
    schema_name = f"migration_verify_{uuid4().hex}"

    with pytest.raises(_RollbackFreshMigration):
        async with database.transaction() as connection:
            await connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_name))
            )
            await connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema_name))
            )
            for migration_path in sorted((PROJECT_ROOT / "migrations").glob("*.sql")):
                await connection.execute(
                    migration_path.read_text(encoding="utf-8"),
                    prepare=False,
                )
            cursor = await connection.execute(
                """
                SELECT conname
                FROM pg_constraint
                WHERE connamespace = %s::regnamespace
                """,
                (schema_name,),
            )
            constraint_names = {row["conname"] for row in await cursor.fetchall()}
            assert {
                "clusters_organization_environment_fkey",
                "incidents_organization_conversation_fkey",
                "skill_assignments_organization_skill_fkey",
                "tool_call_records_organization_cluster_fkey",
                "webhook_credentials_organization_fkey",
                "webhook_credentials_hash_algorithm_check",
                "webhook_credentials_hash_iterations_check",
                "webhook_credentials_salt_length_check",
                "webhook_credentials_secret_hash_length_check",
                "approvals_generation_fkey",
            }.issubset(constraint_names)
            index_cursor = await connection.execute(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE schemaname = %s
                  AND indexname = 'incidents_active_organization_fingerprint_idx'
                """,
                (schema_name,),
            )
            index_row = await index_cursor.fetchone()
            assert index_row is not None
            assert "WHERE (status = 'active'::text)" in index_row["indexdef"]
            raise _RollbackFreshMigration


async def test_hardening_migration_upgrades_the_legacy_schema_shape(
    database: PostgresDatabase,
) -> None:
    """Would fail if upgrades retained nullable cluster scope or unvalidated tenant FKs."""
    schema_name = f"migration_upgrade_{uuid4().hex}"

    with pytest.raises(_RollbackFreshMigration):
        async with database.transaction() as connection:
            await connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_name))
            )
            await connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema_name))
            )
            for migration_name in ("001_initial.sql", "002_evidence_and_audit.sql"):
                await connection.execute(
                    (PROJECT_ROOT / "migrations" / migration_name).read_text(encoding="utf-8"),
                    prepare=False,
                )
            await connection.execute(
                """
                ALTER TABLE clusters DROP CONSTRAINT clusters_organization_environment_fkey;
                ALTER TABLE incidents DROP CONSTRAINT incidents_organization_conversation_fkey;
                ALTER TABLE skill_assignments
                    DROP CONSTRAINT skill_assignments_organization_skill_fkey;
                ALTER TABLE tool_call_records
                    DROP CONSTRAINT tool_call_records_organization_cluster_fkey;
                ALTER TABLE tool_call_records DROP COLUMN cluster_id CASCADE;
                ALTER TABLE tool_call_records
                    ADD CONSTRAINT tool_call_records_organization_id_idempotency_key_key
                    UNIQUE (organization_id, idempotency_key);
                """,
                prepare=False,
            )
            await connection.execute(
                (PROJECT_ROOT / "migrations" / "003_task_10_hardening.sql").read_text(
                    encoding="utf-8"
                ),
                prepare=False,
            )
            nullable_cursor = await connection.execute(
                """
                SELECT is_nullable
                FROM information_schema.columns
                WHERE table_schema = %s
                  AND table_name = 'tool_call_records'
                  AND column_name = 'cluster_id'
                """,
                (schema_name,),
            )
            assert (await nullable_cursor.fetchone())["is_nullable"] == "NO"  # type: ignore[index]
            validation_cursor = await connection.execute(
                """
                SELECT conname, convalidated
                FROM pg_constraint
                WHERE connamespace = %s::regnamespace
                  AND conname IN (
                      'clusters_organization_environment_fkey',
                      'incidents_organization_conversation_fkey',
                      'skill_assignments_organization_skill_fkey',
                      'tool_call_records_organization_cluster_fkey'
                  )
                """,
                (schema_name,),
            )
            validations = {
                row["conname"]: row["convalidated"] for row in await validation_cursor.fetchall()
            }
            assert validations and all(validations.values())
            raise _RollbackFreshMigration


async def test_alert_ingestion_migration_upgrades_and_reapplies_to_task10_schema(
    database: PostgresDatabase,
) -> None:
    """Would fail if migration 004 could not safely upgrade the committed Task 10 schema."""
    schema_name = f"alert_ingestion_upgrade_{uuid4().hex}"

    with pytest.raises(_RollbackFreshMigration):
        async with database.transaction() as connection:
            await connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_name))
            )
            await connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema_name))
            )
            for migration_name in (
                "001_initial.sql",
                "002_evidence_and_audit.sql",
                "003_task_10_hardening.sql",
            ):
                await connection.execute(
                    (PROJECT_ROOT / "migrations" / migration_name).read_text(encoding="utf-8"),
                    prepare=False,
                )
            organization_id = uuid4()
            await connection.execute(
                """
                INSERT INTO organizations (id, slug, name)
                VALUES (%s, %s, %s)
                """,
                (organization_id, f"upgrade-{uuid4().hex}", "Upgrade Organization"),
            )
            await connection.execute(
                """
                INSERT INTO incidents
                    (id, organization_id, fingerprint, status, payload)
                VALUES (%s, %s, %s, 'active', '{}'::jsonb)
                """,
                (uuid4(), organization_id, "existing-active-fingerprint"),
            )
            migration = (PROJECT_ROOT / "migrations" / "004_alertmanager_ingestion.sql").read_text(
                encoding="utf-8"
            )
            await connection.execute(migration, prepare=False)
            await connection.execute(migration, prepare=False)

            cursor = await connection.execute(
                """
                SELECT
                    to_regclass('webhook_credentials') IS NOT NULL AS credential_table,
                    to_regclass('incidents_active_organization_fingerprint_idx') IS NOT NULL
                        AS active_index
                """
            )
            row = await cursor.fetchone()
            assert row is not None
            assert row["credential_table"] is True
            assert row["active_index"] is True
            await connection.execute(
                """
                INSERT INTO incidents
                    (id, organization_id, fingerprint, status, payload)
                VALUES (%s, %s, %s, 'resolved', '{}'::jsonb)
                """,
                (uuid4(), organization_id, "existing-active-fingerprint"),
            )
            with pytest.raises(UniqueViolation):
                async with connection.transaction():
                    await connection.execute(
                        """
                        INSERT INTO incidents
                            (id, organization_id, fingerprint, status, payload)
                        VALUES (%s, %s, %s, 'active', '{}'::jsonb)
                        """,
                        (uuid4(), organization_id, "existing-active-fingerprint"),
                    )
            raise _RollbackFreshMigration


async def test_webhook_credential_hardening_migration_upgrades_and_reapplies(
    database: PostgresDatabase,
) -> None:
    """Would fail if migration 005 retained dangerous stored PBKDF2 parameters."""
    schema_name = f"credential_hardening_upgrade_{uuid4().hex}"

    with pytest.raises(_RollbackFreshMigration):
        async with database.transaction() as connection:
            await connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_name))
            )
            await connection.execute(
                sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema_name))
            )
            for migration_name in (
                "001_initial.sql",
                "002_evidence_and_audit.sql",
                "003_task_10_hardening.sql",
                "004_alertmanager_ingestion.sql",
            ):
                await connection.execute(
                    (PROJECT_ROOT / "migrations" / migration_name).read_text(encoding="utf-8"),
                    prepare=False,
                )
            organization_id = uuid4()
            credential_id = uuid4()
            await connection.execute(
                "INSERT INTO organizations (id, slug, name) VALUES (%s, %s, %s)",
                (organization_id, f"credential-upgrade-{uuid4().hex}", "Credential Upgrade"),
            )
            await connection.execute(
                """
                INSERT INTO webhook_credentials
                    (id, organization_id, token_id, hash_algorithm, hash_iterations,
                     salt, secret_hash, status)
                VALUES (%s, %s, %s, 'unsupported', 1, %s, %s, 'active')
                """,
                (credential_id, organization_id, "weak_token_id", b"x", b"y"),
            )

            migration = (
                PROJECT_ROOT / "migrations" / "005_webhook_credential_hardening.sql"
            ).read_text(encoding="utf-8")
            await connection.execute(migration, prepare=False)
            await connection.execute(migration, prepare=False)

            row_cursor = await connection.execute(
                """
                SELECT status, hash_algorithm, hash_iterations,
                       octet_length(salt) AS salt_length,
                       octet_length(secret_hash) AS hash_length
                FROM webhook_credentials
                WHERE id = %s
                """,
                (credential_id,),
            )
            row = await row_cursor.fetchone()
            assert row is not None
            assert row["status"] == "revoked"
            assert row["hash_algorithm"] == "pbkdf2-hmac-sha256"
            assert row["hash_iterations"] == 600_000
            assert row["salt_length"] == 16
            assert row["hash_length"] == 32

            constraint_cursor = await connection.execute(
                """
                SELECT conname, convalidated
                FROM pg_constraint
                WHERE connamespace = %s::regnamespace
                  AND conname LIKE 'webhook_credentials_%%_check'
                """,
                (schema_name,),
            )
            constraints = {
                item["conname"]: item["convalidated"] for item in await constraint_cursor.fetchall()
            }
            assert {
                "webhook_credentials_hash_algorithm_check",
                "webhook_credentials_hash_iterations_check",
                "webhook_credentials_salt_length_check",
                "webhook_credentials_secret_hash_length_check",
            }.issubset(constraints)
            assert all(constraints.values())

            unsafe_rows = [
                ("unsupported", 600_000, b"s" * 16, b"h" * 32),
                ("pbkdf2-hmac-sha256", 1_200_001, b"s" * 16, b"h" * 32),
                ("pbkdf2-hmac-sha256", 600_000, b"short", b"h" * 32),
                ("pbkdf2-hmac-sha256", 600_000, b"s" * 16, b"short"),
            ]
            for index, (algorithm, iterations, salt_value, hash_value) in enumerate(unsafe_rows):
                with pytest.raises(CheckViolation):
                    async with connection.transaction():
                        await connection.execute(
                            """
                            INSERT INTO webhook_credentials
                                (id, organization_id, token_id, hash_algorithm, hash_iterations,
                                 salt, secret_hash, status)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, 'active')
                            """,
                            (
                                uuid4(),
                                organization_id,
                                f"unsafe_token_id_{index}",
                                algorithm,
                                iterations,
                                salt_value,
                                hash_value,
                            ),
                        )
            raise _RollbackFreshMigration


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


async def test_environment_repository_lists_only_one_organization(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if workspace target discovery crossed organization boundaries."""
    organization_id = await _organization(repositories)
    other_organization_id = await _organization(repositories)
    production = EnvironmentRecord.new(
        organization_id=organization_id,
        name="production",
    )
    staging = EnvironmentRecord.new(
        organization_id=organization_id,
        name="staging",
    )
    foreign = EnvironmentRecord.new(
        organization_id=other_organization_id,
        name="foreign",
    )
    for environment in (staging, production, foreign):
        await repositories.environments.add(environment)

    stored = await repositories.environments.list_for_organization(organization_id)

    assert stored == (production, staging)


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


async def test_tool_idempotency_key_is_scoped_by_organization_and_cluster(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if a replay key collided across clusters or duplicated within one cluster."""
    organization_id = await _organization(repositories)
    first_cluster = ClusterRecord.new(
        organization_id=organization_id,
        external_id=f"cluster-a-{uuid4()}",
        name="cluster-a",
    )
    second_cluster = ClusterRecord.new(
        organization_id=organization_id,
        external_id=f"cluster-b-{uuid4()}",
        name="cluster-b",
    )
    await repositories.clusters.add(first_cluster)
    await repositories.clusters.add(second_cluster)
    first = ToolCallRecord.new(
        organization_id=organization_id,
        cluster_id=first_cluster.id,
        call_id="call-1",
        tool_name="resource_change",
        idempotency_key="shared-key",
        request_fingerprint="a" * 64,
        payload={"resource": "deployment/payments"},
    )
    other_cluster = ToolCallRecord.new(
        organization_id=organization_id,
        cluster_id=second_cluster.id,
        call_id="call-2",
        tool_name="resource_change",
        idempotency_key="shared-key",
        request_fingerprint="b" * 64,
        payload={"resource": "deployment/payments"},
    )
    duplicate = ToolCallRecord.new(
        organization_id=organization_id,
        cluster_id=first_cluster.id,
        call_id="call-3",
        tool_name="resource_change",
        idempotency_key="shared-key",
        request_fingerprint="c" * 64,
        payload={"resource": "deployment/payments"},
    )
    await repositories.tool_calls.add(first)
    await repositories.tool_calls.add(other_cluster)

    with pytest.raises(UniqueViolation):
        await repositories.tool_calls.add(duplicate)

    stored_first = await repositories.tool_calls.get_by_idempotency_key(
        organization_id, first_cluster.id, "shared-key"
    )
    stored_second = await repositories.tool_calls.get_by_idempotency_key(
        organization_id, second_cluster.id, "shared-key"
    )
    assert stored_first is not None and stored_first.id == first.id
    assert stored_second is not None and stored_second.id == other_cluster.id


async def test_tool_call_repository_reads_and_updates_idempotent_result(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if a safe replay could not recover the original tool result."""
    organization_id = await _organization(repositories)
    cluster_id = await _cluster(repositories, organization_id)
    record = ToolCallRecord.new(
        organization_id=organization_id,
        cluster_id=cluster_id,
        call_id="call-1",
        tool_name="resource_change",
        idempotency_key="run-2:call-1",
        request_fingerprint="d" * 64,
        payload={"resource": "deployment/checkout"},
    )
    await repositories.tool_calls.add(record)

    await repositories.tool_calls.update(record.with_result({"status": "success"}))

    stored = await repositories.tool_calls.get_by_idempotency_key(
        organization_id, cluster_id, "run-2:call-1"
    )
    assert stored is not None
    assert stored.result_payload == {"status": "success"}


async def test_empty_optional_json_objects_remain_distinct_from_sql_null(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if repository truthiness checks collapsed a present `{}` into NULL."""
    organization_id = await _organization(repositories)
    cluster_id = await _cluster(repositories, organization_id)
    conversation = ConversationRecord.new(organization_id=organization_id)
    await repositories.conversations.add(conversation)
    run = AgentRunRecord.new(conversation_id=conversation.id, input_text="approve")
    await repositories.runs.add(run)

    added_approval = ApprovalRecord.new(
        run_id=run.id,
        request_hash="1" * 64,
        request_payload={"rule_id": "change.medium"},
    ).with_decision(status="approved", decision_payload={})
    updated_approval = ApprovalRecord.new(
        run_id=run.id,
        request_hash="2" * 64,
        request_payload={"rule_id": "change.medium"},
    )
    added_tool_call = ToolCallRecord.new(
        organization_id=organization_id,
        cluster_id=cluster_id,
        call_id="call-empty-add",
        tool_name="resource_change",
        idempotency_key="empty-add",
        request_fingerprint="3" * 64,
        payload={"resource": "deployment/api"},
    ).with_result({})
    updated_tool_call = ToolCallRecord.new(
        organization_id=organization_id,
        cluster_id=cluster_id,
        call_id="call-empty-update",
        tool_name="resource_change",
        idempotency_key="empty-update",
        request_fingerprint="4" * 64,
        payload={"resource": "deployment/api"},
    )

    await repositories.approvals.add(added_approval)
    await repositories.approvals.add(updated_approval)
    await repositories.approvals.update(
        updated_approval.with_decision(status="approved", decision_payload={})
    )
    await repositories.tool_calls.add(added_tool_call)
    await repositories.tool_calls.add(updated_tool_call)
    await repositories.tool_calls.update(updated_tool_call.with_result({}))

    stored_added_tool_call = await repositories.tool_calls.get_by_idempotency_key(
        organization_id, cluster_id, "empty-add"
    )
    stored_updated_tool_call = await repositories.tool_calls.get_by_idempotency_key(
        organization_id, cluster_id, "empty-update"
    )
    assert (await repositories.approvals.get(added_approval.id)).decision_payload == {}
    assert (await repositories.approvals.get(updated_approval.id)).decision_payload == {}
    assert stored_added_tool_call is not None and stored_added_tool_call.result_payload == {}
    assert stored_updated_tool_call is not None and stored_updated_tool_call.result_payload == {}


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


async def test_installed_skills_list_for_organization_is_isolated_and_deterministic(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if an organization read included another tenant or had unstable version ordering."""
    org_a = await repositories.organizations.create(slug=f"org-a-{uuid4().hex}", name="Organization A")
    org_b = await repositories.organizations.create(slug=f"org-b-{uuid4().hex}", name="Organization B")
    old = replace(
        InstalledSkillRecord.new(
            organization_id=org_a.id,
            name="alpha",
            version="old-digest",
            digest="old-digest",
            content_root="/opt/tianji/skills/alpha/old",
        ),
        created_at=datetime(2026, 8, 4, 12, 0, tzinfo=UTC),
    )
    new = replace(
        InstalledSkillRecord.new(
            organization_id=org_a.id,
            name="alpha",
            version="new-digest",
            digest="new-digest",
            content_root="/opt/tianji/skills/alpha/new",
        ),
        created_at=datetime(2026, 8, 4, 12, 1, tzinfo=UTC),
    )
    foreign = replace(
        InstalledSkillRecord.new(
            organization_id=org_b.id,
            name="beta",
            version="foreign-digest",
            digest="foreign-digest",
            content_root="/opt/tianji/skills/beta/foreign",
        ),
        created_at=datetime(2026, 8, 4, 12, 2, tzinfo=UTC),
    )

    await repositories.installed_skills.add(old)
    await repositories.installed_skills.add(new)
    await repositories.installed_skills.add(foreign)

    records = await repositories.installed_skills.list_for_organization(org_a.id)

    assert [(item.name, item.digest) for item in records] == [
        ("alpha", "new-digest"),
        ("alpha", "old-digest"),
    ]


async def test_skill_service_upgrade_rolls_back_all_writes_when_its_audit_append_fails(
    database: PostgresDatabase, repositories: PostgresRepositories, tmp_path: Path
) -> None:
    """Would fail if the real transaction committed a version or assignment before upgrade audit failed."""
    organization_id = await _organization(repositories)
    actor = Actor(id="admin-1", organization_id=organization_id, roles=frozenset({"admin"}))
    data_root = tmp_path / "data"
    service = SkillService(data_root=data_root, repositories=repositories)
    old = await service.install_zip(
        org_id=organization_id, archive=_skill_archive("v1"), actor=actor
    )
    await service.enable(
        org_id=organization_id,
        name="safe",
        digest=old.digest,
        profile="default",
        actor=actor,
    )
    assignments_before = await repositories.skill_assignments.for_profile(organization_id, "default")
    audits_before = await repositories.audit.for_organization(organization_id)
    failed_service = SkillService(
        data_root=data_root, repositories=_FailUpgradeAuditRepositories(repositories)  # type: ignore[arg-type]
    )

    with pytest.raises(RuntimeError, match="forced upgrade audit failure"):
        await failed_service.upgrade(
            org_id=organization_id,
            name="safe",
            archive=_skill_archive("v2"),
            profile="default",
            actor=actor,
        )

    stored_versions = await database.fetch_all(
        """
        SELECT digest
        FROM installed_skills
        WHERE organization_id::text = %s AND name = %s
        ORDER BY digest
        """,
        (organization_id, "safe"),
    )
    assert stored_versions == [{"digest": old.digest}]
    assert await repositories.skill_assignments.for_profile(organization_id, "default") == assignments_before
    assert await repositories.audit.for_organization(organization_id) == audits_before
    assert {path.name for path in (data_root / "skills" / organization_id / "safe").iterdir()} == {
        old.digest
    }


async def test_cluster_rejects_environment_owned_by_another_organization(
    repositories: PostgresRepositories, database: PostgresDatabase
) -> None:
    """Would fail if duplicated cluster ownership could disagree with its Environment."""
    cluster_organization_id = await _organization(repositories)
    environment_organization_id = await _organization(repositories)
    environment = EnvironmentRecord.new(
        organization_id=environment_organization_id,
        name=f"foreign-environment-{uuid4()}",
    )
    await repositories.environments.add(environment)
    invalid = ClusterRecord.new(
        organization_id=cluster_organization_id,
        environment_id=environment.id,
        external_id=f"foreign-cluster-{uuid4()}",
        name="foreign-cluster",
    )

    with pytest.raises(ForeignKeyViolation):
        async with database.transaction() as connection:
            transactional = PostgresRepositories(database, connection)
            await transactional.clusters.add(invalid)
            raise AssertionError("cross-organization Environment link was accepted")


async def test_incident_rejects_conversation_owned_by_another_organization(
    repositories: PostgresRepositories, database: PostgresDatabase
) -> None:
    """Would fail if duplicated Incident ownership could disagree with its Conversation."""
    incident_organization_id = await _organization(repositories)
    conversation_organization_id = await _organization(repositories)
    conversation = ConversationRecord.new(organization_id=conversation_organization_id)
    await repositories.conversations.add(conversation)
    invalid = IncidentRecord.new(
        organization_id=incident_organization_id,
        conversation_id=conversation.id,
        fingerprint=f"foreign-conversation-{uuid4()}",
        payload={"status": "firing"},
    )

    with pytest.raises(ForeignKeyViolation):
        async with database.transaction() as connection:
            transactional = PostgresRepositories(database, connection)
            await transactional.incidents.add(invalid)
            raise AssertionError("cross-organization Conversation link was accepted")


async def test_skill_assignment_rejects_skill_owned_by_another_organization(
    repositories: PostgresRepositories, database: PostgresDatabase
) -> None:
    """Would fail if one tenant could assign another tenant's installed Skill."""
    assignment_organization_id = await _organization(repositories)
    skill_organization_id = await _organization(repositories)
    skill = InstalledSkillRecord.new(
        organization_id=skill_organization_id,
        name=f"foreign-skill-{uuid4()}",
        version="1.0.0",
        digest=uuid4().hex * 2,
        content_root="/opt/tianji/skills/foreign",
    )
    await repositories.installed_skills.add(skill)
    invalid = SkillAssignmentRecord.new(
        organization_id=assignment_organization_id,
        installed_skill_id=skill.id,
        agent_profile="default",
    )

    with pytest.raises(ForeignKeyViolation):
        async with database.transaction() as connection:
            transactional = PostgresRepositories(database, connection)
            await transactional.skill_assignments.add(invalid)
            raise AssertionError("cross-organization Skill assignment was accepted")


async def test_tool_call_rejects_cluster_owned_by_another_organization(
    repositories: PostgresRepositories, database: PostgresDatabase
) -> None:
    """Would fail if idempotency ownership could disagree with the target Cluster."""
    call_organization_id = await _organization(repositories)
    cluster_organization_id = await _organization(repositories)
    cluster_id = await _cluster(repositories, cluster_organization_id)
    invalid = ToolCallRecord.new(
        organization_id=call_organization_id,
        cluster_id=cluster_id,
        call_id="cross-tenant-call",
        tool_name="resource_change",
        idempotency_key=f"cross-tenant-{uuid4()}",
        request_fingerprint="5" * 64,
        payload={"resource": "deployment/api"},
    )

    with pytest.raises(ForeignKeyViolation):
        async with database.transaction() as connection:
            transactional = PostgresRepositories(database, connection)
            await transactional.tool_calls.add(invalid)
            raise AssertionError("cross-organization Cluster link was accepted")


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


async def test_postgres_failed_waiting_approval_run_commits_coherent_terminal_state(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if WaitingApproval failure rolled back its durable terminal event."""
    organization_id = await _organization(repositories)
    conversation = ConversationRecord.new(organization_id=organization_id)
    await repositories.conversations.add(conversation)
    service = SessionService(repositories)
    run = await service.create_run(conversation_id=conversation.id, input_text="restart api")
    await service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-waiting-failure",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    waiting = await service.apply_agent_event(
        run.id,
        ApprovalNeeded(request={"approval_id": "approval-postgres"}),
    )
    assert waiting.status.value == "waiting"

    stored = await service.apply_agent_event(
        run.id,
        AgentRunFailed(
            error="approval channel failed",
            consumed_budget=BudgetConsumption(
                model_turns=1,
                tool_calls=1,
                concurrent_tool_calls=1,
                elapsed_seconds=0.1,
                estimated_model_cost=0.0,
            ),
        ),
    )

    operation = await repositories.operations.for_run(run.id)
    events = await repositories.application_events.for_aggregate(run.id)
    assert events[-1].event_type == "run_failed"
    assert stored.status.value == "failed"
    assert (await repositories.conversations.get(conversation.id)).status.value == "idle"
    assert operation is not None and operation.status.value == "closed"
    assert operation.outcome is not None and operation.outcome.value == "inconclusive"


async def test_postgres_verification_call_id_round_trip_rejects_stale_evidence(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if JSONB snapshots lost the verification call ID or accepted stale evidence."""
    organization_id = await _organization(repositories)
    conversation = ConversationRecord.new(organization_id=organization_id)
    await repositories.conversations.add(conversation)
    service = SessionService(repositories)
    run = await service.create_run(conversation_id=conversation.id, input_text="repair api")
    await service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    await service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload scaled"},
        ),
    )
    await service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-verify-stale",
            tool_name="resource_query",
            arguments={"kind": "Deployment", "name": "api"},
        ),
    )
    await service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-verify-current",
            tool_name="resource_query",
            arguments={"kind": "Deployment", "name": "api"},
        ),
    )

    reloaded_run = await repositories.runs.get(run.id)
    reloaded_operation = await repositories.operations.for_run(run.id)
    assert reloaded_operation is not None
    assert reloaded_run.snapshot.operation == reloaded_operation.snapshot
    assert (
        getattr(reloaded_run.snapshot.operation, "expected_verification_call_id", None)
        == "call-verify-current"
    )
    evidence = {
        "status": "success",
        "summary": "workload is healthy",
        "evidence_refs": [
            {
                "uri": "evidence://kubernetes/payments-ready",
                "source": "kubernetes",
                "captured_at": "2026-08-05T00:00:00Z",
                "content_sha256": "b" * 64,
                "redaction_version": "v1",
            }
        ],
    }
    stale = await service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-verify-stale",
            tool_name="resource_query",
            result=evidence,
        ),
    )
    assert stale.snapshot.operation is not None
    assert stale.snapshot.operation.status.value == "verifying"

    verified = await service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-verify-current",
            tool_name="resource_query",
            result=evidence,
        ),
    )
    assert verified.snapshot.operation is not None
    assert verified.snapshot.operation.outcome is not None
    assert verified.snapshot.operation.outcome.value == "verified"


class _ConcurrentReadBarrier:
    def __init__(self) -> None:
        self.first_read = asyncio.Event()
        self.release = asyncio.Event()
        self._reads = 0
        self._lock = asyncio.Lock()

    async def after_unlocked_read(self) -> None:
        async with self._lock:
            self._reads += 1
            self.first_read.set()
            if self._reads == 2:
                self.release.set()
        await self.release.wait()


class _SkillTransactionLockState:
    def __init__(self) -> None:
        self.locked = False


class _CoordinatedSkillAssignments:
    def __init__(
        self, inner: object, barrier: _ConcurrentReadBarrier, state: _SkillTransactionLockState
    ) -> None:
        self._inner = inner
        self._barrier = barrier
        self._state = state

    async def add(self, assignment: SkillAssignmentRecord) -> None:
        await self._inner.add(assignment)  # type: ignore[attr-defined]

    async def update(self, assignment: SkillAssignmentRecord) -> None:
        await self._inner.update(assignment)  # type: ignore[attr-defined]

    async def for_profile(
        self, organization_id: str, agent_profile: str
    ) -> tuple[SkillAssignmentRecord, ...]:
        assignments = await self._inner.for_profile(  # type: ignore[attr-defined]
            organization_id, agent_profile
        )
        if not self._state.locked:
            await self._barrier.after_unlocked_read()
        return assignments


class _CoordinatedSkillTransaction:
    def __init__(self, inner: object, barrier: _ConcurrentReadBarrier) -> None:
        self._inner = inner
        self._state = _SkillTransactionLockState()
        self.installed_skills = inner.installed_skills  # type: ignore[attr-defined]
        self.skill_assignments = _CoordinatedSkillAssignments(
            inner.skill_assignments, barrier, self._state  # type: ignore[attr-defined]
        )
        self.audit = inner.audit  # type: ignore[attr-defined]

    async def transaction_lock(self, key: str) -> None:
        self._state.locked = True
        await self._inner.transaction_lock(key)  # type: ignore[attr-defined]


class _CoordinatedSkillRepositories:
    def __init__(self, inner: PostgresRepositories, barrier: _ConcurrentReadBarrier) -> None:
        self._inner = inner
        self._barrier = barrier
        self.installed_skills = inner.installed_skills
        self.skill_assignments = inner.skill_assignments
        self.audit = inner.audit

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_CoordinatedSkillTransaction]:
        async with self._inner.transaction() as transaction:
            yield _CoordinatedSkillTransaction(transaction, self._barrier)


async def test_concurrent_skill_upgrades_serialize_one_enabled_version_per_name(
    repositories: PostgresRepositories, tmp_path: Path
) -> None:
    """Would fail if different digests could both activate for one organization/profile/name."""
    organization_id = await _organization(repositories)
    actor = Actor(id="admin-1", organization_id=organization_id, roles=frozenset({"admin"}))
    setup = SkillService(data_root=tmp_path / "data", repositories=repositories)
    old = await setup.install_zip(
        org_id=organization_id, archive=_skill_archive("v1"), actor=actor
    )
    await setup.enable(
        org_id=organization_id,
        name="safe",
        digest=old.digest,
        profile="default",
        actor=actor,
    )
    barrier = _ConcurrentReadBarrier()
    coordinated = _CoordinatedSkillRepositories(repositories, barrier)
    service = SkillService(
        data_root=tmp_path / "data", repositories=coordinated  # type: ignore[arg-type]
    )

    await asyncio.wait_for(
        asyncio.gather(
            service.upgrade(
                org_id=organization_id,
                name="safe",
                archive=_skill_archive("v2-a"),
                profile="default",
                actor=actor,
            ),
            service.upgrade(
                org_id=organization_id,
                name="safe",
                archive=_skill_archive("v2-b"),
                profile="default",
                actor=actor,
            ),
        ),
        timeout=3.0,
    )

    enabled_same_name = []
    for assignment in await repositories.skill_assignments.for_profile(
        organization_id, "default"
    ):
        installed = await repositories.installed_skills.get(assignment.installed_skill_id)
        if assignment.enabled and installed.name == "safe":
            enabled_same_name.append(assignment)
    assert len(enabled_same_name) == 1


class _CoordinatedRunRepository:
    def __init__(self, inner: object, barrier: _ConcurrentReadBarrier) -> None:
        self._inner = inner
        self._barrier = barrier

    async def get(self, run_id: str) -> AgentRunRecord:
        record = await self._inner.get(run_id)  # type: ignore[attr-defined]
        await self._barrier.after_unlocked_read()
        return record

    async def get_for_update(self, run_id: str) -> AgentRunRecord:
        record = await self._inner.get_for_update(run_id)  # type: ignore[attr-defined]
        self._barrier.first_read.set()
        return record

    async def add(self, run: AgentRunRecord) -> None:
        await self._inner.add(run)  # type: ignore[attr-defined]

    async def update_snapshot(self, run_id: str, snapshot: object) -> AgentRunRecord:
        return await self._inner.update_snapshot(run_id, snapshot)  # type: ignore[attr-defined]

    async def has_active_for_conversation(
        self, conversation_id: str, *, excluding_run_id: str | None = None
    ) -> bool:
        return await self._inner.has_active_for_conversation(  # type: ignore[attr-defined]
            conversation_id,
            excluding_run_id=excluding_run_id,
        )


class _CoordinatedTransaction:
    def __init__(self, inner: object, barrier: _ConcurrentReadBarrier) -> None:
        self.conversations = inner.conversations  # type: ignore[attr-defined]
        self.runs = _CoordinatedRunRepository(inner.runs, barrier)  # type: ignore[attr-defined]
        self.operations = inner.operations  # type: ignore[attr-defined]
        self.application_events = inner.application_events  # type: ignore[attr-defined]


class _CoordinatedRepositories:
    def __init__(self, inner: PostgresRepositories, barrier: _ConcurrentReadBarrier) -> None:
        self._inner = inner
        self._barrier = barrier

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_CoordinatedTransaction]:
        async with self._inner.transaction() as transaction:
            yield _CoordinatedTransaction(transaction, self._barrier)


async def test_concurrent_agent_events_reduce_against_serialized_run_state(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if two transactions could overwrite snapshots derived from one stale read."""
    organization_id = await _organization(repositories)
    conversation = ConversationRecord.new(organization_id=organization_id)
    await repositories.conversations.add(conversation)
    setup_service = SessionService(repositories)
    run = await setup_service.create_run(conversation_id=conversation.id, input_text="inspect")
    await setup_service.apply_agent_event(run.id, RunStarted(run_id=run.id))

    barrier = _ConcurrentReadBarrier()
    service = SessionService(_CoordinatedRepositories(repositories, barrier))  # type: ignore[arg-type]
    tool_task = asyncio.create_task(
        service.apply_agent_event(
            run.id,
            ToolCallProposed(
                call_id="call-concurrent",
                tool_name="telemetry_query",
                arguments={"query": "up"},
            ),
        )
    )
    await asyncio.wait_for(barrier.first_read.wait(), timeout=1.0)
    finish_task = asyncio.create_task(
        service.apply_agent_event(
            run.id,
            RunFinished(
                outcome="completed",
                consumed_budget=BudgetConsumption(
                    model_turns=1,
                    tool_calls=1,
                    concurrent_tool_calls=1,
                    elapsed_seconds=0.1,
                    estimated_model_cost=0.0,
                ),
            ),
        )
    )
    await asyncio.gather(tool_task, finish_task)

    stored = await repositories.runs.get(run.id)
    operation = await repositories.operations.for_run(run.id)
    event_types = [
        event.event_type for event in await repositories.application_events.for_aggregate(run.id)
    ]
    assert event_types[-2:] == ["tool_call_proposed", "run_finished"]
    assert stored.status.value == "finished"
    assert stored.snapshot.operation is not None
    assert operation is not None and operation.snapshot == stored.snapshot.operation


async def test_postgres_conversation_idles_only_after_its_last_active_run(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if the active-run query or transactional status update diverged in PostgreSQL."""
    organization_id = await _organization(repositories)
    conversation = ConversationRecord.new(organization_id=organization_id)
    await repositories.conversations.add(conversation)
    service = SessionService(repositories)
    first = await service.create_run(conversation_id=conversation.id, input_text="first")
    second = await service.create_run(conversation_id=conversation.id, input_text="second")
    await service.apply_agent_event(first.id, RunStarted(run_id=first.id))
    await service.apply_agent_event(second.id, RunStarted(run_id=second.id))

    await service.apply_agent_event(
        first.id,
        RunFinished(
            outcome="responded",
            consumed_budget=BudgetConsumption(
                model_turns=1,
                tool_calls=0,
                concurrent_tool_calls=0,
                elapsed_seconds=0.1,
                estimated_model_cost=0.0,
            ),
        ),
    )
    assert (await repositories.conversations.get(conversation.id)).status.value == "active"

    await service.apply_agent_event(
        second.id,
        RunFinished(
            outcome="responded",
            consumed_budget=BudgetConsumption(
                model_turns=1,
                tool_calls=0,
                concurrent_tool_calls=0,
                elapsed_seconds=0.1,
                estimated_model_cost=0.0,
            ),
        ),
    )
    assert (await repositories.conversations.get(conversation.id)).status.value == "idle"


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


async def test_change_adapter_persists_through_async_postgres_evidence_store(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if the existing evidence abstraction could not use PostgreSQL asynchronously."""
    marker = "fixture-change-value"
    store = AsyncEvidenceStore(repositories.evidence, Redactor(), max_excerpt_bytes=512)
    adapter = ChangeEvidenceAdapter(
        fixtures=(
            {
                "id": "change-1",
                "cluster": "cluster-a",
                "workload": "checkout",
                "occurred_at": "2026-08-01T00:05:00+00:00",
                "summary": f"token={marker}",
            },
        ),
        evidence_store=store,
    )

    result = await adapter.search(
        cluster="cluster-a",
        workload="checkout",
        start="2026-08-01T00:00:00+00:00",
        end="2026-08-01T00:10:00+00:00",
    )

    assert result.status == "success"
    evidence = await store.read_redacted(result.evidence_refs[0])
    assert marker not in evidence.excerpt
    assert "[REDACTED]" in evidence.excerpt


async def test_audit_repository_exposes_append_only_api_and_database_enforces_it(
    repositories: PostgresRepositories, database: PostgresDatabase
) -> None:
    """Would fail if audit history could be rewritten or deleted."""
    organization_id = await _organization(repositories)
    marker = "audit-bearer-secret"
    event = AuditEvent(
        call=ToolCall(
            id="call-audit",
            name="telemetry_query",
            arguments={
                "authorization": f"Bearer {marker}",
                "items": ["x" * 4_096 for _ in range(40)],
            },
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
    serialized_payload = json.dumps(stored.payload, separators=(",", ":"), sort_keys=True)

    assert not hasattr(repositories.audit, "update")
    assert not hasattr(repositories.audit, "delete")
    assert marker not in serialized_payload
    assert "[REDACTED]" in serialized_payload
    assert len(serialized_payload.encode("utf-8")) <= 65_536
    replayed = AuditEvent.model_validate(stored.payload)
    assert replayed.outcome == event.outcome
    assert replayed.call.id == event.call.id
    assert replayed.call.name == event.call.name
    assert isinstance(replayed.result, PolicyDenied)
    assert replayed.result.rule_id == event.result.rule_id
    assert replayed.result.risk == event.result.risk
    assert [record.id for record in await repositories.audit.for_organization(organization_id)] == [
        stored.id
    ]
    with pytest.raises(RaiseException, match="append-only"):
        await database.execute(
            "UPDATE audit_events SET event_type = 'rewritten' WHERE id = %s",
            (stored.id,),
        )
    with pytest.raises(RaiseException, match="append-only"):
        await database.execute("TRUNCATE audit_events")
    assert [record.id for record in await repositories.audit.for_organization(organization_id)] == [
        stored.id
    ]


async def test_audit_repository_preserves_tool_result_contract_while_fitting_variable_data(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if fitting a ToolResult erased its mandatory outcome contract."""
    organization_id = await _organization(repositories)
    event = AuditEvent(
        call=ToolCall(
            id="call-audit-result",
            name="telemetry_query",
            arguments={"items": ["x" * 4_096 for _ in range(40)]},
            actor=Actor(id="actor-1", organization_id=organization_id),
            scope=Scope(organization_id=organization_id),
        ),
        outcome="completed",
        result=ToolResult.failed(
            error_code="provider.timeout",
            retryable=True,
            summary="provider failed " + ("s" * 10_000),
            data={"samples": ["y" * 4_096 for _ in range(40)]},
            warnings=("retry exhausted " + ("w" * 10_000),),
        ),
    )

    stored = await repositories.audit.append(event)
    replayed = AuditEvent.model_validate(stored.payload)
    serialized_payload = json.dumps(stored.payload, separators=(",", ":"), sort_keys=True)

    assert replayed.outcome == event.outcome
    assert replayed.call.id == event.call.id
    assert isinstance(replayed.result, ToolResult)
    assert replayed.result.status == event.result.status
    assert replayed.result.retryable is event.result.retryable
    assert replayed.result.error_code == event.result.error_code
    assert len(serialized_payload.encode("utf-8")) <= 65_536


async def test_audit_repository_rejects_oversized_governance_identifier_without_persistence(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if fitting silently truncated a governance identifier into a collision."""
    organization_id = await _organization(repositories)
    event = AuditEvent(
        call=ToolCall(
            id="x" * 513,
            name="telemetry_query",
            arguments={},
            actor=Actor(id="actor-1", organization_id=organization_id),
            scope=Scope(organization_id=organization_id),
        ),
        outcome="denied",
        result=PolicyDenied(
            call_id="x" * 513,
            tool_name="telemetry_query",
            rule_id="test.denied",
            reason="test policy denial",
            risk=RiskLevel.HIGH,
        ),
    )

    with pytest.raises(ValueError, match="governance field 'id' exceeds byte limit"):
        await repositories.audit.append(event)

    assert await repositories.audit.for_organization(organization_id) == ()


@pytest.mark.parametrize("secret_suffix", ["A" * 1_000, "B" * 1_000])
async def test_audit_redaction_cannot_collapse_distinct_oversized_governance_identifiers(
    secret_suffix: str,
    repositories: PostgresRepositories,
) -> None:
    """Would fail if redaction shortened distinct oversized governance IDs before validation."""
    organization_id = await _organization(repositories)
    call_id = f"Bearer {secret_suffix}"
    event = AuditEvent(
        call=ToolCall(
            id=call_id,
            name="telemetry_query",
            arguments={},
            actor=Actor(id="actor-1", organization_id=organization_id),
            scope=Scope(organization_id=organization_id),
        ),
        outcome="denied",
        result=PolicyDenied(
            call_id=call_id,
            tool_name="telemetry_query",
            rule_id="test.denied",
            reason="test policy denial",
            risk=RiskLevel.HIGH,
        ),
    )

    with pytest.raises(ValueError, match="governance field 'id' exceeds byte limit"):
        await repositories.audit.append(event)

    assert await repositories.audit.for_organization(organization_id) == ()


@pytest.mark.parametrize("call_id", ["Bearer distinct-token-a", "Bearer distinct-token-b"])
async def test_audit_redaction_cannot_mutate_governance_identifier(
    call_id: str,
    repositories: PostgresRepositories,
) -> None:
    """Would fail if sensitive-looking governance IDs normalized into one stored identity."""
    organization_id = await _organization(repositories)
    event = AuditEvent(
        call=ToolCall(
            id=call_id,
            name="telemetry_query",
            arguments={},
            actor=Actor(id="actor-1", organization_id=organization_id),
            scope=Scope(organization_id=organization_id),
        ),
        outcome="denied",
        result=PolicyDenied(
            call_id=call_id,
            tool_name="telemetry_query",
            rule_id="test.denied",
            reason="test policy denial",
            risk=RiskLevel.HIGH,
        ),
    )

    with pytest.raises(ValueError, match="governance fields cannot be changed by redaction"):
        await repositories.audit.append(event)

    assert await repositories.audit.for_organization(organization_id) == ()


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
