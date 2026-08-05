"""Thin authenticated HTTP boundary for immutable approval decisions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol, cast

from fastapi import APIRouter, Request, status
from starlette.responses import JSONResponse

from tianji_ops_agent.approvals.service import (
    ApprovalAlreadyDecided,
    ApprovalBindingMismatch,
    ApprovalExpired,
    ApprovalNotFound,
    ApprovalPrincipal,
    ApprovalService,
    ApprovalUnauthorized,
)
from tianji_ops_agent.domain.models import Actor
from tianji_ops_agent.i18n import tr

_MAX_DECISION_BODY_BYTES = 16_384
_MAX_REASON_BYTES = 2_048


class ApprovalActorResolver(Protocol):
    """Resolve a trusted authenticated principal with explicit scope claims."""

    async def resolve(self, request: Request) -> Actor | ApprovalPrincipal | None: ...


@dataclass(frozen=True)
class ApprovalRouteServices:
    approvals: ApprovalService
    actor_resolver: ApprovalActorResolver


router = APIRouter(prefix="/v1/approvals", tags=["approvals"])


@router.post("/{approval_id}/decision", response_model=None)
async def approval_decision(
    approval_id: str,
    request: Request,
) -> dict[str, object] | JSONResponse:
    services = _services(request)
    if services is None:
        return _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            tr("errors.approval_service_unavailable", _locale(request)),
        )
    try:
        actor = await services.actor_resolver.resolve(request)
    except Exception:  # noqa: BLE001 - authentication backend errors stay generic
        return _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            tr("errors.approval_unavailable", _locale(request)),
        )
    if actor is None:
        return _error_response(
            status.HTTP_401_UNAUTHORIZED,
            tr("errors.unauthorized", _locale(request)),
        )

    parsed = await _decision_json(request)
    if isinstance(parsed, JSONResponse):
        return parsed
    approved, reason = parsed
    try:
        decided = await services.approvals.decide(
            approval_id,
            actor=actor,
            approved=approved,
            reason=reason,
        )
    except ApprovalNotFound:
        return _error_response(
            status.HTTP_404_NOT_FOUND,
            tr("errors.approval_not_found", _locale(request)),
        )
    except ApprovalUnauthorized:
        return _error_response(
            status.HTTP_403_FORBIDDEN,
            tr("errors.forbidden", _locale(request)),
        )
    except ApprovalExpired:
        return _error_response(
            status.HTTP_409_CONFLICT,
            tr("errors.approval_expired", _locale(request)),
        )
    except (ApprovalAlreadyDecided, ApprovalBindingMismatch):
        return _error_response(
            status.HTTP_409_CONFLICT,
            tr("errors.approval_conflict", _locale(request)),
        )
    except Exception:  # noqa: BLE001 - parsed body must not escape through traceback
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            tr("errors.internal_server_error", _locale(request)),
        )
    return {"id": decided.id, "status": decided.status}


def _locale(request: Request) -> str:
    return getattr(request.state, "locale", "en-US")


def _services(request: Request) -> ApprovalRouteServices | None:
    services = getattr(request.app.state, "approval_route_services", None)
    return services if isinstance(services, ApprovalRouteServices) else None


async def _decision_json(request: Request) -> tuple[bool, str | None] | JSONResponse:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > _MAX_DECISION_BODY_BYTES:
            return _error_response(
                status.HTTP_413_CONTENT_TOO_LARGE,
                tr("errors.request_body_too_large", _locale(request)),
            )
    try:
        payload = json.loads(bytes(body), object_pairs_hook=_reject_duplicate_pairs)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError):
        return _error_response(
            status.HTTP_400_BAD_REQUEST,
            tr("errors.malformed_json_body", _locale(request)),
        )
    if not isinstance(payload, dict) or not isinstance(payload.get("approved"), bool):
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            tr("errors.invalid_approval_decision", _locale(request)),
        )
    reason = payload.get("reason")
    if reason is not None and (
        not isinstance(reason, str) or len(reason.encode("utf-8")) > _MAX_REASON_BYTES
    ):
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            tr("errors.invalid_approval_decision", _locale(request)),
        )
    return cast(bool, payload["approved"]), reason


def _reject_duplicate_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    parsed: dict[str, object] = {}
    for key, value in pairs:
        if key in parsed:
            raise ValueError("duplicate JSON object key")
        parsed[key] = value
    return parsed


def _error_response(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail})
