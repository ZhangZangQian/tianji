from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from tianji_ops_agent.agent.events import (
    ApprovalNeeded,
    BudgetConsumption,
    RunFinished,
    RunStarted,
    ToolCallCompleted,
    ToolCallProposed,
)
from tianji_ops_agent.agent.events import RunFailed as AgentRunFailed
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

    async def get_for_update(self, conversation_id: str) -> ConversationRecord:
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

    async def get_for_update(self, run_id: str) -> AgentRunRecord:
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

    async def has_active_for_conversation(
        self, conversation_id: str, *, excluding_run_id: str | None = None
    ) -> bool:
        active_statuses = {"queued", "running", "waiting"}
        return any(
            record.conversation_id == conversation_id
            and record.id != excluding_run_id
            and record.status.value in active_statuses
            for record in self.records.values()
        )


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


async def test_conversation_stays_active_until_its_last_active_run_finishes(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if finishing one of several runs incorrectly idled the Conversation."""
    first = await session_service.create_run(conversation_id="conv-1", input_text="first")
    second = await session_service.create_run(conversation_id="conv-1", input_text="second")
    await session_service.apply_agent_event(first.id, RunStarted(run_id=first.id))
    await session_service.apply_agent_event(second.id, RunStarted(run_id=second.id))

    await session_service.apply_agent_event(
        first.id,
        RunFinished(outcome="responded", consumed_budget=_budget()),
    )

    conversation = await repositories.conversations.get("conv-1")
    assert conversation.status is ConversationStatus.ACTIVE

    await session_service.apply_agent_event(
        second.id,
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


async def test_second_operations_tool_reuses_the_existing_operation(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if every real tool call tried to create a second Operation."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    first = await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-1",
            tool_name="resource_query",
            arguments={"kind": "Pod"},
        ),
    )

    stored = await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-2",
            tool_name="telemetry_query",
            arguments={"expression": "up"},
        ),
    )

    operation = await repositories.operations.for_run(run.id)
    assert stored.snapshot.operation == first.snapshot.operation
    assert operation is not None and operation.snapshot == stored.snapshot.operation


async def test_successful_mutation_result_advances_operation_to_executing(
    session_service: SessionService,
) -> None:
    """Would fail if completed governed mutations never advanced the Operation lifecycle."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="scale api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )

    stored = await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload scaled"},
        ),
    )

    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.status.value == "executing"


async def test_second_successful_mutation_reuses_executing_operation(
    session_service: SessionService,
) -> None:
    """Would fail if a normal multi-step mutation tried to restart the lifecycle transition."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="repair api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    for index in (1, 2):
        await session_service.apply_agent_event(
            run.id,
            ToolCallProposed(
                call_id=f"call-change-{index}",
                tool_name="resource_change",
                arguments={"operation": "scale", "replicas": index + 1},
            ),
        )
        stored = await session_service.apply_agent_event(
            run.id,
            ToolCallCompleted(
                call_id=f"call-change-{index}",
                tool_name="resource_change",
                result={"status": "success", "summary": "workload changed"},
            ),
        )

    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.status.value == "executing"


async def test_successful_verification_with_canonical_evidence_closes_operation_verified(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if successful post-mutation verification could not govern a Verified close."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="scale api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload scaled"},
        ),
    )

    verifying = await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-verify",
            tool_name="telemetry_query",
            arguments={"expression": "up"},
        ),
    )
    assert verifying.snapshot.operation is not None
    assert verifying.snapshot.operation.status.value == "verifying"

    observed = await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-verify",
            tool_name="telemetry_query",
            result={
                "status": "success",
                "summary": "workload is healthy",
                "evidence_refs": [
                    {
                        "uri": "evidence://prometheus/after-change",
                        "source": "prometheus",
                        "captured_at": "2026-08-05T00:00:00Z",
                        "content_sha256": "a" * 64,
                        "redaction_version": "v1",
                    }
                ],
            },
        ),
    )

    assert observed.snapshot.operation is not None
    assert observed.snapshot.operation.status.value == "closed"
    assert observed.snapshot.operation.outcome is not None
    assert observed.snapshot.operation.outcome.value == "verified"
    assert observed.snapshot.operation.evidence_references == (
        "evidence://prometheus/after-change",
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    assert operation.outcome is not None and operation.outcome.value == "verified"


async def test_only_the_latest_proposed_verification_call_can_close_an_operation(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if stale, concurrent, or replayed verification evidence could close Verified."""
    evidence = {
        "status": "success",
        "summary": "workload is healthy",
        "evidence_refs": [
            {
                "uri": "evidence://prometheus/after-change",
                "source": "prometheus",
                "captured_at": "2026-08-05T00:00:00Z",
                "content_sha256": "a" * 64,
                "redaction_version": "v1",
            }
        ],
    }
    run = await session_service.create_run(conversation_id="conv-1", input_text="repair api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload scaled"},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-verify-stale",
            tool_name="telemetry_query",
            arguments={"expression": "up"},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-verify-current",
            tool_name="telemetry_query",
            arguments={"expression": "up"},
        ),
    )

    stale = await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-verify-stale",
            tool_name="telemetry_query",
            result=evidence,
        ),
    )
    unrelated = await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-verify-unrelated",
            tool_name="telemetry_query",
            result=evidence,
        ),
    )

    for stored in (stale, unrelated):
        assert stored.snapshot.operation is not None
        assert stored.snapshot.operation.status.value == "verifying"
        assert (
            getattr(stored.snapshot.operation, "expected_verification_call_id", None)
            == "call-verify-current"
        )

    verified = await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-verify-current",
            tool_name="telemetry_query",
            result=evidence,
        ),
    )
    replayed = await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-verify-current",
            tool_name="telemetry_query",
            result=evidence,
        ),
    )

    assert verified.snapshot.operation is not None
    assert verified.snapshot.operation.outcome is not None
    assert verified.snapshot.operation.outcome.value == "verified"
    assert replayed.snapshot == verified.snapshot
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    assert operation.snapshot == verified.snapshot.operation


@pytest.mark.parametrize(
    "verification_result",
    [
        {"status": "success", "summary": "query returned no evidence"},
        {
            "status": "success",
            "summary": "query returned malformed evidence",
            "evidence_refs": [
                {
                    "uri": "https://untrusted.example/evidence",
                    "source": "prometheus",
                    "captured_at": "2026-08-05T00:00:00Z",
                    "content_sha256": "a" * 64,
                    "redaction_version": "v1",
                }
            ],
        },
        {
            "status": "failed",
            "summary": "verification query failed",
            "evidence_refs": [
                {
                    "uri": "evidence://prometheus/after-change",
                    "source": "prometheus",
                    "captured_at": "2026-08-05T00:00:00Z",
                    "content_sha256": "a" * 64,
                    "redaction_version": "v1",
                }
            ],
        },
    ],
    ids=["empty", "malformed", "failed"],
)
async def test_verification_without_successful_canonical_evidence_remains_non_verified(
    session_service: SessionService,
    verifying_operation: _OperationalRun,
    verification_result: dict[str, object],
) -> None:
    """Would fail if invalid, empty, or failed verification could close as Verified."""
    await session_service.apply_agent_event(
        verifying_operation.run_id,
        ToolCallCompleted(
            call_id="call-verify",
            tool_name="resource_query",
            result=verification_result,
        ),
    )
    stored = await session_service.apply_agent_event(
        verifying_operation.run_id,
        RunFinished(outcome="completed", consumed_budget=_budget()),
    )

    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.outcome is not None
    assert stored.snapshot.operation.outcome.value == "inconclusive"


async def test_change_history_query_does_not_start_post_mutation_verification(
    session_service: SessionService,
) -> None:
    """Would fail if historical change evidence were mistaken for current-state verification."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="scale api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload scaled"},
        ),
    )

    stored = await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-history",
            tool_name="change_query",
            arguments={"workload": "api"},
        ),
    )

    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.status.value == "executing"


async def test_successful_mutation_after_verification_returns_to_executing(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if a corrective mutation after verification could not re-enter execution."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="repair api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change-1",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change-1",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload changed"},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-verify",
            tool_name="telemetry_query",
            arguments={"expression": "up"},
        ),
    )
    before_correction = await repositories.operations.for_run(run.id)
    assert before_correction is not None
    assert (
        getattr(before_correction.snapshot, "expected_verification_call_id", None) == "call-verify"
    )

    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change-2",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 3},
        ),
    )
    stored = await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change-2",
            tool_name="resource_change",
            result={"status": "success", "summary": "corrective change completed"},
        ),
    )

    events = await repositories.application_events.for_aggregate(run.id)
    assert events[-1].event_type == "tool_call_completed"
    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.status.value == "executing"
    assert getattr(stored.snapshot.operation, "expected_verification_call_id", None) is None


@pytest.mark.parametrize(
    ("mutation_result", "expected_status"),
    [
        ({"status": "success", "summary": "corrective change completed"}, "executing"),
        ({"status": "failed", "summary": "corrective change rejected"}, "verifying"),
    ],
    ids=["success", "failure"],
)
async def test_corrective_mutation_proposal_invalidates_old_verification_before_completion(
    session_service: SessionService,
    verifying_operation: _OperationalRun,
    mutation_result: dict[str, str],
    expected_status: str,
) -> None:
    """Would fail if a stale verification could win after a corrective mutation was proposed."""
    proposed = await session_service.apply_agent_event(
        verifying_operation.run_id,
        ToolCallProposed(
            call_id="call-corrective-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 3},
        ),
    )
    assert proposed.snapshot.operation is not None
    assert proposed.snapshot.operation.status.value == "verifying"
    assert proposed.snapshot.operation.expected_verification_call_id is None

    stale = await session_service.apply_agent_event(
        verifying_operation.run_id,
        ToolCallCompleted(
            call_id="call-verify",
            tool_name="resource_query",
            result={
                "status": "success",
                "summary": "old post-change observation",
                "evidence_refs": [
                    {
                        "uri": "evidence://kubernetes/old-observation",
                        "source": "kubernetes",
                        "captured_at": "2026-08-05T00:00:00Z",
                        "content_sha256": "a" * 64,
                        "redaction_version": "v1",
                    }
                ],
            },
        ),
    )
    assert stale.snapshot.operation is not None
    assert stale.snapshot.operation.status.value == "verifying"
    assert stale.snapshot.operation.outcome is None
    assert stale.snapshot.operation.expected_verification_call_id is None

    completed = await session_service.apply_agent_event(
        verifying_operation.run_id,
        ToolCallCompleted(
            call_id="call-corrective-change",
            tool_name="resource_change",
            result=mutation_result,
        ),
    )
    assert completed.snapshot.operation is not None
    assert completed.snapshot.operation.status.value == expected_status
    assert completed.snapshot.operation.expected_verification_call_id is None


async def test_completed_read_only_run_closes_operation_as_investigated(
    session_service: SessionService,
) -> None:
    """Would fail if a successful investigation left its Operation open."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-query",
            tool_name="telemetry_query",
            arguments={"expression": "up"},
        ),
    )

    stored = await session_service.apply_agent_event(
        run.id,
        RunFinished(outcome="completed", consumed_budget=_budget()),
    )

    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.status.value == "closed"
    assert stored.snapshot.operation.outcome is not None
    assert stored.snapshot.operation.outcome.value == "investigated"


async def test_completed_mutation_run_closes_operation_as_executed(
    session_service: SessionService,
) -> None:
    """Would fail if a successful mutation were recorded as only an investigation."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="scale api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload scaled"},
        ),
    )

    stored = await session_service.apply_agent_event(
        run.id,
        RunFinished(outcome="completed", consumed_budget=_budget()),
    )

    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.outcome is not None
    assert stored.snapshot.operation.outcome.value == "executed"


async def test_unproven_verification_closes_operation_as_inconclusive(
    session_service: SessionService,
) -> None:
    """Would fail if merely starting verification could imply a successful outcome."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="scale api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload scaled"},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-verify",
            tool_name="telemetry_query",
            arguments={"expression": "up"},
        ),
    )

    stored = await session_service.apply_agent_event(
        run.id,
        RunFinished(outcome="completed", consumed_budget=_budget()),
    )

    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.outcome is not None
    assert stored.snapshot.operation.outcome.value == "inconclusive"


async def test_failed_operational_run_closes_operation_as_inconclusive(
    session_service: SessionService,
) -> None:
    """Would fail if a failed Run left its Operation open or implied success."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-query",
            tool_name="telemetry_query",
            arguments={"expression": "up"},
        ),
    )

    stored = await session_service.apply_agent_event(
        run.id,
        AgentRunFailed(error="provider unavailable", consumed_budget=_budget()),
    )

    assert stored.status.value == "failed"
    assert stored.snapshot.operation is not None
    assert stored.snapshot.operation.status.value == "closed"
    assert stored.snapshot.operation.outcome is not None
    assert stored.snapshot.operation.outcome.value == "inconclusive"


async def test_failed_waiting_approval_run_reaches_coherent_terminal_state(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if failure while WaitingApproval rolled back its terminal event."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="restart api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    waiting = await session_service.apply_agent_event(
        run.id,
        ApprovalNeeded(request={"approval_id": "approval-1"}),
    )
    assert waiting.status.value == "waiting"

    stored = await session_service.apply_agent_event(
        run.id,
        AgentRunFailed(error="approval channel failed", consumed_budget=_budget()),
    )

    conversation = await repositories.conversations.get("conv-1")
    events = await repositories.application_events.for_aggregate(run.id)
    operation = await repositories.operations.for_run(run.id)
    assert events[-1].event_type == "run_failed"
    assert stored.status.value == "failed"
    assert conversation.status is ConversationStatus.IDLE
    assert operation is not None and operation.status.value == "closed"
    assert operation.outcome is not None and operation.outcome.value == "inconclusive"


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


@pytest.fixture
async def verifying_operation(
    session_service: SessionService,
) -> _OperationalRun:
    run = await session_service.create_run(conversation_id="conv-1", input_text="scale api")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-change",
            tool_name="resource_change",
            arguments={"operation": "scale", "replicas": 2},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-change",
            tool_name="resource_change",
            result={"status": "success", "summary": "workload changed"},
        ),
    )
    await session_service.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-verify",
            tool_name="resource_query",
            arguments={"kind": "Deployment", "name": "api"},
        ),
    )
    operation = await session_service.repositories.operations.for_run(run.id)
    assert operation is not None
    assert operation.snapshot.status.value == "verifying"
    return _OperationalRun(run_id=run.id, operation_id=operation.id)


@pytest.mark.parametrize(
    "evidence_references",
    [(), ("evidence://manual/after-change",)],
    ids=["empty", "unverified-string"],
)
async def test_close_operation_rejects_verified_even_with_evidence_reference_strings(
    session_service: SessionService,
    verifying_operation: _OperationalRun,
    evidence_references: tuple[str, ...],
) -> None:
    """Would fail if callers could claim Verified without a verification ToolCallCompleted."""
    events_before = await session_service.repositories.application_events.for_aggregate(
        verifying_operation.run_id
    )
    with pytest.raises(
        InvalidTransition,
        match="must be closed by a successful post-mutation verification ToolCallCompleted",
    ):
        await session_service.close_operation(
            verifying_operation.operation_id,
            outcome="verified",
            evidence_references=evidence_references,
        )
    operation = await session_service.repositories.operations.get(verifying_operation.operation_id)
    assert operation.snapshot.status.value == "verifying"
    assert operation.snapshot.outcome is None
    assert (
        await session_service.repositories.application_events.for_aggregate(verifying_operation.run_id)
    ) == events_before


async def test_handle_input_records_input_before_creating_run(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if a user input could create a snapshot with no event history."""
    repositories.actions.clear()

    run = await session_service.handle_input(conversation_id="conv-1", input_text="hello")

    assert repositories.actions[:2] == ["event.append", "run.add"]
    events = await repositories.application_events.for_aggregate(run.id)
    assert [event.event_type for event in events] == ["input_received"]


async def test_input_is_redacted_before_run_and_event_persistence(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if credential-shaped user input reached either persistence representation."""
    marker = "fixture-bearer-value"

    run = await session_service.handle_input(
        conversation_id="conv-1",
        input_text=f"Authorization: Bearer {marker}",
    )

    stored = await repositories.runs.get(run.id)
    events = await repositories.application_events.for_aggregate(run.id)
    persisted = f"{stored.input_text} {events[0].payload}"
    assert marker not in persisted
    assert "[REDACTED]" in persisted


async def test_agent_event_is_redacted_and_bounded_before_persistence(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if an arbitrary ToolResult persisted credentials or an unbounded envelope."""
    marker = "fixture-result-value"
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))

    await session_service.apply_agent_event(
        run.id,
        ToolCallCompleted(
            call_id="call-result",
            result={
                "authorization": marker,
                "items": ["x" * 4_096 for _ in range(40)],
            },
        ),
    )

    events = await repositories.application_events.for_aggregate(run.id)
    payload = events[-1].payload
    serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    assert marker not in serialized
    assert "[REDACTED]" in serialized
    assert len(serialized.encode("utf-8")) <= 65_536
    assert payload["type"] == "tool_call_completed"
    assert payload["call_id"] == "call-result"
    assert payload["tool_name"] is None


async def test_oversized_event_identifier_fails_closed_without_persistence(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if a protected identifier could escape the global event byte cap."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    events_before = await repositories.application_events.for_aggregate(run.id)

    with pytest.raises(ValueError, match="call_id"):
        await session_service.apply_agent_event(
            run.id,
            ToolCallCompleted(
                call_id="c" * 100_000,
                tool_name="telemetry_query",
                result={"status": "success"},
            ),
        )

    assert await repositories.application_events.for_aggregate(run.id) == events_before


@pytest.mark.parametrize("secret_suffix", ["A" * 1_000, "B" * 1_000])
async def test_redaction_cannot_collapse_distinct_oversized_event_identifiers(
    secret_suffix: str,
    session_service: SessionService,
    repositories: _MemoryRepositories,
) -> None:
    """Would fail if redaction shortened distinct oversized IDs before validation."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    events_before = await repositories.application_events.for_aggregate(run.id)

    with pytest.raises(ValueError, match="call_id"):
        await session_service.apply_agent_event(
            run.id,
            ToolCallCompleted(
                call_id=f"Bearer {secret_suffix}",
                tool_name="telemetry_query",
                result={"status": "success"},
            ),
        )

    assert await repositories.application_events.for_aggregate(run.id) == events_before


@pytest.mark.parametrize("call_id", ["Bearer distinct-token-a", "Bearer distinct-token-b"])
async def test_redaction_cannot_mutate_event_identifier(
    call_id: str,
    session_service: SessionService,
    repositories: _MemoryRepositories,
) -> None:
    """Would fail if sensitive-looking IDs were normalized into one persisted identity."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    events_before = await repositories.application_events.for_aggregate(run.id)

    with pytest.raises(ValueError, match="call_id"):
        await session_service.apply_agent_event(
            run.id,
            ToolCallCompleted(
                call_id=call_id,
                tool_name="telemetry_query",
                result={"status": "success"},
            ),
        )

    assert await repositories.application_events.for_aggregate(run.id) == events_before


async def test_model_validated_event_keeps_replay_envelope_within_canonical_byte_cap(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if model-validation and constructor paths persisted different envelopes."""
    run = await session_service.create_run(conversation_id="conv-1", input_text="inspect")
    await session_service.apply_agent_event(run.id, RunStarted(run_id=run.id))
    event = ToolCallCompleted.model_validate(
        {
            "call_id": "call-model-validated",
            "tool_name": "telemetry_query",
            "result": {"items": ["x" * 4_096 for _ in range(40)]},
        }
    )

    await session_service.apply_agent_event(run.id, event)

    payload = (await repositories.application_events.for_aggregate(run.id))[-1].payload
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    replayed = ToolCallCompleted.model_validate(payload)
    assert len(canonical) <= 65_536
    assert replayed.type == event.type
    assert replayed.call_id == event.call_id
    assert replayed.tool_name == event.tool_name


async def test_oversized_input_is_deterministically_bounded(
    session_service: SessionService, repositories: _MemoryRepositories
) -> None:
    """Would fail if one input could create an unbounded run row or event payload."""
    run = await session_service.create_run(
        conversation_id="conv-1",
        input_text="x" * 32_768,
    )

    events = await repositories.application_events.for_aggregate(run.id)
    assert len(run.input_text.encode("utf-8")) <= 16_384
    assert len(str(events[0].payload["input_text"]).encode("utf-8")) <= 16_384


async def test_operation_evidence_is_redacted_before_snapshot_persistence(
    session_service: SessionService, operational_run: _OperationalRun
) -> None:
    """Would fail if evidence references bypassed the session persistence boundary."""
    marker = "fixture-evidence-value"

    stored = await session_service.close_operation(
        operational_run.operation_id,
        outcome="investigated",
        evidence_references=(f"Authorization: Bearer {marker}",),
    )

    assert marker not in stored.snapshot.evidence_references[0]
    assert "[REDACTED]" in stored.snapshot.evidence_references[0]
