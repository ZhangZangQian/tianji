"""Framework-neutral persisted session records and repository protocols."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from tianji_ops_agent.domain.states import (
    ConversationStatus,
    OperationOutcome,
    OperationSnapshot,
    OperationStatus,
    RunOutcome,
    RunSnapshot,
    RunStatus,
)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ConversationRecord:
    id: str
    organization_id: str
    status: ConversationStatus
    title: str | None
    context: Mapping[str, object]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        organization_id: str,
        title: str | None = None,
        context: Mapping[str, object] | None = None,
        conversation_id: str | None = None,
    ) -> ConversationRecord:
        now = _now()
        return cls(
            id=conversation_id or str(uuid4()),
            organization_id=organization_id,
            status=ConversationStatus.IDLE,
            title=title,
            context=dict(context or {}),
            created_at=now,
            updated_at=now,
        )

    def with_status(self, status: ConversationStatus) -> ConversationRecord:
        return replace(self, status=status, updated_at=_now())


@dataclass(frozen=True)
class AgentRunRecord:
    id: str
    conversation_id: str
    input_text: str
    snapshot: RunSnapshot
    created_at: datetime
    updated_at: datetime
    locale: str = "en-US"

    @classmethod
    def new(
        cls,
        *,
        conversation_id: str,
        input_text: str,
        run_id: str | None = None,
        locale: str = "en-US",
    ) -> AgentRunRecord:
        now = _now()
        identifier = run_id or str(uuid4())
        return cls(
            id=identifier,
            conversation_id=conversation_id,
            input_text=input_text,
            snapshot=RunSnapshot.new(identifier),
            created_at=now,
            updated_at=now,
            locale=locale,
        )

    @property
    def status(self) -> RunStatus:
        return self.snapshot.status

    @property
    def outcome(self) -> RunOutcome | None:
        return self.snapshot.outcome

    def with_snapshot(self, snapshot: RunSnapshot) -> AgentRunRecord:
        if snapshot.id != self.id:
            raise ValueError("run snapshot ID does not match persisted run")
        return replace(self, snapshot=snapshot, updated_at=_now())


@dataclass(frozen=True)
class OperationRecord:
    id: str
    run_id: str
    snapshot: OperationSnapshot
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        run_id: str,
        snapshot: OperationSnapshot,
        operation_id: str | None = None,
    ) -> OperationRecord:
        now = _now()
        return cls(
            id=operation_id or str(uuid4()),
            run_id=run_id,
            snapshot=snapshot,
            created_at=now,
            updated_at=now,
        )

    @property
    def tool_name(self) -> str:
        return self.snapshot.tool_name

    @property
    def status(self) -> OperationStatus:
        return self.snapshot.status

    @property
    def outcome(self) -> OperationOutcome | None:
        return self.snapshot.outcome

    def with_snapshot(self, snapshot: OperationSnapshot) -> OperationRecord:
        return replace(self, snapshot=snapshot, updated_at=_now())


@dataclass(frozen=True)
class ApplicationEventRecord:
    id: str
    aggregate_type: str
    aggregate_id: str
    event_type: str
    payload_version: int
    payload: Mapping[str, object]
    position: int | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def new(
        cls,
        *,
        aggregate_type: str,
        aggregate_id: str,
        event_type: str,
        payload: Mapping[str, object],
        payload_version: int = 1,
        event_id: str | None = None,
    ) -> ApplicationEventRecord:
        if payload_version < 1:
            raise ValueError("event payload version must be positive")
        now = _now()
        return cls(
            id=event_id or str(uuid4()),
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload_version=payload_version,
            payload=dict(payload),
            position=None,
            created_at=now,
            updated_at=now,
        )

    def with_position(self, position: int) -> ApplicationEventRecord:
        return replace(self, position=position)


class ConversationRepository(Protocol):
    async def get(self, conversation_id: str) -> ConversationRecord: ...

    async def get_for_update(self, conversation_id: str) -> ConversationRecord: ...

    async def add(self, conversation: ConversationRecord) -> None: ...

    async def update_status(
        self, conversation_id: str, status: ConversationStatus
    ) -> ConversationRecord: ...


class RunRepository(Protocol):
    async def get(self, run_id: str) -> AgentRunRecord: ...

    async def get_for_update(self, run_id: str) -> AgentRunRecord: ...

    async def add(self, run: AgentRunRecord) -> None: ...

    async def update_snapshot(self, run_id: str, snapshot: RunSnapshot) -> AgentRunRecord: ...

    async def has_active_for_conversation(
        self, conversation_id: str, *, excluding_run_id: str | None = None
    ) -> bool: ...


class OperationRepository(Protocol):
    async def get(self, operation_id: str) -> OperationRecord: ...

    async def add(self, operation: OperationRecord) -> None: ...

    async def update(self, operation: OperationRecord) -> None: ...

    async def for_run(self, run_id: str) -> OperationRecord | None: ...


class ApplicationEventRepository(Protocol):
    async def append(self, event: ApplicationEventRecord) -> ApplicationEventRecord: ...

    async def for_aggregate(self, aggregate_id: str) -> tuple[ApplicationEventRecord, ...]: ...


class SessionRepositories(Protocol):
    conversations: ConversationRepository
    runs: RunRepository
    operations: OperationRepository
    application_events: ApplicationEventRepository

    def transaction(self) -> AbstractAsyncContextManager[SessionRepositories]: ...
