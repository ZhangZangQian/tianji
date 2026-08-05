"""Trusted bearer-token dependencies shared by authenticated API routes."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, cast
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from tianji_ops_agent.domain.models import Actor
from tianji_ops_agent.i18n import tr

_bearer = HTTPBearer(auto_error=False)


def _locale(request: Request) -> str:
    return getattr(request.state, "locale", "en-US")


@dataclass(frozen=True)
class JwtActorResolver:
    """Validate a signed JWT and translate its public claims into an Actor."""

    key: str
    issuer: str
    audience: str
    algorithms: tuple[str, ...]

    def __init__(
        self,
        *,
        key: str,
        issuer: str,
        audience: str,
        algorithms: Sequence[str],
    ) -> None:
        if not key or not issuer or not audience or not algorithms:
            raise ValueError("JWT key, issuer, audience, and algorithms are required")
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "issuer", issuer)
        object.__setattr__(self, "audience", audience)
        object.__setattr__(self, "algorithms", tuple(algorithms))

    async def resolve(self, request: Request) -> Actor | None:
        authorization = request.headers.get("Authorization")
        if authorization is None:
            return None
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not token:
            return None
        try:
            claims = jwt.decode(
                token,
                self.key,
                algorithms=list(self.algorithms),
                issuer=self.issuer,
                audience=self.audience,
                options={
                    "require": ["iss", "aud", "exp", "sub", "org_id", "roles"]
                },
            )
        except jwt.PyJWTError:
            return None
        subject = claims.get("sub")
        organization_id = claims.get("org_id")
        raw_roles = claims.get("roles")
        if (
            not isinstance(subject, str)
            or not subject.strip()
            or not isinstance(organization_id, str)
            or not organization_id.strip()
            or not isinstance(raw_roles, list)
            or any(not isinstance(role, str) or not role.strip() for role in raw_roles)
        ):
            return None
        try:
            UUID(organization_id)
        except ValueError:
            return None
        return Actor(
            id=subject.strip(),
            organization_id=organization_id.strip(),
            roles=frozenset(cast(list[str], raw_roles)),
        )


async def get_actor(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Actor:
    """Resolve the request Actor without any unauthenticated fallback."""
    del credentials
    resolver = getattr(request.app.state, "actor_resolver", None)
    if resolver is None or not hasattr(resolver, "resolve"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=tr("errors.authentication_unavailable", _locale(request)),
        )
    try:
        actor = await resolver.resolve(request)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=tr("errors.authentication_unavailable", _locale(request)),
        ) from exc
    if not isinstance(actor, Actor):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=tr("errors.unauthorized", _locale(request)),
        )
    return actor


async def require_admin(
    request: Request,
    actor: Annotated[Actor, Depends(get_actor)],
) -> Actor:
    if "admin" not in actor.roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr("errors.forbidden", _locale(request)),
        )
    return actor
