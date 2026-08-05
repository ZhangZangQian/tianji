from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import jwt
from fastapi.testclient import TestClient

from tianji_ops_agent.agent.contracts import RunContext, TextInput
from tianji_ops_agent.agent.events import AgentEvent
from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.api.dependencies import JwtActorResolver
from tianji_ops_agent.api.routes_admin import AdminRouteServices
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.config import Settings
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.skills.service import SkillService

JWT_KEY = "test-secret-with-at-least-32-bytes-long"


class _WebhookCredentials:
    async def find_by_token_id(self, token_id: str) -> None:
        del token_id


class _MissingRepository:
    async def get(self, key: str) -> object:
        raise KeyError(key)

    async def get_for_update(self, key: str) -> object:
        raise KeyError(key)


class _Repositories:
    def __init__(self) -> None:
        self.conversations = _MissingRepository()
        self.runs = _MissingRepository()
        self.operations = _MissingRepository()
        self.application_events = _MissingRepository()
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
            "org_id": "org-1",
            "roles": roles or ["operator"],
        },
        JWT_KEY,
        algorithm="HS256",
    )


def _client(*, admin_services: AdminRouteServices | None = None) -> TestClient:
    # Lifespan short-circuits when repositories are injected, so Postgres is never opened.
    repositories = _Repositories()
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
    return TestClient(app)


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
