"""Unit tests for JwtActorResolver org_id claim validation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import Request

from tianji_ops_agent.api.dependencies import JwtActorResolver
from tianji_ops_agent.domain.models import Actor

JWT_KEY = "test-secret-with-at-least-32-bytes-long"
ISSUER = "https://issuer.example"
AUDIENCE = "tianji-agent"
ORG_UUID = "00000000-0000-0000-0000-0000000000a1"
NOW = datetime.now(UTC)


def _request(authorization: str | None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if authorization is not None:
        headers.append((b"authorization", authorization.encode()))
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "method": "GET",
            "path": "/v1/conversations",
            "headers": headers,
            "server": ("testserver", 80),
            "query_string": b"",
            "scheme": "http",
        }
    )


def _resolver() -> JwtActorResolver:
    return JwtActorResolver(
        key=JWT_KEY,
        issuer=ISSUER,
        audience=AUDIENCE,
        algorithms=("HS256",),
    )


def _token(claims: dict[str, object]) -> str:
    return jwt.encode(claims, JWT_KEY, algorithm="HS256")


@pytest.mark.asyncio
async def test_resolver_accepts_uuid_organization_id() -> None:
    token = _token(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "exp": NOW + timedelta(minutes=5),
            "sub": "operator-1",
            "org_id": ORG_UUID,
            "roles": ["admin", "operator"],
        }
    )
    actor = await _resolver().resolve(_request(f"Bearer {token}"))
    assert isinstance(actor, Actor)
    assert actor.id == "operator-1"
    assert actor.organization_id == ORG_UUID
    assert actor.roles == frozenset({"admin", "operator"})


@pytest.mark.asyncio
async def test_resolver_rejects_non_uuid_organization_id() -> None:
    """A non-UUID org_id (e.g. the dev default 'pilot-org') must never become an Actor."""
    token = _token(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "exp": NOW + timedelta(minutes=5),
            "sub": "operator-1",
            "org_id": "pilot-org",
            "roles": ["admin"],
        }
    )
    assert await _resolver().resolve(_request(f"Bearer {token}")) is None


@pytest.mark.asyncio
async def test_resolver_rejects_blank_organization_id() -> None:
    token = _token(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "exp": NOW + timedelta(minutes=5),
            "sub": "operator-1",
            "org_id": "   ",
            "roles": ["admin"],
        }
    )
    assert await _resolver().resolve(_request(f"Bearer {token}")) is None
