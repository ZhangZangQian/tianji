from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from tianji_ops_agent.agent.contracts import RunContext, TextInput
from tianji_ops_agent.agent.events import AgentEvent
from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.api.dependencies import JwtActorResolver
from tianji_ops_agent.api.routes_admin import AdminRouteServices
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.config import Settings
from tianji_ops_agent.sessions.repository import (
    AgentRunRecord,
    ApplicationEventRecord,
    ConversationRecord,
    OperationRecord,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.skills.service import SkillService

JWT_KEY = "test-secret-with-at-least-32-bytes-long"
ORG_UUID = "00000000-0000-0000-0000-0000000000a1"


class _WebhookCredentials:
    async def find_by_token_id(self, token_id: str) -> None:
        del token_id


class _MissingRepository:
    async def get(self, key: str) -> object:
        raise KeyError(key)

    async def get_for_update(self, key: str) -> object:
        raise KeyError(key)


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


class _OrganizationRepository:
    def __init__(self, organization_ids: tuple[str, ...] = (ORG_UUID,)) -> None:
        self.organization_ids = organization_ids

    async def get(self, organization_id: str) -> object:
        if organization_id not in self.organization_ids:
            raise KeyError(f"unknown organization: {organization_id}")
        return object()


class _Repositories:
    def __init__(self, *, in_memory: bool = False) -> None:
        if in_memory:
            self.conversations = _ConversationRepository()
            self.runs = _RunRepository()
            self.operations = _OperationRepository()
            self.application_events = _EventRepository()
        else:
            self.conversations = _MissingRepository()
            self.runs = _MissingRepository()
            self.operations = _MissingRepository()
            self.application_events = _MissingRepository()
        self.organizations = _OrganizationRepository()
        self.webhook_credentials = _WebhookCredentials()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_Repositories]:
        yield self


class _IdleRuntime:
    """Stand-in agent runtime; the i18n 404 paths never reach its run loop."""

    async def run(self, context: RunContext, input: TextInput) -> AsyncIterator[AgentEvent]:
        del context, input
        return
        yield  # unreachable; keeps the method an async generator


def _token(*, roles: list[str] | None = None) -> str:
    return jwt.encode(
        {
            "iss": "https://issuer.example",
            "aud": "tianji-agent",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
            "sub": "operator-1",
            "org_id": ORG_UUID,
            "roles": roles or ["operator"],
        },
        JWT_KEY,
        algorithm="HS256",
    )


def _build_app(
    repositories: _Repositories, *, admin_services: AdminRouteServices | None = None
):
    # Lifespan short-circuits when repositories are injected, so Postgres is never opened.
    app = create_app(
        Settings(database_url="postgresql://unused"),
        repositories=repositories,
        chat_services=ChatRouteServices(
            sessions=SessionService(cast(object, repositories)),
            runtime=_IdleRuntime(),
            agent_profile="default",
            model_profile="test-model",
        ),
        admin_services=admin_services,
        actor_resolver=JwtActorResolver(
            key=JWT_KEY,
            issuer="https://issuer.example",
            audience="tianji-agent",
            algorithms=("HS256",),
        ),
    )
    return app


def _client(*, admin_services: AdminRouteServices | None = None) -> TestClient:
    return TestClient(_build_app(_Repositories(), admin_services=admin_services))


def test_unauthorized_detail_follows_accept_language() -> None:
    with _client() as client:
        response = client.post(
            "/v1/conversations",
            json={"scope": {}},
            headers={"Accept-Language": "zh-CN"},
        )
    assert response.status_code == 401
    assert response.json()["detail"] == "未授权"


def test_unauthorized_detail_uses_en_by_default() -> None:
    with _client() as client:
        response = client.post("/v1/conversations", json={"scope": {}})
    assert response.status_code == 401
    assert response.json()["detail"] == "Unauthorized"


def test_chat_operation_not_found_in_zh() -> None:
    with _client() as client:
        response = client.get(
            "/v1/operations/missing",
            headers={"Authorization": f"Bearer {_token()}", "Accept-Language": "zh-CN"},
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "操作不存在"


def test_chat_operation_not_found_in_en() -> None:
    with _client() as client:
        response = client.get(
            "/v1/operations/missing",
            headers={"Authorization": f"Bearer {_token()}"},
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "Operation not found"


def test_chat_run_not_found_in_zh() -> None:
    with _client() as client:
        response = client.get(
            "/v1/runs/missing/events",
            headers={"Authorization": f"Bearer {_token()}", "Accept-Language": "zh-CN"},
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "运行不存在"


def test_chat_conversation_not_found_in_zh() -> None:
    with _client() as client:
        response = client.post(
            "/v1/conversations/missing/messages",
            json={"text": "hello"},
            headers={"Authorization": f"Bearer {_token()}", "Accept-Language": "zh-CN"},
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "会话不存在"


def test_admin_invalid_content_length_in_zh(tmp_path: Path) -> None:
    skill_root = tmp_path / "skills"
    skill_root.mkdir()
    admin_services = AdminRouteServices(
        repositories=cast(object, _Repositories()),
        model_profiles={},
        skill_registry=SkillRegistry(skill_root),
        skill_service=SkillService(
            data_root=tmp_path / "data",
            repositories=cast(object, _Repositories()),
        ),
    )
    with _client(admin_services=admin_services) as client:
        response = client.post(
            "/v1/admin/skills/install",
            content=b"x",
            headers={
                "Authorization": f"Bearer {_token(roles=["admin"])}",
                "Content-Length": "-1",
                "Accept-Language": "zh-CN",
            },
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "无效的 Content-Length"


def test_validation_error_detail_in_zh() -> None:
    with _client() as client:
        response = client.post(
            "/v1/conversations/missing/messages",
            json={"text": "   "},
            headers={"Authorization": f"Bearer {_token()}", "Accept-Language": "zh-CN"},
        )
    assert response.status_code == 422
    details = response.json()["detail"]
    assert isinstance(details, list) and details
    assert any("消息不能为空" in item.get("msg", "") for item in details)


@pytest.mark.asyncio
async def test_run_created_with_request_locale() -> None:
    repositories = _Repositories(in_memory=True)
    app = _build_app(repositories)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        headers = {
            "Authorization": f"Bearer {_token(roles=['operator', 'environment:prod', 'cluster:cluster-a', 'namespace:payments'])}",
            "Accept-Language": "zh-CN",
        }
        created = await client.post(
            "/v1/conversations",
            json={
                "scope": {
                    "environment": "prod",
                    "cluster_ids": ["cluster-a"],
                    "namespaces": ["payments"],
                }
            },
            headers=headers,
        )
        conversation_id = created.json()["id"]
        started = await client.post(
            f"/v1/conversations/{conversation_id}/messages",
            json={"text": "hello"},
            headers=headers,
        )
        run_id = started.json()["id"]
        run = await repositories.runs.get(run_id)
    assert created.status_code == 201
    assert started.status_code == 202
    assert run.locale == "zh-CN"


@pytest.mark.asyncio
async def test_run_created_with_default_locale() -> None:
    repositories = _Repositories(in_memory=True)
    app = _build_app(repositories)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        headers = {
            "Authorization": f"Bearer {_token(roles=['operator', 'environment:prod', 'cluster:cluster-a', 'namespace:payments'])}"
        }
        created = await client.post(
            "/v1/conversations",
            json={
                "scope": {
                    "environment": "prod",
                    "cluster_ids": ["cluster-a"],
                    "namespaces": ["payments"],
                }
            },
            headers=headers,
        )
        conversation_id = created.json()["id"]
        started = await client.post(
            f"/v1/conversations/{conversation_id}/messages",
            json={"text": "hello"},
            headers=headers,
        )
        run_id = started.json()["id"]
        run = await repositories.runs.get(run_id)
    assert created.status_code == 201
    assert started.status_code == 202
    assert run.locale == "en-US"
