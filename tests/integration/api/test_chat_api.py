from __future__ import annotations

import asyncio
import sys
import types
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.agent.events import (
    AgentEvent,
    BudgetConsumption,
    MessageDelta,
    RunFinished,
    RunStarted,
)
from tianji_ops_agent.agent.model_gateway import ModelProfile
from tianji_ops_agent.agent.runtime import AgentRuntime, RunContext, TextInput
from tianji_ops_agent.api.app import RuntimeComposition, create_app
from tianji_ops_agent.api.dependencies import JwtActorResolver, get_actor
from tianji_ops_agent.api.routes_admin import AdminRouteServices
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.approvals.service import ApprovalService
from tianji_ops_agent.config import Settings
from tianji_ops_agent.domain.models import Actor
from tianji_ops_agent.domain.states import OperationSnapshot, OperationStatus
from tianji_ops_agent.executor.protocol import ExecutorHello
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ConversationRecord,
    OperationRecord,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.skills.service import SkillService
from tianji_ops_agent.storage.repositories import (
    ClusterRecord,
    EnvironmentRecord,
    OrganizationRecord,
    _uuid,
)

NOW = datetime.now(UTC)
JWT_KEY = "test-secret-with-at-least-32-bytes-long"
ORG_UUID = "00000000-0000-0000-0000-0000000000a1"
UNKNOWN_ORG_UUID = "11111111-1111-4111-8111-111111111111"


class _ConversationRepository:
    def __init__(self) -> None:
        self.records: dict[str, ConversationRecord] = {}

    async def add(self, conversation: ConversationRecord) -> None:
        self.records[conversation.id] = conversation

    async def get(self, conversation_id: str) -> ConversationRecord:
        return self.records[conversation_id]

    async def get_for_update(self, conversation_id: str) -> ConversationRecord:
        return await self.get(conversation_id)

    async def update_status(self, conversation_id: str, status: object) -> ConversationRecord:
        current = self.records[conversation_id]
        updated = current.with_status(status)  # type: ignore[arg-type]
        self.records[conversation_id] = updated
        return updated


class _RunRepository:
    def __init__(self) -> None:
        self.records: dict[str, AgentRunRecord] = {}

    async def add(self, run: AgentRunRecord) -> None:
        self.records[run.id] = run

    async def get(self, run_id: str) -> AgentRunRecord:
        return self.records[run_id]

    async def get_for_update(self, run_id: str) -> AgentRunRecord:
        return await self.get(run_id)

    async def update_snapshot(self, run_id: str, snapshot: object) -> AgentRunRecord:
        current = self.records[run_id]
        updated = current.with_snapshot(snapshot)  # type: ignore[arg-type]
        self.records[run_id] = updated
        return updated

    async def has_active_for_conversation(
        self, conversation_id: str, *, excluding_run_id: str | None = None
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

    async def add(self, operation: OperationRecord) -> None:
        self.records[operation.id] = operation

    async def get(self, operation_id: str) -> OperationRecord:
        return self.records[operation_id]

    async def update(self, operation: OperationRecord) -> None:
        self.records[operation.id] = operation

    async def for_run(self, run_id: str) -> OperationRecord | None:
        return next((record for record in self.records.values() if record.run_id == run_id), None)


class _EventRepository:
    def __init__(self) -> None:
        self.records: list[ApplicationEventRecord] = []

    async def append(self, event: ApplicationEventRecord) -> ApplicationEventRecord:
        stored = event.with_position(len(self.records) + 1)
        self.records.append(stored)
        return stored

    async def for_aggregate(self, aggregate_id: str) -> tuple[ApplicationEventRecord, ...]:
        return tuple(record for record in self.records if record.aggregate_id == aggregate_id)


class _ClusterRepository:
    def __init__(self, records: tuple[ClusterRecord, ...] = ()) -> None:
        self.records = records

    async def list_for_organization(self, organization_id: str) -> tuple[ClusterRecord, ...]:
        return tuple(record for record in self.records if record.organization_id == organization_id)


class _EnvironmentRepository:
    def __init__(self, records: tuple[EnvironmentRecord, ...] = ()) -> None:
        self.records = records

    async def list_for_organization(
        self, organization_id: str
    ) -> tuple[EnvironmentRecord, ...]:
        return tuple(record for record in self.records if record.organization_id == organization_id)


class _InstalledSkills:
    async def list_for_organization(self, organization_id: str) -> tuple[object, ...]:
        del organization_id
        return ()


class _SkillAssignments:
    async def for_profile(
        self, organization_id: str, agent_profile: str
    ) -> tuple[object, ...]:
        del organization_id, agent_profile
        return ()


class _OrganizationRepository:
    def __init__(self, organization_ids: tuple[str, ...] = ()) -> None:
        self.records = {
            organization_id: OrganizationRecord.new(
                slug=f"org-{organization_id}",
                name="Test Organization",
                organization_id=organization_id,
            )
            for organization_id in organization_ids
        }

    async def get(self, organization_id: str) -> OrganizationRecord:
        try:
            return self.records[organization_id]
        except KeyError as exc:
            raise KeyError(f"unknown organization: {organization_id}") from exc


class _Repositories:
    def __init__(
        self,
        clusters: tuple[ClusterRecord, ...] = (),
        environments: tuple[EnvironmentRecord, ...] = (),
    ) -> None:
        self.organizations = _OrganizationRepository(("org-1", "org-2", ORG_UUID))
        self.conversations = _ConversationRepository()
        self.runs = _RunRepository()
        self.operations = _OperationRepository()
        self.application_events = _EventRepository()
        self.clusters = _ClusterRepository(clusters)
        self.environments = _EnvironmentRepository(environments)
        self.installed_skills = _InstalledSkills()
        self.skill_assignments = _SkillAssignments()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_Repositories]:
        yield self


class _Database:
    def __init__(self) -> None:
        self.opened = False
        self.closed = False
        self.migrations_path: Path | None = None

    async def open(self) -> None:
        self.opened = True

    async def close(self) -> None:
        self.closed = True

    async def apply_migrations(self, migrations_path: Path) -> None:
        self.migrations_path = migrations_path


class _Resumer:
    async def resume(self, binding: object, decisions: object) -> None:
        del binding, decisions


class _RuntimeCompositionFactory:
    def __init__(self, runtime: AgentRuntime) -> None:
        self.runtime = runtime
        self.closed = False

    async def build(
        self,
        *,
        settings: Settings,
        database: object,
        repositories: object,
        model_profiles: object,
        skill_registry: SkillRegistry,
    ) -> RuntimeComposition:
        del settings, database, model_profiles, skill_registry

        async def close() -> None:
            self.closed = True

        return RuntimeComposition(
            runtime=self.runtime,
            approvals=ApprovalService(cast(object, repositories), _Resumer()),
            close=close,
        )


class _ChatRuntime(AgentRuntime):
    def __init__(self, *, hold_open: bool = False) -> None:
        self.started = asyncio.Event()
        self.hold_open = hold_open
        self.contexts: list[RunContext] = []

    async def run(self, context: RunContext, input: TextInput) -> AsyncIterator[AgentEvent]:
        self.contexts.append(context)
        self.started.set()
        yield RunStarted(run_id=context.run_id)
        if self.hold_open:
            await asyncio.Event().wait()
        yield MessageDelta(text=f"reply: {input.text}")
        yield RunFinished(
            outcome="responded",
            consumed_budget=BudgetConsumption(
                model_turns=1,
                tool_calls=0,
                concurrent_tool_calls=0,
                elapsed_seconds=0,
                estimated_model_cost=0,
            ),
        )


def _actor(*, org_id: str = "org-1", roles: frozenset[str] | None = None) -> Actor:
    return Actor(
        id="operator-1",
        organization_id=org_id,
        roles=roles
        or frozenset(
            {"operator", "environment:prod", "cluster:cluster-a", "namespace:payments"}
        ),
    )


def _services(
    repositories: _Repositories,
    runtime: AgentRuntime,
) -> ChatRouteServices:
    return ChatRouteServices(
        sessions=SessionService(cast(object, repositories)),
        runtime=runtime,
        agent_profile="default",
        model_profile="test-model",
    )


def _app(
    repositories: _Repositories,
    runtime: AgentRuntime,
    *,
    actor: Actor | None = None,
    resolver: JwtActorResolver | None = None,
    admin_services: AdminRouteServices | None = None,
):
    app = create_app(
        Settings(database_url="postgresql://unused"),
        chat_services=_services(repositories, runtime),
        admin_services=admin_services,
        actor_resolver=resolver,
    )
    if actor is not None:
        app.dependency_overrides[get_actor] = lambda: actor
    return app


def test_default_factory_binds_production_services_and_closes_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Would fail if the documented Uvicorn factory started with unavailable API services."""
    profiles_path = tmp_path / "models.json"
    profiles_path.write_text(
        '{"profiles":[{"id":"test-model","provider":"test","model":"test-chat",'
        '"generation":{},"credential_env_var":"TEST_API_KEY"}]}',
        encoding="utf-8",
    )
    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    database = _Database()
    factory = _RuntimeCompositionFactory(_ChatRuntime())
    module = types.ModuleType("task13_runtime_factory")
    module.factory = factory  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(
        "tianji_ops_agent.api.app.PostgresDatabase.from_dsn",
        lambda dsn: database,
    )
    settings = Settings(
        database_url="postgresql://configured",
        model_profiles_path=profiles_path,
        skills_root=skills_root,
        runtime_composition_factory="task13_runtime_factory:factory",
        jwt_signing_key=JWT_KEY,
        jwt_issuer="https://issuer.example",
        jwt_audience="tianji-agent",
        jwt_algorithms=("HS256",),
        default_model_profile="test-model",
    )

    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert isinstance(app.state.chat_route_services, ChatRouteServices)
        assert isinstance(app.state.admin_route_services, AdminRouteServices)
        assert app.state.approval_route_services.approvals is not None
        assert isinstance(app.state.actor_resolver, JwtActorResolver)

    assert database.opened is True
    assert database.migrations_path == Path("migrations")
    assert database.closed is True
    assert factory.closed is True


@pytest.mark.asyncio
async def test_conversation_and_plain_chat_create_run_without_operation() -> None:
    """Would fail if a chat message eagerly created an Operation before a tool call."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    app = _app(repositories, runtime, actor=_actor())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        conversation_response = await client.post(
            "/v1/conversations",
            json={
                "scope": {
                    "environment": "prod",
                    "cluster_ids": ["cluster-a"],
                    "namespaces": ["payments"],
                }
            },
        )
        conversation = conversation_response.json()
        run_response = await client.post(
            f"/v1/conversations/{conversation['id']}/messages",
            json={"text": "hello"},
        )
        run = run_response.json()
        await runtime.started.wait()
        for _ in range(20):
            if (await repositories.runs.get(run["id"])).status.value == "finished":
                break
            await asyncio.sleep(0)

    assert conversation_response.status_code == 201
    assert run_response.status_code == 202
    assert run["conversation_id"] == conversation["id"]
    assert await repositories.operations.for_run(run["id"]) is None


@pytest.mark.asyncio
async def test_conversation_scope_rejects_cluster_outside_actor_claims() -> None:
    """Would fail if a same-organization bearer could select an unauthorized cluster."""
    repositories = _Repositories()
    app = _app(repositories, _ChatRuntime(), actor=_actor())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/v1/conversations",
            json={
                "scope": {
                    "environment": "prod",
                    "cluster_ids": ["cluster-b"],
                    "namespaces": ["payments"],
                }
            },
        )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


@pytest.mark.parametrize(
    "scope",
    (
        {"cluster_ids": ["cluster-a"], "namespaces": []},
        {"environment": "prod", "cluster_ids": [], "namespaces": []},
    ),
)
@pytest.mark.asyncio
async def test_conversation_requires_environment_and_cluster(
    scope: dict[str, object],
) -> None:
    """Would fail if the workspace could create an ambiguous unscoped conversation."""
    repositories = _Repositories()
    app = _app(repositories, _ChatRuntime(), actor=_actor())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/v1/conversations", json={"scope": scope})

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_legacy_unscoped_conversation_remains_usable() -> None:
    """Would fail if stricter creation validation also rejected persisted legacy scope."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    conversation = ConversationRecord.new(
        organization_id="org-1",
        title="Legacy conversation",
        context={"scope": {}},
    )
    await repositories.conversations.add(conversation)
    app = _app(
        repositories,
        runtime,
        actor=_actor(roles=frozenset({"operator"})),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            f"/v1/conversations/{conversation.id}/messages",
            json={"text": "continue legacy investigation"},
        )
        assert response.status_code == 202
        await runtime.started.wait()

    assert [scope.model_dump(mode="json") for scope in runtime.contexts[0].target_scopes] == [
        {
            "organization_id": "org-1",
            "environment": None,
            "cluster": None,
            "namespaces": [],
        }
    ]


@pytest.mark.asyncio
async def test_workspace_target_catalog_filters_exact_actor_claims() -> None:
    """Would fail if the workspace leaked unauthorized target names or cluster metadata."""
    production = EnvironmentRecord.new(
        organization_id="org-1",
        name="prod",
        environment_id="00000000-0000-0000-0000-000000000011",
    )
    staging = EnvironmentRecord.new(
        organization_id="org-1",
        name="staging",
        environment_id="00000000-0000-0000-0000-000000000012",
    )
    repositories = _Repositories(
        environments=(production, staging),
        clusters=(
            ClusterRecord.new(
                organization_id="org-1",
                environment_id=production.id,
                external_id="cluster-a",
                name="Primary",
                metadata={"authorization": "Bearer cluster-secret"},
                cluster_id="00000000-0000-0000-0000-000000000021",
            ),
            ClusterRecord.new(
                organization_id="org-1",
                environment_id=staging.id,
                external_id="cluster-b",
                name="Staging",
                cluster_id="00000000-0000-0000-0000-000000000022",
            ),
        ),
    )
    app = _app(
        repositories,
        _ChatRuntime(),
        actor=_actor(
            roles=frozenset(
                {
                    "operator",
                    "environment:prod",
                    "environment:",
                    "cluster:cluster-a",
                    "cluster:",
                    "namespace:payments",
                    "namespace:",
                }
            )
        ),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/v1/workspace/targets")

    assert response.status_code == 200
    assert response.json() == {
        "environments": [{"name": "prod"}],
        "clusters": [
            {
                "external_id": "cluster-a",
                "name": "Primary",
                "environment": "prod",
            }
        ],
        "namespaces": ["payments"],
        "allow_custom_environment": False,
        "allow_custom_namespaces": False,
    }


@pytest.mark.parametrize(
    "roles",
    (
        frozenset({"admin"}),
        frozenset({"viewer", "environment:*", "cluster:*", "namespace:*"}),
    ),
)
@pytest.mark.asyncio
async def test_workspace_target_catalog_allows_wildcard_or_admin_targets(
    roles: frozenset[str],
) -> None:
    """Would fail if broad authorized actors could not select configured targets."""
    production = EnvironmentRecord.new(
        organization_id="org-1",
        name="prod",
        environment_id="00000000-0000-0000-0000-000000000031",
    )
    staging = EnvironmentRecord.new(
        organization_id="org-1",
        name="staging",
        environment_id="00000000-0000-0000-0000-000000000032",
    )
    repositories = _Repositories(
        environments=(staging, production),
        clusters=(
            ClusterRecord.new(
                organization_id="org-1",
                environment_id=staging.id,
                external_id="cluster-b",
                name="Staging",
                cluster_id="00000000-0000-0000-0000-000000000041",
            ),
            ClusterRecord.new(
                organization_id="org-1",
                environment_id=production.id,
                external_id="cluster-a",
                name="Primary",
                cluster_id="00000000-0000-0000-0000-000000000042",
            ),
        ),
    )
    app = _app(repositories, _ChatRuntime(), actor=_actor(roles=roles))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/v1/workspace/targets")

    assert response.status_code == 200
    assert response.json() == {
        "environments": [{"name": "prod"}, {"name": "staging"}],
        "clusters": [
            {
                "external_id": "cluster-a",
                "name": "Primary",
                "environment": "prod",
            },
            {
                "external_id": "cluster-b",
                "name": "Staging",
                "environment": "staging",
            },
        ],
        "namespaces": [],
        "allow_custom_environment": True,
        "allow_custom_namespaces": True,
    }


@pytest.mark.asyncio
async def test_persisted_scope_is_revalidated_for_message_stream_and_cancel() -> None:
    """Would fail if same-org UUID knowledge bypassed current target-scope claims."""
    repositories = _Repositories()
    runtime = _ChatRuntime(hold_open=True)
    owner_app = _app(repositories, runtime, actor=_actor())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="http://testserver"
    ) as client:
        conversation = (
            await client.post(
                "/v1/conversations",
                json={
                    "scope": {
                        "environment": "prod",
                        "cluster_ids": ["cluster-a"],
                        "namespaces": ["payments"],
                    }
                },
            )
        ).json()
        run = (
            await client.post(
                f"/v1/conversations/{conversation['id']}/messages",
                json={"text": "inspect"},
            )
        ).json()
        await runtime.started.wait()

    insufficient = _actor(roles=frozenset({"operator"}))
    insufficient_app = _app(repositories, runtime, actor=insufficient)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=insufficient_app), base_url="http://testserver"
    ) as client:
        message = await client.post(
            f"/v1/conversations/{conversation['id']}/messages",
            json={"text": "unauthorized"},
        )
        stream = await client.get(f"/v1/runs/{run['id']}/events")
        cancel = await client.post(f"/v1/runs/{run['id']}/cancel")

    outsider_app = _app(repositories, runtime, actor=_actor(org_id="org-2"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=outsider_app), base_url="http://testserver"
    ) as client:
        outsider_message = await client.post(
            f"/v1/conversations/{conversation['id']}/messages",
            json={"text": "cross tenant"},
        )
        outsider_cancel = await client.post(f"/v1/runs/{run['id']}/cancel")
        missing_message = await client.post(
            "/v1/conversations/missing/messages",
            json={"text": "missing"},
        )
        missing_cancel = await client.post("/v1/runs/missing/cancel")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="http://testserver"
    ) as client:
        await client.post(f"/v1/runs/{run['id']}/cancel")

    assert message.status_code == 403
    assert stream.status_code == 403
    assert cancel.status_code == 403
    assert outsider_message.status_code == 403
    assert outsider_cancel.status_code == 403
    assert missing_message.status_code == 404
    assert missing_cancel.status_code == 404


@pytest.mark.asyncio
async def test_message_binds_authenticated_actor_and_target_scope_to_runtime() -> None:
    """Would fail if governed tool adapters could not inherit request identity and scope."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    actor = _actor()
    app = _app(repositories, runtime, actor=actor)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        conversation = (
            await client.post(
                "/v1/conversations",
                json={
                    "scope": {
                        "environment": "prod",
                        "cluster_ids": ["cluster-a"],
                        "namespaces": ["payments"],
                    }
                },
            )
        ).json()
        await client.post(
            f"/v1/conversations/{conversation['id']}/messages",
            json={"text": "inspect payments"},
        )
        await runtime.started.wait()

    context = runtime.contexts[0]
    assert context.actor == actor
    assert [scope.model_dump(mode="json") for scope in context.target_scopes] == [
        {
            "organization_id": "org-1",
            "environment": "prod",
            "cluster": "cluster-a",
            "namespaces": ["payments"],
        }
    ]


@pytest.mark.asyncio
async def test_message_preserves_two_authorized_clusters_in_runtime_context() -> None:
    """Would fail if the API collapsed a multi-cluster conversation to one target."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    actor = _actor(
        roles=frozenset(
            {
                "operator",
                "environment:prod",
                "cluster:cluster-a",
                "cluster:cluster-b",
                "namespace:payments",
            }
        )
    )
    app = _app(repositories, runtime, actor=actor)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        conversation = (
            await client.post(
                "/v1/conversations",
                json={
                    "scope": {
                        "environment": "prod",
                        "cluster_ids": ["cluster-a", "cluster-b"],
                        "namespaces": ["payments"],
                    }
                },
            )
        ).json()
        await client.post(
            f"/v1/conversations/{conversation['id']}/messages",
            json={"text": "compare both clusters"},
        )
        await runtime.started.wait()

    assert [scope.cluster for scope in runtime.contexts[0].target_scopes] == [
        "cluster-a",
        "cluster-b",
    ]


@pytest.mark.asyncio
async def test_jwt_bearer_validates_claims_and_preserves_explicit_scope_roles() -> None:
    """Would fail if JWT validation skipped audience/issuer or discarded target-scope claims."""
    repositories = _Repositories()
    resolver = JwtActorResolver(
        key=JWT_KEY,
        issuer="https://issuer.example",
        audience="tianji-agent",
        algorithms=("HS256",),
    )
    app = _app(repositories, _ChatRuntime(), resolver=resolver)
    token = jwt.encode(
        {
            "iss": "https://issuer.example",
            "aud": "tianji-agent",
            "exp": NOW + timedelta(minutes=5),
            "sub": "operator-1",
            "org_id": ORG_UUID,
            "roles": [
                "operator",
                "environment:prod",
                "cluster:cluster-a",
                "namespace:payments",
            ],
        },
        JWT_KEY,
        algorithm="HS256",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        authorized = await client.post(
            "/v1/conversations",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "scope": {
                    "environment": "prod",
                    "cluster_ids": ["cluster-a"],
                    "namespaces": ["payments"],
                }
            },
        )
        missing = await client.post(
            "/v1/conversations", json={"scope": {"cluster_ids": []}}
        )

    assert authorized.status_code == 201
    assert authorized.json()["scope"]["cluster_ids"] == ["cluster-a"]
    assert missing.status_code == 401


@pytest.mark.parametrize(
    ("claim_update", "removed_claim", "signing_key"),
    [
        ({"iss": "https://wrong.example"}, None, JWT_KEY),
        ({"aud": "wrong-audience"}, None, JWT_KEY),
        ({"exp": NOW - timedelta(seconds=1)}, None, JWT_KEY),
        ({}, "sub", JWT_KEY),
        ({}, "org_id", JWT_KEY),
        ({}, "roles", JWT_KEY),
        ({"roles": "admin"}, None, JWT_KEY),
        ({}, None, "different-signing-key-with-32-bytes"),
    ],
)
@pytest.mark.asyncio
async def test_jwt_bearer_rejects_invalid_identity_claims(
    claim_update: dict[str, object],
    removed_claim: str | None,
    signing_key: str,
) -> None:
    """Would fail if any required JWT trust or identity check were skipped."""
    repositories = _Repositories()
    resolver = JwtActorResolver(
        key=JWT_KEY,
        issuer="https://issuer.example",
        audience="tianji-agent",
        algorithms=("HS256",),
    )
    app = _app(repositories, _ChatRuntime(), resolver=resolver)
    claims: dict[str, object] = {
        "iss": "https://issuer.example",
        "aud": "tianji-agent",
        "exp": NOW + timedelta(minutes=5),
        "sub": "operator-1",
        "org_id": ORG_UUID,
        "roles": ["operator"],
    }
    claims.update(claim_update)
    if removed_claim is not None:
        claims.pop(removed_claim)
    token = jwt.encode(claims, signing_key, algorithm="HS256")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
            response = await client.post(
                "/v1/conversations",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "scope": {
                        "environment": "prod",
                        "cluster_ids": ["cluster-a"],
                        "namespaces": ["payments"],
                    }
                },
            )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_conversation_creation_rejects_non_uuid_org_id_claim() -> None:
    """A signed token whose org_id is not a UUID must be rejected (401), never 500."""
    repositories = _Repositories()
    resolver = JwtActorResolver(
        key=JWT_KEY,
        issuer="https://issuer.example",
        audience="tianji-agent",
        algorithms=("HS256",),
    )
    app = _app(repositories, _ChatRuntime(), resolver=resolver)
    token = jwt.encode(
        {
            "iss": "https://issuer.example",
            "aud": "tianji-agent",
            "exp": NOW + timedelta(minutes=5),
            "sub": "operator-1",
            "org_id": "pilot-org",
            "roles": ["admin"],
        },
        JWT_KEY,
        algorithm="HS256",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/v1/conversations",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "scope": {
                    "environment": "prod",
                    "cluster_ids": ["cluster-a"],
                    "namespaces": ["payments"],
                }
            },
        )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_conversation_creation_rejects_unknown_organization() -> None:
    """A well-formed UUID org that does not exist must 400, not 500 on the FK constraint."""
    repositories = _Repositories()
    resolver = JwtActorResolver(
        key=JWT_KEY,
        issuer="https://issuer.example",
        audience="tianji-agent",
        algorithms=("HS256",),
    )
    app = _app(repositories, _ChatRuntime(), resolver=resolver)
    token = jwt.encode(
        {
            "iss": "https://issuer.example",
            "aud": "tianji-agent",
            "exp": NOW + timedelta(minutes=5),
            "sub": "operator-1",
            "org_id": UNKNOWN_ORG_UUID,
            "roles": ["admin"],
        },
        JWT_KEY,
        algorithm="HS256",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/v1/conversations",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "scope": {
                    "environment": "prod",
                    "cluster_ids": ["cluster-a"],
                    "namespaces": ["payments"],
                }
            },
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Organization not found"


@pytest.mark.asyncio
async def test_cancel_marks_run_cancelled_and_stops_runtime_task() -> None:
    """Would fail if cancellation changed only the HTTP response or left the agent running."""
    repositories = _Repositories()
    runtime = _ChatRuntime(hold_open=True)
    app = _app(repositories, runtime, actor=_actor())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        conversation = (
            await client.post(
                "/v1/conversations",
                json={
                    "scope": {
                        "environment": "prod",
                        "cluster_ids": ["cluster-a"],
                        "namespaces": ["payments"],
                    }
                },
            )
        ).json()
        run = (
            await client.post(
                f"/v1/conversations/{conversation['id']}/messages",
                json={"text": "wait"},
            )
        ).json()
        await runtime.started.wait()
        response = await client.post(f"/v1/runs/{run['id']}/cancel")

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert (await repositories.runs.get(run["id"])).status.value == "cancelled"


@pytest.mark.asyncio
async def test_admin_catalogs_require_admin_and_return_read_only_metadata(tmp_path: Path) -> None:
    """Would fail if an operator could enumerate admin catalogs or model secrets leaked."""
    org_id = "org-1"
    repositories = _Repositories(
        (
            ClusterRecord.new(
                organization_id=org_id,
                external_id="cluster-a",
                name="Primary",
                metadata={
                    "region": "us-east-1",
                    "authorization": "Bearer cluster-secret",
                    "api_key": "secret-key",
                },
                cluster_id="00000000-0000-0000-0000-000000000001",
            ),
        )
    )
    skill_root = tmp_path / "skills"
    skill = skill_root / "workload-health"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: workload-health\ndescription: Inspect workload health.\n---\n",
        encoding="utf-8",
    )
    admin_services = AdminRouteServices(
        repositories=cast(object, repositories),
        model_profiles={
            "test-model": ModelProfile(
                id="test-model",
                provider="test",
                model="test-chat",
                generation={"temperature": 0},
                credential_env_var="TEST_API_KEY",
            )
        },
        skill_registry=SkillRegistry(skill_root),
        skill_service=SkillService(data_root=tmp_path / "data", repositories=cast(object, repositories)),
    )

    operator_app = _app(
        repositories, _ChatRuntime(), actor=_actor(), admin_services=admin_services
    )
    admin_app = _app(
        repositories,
        _ChatRuntime(),
        actor=_actor(roles=frozenset({"admin"})),
        admin_services=admin_services,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=operator_app), base_url="http://testserver"
    ) as client:
        forbidden = await client.get("/v1/admin/models")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_app), base_url="http://testserver"
    ) as client:
        models = await client.get("/v1/admin/models")
        clusters = await client.get("/v1/admin/clusters")
        skills = await client.get("/v1/admin/skills")

    assert forbidden.status_code == 403
    assert models.json() == [
        {"id": "test-model", "provider": "test", "model": "test-chat"}
    ]
    assert "credential_env_var" not in models.text
    assert clusters.json()[0]["name"] == "Primary"
    assert "metadata" not in clusters.json()[0]
    assert "cluster-secret" not in clusters.text
    assert "secret-key" not in clusters.text
    assert skills.json() == {
        "profile": "default",
        "reference": [{"name": "workload-health", "description": "Inspect workload health."}],
        "installed": [],
    }


@pytest.mark.asyncio
async def test_admin_executor_connections_are_authorized_and_never_expose_credentials(
    tmp_path: Path,
) -> None:
    """Would fail if executor health leaked bearer material or operational task state."""
    token = "cluster-a-secret-token"
    gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token(
                "org-1", "cluster-a", token, "executor-cluster-a"
            ),
        )
    )

    class _Transport:
        async def send(self, request: object) -> object:
            del request
            raise AssertionError("the admin endpoint must not dispatch executor work")

    connection = gateway.connect(
        ExecutorHello(
            protocol_version="1",
            organization_id="org-1",
            cluster_id="cluster-a",
            executor_id="executor-cluster-a",
            started_at=NOW,
            capabilities=("resource_query",),
        ),
        bearer_token=token,
        transport=_Transport(),  # type: ignore[arg-type]
    )
    repositories = _Repositories()
    skill_root = tmp_path / "skills"
    skill_root.mkdir()
    services = AdminRouteServices(
        repositories=cast(object, repositories),
        model_profiles={},
        skill_registry=SkillRegistry(skill_root),
        cluster_gateway=gateway,
    )
    operator_app = _app(repositories, _ChatRuntime(), actor=_actor(), admin_services=services)
    admin_app = _app(
        repositories,
        _ChatRuntime(),
        actor=_actor(roles=frozenset({"admin"})),
        admin_services=services,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=operator_app), base_url="http://testserver"
    ) as client:
        forbidden = await client.get("/v1/admin/executors")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_app), base_url="http://testserver"
    ) as client:
        connected = await client.get("/v1/admin/executors")
    gateway.disconnect(connection)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_app), base_url="http://testserver"
    ) as client:
        disconnected = await client.get("/v1/admin/executors")

    assert forbidden.status_code == 403
    assert connected.json()[0].keys() == {
        "cluster_id",
        "executor_id",
        "connected",
        "connected_at",
        "last_heartbeat_at",
    }
    assert connected.json()[0]["connected"] is True
    assert disconnected.json()[0]["connected"] is False
    assert token not in connected.text
    assert "active_call_ids" not in connected.text


@pytest.mark.asyncio
async def test_operation_lookup_enforces_scope_and_handles_missing_ids() -> None:
    """Would fail if Operation reads skipped ownership/scope or leaked missing records as 500s."""
    repositories = _Repositories()
    runtime = _ChatRuntime()
    owner = _actor()
    owner_app = _app(repositories, runtime, actor=owner)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=owner_app), base_url="http://testserver"
    ) as client:
        conversation = (
            await client.post(
                "/v1/conversations",
                json={
                    "scope": {
                        "environment": "prod",
                        "cluster_ids": ["cluster-a"],
                        "namespaces": ["payments"],
                    }
                },
            )
        ).json()
        run = (
            await client.post(
                f"/v1/conversations/{conversation['id']}/messages",
                json={"text": "inspect"},
            )
        ).json()
        await runtime.started.wait()
        operation = OperationRecord.new(
            run_id=run["id"],
            snapshot=OperationSnapshot(
                tool_name="resource_query",
                status=OperationStatus.INVESTIGATING,
            ),
        )
        await repositories.operations.add(operation)
        allowed = await client.get(f"/v1/operations/{operation.id}")
        missing_operation = await client.get("/v1/operations/missing")
        missing_run = await client.get("/v1/runs/missing/events")
        await asyncio.sleep(0)

    insufficient_app = _app(
        repositories,
        runtime,
        actor=_actor(roles=frozenset({"operator"})),
    )
    outsider_app = _app(repositories, runtime, actor=_actor(org_id="org-2"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=insufficient_app), base_url="http://testserver"
    ) as client:
        insufficient = await client.get(f"/v1/operations/{operation.id}")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=outsider_app), base_url="http://testserver"
    ) as client:
        outsider = await client.get(f"/v1/operations/{operation.id}")

    assert allowed.status_code == 200
    assert allowed.json()["id"] == operation.id
    assert missing_operation.status_code == 404
    assert missing_run.status_code == 404
    assert insufficient.status_code == 403
    assert outsider.status_code == 403


@pytest.mark.asyncio
async def test_malformed_production_uuid_ids_are_safe_not_found_responses() -> None:
    """Would fail if PostgreSQL UUID parsing escaped the API boundary as a 500."""
    assert _uuid("00000000-0000-0000-0000-000000000001").version is None
    with pytest.raises(ValueError):
        _uuid("malformed-id")

    repositories = _Repositories()
    app = _app(repositories, _ChatRuntime(), actor=_actor())

    async def malformed_conversation(_conversation_id: str) -> ConversationRecord:
        raise ValueError("invalid input syntax for type uuid")

    async def malformed_run(_run_id: str) -> AgentRunRecord:
        raise ValueError("invalid input syntax for type uuid")

    async def malformed_operation(_operation_id: str) -> OperationRecord:
        raise ValueError("invalid input syntax for type uuid")

    repositories.conversations.get = malformed_conversation  # type: ignore[method-assign]
    repositories.runs.get = malformed_run  # type: ignore[method-assign]
    repositories.operations.get = malformed_operation  # type: ignore[method-assign]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        malformed_message = await client.post(
            "/v1/conversations/malformed-id/messages", json={"text": "hello"}
        )
        malformed_stream = await client.get("/v1/runs/malformed-id/events")
        malformed_cancel = await client.post("/v1/runs/malformed-id/cancel")
        malformed_operation_response = await client.get("/v1/operations/malformed-id")

    assert malformed_message.status_code == 404
    assert malformed_stream.status_code == 404
    assert malformed_cancel.status_code == 404
    assert malformed_operation_response.status_code == 404
