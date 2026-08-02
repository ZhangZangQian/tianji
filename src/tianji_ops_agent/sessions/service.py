"""Atomic session orchestration over the pure run reducer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from tianji_ops_agent.agent.events import (
    AgentEvent,
    ApprovalNeeded,
    RunFinished,
    RunStarted,
    ToolCallProposed,
)
from tianji_ops_agent.agent.events import (
    RunFailed as AgentRunFailed,
)
from tianji_ops_agent.domain.reducer import InvalidTransition, reduce_run
from tianji_ops_agent.domain.states import (
    ApprovalRequested,
    ConversationStatus,
    DomainEvent,
    ModelFinished,
    ModelStarted,
    OperationClosed,
    OperationOutcome,
    OperationToolCalled,
    RunFailed,
    RunOutcome,
    RunSnapshot,
    RunStatus,
)
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    OperationRecord,
    SessionRepositories,
)

_OPERATION_TOOL_NAMES = frozenset(
    {"resource_query", "telemetry_query", "change_query", "resource_change", "shell_run"}
)


class SessionService:
    """Persist event history and derived snapshots in one database transaction."""

    def __init__(self, repositories: SessionRepositories) -> None:
        self._repositories = repositories

    @property
    def repositories(self) -> SessionRepositories:
        return self._repositories

    async def handle_input(self, *, conversation_id: str, input_text: str) -> AgentRunRecord:
        """Record one user input and create its queued AgentRun atomically."""
        return await self.create_run(conversation_id=conversation_id, input_text=input_text)

    async def create_run(self, *, conversation_id: str, input_text: str) -> AgentRunRecord:
        run = AgentRunRecord.new(conversation_id=conversation_id, input_text=input_text)
        incoming = ApplicationEventRecord.new(
            aggregate_type="agent_run",
            aggregate_id=run.id,
            event_type="input_received",
            payload={"conversation_id": conversation_id, "input_text": input_text},
        )
        async with self._repositories.transaction() as repositories:
            await repositories.application_events.append(incoming)
            await repositories.conversations.get(conversation_id)
            await repositories.runs.add(run)
            await repositories.conversations.update_status(
                conversation_id, status=ConversationStatus.ACTIVE
            )
        return run

    async def apply_agent_event(self, run_id: str, event: AgentEvent) -> AgentRunRecord:
        """Append an AgentEvent, reduce it, and persist the resulting snapshots atomically."""
        incoming = ApplicationEventRecord.new(
            aggregate_type="agent_run",
            aggregate_id=run_id,
            event_type=event.type,
            payload=_event_payload(event),
        )
        async with self._repositories.transaction() as repositories:
            await repositories.application_events.append(incoming)
            current = await repositories.runs.get(run_id)
            next_snapshot = _reduce_agent_event(current.snapshot, event, run_id=run_id)
            if next_snapshot == current.snapshot:
                return current
            stored = await repositories.runs.update_snapshot(run_id, next_snapshot)
            await _sync_operation(repositories, current.snapshot, next_snapshot)
            if next_snapshot.status in {
                RunStatus.FINISHED,
                RunStatus.FAILED,
                RunStatus.CANCELLED,
            }:
                await repositories.conversations.update_status(
                    current.conversation_id, ConversationStatus.IDLE
                )
            return stored

    async def close_operation(
        self,
        operation_id: str,
        *,
        outcome: str,
        evidence_references: tuple[str, ...] = (),
    ) -> OperationRecord:
        """Close one operation through the reducer, requiring evidence for Verified."""
        operation_outcome = OperationOutcome(outcome)
        event = OperationClosed(
            outcome=operation_outcome,
            evidence_references=evidence_references,
        )
        async with self._repositories.transaction() as repositories:
            operation = await repositories.operations.get(operation_id)
            run = await repositories.runs.get(operation.run_id)
            await repositories.application_events.append(
                ApplicationEventRecord.new(
                    aggregate_type="agent_run",
                    aggregate_id=run.id,
                    event_type="operation_closed",
                    payload=_domain_event_payload(event),
                )
            )
            if operation_outcome is OperationOutcome.VERIFIED and not evidence_references:
                raise InvalidTransition("verified operation requires verification evidence")
            next_snapshot = reduce_run(run.snapshot, event)
            await repositories.runs.update_snapshot(run.id, next_snapshot)
            next_operation_snapshot = next_snapshot.operation
            if next_operation_snapshot is None:
                raise InvalidTransition("operation disappeared while closing")
            stored = operation.with_snapshot(next_operation_snapshot)
            await repositories.operations.update(stored)
            return stored


def _event_payload(event: AgentEvent) -> Mapping[str, object]:
    payload = event.model_dump(mode="json", warnings="none", fallback=str)
    return cast(Mapping[str, object], payload)


def _domain_event_payload(event: DomainEvent) -> Mapping[str, object]:
    payload = event.model_dump(mode="json", warnings="none", fallback=str)
    return cast(Mapping[str, object], payload)


def _reduce_agent_event(state: RunSnapshot, event: AgentEvent, *, run_id: str) -> RunSnapshot:
    if isinstance(event, RunStarted):
        if event.run_id != run_id:
            raise InvalidTransition("RunStarted ID does not match the persisted run")
        return reduce_run(state, ModelStarted())
    if isinstance(event, ToolCallProposed):
        if event.tool_name not in _OPERATION_TOOL_NAMES:
            return state
        return reduce_run(state, OperationToolCalled(tool_name=event.tool_name))
    if isinstance(event, ApprovalNeeded):
        return reduce_run(state, ApprovalRequested())
    if isinstance(event, RunFinished):
        next_state = state
        if state.operation is not None and event.outcome in {"escalated", "inconclusive"}:
            operation_outcome = (
                OperationOutcome.ESCALATED
                if event.outcome == "escalated"
                else OperationOutcome.INCONCLUSIVE
            )
            next_state = reduce_run(next_state, OperationClosed(outcome=operation_outcome))
        run_outcome = RunOutcome.RESPONDED if event.outcome == "responded" else RunOutcome.COMPLETED
        return reduce_run(next_state, ModelFinished(outcome=run_outcome))
    if isinstance(event, AgentRunFailed):
        return reduce_run(state, RunFailed())
    return state


async def _sync_operation(
    repositories: SessionRepositories,
    previous: RunSnapshot,
    current: RunSnapshot,
) -> None:
    if current.operation is None:
        return
    stored = await repositories.operations.for_run(current.id)
    if stored is None:
        await repositories.operations.add(
            OperationRecord.new(run_id=current.id, snapshot=current.operation)
        )
        return
    if previous.operation != current.operation:
        await repositories.operations.update(stored.with_snapshot(current.operation))
