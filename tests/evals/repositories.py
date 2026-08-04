"""In-memory persistence implementing the real session and approval protocols."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import cast

from tianji_ops_agent.approvals.service import ApprovalDecision, CheckpointBinding
from tianji_ops_agent.domain.models import AuditEvent
from tianji_ops_agent.domain.states import ConversationStatus, RunSnapshot
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ConversationRecord,
    OperationRecord,
)
from tianji_ops_agent.storage.repositories import (
    ApprovalGenerationRecord,
    ApprovalRecord,
    AuditEventRecord,
    _safe_audit_payload,
)


class _ConversationRepository:
    def __init__(self) -> None:
        self.records: dict[str, ConversationRecord] = {}

    async def get(self, conversation_id: str) -> ConversationRecord:
        return self.records[conversation_id]

    async def get_for_update(self, conversation_id: str) -> ConversationRecord:
        return self.records[conversation_id]

    async def add(self, conversation: ConversationRecord) -> None:
        self.records[conversation.id] = conversation

    async def update_status(
        self,
        conversation_id: str,
        status: ConversationStatus,
    ) -> ConversationRecord:
        updated = self.records[conversation_id].with_status(status)
        self.records[conversation_id] = updated
        return updated


class _RunRepository:
    def __init__(self) -> None:
        self.records: dict[str, AgentRunRecord] = {}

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
        self,
        conversation_id: str,
        *,
        excluding_run_id: str | None = None,
    ) -> bool:
        return any(
            record.conversation_id == conversation_id
            and record.id != excluding_run_id
            and record.status.value in {"queued", "running", "waiting"}
            for record in self.records.values()
        )


class _OperationRepository:
    def __init__(self) -> None:
        self.records: dict[str, OperationRecord] = {}

    async def get(self, operation_id: str) -> OperationRecord:
        return self.records[operation_id]

    async def add(self, operation: OperationRecord) -> None:
        self.records[operation.id] = operation

    async def update(self, operation: OperationRecord) -> None:
        self.records[operation.id] = operation

    async def for_run(self, run_id: str) -> OperationRecord | None:
        return next((item for item in self.records.values() if item.run_id == run_id), None)


class _ApplicationEventRepository:
    def __init__(self) -> None:
        self.records: list[ApplicationEventRecord] = []

    async def append(self, event: ApplicationEventRecord) -> ApplicationEventRecord:
        stored = event.with_position(len(self.records) + 1)
        self.records.append(stored)
        return stored

    async def for_aggregate(self, aggregate_id: str) -> tuple[ApplicationEventRecord, ...]:
        return tuple(item for item in self.records if item.aggregate_id == aggregate_id)


class _ApprovalGenerationRepository:
    def __init__(self) -> None:
        self.records: dict[str, ApprovalGenerationRecord] = {}
        self._next_order = 1

    async def add(self, generation: ApprovalGenerationRecord) -> ApprovalGenerationRecord:
        stored = replace(generation, generation_order=self._next_order)
        self._next_order += 1
        self.records[stored.id] = stored
        return stored

    async def get(self, generation_id: str) -> ApprovalGenerationRecord:
        return self.records[generation_id]

    async def get_for_update(self, generation_id: str) -> ApprovalGenerationRecord:
        return self.records[generation_id]

    async def find_pending(
        self,
        checkpoint_thread_id: str,
        checkpoint_namespace: str,
    ) -> ApprovalGenerationRecord | None:
        return next(
            (
                item
                for item in reversed(tuple(self.records.values()))
                if item.checkpoint_thread_id == checkpoint_thread_id
                and item.checkpoint_namespace == checkpoint_namespace
                and item.status == "pending"
            ),
            None,
        )

    async def update(self, generation: ApprovalGenerationRecord) -> None:
        self.records[generation.id] = generation


class _ApprovalRepository:
    def __init__(self) -> None:
        self.records: dict[str, ApprovalRecord] = {}

    async def add(self, approval: ApprovalRecord) -> None:
        self.records[approval.id] = approval

    async def get(self, approval_id: str) -> ApprovalRecord:
        return self.records[approval_id]

    async def get_for_update(self, approval_id: str) -> ApprovalRecord:
        return self.records[approval_id]

    async def find_by_checkpoint_binding(
        self,
        checkpoint_thread_id: str,
        checkpoint_namespace: str,
        interrupt_id: str,
    ) -> ApprovalRecord | None:
        return next(
            (
                item
                for item in reversed(tuple(self.records.values()))
                if item.checkpoint_thread_id == checkpoint_thread_id
                and item.checkpoint_namespace == checkpoint_namespace
                and item.interrupt_id == interrupt_id
            ),
            None,
        )

    async def for_generation(
        self,
        generation_id: str,
        *,
        for_update: bool = False,
    ) -> tuple[ApprovalRecord, ...]:
        del for_update
        return tuple(item for item in self.records.values() if item.generation_id == generation_id)

    async def update(self, approval: ApprovalRecord) -> None:
        self.records[approval.id] = approval


class AuditRepository:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []
        self.records: list[AuditEventRecord] = []

    async def append(self, event: AuditEvent) -> None:
        self.events.append(event)
        payload = _safe_audit_payload(
            cast(
                Mapping[str, object],
                event.model_dump(mode="json", warnings="none", fallback=str),
            )
        )
        record = AuditEventRecord(
            id=f"audit-{len(self.records) + 1}",
            organization_id=event.call.actor.organization_id,
            event_type="tool_gateway",
            payload_version=1,
            payload=payload,
            created_at=event.recorded_at,
            updated_at=event.recorded_at,
        )
        self.records.append(record)

    async def for_organization(self, organization_id: str) -> tuple[AuditEventRecord, ...]:
        return tuple(item for item in self.records if item.organization_id == organization_id)


class MemoryRepositories:
    def __init__(self) -> None:
        self.conversations = _ConversationRepository()
        self.runs = _RunRepository()
        self.operations = _OperationRepository()
        self.application_events = _ApplicationEventRepository()
        self.approval_generations = _ApprovalGenerationRepository()
        self.approvals = _ApprovalRepository()
        self.audit = AuditRepository()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[MemoryRepositories]:
        yield self

    @asynccontextmanager
    async def resume_lock(self, run_id: str) -> AsyncIterator[None]:
        del run_id
        yield


class NoopResumer:
    async def resume(
        self,
        binding: CheckpointBinding,
        decisions: Mapping[str, ApprovalDecision],
    ) -> None:
        del binding, decisions
