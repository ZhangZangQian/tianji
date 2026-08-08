"""Repository protocols and PostgreSQL implementations for persisted aggregates."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol, cast
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from tianji_ops_agent.domain.models import (
    ApprovalRequest,
    AuditEvent,
    PolicyDenied,
    Scope,
    ToolResult,
    thaw_json_value,
)
from tianji_ops_agent.domain.states import (
    ConversationStatus,
    OperationSnapshot,
    RunSnapshot,
)
from tianji_ops_agent.evidence.bounds import (
    JsonBounder,
    JsonBounds,
    bound_text,
    fit_json_bytes,
    serialized_json_size,
)
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.evidence.store import (
    EncryptionMetadata,
    EvidenceSource,
    StoredEvidence,
)
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ApplicationEventRepository,
    ConversationRecord,
    ConversationRepository,
    OperationRecord,
    OperationRepository,
    RunRepository,
)
from tianji_ops_agent.storage.postgres import DictConnection, PostgresDatabase, QueryParameters

_MAX_AUDIT_PAYLOAD_BYTES = 65_536
_MAX_AUDIT_GOVERNANCE_STRING_BYTES = 512
WEBHOOK_CREDENTIAL_V1_HASH_ALGORITHM = "pbkdf2-hmac-sha256"
WEBHOOK_CREDENTIAL_V1_HASH_BYTES = 32
WEBHOOK_CREDENTIAL_V1_MAX_ITERATIONS = 1_200_000
WEBHOOK_CREDENTIAL_V1_MAX_SALT_BYTES = 64
WEBHOOK_CREDENTIAL_V1_MIN_ITERATIONS = 600_000
WEBHOOK_CREDENTIAL_V1_MIN_SALT_BYTES = 16
_AUDIT_JSON_BOUNDS = JsonBounds(
    max_total_items=512,
    max_mapping_items=128,
    max_depth=8,
    max_string_bytes=8_192,
)
_APPROVAL_SELECT = """
    SELECT approval.*,
           generation.generation_order AS generation_order,
           generation.status AS generation_status
    FROM approvals AS approval
    JOIN approval_resume_generations AS generation
      ON generation.id = approval.generation_id
"""


class InstalledSkillDigestConflict(RuntimeError):
    """A concurrent transaction already persisted the same immutable Skill digest."""


def _now() -> datetime:
    return datetime.now(UTC)


def _id() -> str:
    return str(uuid4())


def _uuid(value: str) -> UUID:
    return UUID(value)


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError("persisted JSON value must be an object")
    return {str(key): item for key, item in value.items()}


def _jsonb(value: Mapping[str, object]) -> Jsonb:
    thawed = thaw_json_value(value)
    if not isinstance(thawed, dict):
        raise TypeError("JSONB repository values must be objects")
    return Jsonb(thawed)


@dataclass(frozen=True)
class OrganizationRecord:
    id: str
    slug: str
    name: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(cls, *, slug: str, name: str, organization_id: str | None = None) -> OrganizationRecord:
        now = _now()
        return cls(
            id=organization_id or _id(),
            slug=slug,
            name=name,
            created_at=now,
            updated_at=now,
        )


@dataclass(frozen=True)
class EnvironmentRecord:
    id: str
    organization_id: str
    name: str
    metadata: Mapping[str, object]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        organization_id: str,
        name: str,
        metadata: Mapping[str, object] | None = None,
        environment_id: str | None = None,
    ) -> EnvironmentRecord:
        now = _now()
        return cls(
            id=environment_id or _id(),
            organization_id=organization_id,
            name=name,
            metadata=dict(metadata or {}),
            created_at=now,
            updated_at=now,
        )


@dataclass(frozen=True)
class ClusterRecord:
    id: str
    organization_id: str
    environment_id: str | None
    external_id: str
    name: str
    metadata: Mapping[str, object]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        organization_id: str,
        external_id: str,
        name: str,
        environment_id: str | None = None,
        metadata: Mapping[str, object] | None = None,
        cluster_id: str | None = None,
    ) -> ClusterRecord:
        now = _now()
        return cls(
            id=cluster_id or _id(),
            organization_id=organization_id,
            environment_id=environment_id,
            external_id=external_id,
            name=name,
            metadata=dict(metadata or {}),
            created_at=now,
            updated_at=now,
        )


@dataclass(frozen=True)
class WebhookCredentialRecord:
    id: str
    organization_id: str
    token_id: str
    hash_algorithm: str
    hash_iterations: int
    salt: bytes
    secret_hash: bytes
    status: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_secret(
        cls,
        *,
        organization_id: str,
        token_id: str,
        secret: str,
        iterations: int = 600_000,
        credential_id: str | None = None,
        salt: bytes | None = None,
    ) -> WebhookCredentialRecord:
        if (
            not WEBHOOK_CREDENTIAL_V1_MIN_ITERATIONS
            <= iterations
            <= (WEBHOOK_CREDENTIAL_V1_MAX_ITERATIONS)
        ):
            raise ValueError("webhook credential iterations are outside the v1 bounds")
        encoded_secret = secret.encode("utf-8")
        credential_salt = salt if salt is not None else secrets.token_bytes(16)
        if (
            not WEBHOOK_CREDENTIAL_V1_MIN_SALT_BYTES
            <= len(credential_salt)
            <= (WEBHOOK_CREDENTIAL_V1_MAX_SALT_BYTES)
        ):
            raise ValueError("webhook credential salt is outside the v1 bounds")
        secret_hash = hashlib.pbkdf2_hmac("sha256", encoded_secret, credential_salt, iterations)
        if len(secret_hash) != WEBHOOK_CREDENTIAL_V1_HASH_BYTES:
            raise RuntimeError("PBKDF2-HMAC-SHA256 returned an unexpected verifier length")
        now = _now()
        return cls(
            id=credential_id or _id(),
            organization_id=organization_id,
            token_id=token_id,
            hash_algorithm=WEBHOOK_CREDENTIAL_V1_HASH_ALGORITHM,
            hash_iterations=iterations,
            salt=credential_salt,
            secret_hash=secret_hash,
            status="active",
            created_at=now,
            updated_at=now,
        )

    def verify_secret(self, secret: str) -> bool:
        if not self.has_valid_v1_verifier_parameters():
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256",
            secret.encode("utf-8"),
            self.salt,
            self.hash_iterations,
        )
        return hmac.compare_digest(candidate, self.secret_hash)

    def has_valid_v1_verifier_parameters(self) -> bool:
        return (
            self.hash_algorithm == WEBHOOK_CREDENTIAL_V1_HASH_ALGORITHM
            and type(self.hash_iterations) is int
            and WEBHOOK_CREDENTIAL_V1_MIN_ITERATIONS
            <= self.hash_iterations
            <= WEBHOOK_CREDENTIAL_V1_MAX_ITERATIONS
            and isinstance(self.salt, bytes)
            and WEBHOOK_CREDENTIAL_V1_MIN_SALT_BYTES
            <= len(self.salt)
            <= WEBHOOK_CREDENTIAL_V1_MAX_SALT_BYTES
            and isinstance(self.secret_hash, bytes)
            and len(self.secret_hash) == WEBHOOK_CREDENTIAL_V1_HASH_BYTES
        )


@dataclass(frozen=True)
class IncidentRecord:
    id: str
    organization_id: str
    conversation_id: str | None
    fingerprint: str
    status: str
    payload: Mapping[str, object]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        organization_id: str,
        fingerprint: str,
        payload: Mapping[str, object],
        conversation_id: str | None = None,
        status: str = "active",
        incident_id: str | None = None,
    ) -> IncidentRecord:
        now = _now()
        return cls(
            id=incident_id or _id(),
            organization_id=organization_id,
            conversation_id=conversation_id,
            fingerprint=fingerprint,
            status=status,
            payload=dict(payload),
            created_at=now,
            updated_at=now,
        )

    def with_payload(
        self, payload: Mapping[str, object], *, status: str | None = None
    ) -> IncidentRecord:
        return replace(
            self,
            payload=dict(payload),
            status=status or self.status,
            updated_at=_now(),
        )

    def with_conversation(self, conversation_id: str) -> IncidentRecord:
        return replace(self, conversation_id=conversation_id, updated_at=_now())


@dataclass(frozen=True)
class ApprovalGenerationRecord:
    id: str
    generation_order: int
    run_id: str
    operation_id: str | None
    organization_id: str
    checkpoint_thread_id: str
    checkpoint_namespace: str
    status: str
    resume_execution_key: str
    claim_owner: str | None
    claimed_at: datetime | None
    completed_at: datetime | None
    ambiguous_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        run_id: str,
        organization_id: str,
        checkpoint_thread_id: str,
        checkpoint_namespace: str,
        operation_id: str | None = None,
        generation_id: str | None = None,
        resume_execution_key: str | None = None,
    ) -> ApprovalGenerationRecord:
        now = _now()
        resolved_id = generation_id or _id()
        return cls(
            id=resolved_id,
            generation_order=0,
            run_id=run_id,
            operation_id=operation_id,
            organization_id=organization_id,
            checkpoint_thread_id=checkpoint_thread_id,
            checkpoint_namespace=checkpoint_namespace,
            status="pending",
            resume_execution_key=(resume_execution_key or f"approval-resume-{resolved_id}"),
            claim_owner=None,
            claimed_at=None,
            completed_at=None,
            ambiguous_at=None,
            created_at=now,
            updated_at=now,
        )

    def with_claim(self, owner: str, claimed_at: datetime) -> ApprovalGenerationRecord:
        return replace(
            self,
            status="claimed",
            claim_owner=owner,
            claimed_at=claimed_at,
            updated_at=_now(),
        )

    def with_completed(self, completed_at: datetime) -> ApprovalGenerationRecord:
        return replace(
            self,
            status="completed",
            completed_at=completed_at,
            updated_at=_now(),
        )

    def with_ambiguous(self, ambiguous_at: datetime) -> ApprovalGenerationRecord:
        return replace(
            self,
            status="ambiguous",
            ambiguous_at=ambiguous_at,
            updated_at=_now(),
        )

    def with_expired(self) -> ApprovalGenerationRecord:
        return replace(self, status="expired", updated_at=_now())


@dataclass(frozen=True)
class ApprovalRecord:
    id: str
    run_id: str
    operation_id: str | None
    request_hash: str
    status: str
    request_payload: Mapping[str, object]
    decision_payload: Mapping[str, object] | None
    created_at: datetime
    updated_at: datetime
    organization_id: str | None
    expires_at: datetime | None
    checkpoint_thread_id: str | None
    checkpoint_namespace: str
    interrupt_id: str | None
    resumed_at: datetime | None
    generation_id: str
    generation_order: int
    generation_status: str
    target_scope: Scope
    execution_key: str
    execution_claimed_at: datetime | None

    @classmethod
    def new(
        cls,
        *,
        run_id: str,
        request_hash: str,
        request_payload: Mapping[str, object],
        operation_id: str | None = None,
        approval_id: str | None = None,
        organization_id: str | None = None,
        expires_at: datetime | None = None,
        checkpoint_thread_id: str | None = None,
        checkpoint_namespace: str = "",
        interrupt_id: str | None = None,
        generation_id: str | None = None,
        generation_order: int = 0,
        generation_status: str = "pending",
        target_scope: Scope | None = None,
        execution_key: str | None = None,
    ) -> ApprovalRecord:
        now = _now()
        resolved_id = approval_id or _id()
        resolved_generation_id = generation_id or resolved_id
        return cls(
            id=resolved_id,
            run_id=run_id,
            operation_id=operation_id,
            request_hash=request_hash,
            status="pending",
            request_payload=dict(request_payload),
            decision_payload=None,
            created_at=now,
            updated_at=now,
            organization_id=organization_id,
            expires_at=expires_at,
            checkpoint_thread_id=checkpoint_thread_id,
            checkpoint_namespace=checkpoint_namespace,
            interrupt_id=interrupt_id,
            resumed_at=None,
            generation_id=resolved_generation_id,
            generation_order=generation_order,
            generation_status=generation_status,
            target_scope=target_scope or Scope(organization_id=organization_id or "legacy"),
            execution_key=execution_key or f"approval-execution-{resolved_id}",
            execution_claimed_at=None,
        )

    def with_decision(
        self, *, status: str, decision_payload: Mapping[str, object]
    ) -> ApprovalRecord:
        return replace(
            self,
            status=status,
            decision_payload=dict(decision_payload),
            updated_at=_now(),
        )

    def with_resumed(self, resumed_at: datetime) -> ApprovalRecord:
        return replace(self, resumed_at=resumed_at, updated_at=_now())

    def with_execution_claimed(self, claimed_at: datetime) -> ApprovalRecord:
        return replace(self, execution_claimed_at=claimed_at, updated_at=_now())

    def with_status(self, status: str) -> ApprovalRecord:
        return replace(self, status=status, updated_at=_now())


@dataclass(frozen=True)
class InstalledSkillRecord:
    id: str
    organization_id: str
    name: str
    version: str
    digest: str
    metadata: Mapping[str, object]
    content_root: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        organization_id: str,
        name: str,
        version: str,
        digest: str,
        content_root: str,
        metadata: Mapping[str, object] | None = None,
        installed_skill_id: str | None = None,
    ) -> InstalledSkillRecord:
        now = _now()
        return cls(
            id=installed_skill_id or _id(),
            organization_id=organization_id,
            name=name,
            version=version,
            digest=digest,
            metadata=dict(metadata or {}),
            content_root=content_root,
            created_at=now,
            updated_at=now,
        )


@dataclass(frozen=True)
class SkillAssignmentRecord:
    id: str
    organization_id: str
    installed_skill_id: str
    agent_profile: str
    enabled: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        organization_id: str,
        installed_skill_id: str,
        agent_profile: str,
        enabled: bool = True,
        assignment_id: str | None = None,
    ) -> SkillAssignmentRecord:
        now = _now()
        return cls(
            id=assignment_id or _id(),
            organization_id=organization_id,
            installed_skill_id=installed_skill_id,
            agent_profile=agent_profile,
            enabled=enabled,
            created_at=now,
            updated_at=now,
        )

    def with_enabled(self, enabled: bool) -> SkillAssignmentRecord:
        return replace(self, enabled=enabled, updated_at=_now())


@dataclass(frozen=True)
class ToolCallRecord:
    id: str
    organization_id: str
    cluster_id: str
    run_id: str | None
    call_id: str
    tool_name: str
    idempotency_key: str | None
    request_fingerprint: str
    payload: Mapping[str, object]
    result_payload: Mapping[str, object] | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        organization_id: str,
        cluster_id: str,
        call_id: str,
        tool_name: str,
        request_fingerprint: str,
        payload: Mapping[str, object],
        run_id: str | None = None,
        idempotency_key: str | None = None,
        tool_call_id: str | None = None,
    ) -> ToolCallRecord:
        now = _now()
        return cls(
            id=tool_call_id or _id(),
            organization_id=organization_id,
            cluster_id=cluster_id,
            run_id=run_id,
            call_id=call_id,
            tool_name=tool_name,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            payload=dict(payload),
            result_payload=None,
            created_at=now,
            updated_at=now,
        )

    def with_result(self, result_payload: Mapping[str, object]) -> ToolCallRecord:
        return replace(
            self,
            result_payload=dict(result_payload),
            updated_at=_now(),
        )


@dataclass(frozen=True)
class AuditEventRecord:
    id: str
    organization_id: str
    event_type: str
    payload_version: int
    payload: Mapping[str, object]
    created_at: datetime
    updated_at: datetime


class OrganizationRepository(Protocol):
    async def create(
        self, *, slug: str, name: str, organization_id: str | None = None
    ) -> OrganizationRecord: ...

    async def get(self, organization_id: str) -> OrganizationRecord: ...


class EnvironmentRepository(Protocol):
    async def add(self, environment: EnvironmentRecord) -> None: ...

    async def get(self, environment_id: str) -> EnvironmentRecord: ...

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[EnvironmentRecord, ...]: ...


class ClusterRepository(Protocol):
    async def add(self, cluster: ClusterRecord) -> None: ...

    async def get(self, cluster_id: str) -> ClusterRecord: ...

    async def find_by_external_id(
        self, organization_id: str, external_id: str
    ) -> ClusterRecord | None: ...

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[ClusterRecord, ...]: ...


class WebhookCredentialRepository(Protocol):
    async def add(self, credential: WebhookCredentialRecord) -> None: ...

    async def find_by_token_id(self, token_id: str) -> WebhookCredentialRecord | None: ...


class IncidentRepository(Protocol):
    async def add(self, incident: IncidentRecord) -> None: ...

    async def try_add_active(self, incident: IncidentRecord) -> bool: ...

    async def get(self, incident_id: str) -> IncidentRecord: ...

    async def find_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None: ...

    async def find_active_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None: ...

    async def find_active_by_fingerprint_for_update(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None: ...

    async def find_latest_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None: ...

    async def find_by_fingerprint_and_starts_at_for_update(
        self, organization_id: str, fingerprint: str, starts_at: str
    ) -> IncidentRecord | None: ...

    async def update(self, incident: IncidentRecord) -> None: ...


class ApprovalRepository(Protocol):
    async def add(self, approval: ApprovalRecord) -> None: ...

    async def get(self, approval_id: str) -> ApprovalRecord: ...

    async def get_for_update(self, approval_id: str) -> ApprovalRecord: ...

    async def find_by_checkpoint_binding(
        self,
        checkpoint_thread_id: str,
        checkpoint_namespace: str,
        interrupt_id: str,
    ) -> ApprovalRecord | None: ...

    async def for_generation(
        self, generation_id: str, *, for_update: bool = False
    ) -> tuple[ApprovalRecord, ...]: ...

    async def update(self, approval: ApprovalRecord) -> None: ...


class ApprovalGenerationRepository(Protocol):
    async def add(self, generation: ApprovalGenerationRecord) -> ApprovalGenerationRecord: ...

    async def get(self, generation_id: str) -> ApprovalGenerationRecord: ...

    async def get_for_update(self, generation_id: str) -> ApprovalGenerationRecord: ...

    async def find_pending(
        self,
        checkpoint_thread_id: str,
        checkpoint_namespace: str,
    ) -> ApprovalGenerationRecord | None: ...

    async def update(self, generation: ApprovalGenerationRecord) -> None: ...


class InstalledSkillRepository(Protocol):
    async def add(self, skill: InstalledSkillRecord) -> None: ...

    async def get(self, installed_skill_id: str) -> InstalledSkillRecord: ...

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[InstalledSkillRecord, ...]: ...

    async def find_by_digest(
        self, organization_id: str, name: str, digest: str
    ) -> InstalledSkillRecord | None: ...


class SkillAssignmentRepository(Protocol):
    async def add(self, assignment: SkillAssignmentRecord) -> None: ...

    async def get(self, assignment_id: str) -> SkillAssignmentRecord: ...

    async def update(self, assignment: SkillAssignmentRecord) -> None: ...

    async def for_profile(
        self, organization_id: str, agent_profile: str
    ) -> tuple[SkillAssignmentRecord, ...]: ...


class StoredEvidenceRepository(Protocol):
    async def add(self, record: StoredEvidence) -> None: ...

    async def get(self, uri: str) -> StoredEvidence: ...


class ToolCallRepository(Protocol):
    async def add(self, record: ToolCallRecord) -> None: ...

    async def get_by_idempotency_key(
        self, organization_id: str, cluster_id: str, idempotency_key: str
    ) -> ToolCallRecord | None: ...

    async def update(self, record: ToolCallRecord) -> None: ...


class AuditRepository(Protocol):
    async def append(self, event: AuditEvent) -> AuditEventRecord: ...

    async def for_organization(self, organization_id: str) -> tuple[AuditEventRecord, ...]: ...


class RepositoryBundle(Protocol):
    organizations: OrganizationRepository
    environments: EnvironmentRepository
    clusters: ClusterRepository
    webhook_credentials: WebhookCredentialRepository
    conversations: ConversationRepository
    runs: RunRepository
    operations: OperationRepository
    incidents: IncidentRepository
    approval_generations: ApprovalGenerationRepository
    approvals: ApprovalRepository
    installed_skills: InstalledSkillRepository
    skill_assignments: SkillAssignmentRepository
    evidence: StoredEvidenceRepository
    application_events: ApplicationEventRepository
    tool_calls: ToolCallRepository
    audit: AuditRepository

    async def transaction_lock(self, key: str) -> None: ...

    def transaction(self) -> AbstractAsyncContextManager[RepositoryBundle]: ...

    def resume_lock(self, run_id: str) -> AbstractAsyncContextManager[None]: ...


class _PostgresRepository:
    def __init__(
        self,
        database: PostgresDatabase,
        connection: DictConnection | None = None,
    ) -> None:
        self._database = database
        self._bound_connection = connection

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[DictConnection]:
        if self._bound_connection is not None:
            yield self._bound_connection
            return
        async with self._database.connection() as connection:
            yield connection

    async def _execute(self, query: str, params: QueryParameters = None) -> None:
        async with self._connection() as connection:
            await connection.execute(query, params)

    async def _fetch_one(
        self,
        query: str,
        params: QueryParameters = None,
        *,
        missing: str | None = None,
    ) -> DictRow:
        async with self._connection() as connection:
            cursor = await connection.execute(query, params)
            row = await cursor.fetchone()
        if row is None:
            if missing is not None:
                raise KeyError(missing)
            raise RuntimeError("PostgreSQL statement returned no row")
        return row

    async def _fetch_all(self, query: str, params: QueryParameters = None) -> list[DictRow]:
        async with self._connection() as connection:
            cursor = await connection.execute(query, params)
            return await cursor.fetchall()


class _OrganizationRepository(_PostgresRepository):
    async def create(
        self, *, slug: str, name: str, organization_id: str | None = None
    ) -> OrganizationRecord:
        record = OrganizationRecord.new(slug=slug, name=name, organization_id=organization_id)
        await self._execute(
            """
            INSERT INTO organizations (id, slug, name, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (_uuid(record.id), record.slug, record.name, record.created_at, record.updated_at),
        )
        return record

    async def get(self, organization_id: str) -> OrganizationRecord:
        row = await self._fetch_one(
            "SELECT * FROM organizations WHERE id = %s",
            (_uuid(organization_id),),
            missing=f"unknown organization: {organization_id}",
        )
        return _organization(row)


class _EnvironmentRepository(_PostgresRepository):
    async def add(self, environment: EnvironmentRecord) -> None:
        await self._execute(
            """
            INSERT INTO environments
                (id, organization_id, name, metadata, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(environment.id),
                _uuid(environment.organization_id),
                environment.name,
                _jsonb(environment.metadata),
                environment.created_at,
                environment.updated_at,
            ),
        )

    async def get(self, environment_id: str) -> EnvironmentRecord:
        row = await self._fetch_one(
            "SELECT * FROM environments WHERE id = %s",
            (_uuid(environment_id),),
            missing=f"unknown environment: {environment_id}",
        )
        return _environment(row)

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[EnvironmentRecord, ...]:
        rows = await self._fetch_all(
            """
            SELECT * FROM environments
            WHERE organization_id = %s
            ORDER BY name, id
            """,
            (_uuid(organization_id),),
        )
        return tuple(_environment(row) for row in rows)


class _ClusterRepository(_PostgresRepository):
    async def add(self, cluster: ClusterRecord) -> None:
        await self._execute(
            """
            INSERT INTO clusters
                (id, organization_id, environment_id, external_id, name, metadata,
                 created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(cluster.id),
                _uuid(cluster.organization_id),
                _uuid(cluster.environment_id) if cluster.environment_id else None,
                cluster.external_id,
                cluster.name,
                _jsonb(cluster.metadata),
                cluster.created_at,
                cluster.updated_at,
            ),
        )

    async def get(self, cluster_id: str) -> ClusterRecord:
        row = await self._fetch_one(
            "SELECT * FROM clusters WHERE id = %s",
            (_uuid(cluster_id),),
            missing=f"unknown cluster: {cluster_id}",
        )
        return _cluster(row)

    async def find_by_external_id(
        self, organization_id: str, external_id: str
    ) -> ClusterRecord | None:
        rows = await self._fetch_all(
            """
            SELECT * FROM clusters
            WHERE organization_id = %s AND external_id = %s
            """,
            (_uuid(organization_id), external_id),
        )
        return _cluster(rows[0]) if rows else None

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[ClusterRecord, ...]:
        rows = await self._fetch_all(
            """
            SELECT * FROM clusters
            WHERE organization_id = %s
            ORDER BY name, id
            """,
            (_uuid(organization_id),),
        )
        return tuple(_cluster(row) for row in rows)


class _WebhookCredentialRepository(_PostgresRepository):
    async def add(self, credential: WebhookCredentialRecord) -> None:
        await self._execute(
            """
            INSERT INTO webhook_credentials
                (id, organization_id, token_id, hash_algorithm, hash_iterations,
                 salt, secret_hash, status, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(credential.id),
                _uuid(credential.organization_id),
                credential.token_id,
                credential.hash_algorithm,
                credential.hash_iterations,
                credential.salt,
                credential.secret_hash,
                credential.status,
                credential.created_at,
                credential.updated_at,
            ),
        )

    async def find_by_token_id(self, token_id: str) -> WebhookCredentialRecord | None:
        rows = await self._fetch_all(
            "SELECT * FROM webhook_credentials WHERE token_id = %s",
            (token_id,),
        )
        return _webhook_credential(rows[0]) if rows else None


class _ConversationRepository(_PostgresRepository):
    async def add(self, conversation: ConversationRecord) -> None:
        await self._execute(
            """
            INSERT INTO conversations
                (id, organization_id, status, title, context, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(conversation.id),
                _uuid(conversation.organization_id),
                conversation.status.value,
                conversation.title,
                _jsonb(conversation.context),
                conversation.created_at,
                conversation.updated_at,
            ),
        )

    async def get(self, conversation_id: str) -> ConversationRecord:
        row = await self._fetch_one(
            "SELECT * FROM conversations WHERE id = %s",
            (_uuid(conversation_id),),
            missing=f"unknown conversation: {conversation_id}",
        )
        return _conversation(row)

    async def get_for_update(self, conversation_id: str) -> ConversationRecord:
        row = await self._fetch_one(
            "SELECT * FROM conversations WHERE id = %s FOR UPDATE",
            (_uuid(conversation_id),),
            missing=f"unknown conversation: {conversation_id}",
        )
        return _conversation(row)

    async def update_status(
        self, conversation_id: str, status: ConversationStatus
    ) -> ConversationRecord:
        row = await self._fetch_one(
            """
            UPDATE conversations SET status = %s
            WHERE id = %s
            RETURNING *
            """,
            (status.value, _uuid(conversation_id)),
            missing=f"unknown conversation: {conversation_id}",
        )
        return _conversation(row)


class _RunRepository(_PostgresRepository):
    async def add(self, run: AgentRunRecord) -> None:
        await self._execute(
            """
            INSERT INTO agent_runs
                (id, conversation_id, status, outcome, input_text, snapshot,
                 locale, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(run.id),
                _uuid(run.conversation_id),
                run.status.value,
                run.outcome.value if run.outcome is not None else None,
                run.input_text,
                Jsonb(run.snapshot.model_dump(mode="json")),
                run.locale,
                run.created_at,
                run.updated_at,
            ),
        )

    async def get(self, run_id: str) -> AgentRunRecord:
        row = await self._fetch_one(
            "SELECT * FROM agent_runs WHERE id = %s",
            (_uuid(run_id),),
            missing=f"unknown run: {run_id}",
        )
        return _run(row)

    async def get_for_update(self, run_id: str) -> AgentRunRecord:
        row = await self._fetch_one(
            "SELECT * FROM agent_runs WHERE id = %s FOR UPDATE",
            (_uuid(run_id),),
            missing=f"unknown run: {run_id}",
        )
        return _run(row)

    async def update_snapshot(self, run_id: str, snapshot: RunSnapshot) -> AgentRunRecord:
        row = await self._fetch_one(
            """
            UPDATE agent_runs
            SET status = %s, outcome = %s, snapshot = %s
            WHERE id = %s
            RETURNING *
            """,
            (
                snapshot.status.value,
                snapshot.outcome.value if snapshot.outcome is not None else None,
                Jsonb(snapshot.model_dump(mode="json")),
                _uuid(run_id),
            ),
            missing=f"unknown run: {run_id}",
        )
        return _run(row)

    async def has_active_for_conversation(
        self, conversation_id: str, *, excluding_run_id: str | None = None
    ) -> bool:
        row = await self._fetch_one(
            """
            SELECT EXISTS (
                SELECT 1
                FROM agent_runs
                WHERE conversation_id = %s
                  AND status IN ('queued', 'running', 'waiting')
                  AND (%s::uuid IS NULL OR id <> %s::uuid)
            ) AS active
            """,
            (
                _uuid(conversation_id),
                _uuid(excluding_run_id) if excluding_run_id else None,
                _uuid(excluding_run_id) if excluding_run_id else None,
            ),
        )
        return bool(row["active"])


class _OperationRepository(_PostgresRepository):
    async def add(self, operation: OperationRecord) -> None:
        await self._execute(
            """
            INSERT INTO operations
                (id, run_id, tool_name, status, outcome, evidence_references, snapshot,
                 created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            _operation_params(operation),
        )

    async def get(self, operation_id: str) -> OperationRecord:
        row = await self._fetch_one(
            "SELECT * FROM operations WHERE id = %s",
            (_uuid(operation_id),),
            missing=f"unknown operation: {operation_id}",
        )
        return _operation(row)

    async def update(self, operation: OperationRecord) -> None:
        await self._execute(
            """
            UPDATE operations
            SET tool_name = %s, status = %s, outcome = %s,
                evidence_references = %s, snapshot = %s
            WHERE id = %s
            """,
            (
                operation.tool_name,
                operation.status.value,
                operation.outcome.value if operation.outcome is not None else None,
                Jsonb(list(operation.snapshot.evidence_references)),
                Jsonb(operation.snapshot.model_dump(mode="json")),
                _uuid(operation.id),
            ),
        )

    async def for_run(self, run_id: str) -> OperationRecord | None:
        rows = await self._fetch_all(
            "SELECT * FROM operations WHERE run_id = %s",
            (_uuid(run_id),),
        )
        return _operation(rows[0]) if rows else None


class _IncidentRepository(_PostgresRepository):
    async def add(self, incident: IncidentRecord) -> None:
        await self._execute(
            """
            INSERT INTO incidents
                (id, organization_id, conversation_id, fingerprint, status, payload,
                 created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(incident.id),
                _uuid(incident.organization_id),
                _uuid(incident.conversation_id) if incident.conversation_id else None,
                incident.fingerprint,
                incident.status,
                _jsonb(incident.payload),
                incident.created_at,
                incident.updated_at,
            ),
        )

    async def try_add_active(self, incident: IncidentRecord) -> bool:
        if incident.status != "active":
            raise ValueError("only active incidents can use active uniqueness insertion")
        rows = await self._fetch_all(
            """
            INSERT INTO incidents
                (id, organization_id, conversation_id, fingerprint, status, payload,
                 created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (organization_id, fingerprint) WHERE status = 'active'
            DO NOTHING
            RETURNING id
            """,
            (
                _uuid(incident.id),
                _uuid(incident.organization_id),
                _uuid(incident.conversation_id) if incident.conversation_id else None,
                incident.fingerprint,
                incident.status,
                _jsonb(incident.payload),
                incident.created_at,
                incident.updated_at,
            ),
        )
        return bool(rows)

    async def get(self, incident_id: str) -> IncidentRecord:
        row = await self._fetch_one(
            "SELECT * FROM incidents WHERE id = %s",
            (_uuid(incident_id),),
            missing=f"unknown incident: {incident_id}",
        )
        return _incident(row)

    async def find_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        return await self.find_latest_by_fingerprint(organization_id, fingerprint)

    async def find_active_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        rows = await self._fetch_all(
            """
            SELECT * FROM incidents
            WHERE organization_id = %s AND fingerprint = %s AND status = 'active'
            """,
            (_uuid(organization_id), fingerprint),
        )
        return _incident(rows[0]) if rows else None

    async def find_active_by_fingerprint_for_update(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        rows = await self._fetch_all(
            """
            SELECT * FROM incidents
            WHERE organization_id = %s AND fingerprint = %s AND status = 'active'
            FOR UPDATE
            """,
            (_uuid(organization_id), fingerprint),
        )
        return _incident(rows[0]) if rows else None

    async def find_latest_by_fingerprint(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        rows = await self._fetch_all(
            """
            SELECT * FROM incidents
            WHERE organization_id = %s AND fingerprint = %s
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (_uuid(organization_id), fingerprint),
        )
        return _incident(rows[0]) if rows else None

    async def find_by_fingerprint_and_starts_at_for_update(
        self, organization_id: str, fingerprint: str, starts_at: str
    ) -> IncidentRecord | None:
        rows = await self._fetch_all(
            """
            SELECT * FROM incidents
            WHERE organization_id = %s
              AND fingerprint = %s
              AND payload ->> 'starts_at' = %s
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            FOR UPDATE
            """,
            (_uuid(organization_id), fingerprint, starts_at),
        )
        return _incident(rows[0]) if rows else None

    async def update(self, incident: IncidentRecord) -> None:
        await self._execute(
            """
            UPDATE incidents
            SET conversation_id = %s, status = %s, payload = %s
            WHERE id = %s
            """,
            (
                _uuid(incident.conversation_id) if incident.conversation_id else None,
                incident.status,
                _jsonb(incident.payload),
                _uuid(incident.id),
            ),
        )


class _ApprovalRepository(_PostgresRepository):
    async def add(self, approval: ApprovalRecord) -> None:
        if (
            approval.organization_id is None
            or approval.expires_at is None
            or approval.checkpoint_thread_id is None
            or approval.interrupt_id is None
        ):
            row = await self._fetch_one(
                """
                SELECT conversation.organization_id
                FROM agent_runs AS run
                JOIN conversations AS conversation ON conversation.id = run.conversation_id
                WHERE run.id = %s
                """,
                (_uuid(approval.run_id),),
                missing=f"unknown approval run: {approval.run_id}",
            )
            approval = replace(
                approval,
                organization_id=(approval.organization_id or str(row["organization_id"])),
                expires_at=approval.expires_at or approval.created_at,
                checkpoint_thread_id=(approval.checkpoint_thread_id or approval.run_id),
                checkpoint_namespace=(
                    approval.checkpoint_namespace
                    if approval.checkpoint_thread_id is not None
                    else "legacy"
                ),
                interrupt_id=approval.interrupt_id or approval.id,
            )
        generation_status = approval.generation_status
        if generation_status == "pending" and approval.status != "pending":
            generation_status = "completed" if approval.resumed_at is not None else "ambiguous"
        await self._execute(
            """
            INSERT INTO approval_resume_generations
                (id, run_id, operation_id, organization_id, checkpoint_thread_id,
                 checkpoint_namespace, status, resume_execution_key, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
            """,
            (
                _uuid(approval.generation_id),
                _uuid(approval.run_id),
                _uuid(approval.operation_id) if approval.operation_id else None,
                _uuid(cast(str, approval.organization_id)),
                cast(str, approval.checkpoint_thread_id),
                approval.checkpoint_namespace,
                generation_status,
                f"approval-resume-{approval.generation_id}",
                approval.created_at,
                approval.updated_at,
            ),
        )
        await self._execute(
            """
            INSERT INTO approvals
                (id, generation_id, run_id, operation_id, organization_id, request_hash, status,
                 request_payload, decision_payload, expires_at, checkpoint_thread_id,
                 checkpoint_namespace, interrupt_id, target_scope, execution_key,
                 execution_claimed_at, resumed_at, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s)
            """,
            (
                _uuid(approval.id),
                _uuid(approval.generation_id),
                _uuid(approval.run_id),
                _uuid(approval.operation_id) if approval.operation_id else None,
                _uuid(approval.organization_id) if approval.organization_id else None,
                approval.request_hash,
                approval.status,
                _jsonb(approval.request_payload),
                (
                    _jsonb(approval.decision_payload)
                    if approval.decision_payload is not None
                    else None
                ),
                approval.expires_at,
                approval.checkpoint_thread_id,
                approval.checkpoint_namespace,
                approval.interrupt_id,
                Jsonb(approval.target_scope.model_dump(mode="json")),
                approval.execution_key,
                approval.execution_claimed_at,
                approval.resumed_at,
                approval.created_at,
                approval.updated_at,
            ),
        )

    async def get(self, approval_id: str) -> ApprovalRecord:
        row = await self._fetch_one(
            _APPROVAL_SELECT + " WHERE approval.id = %s",
            (_uuid(approval_id),),
            missing=f"unknown approval: {approval_id}",
        )
        return _approval(row)

    async def get_for_update(self, approval_id: str) -> ApprovalRecord:
        row = await self._fetch_one(
            _APPROVAL_SELECT + " WHERE approval.id = %s FOR UPDATE OF approval",
            (_uuid(approval_id),),
            missing=f"unknown approval: {approval_id}",
        )
        return _approval(row)

    async def find_by_checkpoint_binding(
        self,
        checkpoint_thread_id: str,
        checkpoint_namespace: str,
        interrupt_id: str,
    ) -> ApprovalRecord | None:
        rows = await self._fetch_all(
            _APPROVAL_SELECT
            + """
            WHERE approval.checkpoint_thread_id = %s
              AND approval.checkpoint_namespace = %s
              AND approval.interrupt_id = %s
            ORDER BY (generation.status = 'pending') DESC,
                     generation.generation_order DESC,
                     approval.id DESC
            LIMIT 1
            """,
            (checkpoint_thread_id, checkpoint_namespace, interrupt_id),
        )
        return _approval(rows[0]) if rows else None

    async def for_generation(
        self, generation_id: str, *, for_update: bool = False
    ) -> tuple[ApprovalRecord, ...]:
        lock_clause = " FOR UPDATE OF approval" if for_update else ""
        rows = await self._fetch_all(
            _APPROVAL_SELECT
            + " WHERE approval.generation_id = %s ORDER BY approval.interrupt_id, approval.id"
            + lock_clause,
            (_uuid(generation_id),),
        )
        return tuple(_approval(row) for row in rows)

    async def update(self, approval: ApprovalRecord) -> None:
        await self._execute(
            """
            UPDATE approvals
            SET status = %s, decision_payload = %s, execution_claimed_at = %s,
                resumed_at = %s, updated_at = %s
            WHERE id = %s
            """,
            (
                approval.status,
                (
                    _jsonb(approval.decision_payload)
                    if approval.decision_payload is not None
                    else None
                ),
                approval.execution_claimed_at,
                approval.resumed_at,
                approval.updated_at,
                _uuid(approval.id),
            ),
        )


class _ApprovalGenerationRepository(_PostgresRepository):
    async def add(self, generation: ApprovalGenerationRecord) -> ApprovalGenerationRecord:
        row = await self._fetch_one(
            """
            INSERT INTO approval_resume_generations
                (id, run_id, operation_id, organization_id, checkpoint_thread_id,
                 checkpoint_namespace, status, resume_execution_key, claim_owner,
                 claimed_at, completed_at, ambiguous_at, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                _uuid(generation.id),
                _uuid(generation.run_id),
                _uuid(generation.operation_id) if generation.operation_id else None,
                _uuid(generation.organization_id),
                generation.checkpoint_thread_id,
                generation.checkpoint_namespace,
                generation.status,
                generation.resume_execution_key,
                generation.claim_owner,
                generation.claimed_at,
                generation.completed_at,
                generation.ambiguous_at,
                generation.created_at,
                generation.updated_at,
            ),
        )
        return _approval_generation(row)

    async def get(self, generation_id: str) -> ApprovalGenerationRecord:
        row = await self._fetch_one(
            "SELECT * FROM approval_resume_generations WHERE id = %s",
            (_uuid(generation_id),),
            missing=f"unknown approval generation: {generation_id}",
        )
        return _approval_generation(row)

    async def get_for_update(self, generation_id: str) -> ApprovalGenerationRecord:
        row = await self._fetch_one(
            "SELECT * FROM approval_resume_generations WHERE id = %s FOR UPDATE",
            (_uuid(generation_id),),
            missing=f"unknown approval generation: {generation_id}",
        )
        return _approval_generation(row)

    async def find_pending(
        self,
        checkpoint_thread_id: str,
        checkpoint_namespace: str,
    ) -> ApprovalGenerationRecord | None:
        rows = await self._fetch_all(
            """
            SELECT * FROM approval_resume_generations
            WHERE checkpoint_thread_id = %s
              AND checkpoint_namespace = %s
              AND status = 'pending'
            ORDER BY generation_order DESC
            LIMIT 1
            """,
            (checkpoint_thread_id, checkpoint_namespace),
        )
        return _approval_generation(rows[0]) if rows else None

    async def update(self, generation: ApprovalGenerationRecord) -> None:
        await self._execute(
            """
            UPDATE approval_resume_generations
            SET status = %s, claim_owner = %s, claimed_at = %s, completed_at = %s,
                ambiguous_at = %s, updated_at = %s
            WHERE id = %s
            """,
            (
                generation.status,
                generation.claim_owner,
                generation.claimed_at,
                generation.completed_at,
                generation.ambiguous_at,
                generation.updated_at,
                _uuid(generation.id),
            ),
        )


class _InstalledSkillRepository(_PostgresRepository):
    async def add(self, skill: InstalledSkillRecord) -> None:
        try:
            await self._execute(
                """
                INSERT INTO installed_skills
                    (id, organization_id, name, version, digest, metadata, content_root,
                     created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    _uuid(skill.id),
                    _uuid(skill.organization_id),
                    skill.name,
                    skill.version,
                    skill.digest,
                    _jsonb(skill.metadata),
                    skill.content_root,
                    skill.created_at,
                    skill.updated_at,
                ),
            )
        except UniqueViolation as exc:
            if exc.diag.constraint_name == "installed_skills_organization_id_name_digest_key":
                raise InstalledSkillDigestConflict(
                    f"installed Skill digest already exists: {skill.name}/{skill.digest}"
                ) from exc
            raise

    async def get(self, installed_skill_id: str) -> InstalledSkillRecord:
        row = await self._fetch_one(
            "SELECT * FROM installed_skills WHERE id = %s",
            (_uuid(installed_skill_id),),
            missing=f"unknown installed skill: {installed_skill_id}",
        )
        return _installed_skill(row)

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[InstalledSkillRecord, ...]:
        rows = await self._fetch_all(
            """
            SELECT * FROM installed_skills
            WHERE organization_id = %s
            ORDER BY name ASC, created_at DESC, digest ASC
            """,
            (_uuid(organization_id),),
        )
        return tuple(_installed_skill(row) for row in rows)

    async def find_by_digest(
        self, organization_id: str, name: str, digest: str
    ) -> InstalledSkillRecord | None:
        rows = await self._fetch_all(
            """
            SELECT * FROM installed_skills
            WHERE organization_id = %s AND name = %s AND digest = %s
            """,
            (_uuid(organization_id), name, digest),
        )
        return _installed_skill(rows[0]) if rows else None


class _SkillAssignmentRepository(_PostgresRepository):
    async def add(self, assignment: SkillAssignmentRecord) -> None:
        await self._execute(
            """
            INSERT INTO skill_assignments
                (id, organization_id, installed_skill_id, agent_profile, enabled,
                 created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(assignment.id),
                _uuid(assignment.organization_id),
                _uuid(assignment.installed_skill_id),
                assignment.agent_profile,
                assignment.enabled,
                assignment.created_at,
                assignment.updated_at,
            ),
        )

    async def get(self, assignment_id: str) -> SkillAssignmentRecord:
        row = await self._fetch_one(
            "SELECT * FROM skill_assignments WHERE id = %s",
            (_uuid(assignment_id),),
            missing=f"unknown skill assignment: {assignment_id}",
        )
        return _skill_assignment(row)

    async def update(self, assignment: SkillAssignmentRecord) -> None:
        await self._execute(
            "UPDATE skill_assignments SET enabled = %s WHERE id = %s",
            (assignment.enabled, _uuid(assignment.id)),
        )

    async def for_profile(
        self, organization_id: str, agent_profile: str
    ) -> tuple[SkillAssignmentRecord, ...]:
        rows = await self._fetch_all(
            """
            SELECT * FROM skill_assignments
            WHERE organization_id = %s AND agent_profile = %s
            ORDER BY created_at, id
            """,
            (_uuid(organization_id), agent_profile),
        )
        return tuple(_skill_assignment(row) for row in rows)


class _EvidenceRepository(_PostgresRepository):
    async def add(self, record: StoredEvidence) -> None:
        await self._execute(
            """
            INSERT INTO evidence
                (id, uri, source, captured_at, content_sha256, redaction_version,
                 locator, query, excerpt, truncated, encrypted_raw,
                 encryption_key_id, encryption_nonce, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                uuid4(),
                record.ref.uri,
                record.ref.source,
                record.ref.captured_at,
                record.ref.content_sha256,
                record.ref.redaction_version,
                record.locator,
                _jsonb(record.query),
                record.excerpt,
                record.truncated,
                record.encrypted_raw,
                record.encryption.key_id if record.encryption else None,
                record.encryption.nonce if record.encryption else None,
                _now(),
                _now(),
            ),
        )

    async def get(self, uri: str) -> StoredEvidence:
        row = await self._fetch_one(
            "SELECT * FROM evidence WHERE uri = %s",
            (uri,),
            missing=f"unknown evidence URI: {uri}",
        )
        encryption = None
        if row["encryption_key_id"] is not None:
            encryption = EncryptionMetadata(
                key_id=cast(str, row["encryption_key_id"]),
                nonce=bytes(cast(bytes, row["encryption_nonce"])),
            )
        from tianji_ops_agent.domain.models import EvidenceRef

        return StoredEvidence(
            ref=EvidenceRef(
                uri=cast(str, row["uri"]),
                source=cast(EvidenceSource, row["source"]),
                captured_at=cast(datetime, row["captured_at"]),
                content_sha256=cast(str, row["content_sha256"]),
                redaction_version=cast(str, row["redaction_version"]),
            ),
            locator=cast(str, row["locator"]),
            query=_mapping(row["query"]),
            excerpt=cast(str, row["excerpt"]),
            truncated=cast(bool, row["truncated"]),
            encrypted_raw=(
                bytes(cast(bytes, row["encrypted_raw"]))
                if row["encrypted_raw"] is not None
                else None
            ),
            encryption=encryption,
        )


class _ApplicationEventRepository(_PostgresRepository):
    async def append(self, event: ApplicationEventRecord) -> ApplicationEventRecord:
        row = await self._fetch_one(
            """
            INSERT INTO application_events
                (id, aggregate_type, aggregate_id, event_type, payload_version, payload,
                 created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING position, created_at, updated_at
            """,
            (
                _uuid(event.id),
                event.aggregate_type,
                _uuid(event.aggregate_id),
                event.event_type,
                event.payload_version,
                _jsonb(event.payload),
                event.created_at,
                event.updated_at,
            ),
        )
        return replace(
            event,
            position=cast(int, row["position"]),
            created_at=cast(datetime, row["created_at"]),
            updated_at=cast(datetime, row["updated_at"]),
        )

    async def for_aggregate(self, aggregate_id: str) -> tuple[ApplicationEventRecord, ...]:
        rows = await self._fetch_all(
            """
            SELECT * FROM application_events
            WHERE aggregate_id = %s
            ORDER BY position
            """,
            (_uuid(aggregate_id),),
        )
        return tuple(_application_event(row) for row in rows)


class _ToolCallRepository(_PostgresRepository):
    async def add(self, record: ToolCallRecord) -> None:
        await self._execute(
            """
            INSERT INTO tool_call_records
                (id, organization_id, cluster_id, run_id, call_id, tool_name,
                 idempotency_key, request_fingerprint, payload, result_payload,
                 created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(record.id),
                _uuid(record.organization_id),
                _uuid(record.cluster_id),
                _uuid(record.run_id) if record.run_id else None,
                record.call_id,
                record.tool_name,
                record.idempotency_key,
                record.request_fingerprint,
                _jsonb(record.payload),
                _jsonb(record.result_payload) if record.result_payload is not None else None,
                record.created_at,
                record.updated_at,
            ),
        )

    async def get_by_idempotency_key(
        self, organization_id: str, cluster_id: str, idempotency_key: str
    ) -> ToolCallRecord | None:
        rows = await self._fetch_all(
            """
            SELECT * FROM tool_call_records
            WHERE organization_id = %s AND cluster_id = %s AND idempotency_key = %s
            """,
            (_uuid(organization_id), _uuid(cluster_id), idempotency_key),
        )
        return _tool_call(rows[0]) if rows else None

    async def update(self, record: ToolCallRecord) -> None:
        await self._execute(
            "UPDATE tool_call_records SET result_payload = %s WHERE id = %s",
            (
                _jsonb(record.result_payload) if record.result_payload is not None else None,
                _uuid(record.id),
            ),
        )


class _AuditRepository(_PostgresRepository):
    async def append(self, event: AuditEvent) -> AuditEventRecord:
        raw_payload = cast(
            Mapping[str, object],
            event.model_dump(mode="json", warnings="none", fallback=str),
        )
        payload = _safe_audit_payload(raw_payload)
        record = AuditEventRecord(
            id=_id(),
            organization_id=event.call.actor.organization_id,
            event_type="tool_gateway",
            payload_version=1,
            payload=payload,
            created_at=event.recorded_at,
            updated_at=event.recorded_at,
        )
        await self._execute(
            """
            INSERT INTO audit_events
                (id, organization_id, event_type, payload_version, payload,
                 created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                _uuid(record.id),
                _uuid(record.organization_id),
                record.event_type,
                record.payload_version,
                _jsonb(record.payload),
                record.created_at,
                record.updated_at,
            ),
        )
        return record

    async def for_organization(self, organization_id: str) -> tuple[AuditEventRecord, ...]:
        rows = await self._fetch_all(
            """
            SELECT * FROM audit_events
            WHERE organization_id = %s
            ORDER BY created_at, id
            """,
            (_uuid(organization_id),),
        )
        return tuple(_audit_event(row) for row in rows)


def _safe_audit_payload(payload: Mapping[str, object]) -> Mapping[str, object]:
    raw = _copy_audit_payload(payload)
    raw_event = AuditEvent.model_validate(raw)
    _validate_audit_governance_strings(raw, raw_event)
    raw_governance = _audit_governance_payload(raw, raw_event)
    redacted = json.loads(Redactor().redact(payload).text)
    if not isinstance(redacted, dict):
        raise TypeError("redacted audit payload must remain an object")
    event = AuditEvent.model_validate(redacted)
    variable_fields = _audit_variable_fields(redacted, event)
    _validate_audit_governance_strings(redacted, event)
    if _audit_governance_payload(redacted, event) != raw_governance:
        raise ValueError("audit governance fields cannot be changed by redaction")
    for parent, key, kind in variable_fields:
        parent[key] = _bound_audit_variable(parent[key], kind=kind)
    while serialized_json_size(redacted) > _MAX_AUDIT_PAYLOAD_BYTES:
        shrinkable = max(
            variable_fields,
            key=lambda field: _audit_variable_size(field[0][field[1]]),
            default=None,
        )
        if shrinkable is None:
            raise ValueError("mandatory audit governance payload exceeds byte limit")
        parent, key, kind = shrinkable
        shrunk = _shrink_audit_variable(parent[key], kind=kind)
        if shrunk == parent[key]:
            variable_fields.remove(shrinkable)
            continue
        parent[key] = shrunk
    AuditEvent.model_validate(redacted)
    return redacted


def _copy_audit_payload(payload: Mapping[str, object]) -> dict[str, object]:
    copied = json.loads(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    )
    if not isinstance(copied, dict):
        raise TypeError("audit payload must remain an object")
    return cast(dict[str, object], copied)


def _audit_governance_payload(payload: dict[str, object], event: AuditEvent) -> dict[str, object]:
    governance = _copy_audit_payload(payload)
    for parent, key, kind in _audit_variable_fields(governance, event):
        parent[key] = _empty_audit_variable(kind)
    return governance


def _empty_audit_variable(kind: str) -> object:
    if kind == "mapping":
        return {}
    if kind == "text":
        return ""
    if kind in {"list", "string_list"}:
        return []
    raise ValueError(f"unknown audit variable kind: {kind}")


def _audit_variable_fields(
    payload: dict[str, object], event: AuditEvent
) -> list[tuple[dict[str, object], str, str]]:
    call = _audit_object(payload, "call")
    fields = _tool_call_variable_fields(call)
    decision = payload.get("decision")
    if decision is not None:
        fields.append((_audit_dict(decision, name="decision"), "reason", "text"))
    result = _audit_object(payload, "result")
    if isinstance(event.result, ToolResult):
        fields.extend(
            (
                (result, "summary", "text"),
                (result, "data", "mapping"),
                (result, "evidence_refs", "list"),
                (result, "warnings", "string_list"),
            )
        )
    elif isinstance(event.result, ApprovalRequest):
        nested_call = _audit_object(result, "call")
        fields.extend(_tool_call_variable_fields(nested_call))
        fields.append((_audit_object(result, "decision"), "reason", "text"))
    elif isinstance(event.result, PolicyDenied):
        fields.append((result, "reason", "text"))
    return fields


def _tool_call_variable_fields(
    call: dict[str, object],
) -> list[tuple[dict[str, object], str, str]]:
    return [
        (call, "arguments", "mapping"),
        (_audit_object(call, "actor"), "roles", "string_list"),
        (_audit_object(call, "scope"), "namespaces", "string_list"),
    ]


def _validate_audit_governance_strings(payload: dict[str, object], event: AuditEvent) -> None:
    call = _audit_object(payload, "call")
    _validate_tool_call_governance_strings(call)
    _validate_audit_strings(payload, ("outcome", "recorded_at"))
    decision = payload.get("decision")
    if decision is not None:
        _validate_audit_strings(
            _audit_dict(decision, name="decision"), ("action", "risk", "rule_id")
        )
    result = _audit_object(payload, "result")
    if isinstance(event.result, ToolResult):
        _validate_audit_strings(result, ("status",), optional=("error_code",))
    elif isinstance(event.result, ApprovalRequest):
        _validate_audit_strings(result, ("id",))
        _validate_tool_call_governance_strings(_audit_object(result, "call"))
        _validate_audit_strings(_audit_object(result, "decision"), ("action", "risk", "rule_id"))
    elif isinstance(event.result, PolicyDenied):
        _validate_audit_strings(result, ("call_id", "tool_name", "rule_id", "risk"))


def _validate_tool_call_governance_strings(call: dict[str, object]) -> None:
    _validate_audit_strings(call, ("id", "name", "source", "policy_profile"))
    _validate_audit_strings(_audit_object(call, "actor"), ("id", "organization_id"))
    _validate_audit_strings(
        _audit_object(call, "scope"),
        ("organization_id",),
        optional=("environment", "cluster"),
    )


def _validate_audit_strings(
    value: dict[str, object],
    required: tuple[str, ...],
    *,
    optional: tuple[str, ...] = (),
) -> None:
    for key in required + optional:
        item = value.get(key)
        if key in optional and item is None:
            continue
        if not isinstance(item, str):
            raise TypeError(f"audit governance field {key!r} must be a string")
        if len(item.encode("utf-8")) > _MAX_AUDIT_GOVERNANCE_STRING_BYTES:
            raise ValueError(f"audit governance field {key!r} exceeds byte limit")


def _bound_audit_variable(value: object, *, kind: str) -> object:
    if kind == "mapping":
        bounded = JsonBounder(_AUDIT_JSON_BOUNDS).bound(value)
        if not isinstance(bounded, dict):
            raise TypeError("audit variable mapping must remain an object")
        return bounded
    if kind == "text":
        if not isinstance(value, str):
            raise TypeError("audit variable text must remain a string")
        return bound_text(value, max_bytes=_AUDIT_JSON_BOUNDS.max_string_bytes)[0]
    if kind in {"list", "string_list"}:
        if not isinstance(value, list):
            raise TypeError("audit variable sequence must remain a list")
        bounded_items = value[: _AUDIT_JSON_BOUNDS.max_total_items]
        if kind == "string_list":
            if not all(isinstance(item, str) for item in bounded_items):
                raise TypeError("audit variable string sequence must contain strings")
            return [
                bound_text(item, max_bytes=_AUDIT_JSON_BOUNDS.max_string_bytes)[0]
                for item in bounded_items
            ]
        return bounded_items
    raise ValueError(f"unknown audit variable kind: {kind}")


def _shrink_audit_variable(value: object, *, kind: str) -> object:
    if kind == "mapping":
        current_size = serialized_json_size(value)
        fitted, _ = fit_json_bytes(value, max_bytes=max(2, current_size // 2))
        if not isinstance(fitted, dict):
            raise TypeError("fitted audit variable mapping must remain an object")
        return fitted
    if kind == "text":
        if not isinstance(value, str):
            raise TypeError("audit variable text must remain a string")
        return bound_text(value, max_bytes=max(1, len(value.encode("utf-8")) // 2))[0]
    if kind in {"list", "string_list"}:
        if not isinstance(value, list):
            raise TypeError("audit variable sequence must remain a list")
        return value[: len(value) // 2]
    raise ValueError(f"unknown audit variable kind: {kind}")


def _audit_variable_size(value: object) -> int:
    return serialized_json_size(value)


def _audit_object(parent: dict[str, object], key: str) -> dict[str, object]:
    return _audit_dict(parent.get(key), name=key)


def _audit_dict(value: object, *, name: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError(f"audit field {name!r} must remain an object")
    return cast(dict[str, object], value)


class PostgresRepositories:
    """Aggregate repository bundle that can be rebound to one transaction connection."""

    def __init__(
        self,
        database: PostgresDatabase,
        connection: DictConnection | None = None,
    ) -> None:
        self._database = database
        self._connection = connection
        self.organizations: OrganizationRepository = _OrganizationRepository(database, connection)
        self.environments: EnvironmentRepository = _EnvironmentRepository(database, connection)
        self.clusters: ClusterRepository = _ClusterRepository(database, connection)
        self.webhook_credentials: WebhookCredentialRepository = _WebhookCredentialRepository(
            database, connection
        )
        self.conversations: ConversationRepository = _ConversationRepository(database, connection)
        self.runs: RunRepository = _RunRepository(database, connection)
        self.operations: OperationRepository = _OperationRepository(database, connection)
        self.incidents: IncidentRepository = _IncidentRepository(database, connection)
        self.approval_generations: ApprovalGenerationRepository = _ApprovalGenerationRepository(
            database, connection
        )
        self.approvals: ApprovalRepository = _ApprovalRepository(database, connection)
        self.installed_skills: InstalledSkillRepository = _InstalledSkillRepository(
            database, connection
        )
        self.skill_assignments: SkillAssignmentRepository = _SkillAssignmentRepository(
            database, connection
        )
        self.evidence: StoredEvidenceRepository = _EvidenceRepository(database, connection)
        self.application_events: ApplicationEventRepository = _ApplicationEventRepository(
            database, connection
        )
        self.tool_calls: ToolCallRepository = _ToolCallRepository(database, connection)
        self.audit: AuditRepository = _AuditRepository(database, connection)

    async def transaction_lock(self, key: str) -> None:
        """Serialize a repository invariant for the lifetime of the current transaction."""
        if self._connection is None:
            raise RuntimeError("transaction lock requires an active repository transaction")
        await self._connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (key,),
        )

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[PostgresRepositories]:
        if self._connection is not None:
            async with self._connection.transaction():
                yield self
            return
        async with self._database.transaction() as connection:
            yield PostgresRepositories(self._database, connection)

    @asynccontextmanager
    async def resume_lock(self, run_id: str) -> AsyncIterator[None]:
        """Serialize checkpoint resume for one run across processes and instances."""
        while True:
            async with self._database.resume_lock_connection() as connection:
                cursor = await connection.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS acquired",
                    (run_id,),
                )
                row = await cursor.fetchone()
                if row is not None and bool(row["acquired"]):
                    try:
                        yield
                    finally:
                        await connection.execute(
                            "SELECT pg_advisory_unlock(hashtextextended(%s, 0))",
                            (run_id,),
                        )
                    return
            await asyncio.sleep(0.01)


def _organization(row: DictRow) -> OrganizationRecord:
    return OrganizationRecord(
        id=str(row["id"]),
        slug=cast(str, row["slug"]),
        name=cast(str, row["name"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _environment(row: DictRow) -> EnvironmentRecord:
    return EnvironmentRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        name=cast(str, row["name"]),
        metadata=_mapping(row["metadata"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _cluster(row: DictRow) -> ClusterRecord:
    return ClusterRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        environment_id=str(row["environment_id"]) if row["environment_id"] else None,
        external_id=cast(str, row["external_id"]),
        name=cast(str, row["name"]),
        metadata=_mapping(row["metadata"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _webhook_credential(row: DictRow) -> WebhookCredentialRecord:
    return WebhookCredentialRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        token_id=cast(str, row["token_id"]),
        hash_algorithm=cast(str, row["hash_algorithm"]),
        hash_iterations=cast(int, row["hash_iterations"]),
        salt=bytes(cast(bytes, row["salt"])),
        secret_hash=bytes(cast(bytes, row["secret_hash"])),
        status=cast(str, row["status"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _conversation(row: DictRow) -> ConversationRecord:
    return ConversationRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        status=ConversationStatus(cast(str, row["status"])),
        title=cast(str | None, row["title"]),
        context=_mapping(row["context"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _run(row: DictRow) -> AgentRunRecord:
    return AgentRunRecord(
        id=str(row["id"]),
        conversation_id=str(row["conversation_id"]),
        input_text=cast(str, row["input_text"]),
        snapshot=RunSnapshot.model_validate(row["snapshot"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
        locale=cast(str, row["locale"]),
    )


def _operation(row: DictRow) -> OperationRecord:
    return OperationRecord(
        id=str(row["id"]),
        run_id=str(row["run_id"]),
        snapshot=OperationSnapshot.model_validate(row["snapshot"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _operation_params(operation: OperationRecord) -> tuple[object, ...]:
    return (
        _uuid(operation.id),
        _uuid(operation.run_id),
        operation.tool_name,
        operation.status.value,
        operation.outcome.value if operation.outcome is not None else None,
        Jsonb(list(operation.snapshot.evidence_references)),
        Jsonb(operation.snapshot.model_dump(mode="json")),
        operation.created_at,
        operation.updated_at,
    )


def _incident(row: DictRow) -> IncidentRecord:
    return IncidentRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        conversation_id=str(row["conversation_id"]) if row["conversation_id"] else None,
        fingerprint=cast(str, row["fingerprint"]),
        status=cast(str, row["status"]),
        payload=_mapping(row["payload"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _approval(row: DictRow) -> ApprovalRecord:
    decision = row["decision_payload"]
    return ApprovalRecord(
        id=str(row["id"]),
        run_id=str(row["run_id"]),
        operation_id=str(row["operation_id"]) if row["operation_id"] else None,
        request_hash=cast(str, row["request_hash"]),
        status=cast(str, row["status"]),
        request_payload=_mapping(row["request_payload"]),
        decision_payload=_mapping(decision) if decision is not None else None,
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
        organization_id=(str(row["organization_id"]) if row["organization_id"] else None),
        expires_at=cast(datetime | None, row["expires_at"]),
        checkpoint_thread_id=cast(str | None, row["checkpoint_thread_id"]),
        checkpoint_namespace=cast(str, row["checkpoint_namespace"]),
        interrupt_id=cast(str | None, row["interrupt_id"]),
        resumed_at=cast(datetime | None, row["resumed_at"]),
        generation_id=str(row["generation_id"]),
        generation_order=int(row["generation_order"]),
        generation_status=cast(str, row["generation_status"]),
        target_scope=Scope.model_validate(row["target_scope"]),
        execution_key=cast(str, row["execution_key"]),
        execution_claimed_at=cast(datetime | None, row["execution_claimed_at"]),
    )


def _approval_generation(row: DictRow) -> ApprovalGenerationRecord:
    return ApprovalGenerationRecord(
        id=str(row["id"]),
        generation_order=int(row["generation_order"]),
        run_id=str(row["run_id"]),
        operation_id=str(row["operation_id"]) if row["operation_id"] else None,
        organization_id=str(row["organization_id"]),
        checkpoint_thread_id=cast(str, row["checkpoint_thread_id"]),
        checkpoint_namespace=cast(str, row["checkpoint_namespace"]),
        status=cast(str, row["status"]),
        resume_execution_key=cast(str, row["resume_execution_key"]),
        claim_owner=cast(str | None, row["claim_owner"]),
        claimed_at=cast(datetime | None, row["claimed_at"]),
        completed_at=cast(datetime | None, row["completed_at"]),
        ambiguous_at=cast(datetime | None, row["ambiguous_at"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _installed_skill(row: DictRow) -> InstalledSkillRecord:
    return InstalledSkillRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        name=cast(str, row["name"]),
        version=cast(str, row["version"]),
        digest=cast(str, row["digest"]),
        metadata=_mapping(row["metadata"]),
        content_root=cast(str, row["content_root"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _skill_assignment(row: DictRow) -> SkillAssignmentRecord:
    return SkillAssignmentRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        installed_skill_id=str(row["installed_skill_id"]),
        agent_profile=cast(str, row["agent_profile"]),
        enabled=cast(bool, row["enabled"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _tool_call(row: DictRow) -> ToolCallRecord:
    result = row["result_payload"]
    return ToolCallRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        cluster_id=str(row["cluster_id"]),
        run_id=str(row["run_id"]) if row["run_id"] else None,
        call_id=cast(str, row["call_id"]),
        tool_name=cast(str, row["tool_name"]),
        idempotency_key=cast(str | None, row["idempotency_key"]),
        request_fingerprint=cast(str, row["request_fingerprint"]),
        payload=_mapping(row["payload"]),
        result_payload=_mapping(result) if result is not None else None,
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _application_event(row: DictRow) -> ApplicationEventRecord:
    return ApplicationEventRecord(
        id=str(row["id"]),
        aggregate_type=cast(str, row["aggregate_type"]),
        aggregate_id=str(row["aggregate_id"]),
        event_type=cast(str, row["event_type"]),
        payload_version=cast(int, row["payload_version"]),
        payload=_mapping(row["payload"]),
        position=cast(int, row["position"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _audit_event(row: DictRow) -> AuditEventRecord:
    return AuditEventRecord(
        id=str(row["id"]),
        organization_id=str(row["organization_id"]),
        event_type=cast(str, row["event_type"]),
        payload_version=cast(int, row["payload_version"]),
        payload=_mapping(row["payload"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )
