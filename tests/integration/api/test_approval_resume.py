from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypedDict, cast
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from starlette.requests import Request
from starlette.responses import Response

from tianji_ops_agent.agent.checkpoint import create_async_postgres_checkpointer
from tianji_ops_agent.agent.events import RunStarted, ToolCallProposed
from tianji_ops_agent.agent.middleware import (
    ApprovalMiddleware,
    DeepAgentCheckpointResumer,
    current_approval_grant,
)
from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.api.routes_approvals import (
    ApprovalRouteServices,
    approval_decision,
)
from tianji_ops_agent.approvals.service import (
    ApprovalAlreadyDecided,
    ApprovalDecision,
    ApprovalInterruption,
    ApprovalPrincipal,
    ApprovalService,
    ApprovalUnauthorized,
    CheckpointBinding,
)
from tianji_ops_agent.config import Settings
from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    PolicyAction,
    PolicyDecision,
    RiskLevel,
    Scope,
    ToolCall,
    ToolResult,
)
from tianji_ops_agent.sessions.repository import ConversationRecord
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import ApprovalRecord, PostgresRepositories

DATABASE_URL = os.environ.get(
    "TIANJI_AGENT_TEST_DATABASE_URL",
    "postgresql://tianji@localhost:55432/tianji_ops_agent",
)
PROJECT_ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 8, 2, 12, 0, tzinfo=UTC)
APPROVER_ROLES = frozenset(
    {"operator", "environment:prod", "cluster:cluster-a", "namespace:payments"}
)


@pytest.fixture(scope="module")
async def database() -> AsyncIterator[PostgresDatabase]:
    database = PostgresDatabase.from_dsn(DATABASE_URL, min_size=4, max_size=8)
    try:
        await database.open()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL integration database is unavailable: {exc}")
    await database.apply_migrations(PROJECT_ROOT / "migrations")
    yield database
    await database.close()


@pytest.fixture
def repositories(database: PostgresDatabase) -> PostgresRepositories:
    return PostgresRepositories(database)


class _Resumer:
    def __init__(self) -> None:
        self.calls: list[tuple[CheckpointBinding, dict[str, ApprovalDecision]]] = []

    async def resume(
        self,
        binding: CheckpointBinding,
        decisions: Mapping[str, ApprovalDecision],
    ) -> Sequence[ApprovalInterruption] | None:
        self.calls.append((binding, dict(decisions)))
        return None


class _ActorResolver:
    def __init__(self, actor: Actor | ApprovalPrincipal | None) -> None:
        self.actor = actor

    async def resolve(self, request: Request) -> ApprovalPrincipal | None:
        del request
        if self.actor is None or isinstance(self.actor, ApprovalPrincipal):
            return self.actor
        return ApprovalPrincipal.from_actor(self.actor)


def _approval_request(organization_id: str) -> ApprovalRequest:
    call = ToolCall(
        id=f"call-{uuid4().hex}",
        name="resource_change",
        arguments={
            "phase": "apply",
            "operation": "delete",
            "kind": "Deployment",
            "namespace": "payments",
            "name": "api",
            "idempotency_key": f"operation-{uuid4().hex}",
        },
        actor=Actor(
            id="operator-1",
            organization_id=organization_id,
            roles=APPROVER_ROLES,
        ),
        scope=Scope(
            organization_id=organization_id,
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
            rule_id="default.require_approval_medium",
            reason="production mutation requires approval",
        ),
    )


async def _paused_approval(
    repositories: PostgresRepositories,
    resumer: _Resumer,
    *,
    expires_at: datetime = NOW + timedelta(minutes=10),
) -> tuple[str, str, str, ApprovalRecord]:
    organization = await repositories.organizations.create(
        slug=f"approval-{uuid4().hex}", name="Approval API Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="delete deployment api",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-operation",
            tool_name="resource_change",
            arguments={"operation": "delete", "name": "api"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    service = ApprovalService(
        repositories,
        resumer,
        clock=lambda: NOW,
        default_ttl=timedelta(minutes=10),
    )
    approval = await service.request(
        service.prepare(_approval_request(organization.id), expires_at=expires_at),
        run_id=run.id,
        operation_id=operation.id,
        checkpoint=CheckpointBinding(
            thread_id=run.id,
            checkpoint_namespace="operations",
            interrupt_id=f"interrupt-{uuid4().hex}",
        ),
    )
    return organization.id, run.id, operation.id, approval


def _client(services: ApprovalRouteServices) -> httpx.AsyncClient:
    app = create_app(
        Settings(database_url=DATABASE_URL),
        repositories=cast(Any, services.approvals.repositories),
        approval_services=services,
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


async def test_restart_uses_persisted_exact_checkpoint_binding(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if a restarted service trusted approval ID without thread/interrupt binding."""
    before_restart = _Resumer()
    organization_id, run_id, operation_id, approval = await _paused_approval(
        repositories, before_restart
    )
    after_restart = _Resumer()
    restarted = ApprovalService(
        PostgresRepositories(cast(Any, repositories)._database),
        after_restart,
        clock=lambda: NOW,
    )
    actor = Actor(
        id="approver-1",
        organization_id=organization_id,
        roles=APPROVER_ROLES,
    )
    services = ApprovalRouteServices(
        approvals=restarted,
        actor_resolver=_ActorResolver(actor),
    )

    async with _client(services) as client:
        response = await client.post(
            f"/v1/approvals/{approval.id}/decision",
            json={"approved": True},
        )

    assert response.status_code == 200
    assert response.json() == {"id": approval.id, "status": "approved"}
    assert before_restart.calls == []
    assert len(after_restart.calls) == 1
    binding, decisions = after_restart.calls[0]
    decision = decisions[cast(str, approval.interrupt_id)]
    assert binding.thread_id == run_id
    assert binding.interrupt_id == approval.interrupt_id
    assert decision.approval_id == approval.id
    stored_run = await repositories.runs.get(run_id)
    events = await repositories.application_events.for_aggregate(run_id)
    assert stored_run.status.value == "running"
    assert [event.event_type for event in events][-2:] == [
        "approval_needed",
        "run_resumed",
    ]
    assert approval.operation_id == operation_id


async def test_concurrent_checkpoint_request_replay_returns_one_approval(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if concurrent replay raced between checkpoint lookup and insert."""
    organization = await repositories.organizations.create(
        slug=f"request-race-{uuid4().hex}", name="Approval Request Race Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="pause one governed action",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-request-race",
            tool_name="resource_change",
            arguments={"operation": "delete"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    service = ApprovalService(repositories, _Resumer(), clock=lambda: NOW)
    prepared = service.prepare(_approval_request(organization.id))
    checkpoint = CheckpointBinding(
        thread_id=run.id,
        checkpoint_namespace="",
        interrupt_id=f"interrupt-{uuid4().hex}",
    )

    results = await asyncio.gather(
        *(
            service.request(
                prepared,
                run_id=run.id,
                operation_id=operation.id,
                checkpoint=checkpoint,
            )
            for _ in range(8)
        ),
        return_exceptions=True,
    )

    assert all(isinstance(result, ApprovalRecord) for result in results)
    assert len({cast(ApprovalRecord, result).id for result in results}) == 1
    events = await repositories.application_events.for_aggregate(run.id)
    assert [event.event_type for event in events][-1:] == ["approval_needed"]


async def test_multiple_interrupts_keep_run_waiting_until_last_decision(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if one parallel approval resumed the run while another stayed pending."""
    organization = await repositories.organizations.create(
        slug=f"multi-approval-{uuid4().hex}", name="Multiple Approval Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="pause two governed actions",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-multi-approval",
            tool_name="resource_change",
            arguments={"operation": "delete"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    resumer = _Resumer()
    service = ApprovalService(repositories, resumer, clock=lambda: NOW)
    approvals = [
        await service.request(
            service.prepare(_approval_request(organization.id)),
            run_id=run.id,
            operation_id=operation.id,
            checkpoint=CheckpointBinding(
                thread_id=run.id,
                checkpoint_namespace="",
                interrupt_id=f"interrupt-{uuid4().hex}",
            ),
        )
        for _ in range(2)
    ]
    actor = Actor(
        id="approver-1",
        organization_id=organization.id,
        roles=APPROVER_ROLES,
    )

    await service.decide(approvals[0].id, actor=actor, approved=True)
    after_first = await repositories.runs.get(run.id)
    await service.decide(approvals[1].id, actor=actor, approved=False)
    after_second = await repositories.runs.get(run.id)

    assert after_first.status.value == "waiting"
    assert after_second.status.value == "running"
    assert len(resumer.calls) == 1
    assert set(resumer.calls[0][1]) == {
        cast(str, approvals[0].interrupt_id),
        cast(str, approvals[1].interrupt_id),
    }
    events = await repositories.application_events.for_aggregate(run.id)
    assert [
        event.event_type
        for event in events
        if event.event_type in {"approval_needed", "run_resumed"}
    ] == ["approval_needed", "approval_needed", "run_resumed"]


async def test_parallel_interrupt_generation_resumes_once_with_every_decision(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if one parallel branch resumed before the whole batch was decided."""
    organization = await repositories.organizations.create(
        slug=f"resume-batch-{uuid4().hex}", name="Resume Batch Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="decide one parallel interrupt batch",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-resume-batch",
            tool_name="resource_change",
            arguments={"operation": "delete"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    resumer = _Resumer()
    service = ApprovalService(repositories, resumer, clock=lambda: NOW)
    approvals = [
        await service.request(
            service.prepare(_approval_request(organization.id)),
            run_id=run.id,
            operation_id=operation.id,
            checkpoint=CheckpointBinding(
                thread_id=run.id,
                checkpoint_namespace="",
                interrupt_id=f"interrupt-batch-{index}",
            ),
        )
        for index in range(2)
    ]
    actor = Actor(
        id="approver-1",
        organization_id=organization.id,
        roles=APPROVER_ROLES,
    )

    await service.decide(approvals[0].id, actor=actor, approved=True)
    assert resumer.calls == []

    await service.decide(approvals[1].id, actor=actor, approved=False)

    assert len(resumer.calls) == 1
    _, decisions = resumer.calls[0]
    assert isinstance(decisions, dict)
    assert set(decisions) == {"interrupt-batch-0", "interrupt-batch-1"}
    assert decisions["interrupt-batch-0"].approved is True
    assert decisions["interrupt-batch-1"].approved is False


async def test_concurrent_parallel_decisions_resume_run_after_last_pending_approval(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if decisions on different rows both observed the other as pending."""

    class _BlockingResumer(_Resumer):
        def __init__(self) -> None:
            super().__init__()
            self.entered = asyncio.Event()
            self.release = asyncio.Event()
            self.active = 0
            self.max_active = 0

        async def resume(
            self,
            binding: CheckpointBinding,
            decisions: Mapping[str, ApprovalDecision],
        ) -> Sequence[ApprovalInterruption] | None:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await super().resume(binding, decisions)
                self.entered.set()
                await self.release.wait()
            finally:
                self.active -= 1
            return None

    organization = await repositories.organizations.create(
        slug=f"decision-race-{uuid4().hex}", name="Approval Decision Race Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="decide two governed actions concurrently",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-decision-race",
            tool_name="resource_change",
            arguments={"operation": "delete"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    resumer = _BlockingResumer()
    service = ApprovalService(repositories, resumer, clock=lambda: NOW)
    approvals = [
        await service.request(
            service.prepare(_approval_request(organization.id)),
            run_id=run.id,
            operation_id=operation.id,
            checkpoint=CheckpointBinding(
                thread_id=run.id,
                checkpoint_namespace="",
                interrupt_id=f"interrupt-{uuid4().hex}",
            ),
        )
        for _ in range(2)
    ]
    actor = Actor(
        id="approver-1",
        organization_id=organization.id,
        roles=APPROVER_ROLES,
    )

    first = asyncio.create_task(service.decide(approvals[0].id, actor=actor, approved=True))
    second = asyncio.create_task(service.decide(approvals[1].id, actor=actor, approved=False))
    await resumer.entered.wait()
    resumer.release.set()
    await asyncio.gather(first, second)

    stored_run = await repositories.runs.get(run.id)
    assert stored_run.status.value == "running"
    assert resumer.max_active == 1
    assert len(resumer.calls) == 1
    assert set(resumer.calls[0][1]) == {
        cast(str, approvals[0].interrupt_id),
        cast(str, approvals[1].interrupt_id),
    }
    events = await repositories.application_events.for_aggregate(run.id)
    assert [event.event_type for event in events].count("run_resumed") == 1


async def test_final_batch_resume_does_not_exhaust_two_connection_pool() -> None:
    """Would deadlock if the one final batch resume exhausted the shared DB pool."""

    class _BlockingResumer(_Resumer):
        def __init__(self) -> None:
            super().__init__()
            self.first_entered = asyncio.Event()
            self.release_first = asyncio.Event()

        async def resume(
            self,
            binding: CheckpointBinding,
            decisions: Mapping[str, ApprovalDecision],
        ) -> Sequence[ApprovalInterruption] | None:
            await super().resume(binding, decisions)
            if len(self.calls) == 1:
                self.first_entered.set()
                await self.release_first.wait()
            return None

    database = PostgresDatabase.from_dsn(DATABASE_URL, min_size=2, max_size=2)
    await database.open()
    try:
        repositories = PostgresRepositories(database)
        organization = await repositories.organizations.create(
            slug=f"resume-pool-{uuid4().hex}", name="Resume Pool Organization"
        )
        conversation = ConversationRecord.new(organization_id=organization.id)
        await repositories.conversations.add(conversation)
        sessions = SessionService(repositories)
        run = await sessions.create_run(
            conversation_id=conversation.id,
            input_text="resume two approvals with a constrained pool",
        )
        await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
        await sessions.apply_agent_event(
            run.id,
            ToolCallProposed(
                call_id="call-resume-pool",
                tool_name="resource_change",
                arguments={"operation": "delete"},
            ),
        )
        operation = await repositories.operations.for_run(run.id)
        assert operation is not None
        resumer = _BlockingResumer()
        service = ApprovalService(repositories, resumer, clock=lambda: NOW)
        approvals = [
            await service.request(
                service.prepare(_approval_request(organization.id)),
                run_id=run.id,
                operation_id=operation.id,
                checkpoint=CheckpointBinding(
                    thread_id=run.id,
                    checkpoint_namespace="",
                    interrupt_id=f"interrupt-{uuid4().hex}",
                ),
            )
            for _ in range(2)
        ]
        actor = Actor(
            id="approver-1",
            organization_id=organization.id,
            roles=APPROVER_ROLES,
        )

        await service.decide(approvals[0].id, actor=actor, approved=True)
        assert resumer.calls == []
        final = asyncio.create_task(service.decide(approvals[1].id, actor=actor, approved=True))
        await resumer.first_entered.wait()
        for _ in range(20):
            if database.pool.get_stats().get("pool_available") == 0:
                break
            await asyncio.sleep(0.01)
        resumer.release_first.set()

        await asyncio.wait_for(final, timeout=1.0)
        assert len(resumer.calls) == 1
    finally:
        await database.close()


async def test_distinct_resume_lock_holders_do_not_exhaust_two_connection_pool() -> None:
    """Would deadlock if successful advisory-lock holders used shared pool slots."""

    class _BlockingResumer(_Resumer):
        def __init__(self) -> None:
            super().__init__()
            self.both_entered = asyncio.Event()
            self.release = asyncio.Event()

        async def resume(
            self,
            binding: CheckpointBinding,
            decisions: Mapping[str, ApprovalDecision],
        ) -> Sequence[ApprovalInterruption] | None:
            await super().resume(binding, decisions)
            if len(self.calls) == 2:
                self.both_entered.set()
            await self.release.wait()
            return None

    database = PostgresDatabase.from_dsn(DATABASE_URL, min_size=2, max_size=2)
    await database.open()
    try:
        repositories = PostgresRepositories(database)
        organization = await repositories.organizations.create(
            slug=f"resume-distinct-pool-{uuid4().hex}",
            name="Distinct Resume Pool Organization",
        )
        sessions = SessionService(repositories)
        resumer = _BlockingResumer()
        service = ApprovalService(repositories, resumer, clock=lambda: NOW)
        approvals: list[ApprovalRecord] = []
        for index in range(2):
            conversation = ConversationRecord.new(organization_id=organization.id)
            await repositories.conversations.add(conversation)
            run = await sessions.create_run(
                conversation_id=conversation.id,
                input_text=f"resume constrained run {index}",
            )
            await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
            await sessions.apply_agent_event(
                run.id,
                ToolCallProposed(
                    call_id=f"call-distinct-resume-pool-{index}",
                    tool_name="resource_change",
                    arguments={"operation": "delete"},
                ),
            )
            operation = await repositories.operations.for_run(run.id)
            assert operation is not None
            approvals.append(
                await service.request(
                    service.prepare(_approval_request(organization.id)),
                    run_id=run.id,
                    operation_id=operation.id,
                    checkpoint=CheckpointBinding(
                        thread_id=run.id,
                        checkpoint_namespace="",
                        interrupt_id=f"interrupt-{uuid4().hex}",
                    ),
                )
            )
        actor = Actor(
            id="approver-1",
            organization_id=organization.id,
            roles=APPROVER_ROLES,
        )
        decisions = [
            asyncio.create_task(service.decide(approval.id, actor=actor, approved=True))
            for approval in approvals
        ]

        await asyncio.wait_for(resumer.both_entered.wait(), timeout=1.0)
        resumer.release.set()

        await asyncio.wait_for(asyncio.gather(*decisions), timeout=1.0)
        assert len(resumer.calls) == 2
    finally:
        await database.close()


async def test_resume_lock_connections_are_bounded_under_same_run_contention() -> None:
    """Would fail if every advisory-lock waiter opened an unpooled DB session."""
    application_name = f"tianji-lock-{uuid4().hex}"
    separator = "&" if "?" in DATABASE_URL else "?"
    database = PostgresDatabase.from_dsn(
        f"{DATABASE_URL}{separator}application_name={application_name}",
        min_size=2,
        max_size=2,
    )
    await database.open()
    release = asyncio.Event()
    holder_entered = asyncio.Event()

    async def _hold_lock(repositories: PostgresRepositories) -> None:
        async with repositories.resume_lock("contended-run"):
            holder_entered.set()
            await release.wait()

    async def _wait_for_lock(repositories: PostgresRepositories) -> None:
        async with repositories.resume_lock("contended-run"):
            return

    tasks: list[asyncio.Task[None]] = []
    try:
        repositories = PostgresRepositories(database)
        holder = asyncio.create_task(_hold_lock(repositories))
        tasks.append(holder)
        await holder_entered.wait()
        tasks.extend(asyncio.create_task(_wait_for_lock(repositories)) for _ in range(5))

        connection_count = 0
        for _ in range(50):
            rows = await database.fetch_all(
                "SELECT count(*) AS count FROM pg_stat_activity WHERE application_name = %s",
                (application_name,),
            )
            connection_count = int(rows[0]["count"])
            if connection_count >= 4:
                break
            await asyncio.sleep(0.01)

        assert connection_count <= 4
    finally:
        release.set()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await database.close()


async def test_checkpoint_lookup_prefers_current_pending_generation_over_newer_terminal_row(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if created_at ordering selected an older consumed interrupt generation."""
    resumer = _Resumer()
    _, _, _, pending = await _paused_approval(repositories, resumer)
    terminal = replace(
        pending,
        id=str(uuid4()),
        generation_id=str(uuid4()),
        generation_status="completed",
        status="approved",
        execution_key=f"approval-execution-{uuid4()}",
        decision_payload={"actor_id": "approver-1", "approved": True, "reason": None},
        resumed_at=datetime(2099, 1, 1, tzinfo=UTC),
        created_at=datetime(2099, 1, 1, tzinfo=UTC),
        updated_at=datetime(2099, 1, 1, tzinfo=UTC),
    )
    await repositories.approvals.add(terminal)

    selected = await repositories.approvals.find_by_checkpoint_binding(
        cast(str, pending.checkpoint_thread_id),
        pending.checkpoint_namespace,
        cast(str, pending.interrupt_id),
    )

    assert selected is not None
    assert selected.id == pending.id
    assert selected.status == "pending"


async def test_body_actor_cannot_override_authenticated_viewer(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if request JSON rather than the injected auth resolver authorized approval."""
    resumer = _Resumer()
    organization_id, _, _, approval = await _paused_approval(repositories, resumer)
    service = ApprovalService(repositories, resumer, clock=lambda: NOW)
    services = ApprovalRouteServices(
        approvals=service,
        actor_resolver=_ActorResolver(
            Actor(
                id="viewer-1",
                organization_id=organization_id,
                roles=frozenset({"viewer"}),
            )
        ),
    )

    async with _client(services) as client:
        response = await client.post(
            f"/v1/approvals/{approval.id}/decision",
            json={
                "approved": True,
                "actor": {
                    "id": "forged-admin",
                    "organization_id": organization_id,
                    "roles": ["admin"],
                },
            },
        )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}
    assert resumer.calls == []


async def test_rejection_and_duplicate_decisions_are_structured_and_single_shot(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if rejection did not resume or duplicate replay resumed twice."""
    resumer = _Resumer()
    organization_id, _, _, approval = await _paused_approval(repositories, resumer)
    actor = Actor(
        id="approver-1",
        organization_id=organization_id,
        roles=APPROVER_ROLES,
    )
    service = ApprovalService(repositories, resumer, clock=lambda: NOW)
    services = ApprovalRouteServices(
        approvals=service,
        actor_resolver=_ActorResolver(actor),
    )

    async with _client(services) as client:
        rejected = await client.post(
            f"/v1/approvals/{approval.id}/decision",
            json={"approved": False, "reason": "change window closed"},
        )
        duplicate_same = await client.post(
            f"/v1/approvals/{approval.id}/decision",
            json={"approved": False},
        )
        duplicate_conflict = await client.post(
            f"/v1/approvals/{approval.id}/decision",
            json={"approved": True},
        )

    assert rejected.status_code == 200
    assert rejected.json() == {"id": approval.id, "status": "rejected"}
    assert duplicate_same.status_code == 409
    assert duplicate_conflict.status_code == 409
    assert len(resumer.calls) == 1
    assert resumer.calls[0][1][cast(str, approval.interrupt_id)].approved is False


async def test_expired_approval_returns_conflict_without_resume(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if API approval ignored the immutable decision deadline."""
    resumer = _Resumer()
    organization_id, _, _, approval = await _paused_approval(
        repositories,
        resumer,
        expires_at=NOW + timedelta(minutes=1),
    )
    expired_service = ApprovalService(
        repositories,
        resumer,
        clock=lambda: NOW + timedelta(minutes=2),
    )
    services = ApprovalRouteServices(
        approvals=expired_service,
        actor_resolver=_ActorResolver(
            Actor(
                id="approver-1",
                organization_id=organization_id,
                roles=APPROVER_ROLES,
            )
        ),
    )

    async with _client(services) as client:
        response = await client.post(
            f"/v1/approvals/{approval.id}/decision",
            json={"approved": True},
        )

    assert response.status_code == 409
    assert response.json() == {"detail": "Approval expired"}
    assert resumer.calls == []


def _request(body: bytes, app: FastAPI) -> Request:
    sent = False

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/v1/approvals/approval-1/decision",
            "raw_path": b"/v1/approvals/approval-1/decision",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
            "app": app,
        },
        receive,
    )


class _ExpectedErrorService:
    @property
    def repositories(self) -> object:
        return object()

    async def decide(self, *args: object, **kwargs: object) -> ApprovalRecord:
        del args, kwargs
        raise ApprovalUnauthorized("expected")


class _CancelledService(_ExpectedErrorService):
    async def decide(self, *args: object, **kwargs: object) -> ApprovalRecord:
        del args, kwargs
        raise asyncio.CancelledError


async def test_expected_error_response_does_not_raise_with_body_secret() -> None:
    """Would fail if expected approval errors retained request-body secrets in tracebacks."""
    marker = "approval-reason-secret-marker"
    app = FastAPI()
    app.state.approval_route_services = ApprovalRouteServices(
        approvals=cast(Any, _ExpectedErrorService()),
        actor_resolver=_ActorResolver(
            Actor(id="viewer-1", organization_id="org-1", roles=frozenset({"viewer"}))
        ),
    )
    response = await approval_decision(
        "approval-1",
        _request(
            json.dumps({"approved": True, "reason": marker}).encode(),
            app,
        ),
    )

    assert isinstance(response, Response)
    assert response.status_code == 403
    assert marker not in bytes(response.body).decode()


async def test_route_propagates_cancellation() -> None:
    """Would fail if request cancellation were converted into approval success or a generic 500."""
    app = FastAPI()
    app.state.approval_route_services = ApprovalRouteServices(
        approvals=cast(Any, _CancelledService()),
        actor_resolver=_ActorResolver(
            Actor(id="operator-1", organization_id="org-1", roles=APPROVER_ROLES)
        ),
    )

    with pytest.raises(asyncio.CancelledError):
        await approval_decision(
            "approval-1",
            _request(b'{"approved":true}', app),
        )


async def test_official_postgres_checkpoint_resumes_after_recompile_without_double_execution(
    database: PostgresDatabase,
    repositories: PostgresRepositories,
) -> None:
    """Would fail if restart lost the interrupt or duplicate approval executed twice."""

    class _State(TypedDict):
        executions: int

    async def governed_action(state: _State) -> dict[str, object]:
        decision = interrupt({"type": "approval", "tool_name": "resource_change"})
        executions = state.get("executions", 0)
        return {
            "executions": executions + (1 if decision.get("approved") is True else 0),
        }

    def compile_graph() -> Any:
        builder = StateGraph(_State)
        builder.add_node("governed_action", governed_action)
        builder.add_edge(START, "governed_action")
        builder.add_edge("governed_action", END)
        saver = create_async_postgres_checkpointer(database.pool)
        return builder.compile(checkpointer=saver)

    organization = await repositories.organizations.create(
        slug=f"checkpoint-{uuid4().hex}", name="Checkpoint Approval Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="execute one governed action",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-checkpoint",
            tool_name="resource_change",
            arguments={"operation": "delete"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    initial_graph = compile_graph()
    config = {"configurable": {"thread_id": run.id}}
    interrupted = await initial_graph.ainvoke({"executions": 0}, config=config)
    interrupts = interrupted["__interrupt__"]
    assert len(interrupts) == 1
    interrupt_id = interrupts[0].id

    restarted_graph = compile_graph()
    resumer = DeepAgentCheckpointResumer(lambda _: restarted_graph)
    approvals = ApprovalService(repositories, resumer, clock=lambda: NOW)
    approval = await approvals.request(
        approvals.prepare(_approval_request(organization.id)),
        run_id=run.id,
        operation_id=operation.id,
        checkpoint=CheckpointBinding(
            thread_id=run.id,
            checkpoint_namespace="",
            interrupt_id=interrupt_id,
        ),
    )
    actor = Actor(
        id="approver-1",
        organization_id=organization.id,
        roles=APPROVER_ROLES,
    )

    await approvals.decide(approval.id, actor=actor, approved=True)
    state = await restarted_graph.aget_state(config)
    assert state.values["executions"] == 1
    assert state.interrupts == ()

    with pytest.raises(ApprovalAlreadyDecided):
        await approvals.decide(approval.id, actor=actor, approved=True)
    replayed = await restarted_graph.aget_state(config)
    assert replayed.values["executions"] == 1


async def test_official_postgres_checkpoint_serializes_parallel_approval_decisions(
    database: PostgresDatabase,
    repositories: PostgresRepositories,
) -> None:
    """Would fail if separate decisions resumed one checkpoint thread concurrently."""

    class _ParallelState(TypedDict):
        left: int
        right: int

    async def left_action(state: _ParallelState) -> dict[str, object]:
        del state
        decision = interrupt({"slot": "left"})
        return {"left": int(decision.get("approved") is True)}

    async def right_action(state: _ParallelState) -> dict[str, object]:
        del state
        decision = interrupt({"slot": "right"})
        return {"right": int(decision.get("approved") is True)}

    def compile_graph() -> Any:
        builder = StateGraph(_ParallelState)
        builder.add_node("left", left_action)
        builder.add_node("right", right_action)
        builder.add_edge(START, "left")
        builder.add_edge(START, "right")
        builder.add_edge("left", END)
        builder.add_edge("right", END)
        return builder.compile(checkpointer=create_async_postgres_checkpointer(database.pool))

    organization = await repositories.organizations.create(
        slug=f"parallel-checkpoint-{uuid4().hex}", name="Parallel Checkpoint Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="execute two governed actions",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-parallel-checkpoint",
            tool_name="resource_change",
            arguments={"operation": "delete"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    config = {"configurable": {"thread_id": run.id}}
    initial = await compile_graph().ainvoke({"left": 0, "right": 0}, config=config)
    interrupts = initial["__interrupt__"]
    assert len(interrupts) == 2

    restarted_graph = compile_graph()
    service = ApprovalService(
        repositories,
        DeepAgentCheckpointResumer(lambda _: restarted_graph),
        clock=lambda: NOW,
    )
    approvals = [
        await service.request(
            service.prepare(_approval_request(organization.id)),
            run_id=run.id,
            operation_id=operation.id,
            checkpoint=CheckpointBinding(
                thread_id=run.id,
                checkpoint_namespace="",
                interrupt_id=item.id,
            ),
        )
        for item in interrupts
    ]
    actor = Actor(
        id="approver-1",
        organization_id=organization.id,
        roles=APPROVER_ROLES,
    )

    await asyncio.gather(
        *(service.decide(item.id, actor=actor, approved=True) for item in approvals)
    )

    state = await restarted_graph.aget_state(config)
    assert state.values["left"] == 1
    assert state.values["right"] == 1
    assert state.interrupts == ()
    stored = [await repositories.approvals.get(item.id) for item in approvals]
    assert all(item.resumed_at is not None for item in stored)


async def test_postgres_resume_exposes_durable_decision_to_approval_middleware(
    database: PostgresDatabase,
    repositories: PostgresRepositories,
) -> None:
    """Would fail if middleware resumed before the durable decision was visible."""

    class _State(TypedDict):
        executions: int

    organization = await repositories.organizations.create(
        slug=f"middleware-{uuid4().hex}", name="Middleware Approval Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="execute one governed middleware action",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-middleware",
            tool_name="resource_change",
            arguments={"operation": "delete"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    approval_request = _approval_request(organization.id)
    config = {"configurable": {"thread_id": run.id}}

    def compile_graph(approvals: ApprovalService) -> Any:
        middleware = ApprovalMiddleware(
            approvals,
            run_id=run.id,
            operation_id=operation.id,
        )

        async def governed_action(state: _State) -> dict[str, object]:
            async def handler(request: ToolCallRequest) -> ToolMessage:
                del request
                if current_approval_grant() is None:
                    return ToolMessage(
                        content=approval_request.model_dump_json(),
                        name=approval_request.call.name,
                        tool_call_id=approval_request.call.id,
                    )
                return ToolMessage(
                    content=ToolResult.succeeded(summary="executed").model_dump_json(),
                    name=approval_request.call.name,
                    tool_call_id=approval_request.call.id,
                )

            result = await middleware.awrap_tool_call(
                ToolCallRequest(
                    tool_call={
                        "id": approval_request.call.id,
                        "name": approval_request.call.name,
                        "args": dict(approval_request.call.arguments),
                        "type": "tool_call",
                    },
                    tool=None,
                    state={},
                    runtime=cast(
                        Any,
                        SimpleNamespace(config=config),
                    ),
                ),
                handler,
            )
            completed = (
                isinstance(result, ToolMessage)
                and isinstance(result.content, str)
                and ToolResult.model_validate_json(result.content).status == "success"
            )
            return {"executions": state.get("executions", 0) + int(completed)}

        builder = StateGraph(_State)
        builder.add_node("governed_action", governed_action)
        builder.add_edge(START, "governed_action")
        builder.add_edge("governed_action", END)
        return builder.compile(checkpointer=create_async_postgres_checkpointer(database.pool))

    initial_approvals = ApprovalService(repositories, _Resumer(), clock=lambda: NOW)
    initial_graph = compile_graph(initial_approvals)
    interrupted = await initial_graph.ainvoke({"executions": 0}, config=config)
    interrupts = interrupted["__interrupt__"]
    assert len(interrupts) == 1

    restarted_graph: Any = None
    resumer = DeepAgentCheckpointResumer(lambda _: restarted_graph)
    restarted_approvals = ApprovalService(repositories, resumer, clock=lambda: NOW)
    restarted_graph = compile_graph(restarted_approvals)
    approval = await restarted_approvals.request(
        restarted_approvals.prepare(approval_request),
        run_id=run.id,
        operation_id=operation.id,
        checkpoint=CheckpointBinding(
            thread_id=run.id,
            checkpoint_namespace="",
            interrupt_id=interrupts[0].id,
        ),
    )

    await restarted_approvals.decide(
        approval.id,
        actor=Actor(
            id="approver-1",
            organization_id=organization.id,
            roles=APPROVER_ROLES,
        ),
        approved=True,
    )

    state = await restarted_graph.aget_state(config)
    assert state.values["executions"] == 1
    assert state.interrupts == ()


async def test_changed_call_during_resume_persists_fresh_checkpoint_approval(
    database: PostgresDatabase,
    repositories: PostgresRepositories,
) -> None:
    """Would fail if the resumer discarded a fresh interrupt from changed call context."""

    class _State(TypedDict):
        attempts: int

    organization = await repositories.organizations.create(
        slug=f"changed-resume-{uuid4().hex}", name="Changed Resume Organization"
    )
    conversation = ConversationRecord.new(organization_id=organization.id)
    await repositories.conversations.add(conversation)
    sessions = SessionService(repositories)
    run = await sessions.create_run(
        conversation_id=conversation.id,
        input_text="change the target while approval is paused",
    )
    await sessions.apply_agent_event(run.id, RunStarted(run_id=run.id))
    await sessions.apply_agent_event(
        run.id,
        ToolCallProposed(
            call_id="call-changed-resume",
            tool_name="resource_change",
            arguments={"operation": "delete"},
        ),
    )
    operation = await repositories.operations.for_run(run.id)
    assert operation is not None
    original = _approval_request(organization.id)
    changed = original.model_copy(
        update={
            "call": original.call.model_copy(
                update={
                    "arguments": {
                        **dict(original.call.arguments),
                        "name": "api-v2",
                    }
                }
            )
        }
    )
    config = {"configurable": {"thread_id": run.id}}

    def compile_graph(approvals: ApprovalService) -> Any:
        middleware = ApprovalMiddleware(
            approvals,
            run_id=run.id,
            operation_id=operation.id,
        )

        async def governed_action(state: _State) -> dict[str, object]:
            async def handler(request: ToolCallRequest) -> ToolMessage:
                del request
                pending = changed if current_approval_grant() is not None else original
                return ToolMessage(
                    content=pending.model_dump_json(),
                    name=pending.call.name,
                    tool_call_id=pending.call.id,
                )

            await middleware.awrap_tool_call(
                ToolCallRequest(
                    tool_call={
                        "id": original.call.id,
                        "name": original.call.name,
                        "args": dict(original.call.arguments),
                        "type": "tool_call",
                    },
                    tool=None,
                    state={},
                    runtime=cast(Any, SimpleNamespace(config=config)),
                ),
                handler,
            )
            return {"attempts": state.get("attempts", 0) + 1}

        builder = StateGraph(_State)
        builder.add_node("governed_action", governed_action)
        builder.add_edge(START, "governed_action")
        builder.add_edge("governed_action", END)
        return builder.compile(checkpointer=create_async_postgres_checkpointer(database.pool))

    initial_service = ApprovalService(repositories, _Resumer(), clock=lambda: NOW)
    initial_graph = compile_graph(initial_service)
    first_pause = await initial_graph.ainvoke({"attempts": 0}, config=config)
    first_interrupt = first_pause["__interrupt__"][0]

    restarted_graph: Any = None
    resumer = DeepAgentCheckpointResumer(lambda _: restarted_graph)
    restarted_service = ApprovalService(repositories, resumer, clock=lambda: NOW)
    restarted_graph = compile_graph(restarted_service)
    first_approval = await restarted_service.request(
        restarted_service.prepare(original),
        run_id=run.id,
        operation_id=operation.id,
        checkpoint=CheckpointBinding(
            thread_id=run.id,
            checkpoint_namespace="",
            interrupt_id=first_interrupt.id,
        ),
    )

    await restarted_service.decide(
        first_approval.id,
        actor=Actor(
            id="approver-1",
            organization_id=organization.id,
            roles=APPROVER_ROLES,
        ),
        approved=True,
    )

    state = await restarted_graph.aget_state(config)
    assert len(state.interrupts) == 1
    next_interrupt = state.interrupts[0]
    # LangGraph reuses the interrupt ID for another interrupt at the same call site.
    assert next_interrupt.id == first_interrupt.id
    next_approval = await repositories.approvals.find_by_checkpoint_binding(
        run.id,
        first_approval.checkpoint_namespace,
        next_interrupt.id,
    )
    assert next_approval is not None
    assert next_approval.status == "pending"
    assert next_approval.request_hash != first_approval.request_hash
    stored_run = await repositories.runs.get(run.id)
    assert stored_run.status.value == "waiting"
