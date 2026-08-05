from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Request
from fastapi.testclient import TestClient

from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.config import Settings


class _WebhookCredentials:
    async def find_by_token_id(self, token_id: str) -> None:
        del token_id


class _Repositories:
    def __init__(self) -> None:
        self.webhook_credentials = _WebhookCredentials()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_Repositories]:
        yield self


class _UnauthenticatedResolver:
    async def resolve(self, request: Request) -> None:
        del request


def _client() -> TestClient:
    # Lifespan short-circuits when repositories are injected, so Postgres is never opened.
    app = create_app(
        Settings(database_url="postgresql://unused"),
        repositories=_Repositories(),
        actor_resolver=_UnauthenticatedResolver(),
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
