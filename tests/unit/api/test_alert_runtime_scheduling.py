from __future__ import annotations

import asyncio

import pytest

from tianji_ops_agent.agent.runtime import AgentRuntime, RunContext, TextInput
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.sessions.repository import AgentRunRecord, ConversationRecord


class _Runs:
    def __init__(self, run: AgentRunRecord) -> None:
        self._run = run

    async def get(self, run_id: str) -> AgentRunRecord:
        assert run_id == self._run.id
        return self._run


class _Conversations:
    def __init__(self, conversation: ConversationRecord) -> None:
        self._conversation = conversation

    async def get(self, conversation_id: str) -> ConversationRecord:
        assert conversation_id == self._conversation.id
        return self._conversation


class _Repositories:
    def __init__(self, run: AgentRunRecord, conversation: ConversationRecord) -> None:
        self.runs = _Runs(run)
        self.conversations = _Conversations(conversation)
        self.operations = _Operations()

class _Operations:
    async def for_run(self, run_id: str) -> None:
        del run_id


class _Sessions:
    def __init__(self, repositories: _Repositories) -> None:
        self.repositories = repositories
        self.cancelled: list[str] = []

    async def apply_agent_event(self, run_id: str, event: object) -> None:
        del run_id, event

    async def cancel_run(self, run_id: str) -> AgentRunRecord:
        self.cancelled.append(run_id)
        return await self.repositories.runs.get(run_id)


class _Runtime(AgentRuntime):
    def __init__(self) -> None:
        self.context: RunContext | None = None
        self.started = asyncio.Event()

    async def run(self, context: RunContext, input: TextInput):  # type: ignore[no-untyped-def]
        del input
        self.context = context
        self.started.set()
        if False:
            yield None


@pytest.mark.asyncio
async def test_alert_created_run_enters_general_runtime_with_complete_bound_scope() -> None:
    """Would fail if Alertmanager only queued a run or omitted its environment/cluster/namespace claims."""
    conversation = ConversationRecord.new(
        organization_id="org-1",
        title="alert",
        context={
            "scope": {
                "environment": "staging",
                "cluster_ids": ("cluster-a",),
                "namespaces": ("payments",),
            }
        },
    )
    run = AgentRunRecord.new(conversation_id=conversation.id, input_text="Investigate alert")
    runtime = _Runtime()
    services = ChatRouteServices(
        sessions=_Sessions(_Repositories(run, conversation)),  # type: ignore[arg-type]
        runtime=runtime,
        agent_profile="default",
        model_profile="openai-triage",
    )

    await services.start_alert_run(run.id)
    await runtime.started.wait()
    assert runtime.context is not None
    assert runtime.context.actor is not None
    assert runtime.context.actor.roles == frozenset(
        {"operator", "environment:staging", "cluster:cluster-a", "namespace:payments"}
    )
    assert runtime.context.target_scopes[0].cluster == "cluster-a"
    assert runtime.context.target_scopes[0].namespaces == ("payments",)
    await asyncio.sleep(0)
    assert services.active_tasks == {}


@pytest.mark.asyncio
async def test_legacy_alert_without_environment_still_enters_runtime() -> None:
    """Would fail if strict workspace creation validation rejected legacy alert scope."""
    conversation = ConversationRecord.new(
        organization_id="org-1",
        title="legacy alert",
        context={
            "scope": {
                "environment": None,
                "cluster_ids": ("cluster-a",),
                "namespaces": (),
            }
        },
    )
    run = AgentRunRecord.new(conversation_id=conversation.id, input_text="Investigate alert")
    runtime = _Runtime()
    sessions = _Sessions(_Repositories(run, conversation))
    services = ChatRouteServices(
        sessions=sessions,  # type: ignore[arg-type]
        runtime=runtime,
        agent_profile="default",
        model_profile="openai-triage",
    )

    await services.start_alert_run(run.id)
    for _ in range(20):
        if runtime.started.is_set() or not services.active_tasks:
            break
        await asyncio.sleep(0)

    assert runtime.started.is_set()
    assert sessions.cancelled == []
    assert runtime.context is not None
    assert runtime.context.target_scopes[0].environment is None
    assert runtime.context.target_scopes[0].cluster == "cluster-a"


@pytest.mark.asyncio
async def test_alert_scheduling_is_tracked_before_lookup_and_shutdown_cancels_it() -> None:
    """Would fail if shutdown could leave a detached alert task waiting on repository I/O."""
    conversation = ConversationRecord.new(
        organization_id="org-1",
        title="alert",
        context={"scope": {"cluster_ids": ("cluster-a",)}},
    )
    run = AgentRunRecord.new(conversation_id=conversation.id, input_text="Investigate alert")

    class _BlockingRuns(_Runs):
        def __init__(self, record: AgentRunRecord) -> None:
            super().__init__(record)
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.calls = 0

        async def get(self, run_id: str) -> AgentRunRecord:
            self.calls += 1
            if self.calls == 1:
                self.started.set()
                await self.release.wait()
            return await super().get(run_id)

    repositories = _Repositories(run, conversation)
    repositories.runs = _BlockingRuns(run)
    sessions = _Sessions(repositories)
    services = ChatRouteServices(
        sessions=sessions,  # type: ignore[arg-type]
        runtime=_Runtime(),
        agent_profile="default",
        model_profile="openai-triage",
    )

    handoff = asyncio.create_task(services.start_alert_run(run.id))
    await repositories.runs.started.wait()
    assert run.id in services.active_tasks

    await services.shutdown()

    if not handoff.done():
        handoff.cancel()
        with pytest.raises(asyncio.CancelledError):
            await handoff
    else:
        await handoff

    assert services.active_tasks == {}
    assert sessions.cancelled == [run.id]


@pytest.mark.asyncio
async def test_alert_lookup_failure_is_consumed_and_terminally_cancelled() -> None:
    """Would fail if a failed alert handoff became an unhandled task and left a queued run."""
    conversation = ConversationRecord.new(
        organization_id="org-1",
        title="alert",
        context={"scope": {"cluster_ids": ("cluster-a",)}},
    )
    run = AgentRunRecord.new(conversation_id=conversation.id, input_text="Investigate alert")

    class _FailingRuns(_Runs):
        async def get(self, run_id: str) -> AgentRunRecord:
            del run_id
            raise LookupError("run disappeared")

    repositories = _Repositories(run, conversation)
    repositories.runs = _FailingRuns(run)
    sessions = _Sessions(repositories)
    services = ChatRouteServices(
        sessions=sessions,  # type: ignore[arg-type]
        runtime=_Runtime(),
        agent_profile="default",
        model_profile="openai-triage",
    )

    await services.start_alert_run(run.id)
    for _ in range(20):
        if not services.active_tasks:
            break
        await asyncio.sleep(0)

    assert services.active_tasks == {}
    assert sessions.cancelled == [run.id]
