from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest

from tianji_ops_agent.approvals.service import (
    ApprovalAlreadyDecided,
    ApprovalBindingMismatch,
    ApprovalDecision,
    ApprovalExpired,
    ApprovalService,
    ApprovalUnauthorized,
    CheckpointBinding,
)
from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    PolicyAction,
    PolicyDecision,
    RiskLevel,
    Scope,
    ToolCall,
)
from tianji_ops_agent.domain.states import (
    ConversationStatus,
    OperationSnapshot,
    OperationStatus,
    RunSnapshot,
    RunStatus,
)
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ConversationRecord,
    OperationRecord,
)
from tianji_ops_agent.storage.repositories import ApprovalGenerationRecord, ApprovalRecord

ORG_ID = "00000000-0000-0000-0000-000000000001"
OTHER_ORG_ID = "00000000-0000-0000-0000-000000000002"
CONVERSATION_ID = "00000000-0000-0000-0000-000000000010"
RUN_ID = "00000000-0000-0000-0000-000000000020"
OTHER_RUN_ID = "00000000-0000-0000-0000-000000000021"
OPERATION_ID = "00000000-0000-0000-0000-000000000030"
OTHER_OPERATION_ID = "00000000-0000-0000-0000-000000000031"
APPROVER_ROLES = frozenset(
    {"operator", "environment:prod", "cluster:cluster-a", "namespace:payments"}
)


def _approval_request(
    *,
    name: str = "resource_change",
    arguments: Mapping[str, object] | None = None,
    actor: Actor | None = None,
    scope: Scope | None = None,
    rule_id: str = "default.require_approval_medium",
) -> ApprovalRequest:
    call = ToolCall(
        id="call-approval",
        name=name,
        arguments=arguments
        or {
            "operation": "delete",
            "kind": "Deployment",
            "namespace": "payments",
            "name": "api",
            "credential": "binding-secret-marker",
        },
        actor=actor
        or Actor(
            id="operator-1",
            organization_id=ORG_ID,
            roles=frozenset({"operator", "namespace:payments"}),
        ),
        scope=scope
        or Scope(
            organization_id=ORG_ID,
            environment="prod",
            cluster="cluster-a",
            namespaces=("payments",),
        ),
    )
    return ApprovalRequest(
        id=f"approval:{call.id}",
        call=call,
        decision=PolicyDecision(
            action=PolicyAction.APPROVAL,
            risk=RiskLevel.MEDIUM,
            rule_id=rule_id,
            reason="production mutation requires approval",
        ),
    )


def _binding(*, interrupt_id: str = "interrupt-1") -> CheckpointBinding:
    return CheckpointBinding(
        thread_id=RUN_ID,
        checkpoint_namespace="",
        interrupt_id=interrupt_id,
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
            run.conversation_id == conversation_id
            and run.id != excluding_run_id
            and run.status in {RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING}
            for run in self.records.values()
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
        return next((item for item in self.records.values() if item.run_id == run_id), None)


class _ApplicationEventRepository:
    def __init__(self, records: list[ApplicationEventRecord]) -> None:
        self.records = records

    async def append(self, event: ApplicationEventRecord) -> ApplicationEventRecord:
        stored = event.with_position(len(self.records) + 1)
        self.records.append(stored)
        return stored

    async def for_aggregate(self, aggregate_id: str) -> tuple[ApplicationEventRecord, ...]:
        return tuple(item for item in self.records if item.aggregate_id == aggregate_id)


class _ApprovalRepository:
    def __init__(self, records: dict[str, ApprovalRecord]) -> None:
        self.records = records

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


class _ApprovalGenerationRepository:
    def __init__(self, records: dict[str, ApprovalGenerationRecord]) -> None:
        self.records = records
        self.next_order = 1

    async def add(self, generation: ApprovalGenerationRecord) -> ApprovalGenerationRecord:
        stored = replace(generation, generation_order=self.next_order)
        self.next_order += 1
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


class _MemoryRepositories:
    def __init__(self) -> None:
        now = datetime(2026, 8, 2, tzinfo=UTC)
        conversation = ConversationRecord(
            id=CONVERSATION_ID,
            organization_id=ORG_ID,
            status=ConversationStatus.ACTIVE,
            title=None,
            context={},
            created_at=now,
            updated_at=now,
        )
        run = AgentRunRecord(
            id=RUN_ID,
            conversation_id=CONVERSATION_ID,
            input_text="delete deployment",
            snapshot=RunSnapshot(
                id=RUN_ID,
                status=RunStatus.RUNNING,
                operation=OperationSnapshot(
                    tool_name="resource_change",
                    status=OperationStatus.INVESTIGATING,
                ),
            ),
            created_at=now,
            updated_at=now,
        )
        operation = OperationRecord(
            id=OPERATION_ID,
            run_id=RUN_ID,
            snapshot=cast(OperationSnapshot, run.snapshot.operation),
            created_at=now,
            updated_at=now,
        )
        self.conversations = _ConversationRepository({conversation.id: conversation})
        self.runs = _RunRepository({run.id: run})
        self.operations = _OperationRepository({operation.id: operation})
        self.application_events = _ApplicationEventRepository([])
        self.approval_generations = _ApprovalGenerationRepository({})
        self.approvals = _ApprovalRepository({})
        self._transaction_lock = asyncio.Lock()
        self._resume_lock = asyncio.Lock()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_MemoryRepositories]:
        async with self._transaction_lock:
            snapshot = deepcopy(
                (
                    self.conversations.records,
                    self.runs.records,
                    self.operations.records,
                    self.application_events.records,
                    self.approval_generations.records,
                    self.approvals.records,
                )
            )
            try:
                yield self
            except BaseException:
                (
                    self.conversations.records,
                    self.runs.records,
                    self.operations.records,
                    self.application_events.records,
                    self.approval_generations.records,
                    self.approvals.records,
                ) = snapshot
                raise

    @asynccontextmanager
    async def resume_lock(self, run_id: str) -> AsyncIterator[None]:
        del run_id
        async with self._resume_lock:
            yield


class _CapturingResumer:
    def __init__(self) -> None:
        self.calls: list[tuple[CheckpointBinding, Mapping[str, ApprovalDecision]]] = []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.block = False
        self.cancel = False

    async def resume(
        self,
        binding: CheckpointBinding,
        decisions: Mapping[str, ApprovalDecision],
    ) -> None:
        self.calls.append((binding, decisions))
        self.entered.set()
        if self.cancel:
            raise asyncio.CancelledError
        if self.block:
            await self.release.wait()


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 8, 2, 12, 0, tzinfo=UTC)


@pytest.fixture
def repositories() -> _MemoryRepositories:
    return _MemoryRepositories()


@pytest.fixture
def resumer() -> _CapturingResumer:
    return _CapturingResumer()


@pytest.fixture
def approval_service(
    repositories: _MemoryRepositories,
    resumer: _CapturingResumer,
    now: datetime,
) -> ApprovalService:
    return ApprovalService(
        cast(Any, repositories),
        resumer,
        clock=lambda: now,
        default_ttl=timedelta(minutes=10),
    )


async def _request(
    service: ApprovalService, request: ApprovalRequest | None = None
) -> ApprovalRecord:
    return await service.request(
        request or _approval_request(),
        run_id=RUN_ID,
        operation_id=OPERATION_ID,
        checkpoint=_binding(),
    )


def test_canonical_binding_is_order_independent_without_persisting_secrets(
    approval_service: ApprovalService,
) -> None:
    """Would fail if dict/set ordering changed hashes or raw arguments entered persistence."""
    first = _approval_request(
        arguments={
            "z": {"token": "binding-secret-marker", "values": [3, 2, 1]},
            "a": "value",
        }
    )
    second = _approval_request(
        arguments={
            "a": "value",
            "z": {"values": [3, 2, 1], "token": "binding-secret-marker"},
        },
        actor=Actor(
            id="operator-1",
            organization_id=ORG_ID,
            roles=frozenset({"namespace:payments", "operator"}),
        ),
    )

    first_snapshot = approval_service.prepare(first)
    second_snapshot = approval_service.prepare(second, expires_at=first_snapshot.expires_at)

    assert first_snapshot.request_hash == second_snapshot.request_hash
    assert "binding-secret-marker" not in first_snapshot.model_dump_json()


async def test_request_persists_approval_needed_once_atomically(
    approval_service: ApprovalService,
    repositories: _MemoryRepositories,
) -> None:
    """Would fail if replay duplicated ApprovalNeeded or approval/run state diverged."""
    first = await _request(approval_service)
    second = await _request(approval_service)

    assert second.id == first.id
    assert repositories.runs.records[RUN_ID].status is RunStatus.WAITING
    events = await repositories.application_events.for_aggregate(RUN_ID)
    assert [event.event_type for event in events] == ["approval_needed"]


async def test_decided_checkpoint_replay_creates_fresh_generation(
    approval_service: ApprovalService,
    repositories: _MemoryRepositories,
) -> None:
    """Would fail if a consumed generation were reused for a later identical interrupt."""
    request = _approval_request()
    approval = await _request(approval_service, request)
    await approval_service.decide(
        approval.id,
        actor=Actor(
            id="approver-1",
            organization_id=ORG_ID,
            roles=APPROVER_ROLES,
        ),
        approved=True,
    )

    replayed = await _request(approval_service, request)

    assert replayed.id != approval.id
    assert replayed.generation_id != approval.generation_id
    assert len(repositories.approvals.records) == 2
    assert [event.event_type for event in repositories.application_events.records] == [
        "approval_needed",
        "run_resumed",
        "approval_needed",
    ]


async def test_changed_call_context_invalidates_approval_and_new_interrupt_gets_new_request(
    approval_service: ApprovalService,
) -> None:
    """Would fail if an approval could authorize a changed call or suppress a new request."""
    approval = await _request(approval_service)
    await approval_service.decide(
        approval.id,
        actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
        approved=True,
        expected_run_id=RUN_ID,
        expected_operation_id=OPERATION_ID,
    )
    changed = _approval_request(
        arguments={
            "operation": "delete",
            "kind": "Deployment",
            "namespace": "payments",
            "name": "api-v2",
        }
    )

    assert not await approval_service.is_valid_for(
        approval.id,
        changed,
        expected_run_id=RUN_ID,
        expected_operation_id=OPERATION_ID,
        checkpoint=_binding(),
    )

    # A fresh paused interrupt must create a separate immutable request.
    repositories = cast(_MemoryRepositories, approval_service.repositories)
    repositories.runs.records[RUN_ID] = repositories.runs.records[RUN_ID].with_snapshot(
        repositories.runs.records[RUN_ID].snapshot.model_copy(update={"status": RunStatus.RUNNING})
    )
    fresh = await approval_service.request(
        changed,
        run_id=RUN_ID,
        operation_id=OPERATION_ID,
        checkpoint=_binding(interrupt_id="interrupt-2"),
    )
    assert fresh.id != approval.id


@pytest.mark.parametrize(
    "change",
    [
        lambda request: request.model_copy(
            update={"call": request.call.model_copy(update={"name": "shell_run"})}
        ),
        lambda request: request.model_copy(
            update={
                "call": request.call.model_copy(
                    update={"scope": request.call.scope.model_copy(update={"cluster": "cluster-b"})}
                )
            }
        ),
        lambda request: request.model_copy(
            update={
                "call": request.call.model_copy(
                    update={"actor": request.call.actor.model_copy(update={"id": "operator-2"})}
                )
            }
        ),
        lambda request: request.model_copy(
            update={"decision": request.decision.model_copy(update={"rule_id": "changed.rule"})}
        ),
    ],
    ids=["name", "scope", "actor", "rule"],
)
async def test_each_bound_context_dimension_is_immutable(
    approval_service: ApprovalService,
    change: Callable[[ApprovalRequest], ApprovalRequest],
) -> None:
    """Would fail if any named immutable approval dimension were omitted from the hash."""
    request = _approval_request()
    approval = await _request(approval_service, request)
    await approval_service.decide(
        approval.id,
        actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
        approved=True,
    )

    assert not await approval_service.is_valid_for(approval.id, change(request))


async def test_changed_expiry_invalidates_approval(
    approval_service: ApprovalService,
) -> None:
    """Would fail if expiry were checked separately but omitted from immutable binding."""
    request = _approval_request()
    approval = await _request(approval_service, request)
    await approval_service.decide(
        approval.id,
        actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
        approved=True,
    )

    assert approval.expires_at is not None
    assert not await approval_service.is_valid_for(
        approval.id,
        request,
        expires_at=approval.expires_at + timedelta(seconds=1),
    )


async def test_completed_approval_cannot_validate_or_issue_another_grant(
    approval_service: ApprovalService,
) -> None:
    """Would fail if a consumed generation could authorize a later identical execution."""
    request = _approval_request()
    approval = await _request(approval_service, request)
    await approval_service.decide(
        approval.id,
        actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
        approved=True,
    )

    assert not await approval_service.is_valid_for(
        approval.id,
        request,
        expected_run_id=RUN_ID,
        expected_operation_id=OPERATION_ID,
        checkpoint=_binding(),
        expires_at=approval.expires_at,
    )
    with pytest.raises(ApprovalBindingMismatch):
        await approval_service.grant_for(
            approval.id,
            request,
            expected_run_id=RUN_ID,
            expected_operation_id=OPERATION_ID,
            checkpoint=_binding(),
        )


async def test_approval_decision_resumes_exact_checkpoint_and_persists_run_resumed(
    approval_service: ApprovalService,
    repositories: _MemoryRepositories,
    resumer: _CapturingResumer,
) -> None:
    """Would fail if an approval ID alone selected a checkpoint or state changed non-atomically."""
    approval = await _request(approval_service)

    decided = await approval_service.decide(
        approval.id,
        actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
        approved=True,
        expected_run_id=RUN_ID,
        expected_operation_id=OPERATION_ID,
    )

    assert decided.status == "approved"
    assert repositories.runs.records[RUN_ID].status is RunStatus.RUNNING
    assert [event.event_type for event in repositories.application_events.records] == [
        "approval_needed",
        "run_resumed",
    ]
    assert len(resumer.calls) == 1
    binding, decisions = resumer.calls[0]
    decision = decisions[_binding().interrupt_id]
    assert binding == _binding()
    assert decision.approval_id == approval.id
    assert decision.approved is True


async def test_rejection_resumes_with_structured_denied_tool_result(
    approval_service: ApprovalService,
    resumer: _CapturingResumer,
) -> None:
    """Would fail if rejection looked successful or could not return to the Agent."""
    request = _approval_request()
    approval = await _request(approval_service, request)
    await approval_service.decide(
        approval.id,
        actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
        approved=False,
        reason="change window closed",
    )

    denied = await approval_service.denied_result(approval.id, request)

    assert denied.status == "denied"
    assert denied.error_code == "approval_rejected"
    assert denied.retryable is False
    assert denied.data["approval_id"] == approval.id
    assert resumer.calls[0][1][_binding().interrupt_id].approved is False


async def test_denied_result_summary_uses_run_locale(
    approval_service: ApprovalService,
    repositories: _MemoryRepositories,
) -> None:
    """Would fail if the rejected summary ignored the persisted run's locale."""
    request = _approval_request()
    approval = await _request(approval_service, request)
    await approval_service.decide(
        approval.id,
        actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
        approved=False,
    )
    repositories.runs.records[RUN_ID] = replace(
        repositories.runs.records[RUN_ID],
        locale="zh-CN",
    )

    denied = await approval_service.denied_result(approval.id, request)

    assert denied.status == "denied"
    assert denied.summary == "该操作已被授权审批人拒绝。"


async def test_expired_approval_fails_closed_without_resume(
    repositories: _MemoryRepositories,
    resumer: _CapturingResumer,
    now: datetime,
) -> None:
    """Would fail if decision-time expiry were advisory or used a naive clock."""
    service = ApprovalService(
        cast(Any, repositories),
        resumer,
        clock=lambda: now + timedelta(minutes=11),
        default_ttl=timedelta(minutes=10),
    )
    approval = await service.request(
        service.prepare(_approval_request(), expires_at=now + timedelta(minutes=10)),
        run_id=RUN_ID,
        operation_id=OPERATION_ID,
        checkpoint=_binding(),
    )

    with pytest.raises(ApprovalExpired):
        await service.decide(
            approval.id,
            actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
            approved=True,
        )

    assert resumer.calls == []
    assert repositories.approvals.records[approval.id].status == "expired"
    assert repositories.runs.records[RUN_ID].status is RunStatus.WAITING


@pytest.mark.parametrize(
    "actor",
    [
        Actor(id="viewer-1", organization_id=ORG_ID, roles=frozenset({"viewer"})),
        Actor(id="operator-1", organization_id=ORG_ID, roles=frozenset({"operator"})),
        Actor(id="operator-2", organization_id=OTHER_ORG_ID, roles=APPROVER_ROLES),
    ],
    ids=["role", "missing-scope-claims", "organization"],
)
async def test_unauthorized_approver_fails_closed(
    approval_service: ApprovalService,
    resumer: _CapturingResumer,
    actor: Actor,
) -> None:
    """Would fail if body identity, viewer access, or cross-organization access could approve."""
    approval = await _request(approval_service)

    with pytest.raises(ApprovalUnauthorized):
        await approval_service.decide(approval.id, actor=actor, approved=True)

    assert resumer.calls == []


@pytest.mark.parametrize(
    "roles",
    [
        frozenset(
            {
                "operator",
                "environment:prod",
                "cluster:cluster-b",
                "namespace:payments",
            }
        ),
        frozenset(
            {
                "operator",
                "environment:prod",
                "cluster:cluster-a",
                "namespace:orders",
            }
        ),
    ],
    ids=["cluster", "namespace"],
)
async def test_approver_scope_claims_fail_closed_outside_target(
    approval_service: ApprovalService,
    resumer: _CapturingResumer,
    roles: frozenset[str],
) -> None:
    """Would fail if a generic same-org role could approve a different target scope."""
    approval = await _request(approval_service)

    with pytest.raises(ApprovalUnauthorized):
        await approval_service.decide(
            approval.id,
            actor=Actor(id="approver-1", organization_id=ORG_ID, roles=roles),
            approved=True,
        )

    assert resumer.calls == []


@pytest.mark.parametrize("second_decision", [True, False], ids=["same", "conflicting"])
async def test_duplicate_decisions_fail_closed_and_never_resume_twice(
    approval_service: ApprovalService,
    resumer: _CapturingResumer,
    second_decision: bool,
) -> None:
    """Would fail if replay could invoke an approved action twice or overwrite a decision."""
    approval = await _request(approval_service)
    actor = Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES)
    await approval_service.decide(approval.id, actor=actor, approved=True)

    with pytest.raises(ApprovalAlreadyDecided):
        await approval_service.decide(approval.id, actor=actor, approved=second_decision)

    assert len(resumer.calls) == 1


@pytest.mark.parametrize(
    ("expected_run_id", "expected_operation_id"),
    [(OTHER_RUN_ID, OPERATION_ID), (RUN_ID, OTHER_OPERATION_ID)],
    ids=["run", "operation"],
)
async def test_wrong_run_or_operation_binding_fails_closed(
    approval_service: ApprovalService,
    resumer: _CapturingResumer,
    expected_run_id: str,
    expected_operation_id: str,
) -> None:
    """Would fail if a caller could attach a decision to another run or operation."""
    approval = await _request(approval_service)

    with pytest.raises(ApprovalBindingMismatch):
        await approval_service.decide(
            approval.id,
            actor=Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES),
            approved=True,
            expected_run_id=expected_run_id,
            expected_operation_id=expected_operation_id,
        )

    assert resumer.calls == []


async def test_concurrent_decision_is_single_shot(
    approval_service: ApprovalService,
    resumer: _CapturingResumer,
) -> None:
    """Would fail if two transactions could both pass the pending-state check."""
    approval = await _request(approval_service)
    actor = Actor(id="approver-1", organization_id=ORG_ID, roles=APPROVER_ROLES)
    resumer.block = True

    first = asyncio.create_task(approval_service.decide(approval.id, actor=actor, approved=True))
    await resumer.entered.wait()
    second = asyncio.create_task(approval_service.decide(approval.id, actor=actor, approved=False))
    await asyncio.sleep(0)
    resumer.release.set()
    results = await asyncio.gather(first, second, return_exceptions=True)

    assert sum(isinstance(result, ApprovalRecord) for result in results) == 1
    assert sum(isinstance(result, ApprovalAlreadyDecided) for result in results) == 1
    assert len(resumer.calls) == 1


async def test_resume_cancellation_fails_closed_without_replaying_the_generation(
    approval_service: ApprovalService,
    repositories: _MemoryRepositories,
    resumer: _CapturingResumer,
) -> None:
    """Would fail if an ambiguous resume could rerun a possibly executed mutation."""
    approval = await _request(approval_service)
    resumer.cancel = True
    actor = Actor(
        id="approver-1",
        organization_id=ORG_ID,
        roles=APPROVER_ROLES,
    )

    with pytest.raises(asyncio.CancelledError):
        await approval_service.decide(
            approval.id,
            actor=actor,
            approved=True,
        )

    assert repositories.approvals.records[approval.id].status == "approved"
    assert repositories.approvals.records[approval.id].resumed_at is None
    assert repositories.runs.records[RUN_ID].status is RunStatus.RUNNING
    assert [event.event_type for event in repositories.application_events.records] == [
        "approval_needed",
        "run_resumed",
    ]
    resumer.cancel = False
    with pytest.raises(ApprovalAlreadyDecided):
        await approval_service.decide(approval.id, actor=actor, approved=True)

    assert repositories.approvals.records[approval.id].resumed_at is None
    assert repositories.approval_generations.records[approval.generation_id].status == "ambiguous"
    assert len(resumer.calls) == 1
