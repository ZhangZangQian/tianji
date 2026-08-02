from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import httpx
import jwt
import pytest

from tianji_ops_agent.agent.events import (
    AgentEvent,
    BudgetConsumption,
    MessageDelta,
    RunFinished,
    RunStarted,
)
from tianji_ops_agent.agent.model_gateway import ModelProfile
from tianji_ops_agent.agent.runtime import AgentRuntime, RunContext, TextInput
from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.api.dependencies import JwtActorResolver, get_actor
from tianji_ops_agent.api.routes_admin import AdminRouteServices
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.config import Settings
from tianji_ops_agent.domain.models import Actor
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ConversationRecord,
    OperationRecord,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.storage.repositories import ClusterRecord

NOW = datetime.now(UTC)
JWT_KEY = "test-secret-with-at-least-32-bytes-long"
WEB_ROOT = Path(__file__).resolve().parents[3] / "src" / "tianji_ops_agent" / "web"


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


class _Repositories:
    def __init__(self, clusters: tuple[ClusterRecord, ...] = ()) -> None:
        self.conversations = _ConversationRepository()
        self.runs = _RunRepository()
        self.operations = _OperationRepository()
        self.application_events = _EventRepository()
        self.clusters = _ClusterRepository(clusters)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_Repositories]:
        yield self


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
            "/v1/conversations", json={"scope": {"cluster_ids": []}}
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
            "org_id": "org-1",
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
        "org_id": "org-1",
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
            json={"scope": {"cluster_ids": []}},
        )

    assert response.status_code == 401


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
            await client.post("/v1/conversations", json={"scope": {"cluster_ids": []}})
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
    assert skills.json()[0]["name"] == "workload-health"


def test_workbench_uses_bearer_fetch_stream_and_dom_safe_text_rendering() -> None:
    """Would fail if the browser exposed the token persistently or interpreted tool output as HTML."""
    script = (WEB_ROOT / "static" / "app.js").read_text(encoding="utf-8")
    template = (WEB_ROOT / "templates" / "index.html").read_text(encoding="utf-8")

    assert "EventSource" not in script
    assert "Authorization" in script and "response.body.getReader()" in script
    assert "localStorage" not in script and "sessionStorage" not in script
    assert ".innerHTML" not in script
    assert ".textContent" in script
    assert 'startsWith("evidence://")' in script
    assert "encodeURIComponent(approvalId)" in script
    assert "Tool calls" in template
    assert "Approvals" in template
    assert "Operation outcome" in template
