from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from tianji_ops_agent.agent.events import (
    BudgetConsumption,
    RunFinished,
    RunStarted,
    ToolCallProposed,
)
from tianji_ops_agent.domain.reducer import InvalidTransition
from tianji_ops_agent.domain.states import ConversationStatus, RunSnapshot
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ConversationRecord,
    OperationRecord,
)
from tianji_ops_agent.sessions.service import SessionService


def _budget() -> BudgetConsumption:
    return BudgetConsumption(
        model_turns=1,
        tool_calls=0,
        concurrent_tool_calls=0,
        elapsed_seconds=0.1,
        estimated_model_cost=0.0,
    )


class _ConversationRepository:
    def __init__(self, records: dict[str, ConversationRecord]) -> None:
        self.records = records

    async def get(self, conversation_id: str) -> ConversationRecord:
        return self.records[conversation_id]

    async def add(self, conversation: ConversationRecord) -> None:
        self.records[conversation.id] = conversation

    async def update_status(
        self, conversation_id: str, status: ConversationStatus
    ) -> ConversationRecord:
        current = self.records[conversation_id]
        updated = current.with_status(status)
        self.records[conversation_id] = updated
        return updated


class _RunRepository:
    def __init__(self, records: dict[str, AgentRunRecord], actions: list[str]) -> None:
        self.records = records
        self.actions = actions

    async def get(self, run_id: str) -> AgentRunRecord:
        return self.records[run_id]

    async def add(self, run: AgentRunRecord) -> None:
        self.actions.append("run.add")
        self.records[run.id] = run

    async def update_snapshot(self, run_id: str, snapshot: RunSnapshot) -> AgentRunRecord:
        self.actions.append("run.update")
        current = self.records[run_id]
        updated = current.with_snapshot(snapshot)
        self.records[run_id] = updated
        return updated


class _OperationRepository:
    def __init__(self, records: dict[str, OperationRecord]) -> None:
        self.records = records

    async def get(self, operation_id: str) -> OperationRecord:
        return self.records[operation_id]

    async def add(self, operation: OperationRecord) -> None:
        self.records[operation.id] = operation

    async def update(self, operation: OperationRecord) -> None:
        self.records[operation.id] = operation

    async def for_run(self, run_id: str) -> OperationRecord | None:
        return next((record for record in self.records.values() if record.run_id == run_id), None)


class _ApplicationEventRepository:
    def __init__(self, records: list[ApplicationEventRecord], actions: list[str]) -> None:
        self.records = records
        self.actions = actions

    async def append(self, event: ApplicationEventRecord) -> ApplicationEventRecord:
        self.actions.append("event.append")
        stored = event.with_position(len(self.records) + 1)
        self.records.append(stored)
        return stored

    async def for_aggregate(self, aggregate_id: str) -> tuple[ApplicationEventRecord, ...]:
        return tuple(record for record in self.records if record.aggregate_id == aggregate_id)


class _MemoryRepositories:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self._conversation_records = {
            "conv-1": ConversationRecord(
                id="conv-1",
                organization_id="org-1",
                status=ConversationStatus.IDLE,
                title=None,
                context={},
                created_at=now,
                updated_at=now,
            )
        }
        self._run_records: dict[str, AgentRunRecord] = {}
        self._operation_records: dict[str, OperationRecord] = {}
        self._event_records: list[ApplicationEventRecord] = []
        self.actions: list[str] = []
        self._bind()

    def _bind(self) -> None:
        self.conversations = _ConversationRepository(self._conversation_records)
        self.runs = _RunRepository(self._run_records, self.actions)
        self.operations = _OperationRepository(self._operation_records)
        self.application_events = _ApplicationEventRepository(self._event_records, self.actions)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_MemoryRepositories]:
        snapshot = deepcopy(
            (
                self._conversation_records,
                self._run_records,
                self._operation_records,
                self._event_records,
            )
        )
        try:
            yield self
        except BaseException:
            (
                self._conversation_records,
                self._run_records,
                self._operation_records,
                self._event_records,
            ) = snapshot
            self._bind()
            raise


@pytest.fixture
def repositories() -> _MemoryRepositories:
    return _MemoryRepositories()


@pytest.fixture
def session_service(repositories: _MemoryRepositories) -> SessionService:
    return SessionService(repositories)


async def test_chat_run_finishes_without_operation(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if a plain chat run implicitly created an Operation."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="hello")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        RunFinished(outcome="responded", consumed_budget=_budget()),
    )

    stored = await repositories.runs.get(run.id)

    assert stored.status.value == "finished"
    assert stored.outcome is not None and stored.outcome.value == "responded"
    assert await repositories.operations.for_run(run.id) is None


async def test_finished_chat_returns_conversation_to_idle(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if a terminal chat left its long-lived Conversation active."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="hello")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))

    await session_service.apply_agent_event(
        run.id,
        RunFinished(outcome="responded", consumed_budget=_budget()),
    )

    conversation = await repositories.conversations.get("conv-1")
    assert conversation.status is ConversationStatus.IDLE


async def test_skill_helper_tool_does_not_create_operation(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if framework or Skill file helpers were treated as real operations tools."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="use a skill")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))

    stored = await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-skill",
            tool_name="read_file",
            arguments={"file_path": "/skills/example/SKILL.md"},
        ),
    )

    assert stored.snapshot.operation is None
    assert await repositories.operations.for_run(run.id) is None


async def test_agent_event_is_appended_before_snapshot_update(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if the current snapshot were updated before its source event was durable."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="hello")
    repositories.actions.clear()

    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))

    assert repositories.actions == ["event.append", "run.update"]


async def test_invalid_transition_rolls_back_appended_event(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if append-first persistence were not atomic with reduction."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="hello")
    events_before = await repositories.application_events.for_aggregate(run.id)

    with pytest.raises(InvalidTransition):
        await session_service.apply_agent_event(
            run.id,
            RunFinished(outcome="responded", consumed_budget=_budget()),
        )

    stored = await repositories.runs.get(run.id)
    assert stored.status.value == "queued"
    assert await repositories.application_events.for_aggregate(run.id) == events_before


@dataclass(frozen=True)
class _OperationalRun:
    run_id: str
    operation_id: str


@pytest.fixture
async def operational_run(
    session_service: SessionService,
) -> _OperationalRun:
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-1",
            tool_name="telemetry_query",
            arguments={"query": "up"},
        ),
    )
    operation = await session_service.repositories.operations.for_run(run.id)
    assert operation is not None
    return _OperationalRun(run_id=run.id, operation_id=operation.id)


async def test_operation_cannot_be_verified_without_verification_evidence(
    session_service: SessionService, operational_run: _OperationalRun
) -> None:
    """Would fail if callers could claim Verified without independent evidence."""
    with pytest.raises(InvalidTransition, match="verification evidence"):
        await session_service.close_operation(
            operational_run.operation_id,
            outcome="verified",
        )


async def test_handle_input_records_input_before_creating_run(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if a user input could create a snapshot with no event history."""
    repositories.actions.clear()

    run = await session_service.handle_input(conversation_id="conv-1", input_text="hello")

    assert repositories.actions[:2] == ["event.append", "run.add"]
    events = await repositories.application_events.for_aggregate(run.id)
    assert [event.event_type for event in events] == ["input_received"]
