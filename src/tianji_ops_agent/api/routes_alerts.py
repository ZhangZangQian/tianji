"""Thin HTTP boundary for authenticated Alertmanager webhooks."""

from __future__ import annotations

import json
import math
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Never, cast

from fastapi import APIRouter, Request, status
from starlette.responses import JSONResponse

from tianji_ops_agent.i18n import tr
from tianji_ops_agent.incidents.service import (
    AlertBatch,
    AlertValidationError,
    IncidentService,
    WebhookAuthenticationError,
    WebhookAuthenticator,
)

_MAX_WEBHOOK_BODY_BYTES = 1_048_576


@dataclass(frozen=True)
class AlertRouteServices:
    authenticator: WebhookAuthenticator
    incidents: IncidentService
    start_run: Callable[[str], Awaitable[None]] | None = None


router = APIRouter(prefix="/v1/alerts", tags=["alerts"])


@router.post(
    "/alertmanager",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=None,
)
async def alertmanager_webhook(request: Request) -> dict[str, object] | JSONResponse:
    services = _services(request)
    if services is None:
        return _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            tr("errors.alert_ingestion_unavailable", _locale(request)),
        )
    try:
        organization_id = await services.authenticator.authenticate(
            request.headers.get("X-Tianji-Webhook-Token")
        )
    except WebhookAuthenticationError:
        return _error_response(
            status.HTTP_401_UNAUTHORIZED,
            tr("errors.unauthorized", _locale(request)),
        )
    except Exception:  # noqa: BLE001 - prevent secret-bearing traceback escape
        return _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            tr("errors.alert_ingestion_unavailable", _locale(request)),
        )

    try:
        payload = await _authenticated_json(request)
    except Exception:  # noqa: BLE001 - prevent raw-body traceback escape
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            tr("errors.internal_server_error", _locale(request)),
        )
    if isinstance(payload, JSONResponse):
        return payload
    try:
        results = await services.incidents.ingest(
            AlertBatch(organization_id=organization_id, payload=payload)
        )
    except AlertValidationError:
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            tr("errors.invalid_alert_payload", _locale(request)),
        )
    except Exception:  # noqa: BLE001 - prevent parsed-payload traceback escape
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            tr("errors.internal_server_error", _locale(request)),
        )
    if services.start_run is not None:
        for result in results:
            if result.created_new_run and result.run_id is not None:
                await services.start_run(result.run_id)
    return {"results": [asdict(result) for result in results]}


def _locale(request: Request) -> str:
    return getattr(request.state, "locale", "en-US")


def _services(request: Request) -> AlertRouteServices | None:
    services = getattr(request.app.state, "alert_route_services", None)
    if not isinstance(services, AlertRouteServices):
        return None
    return services


async def _authenticated_json(request: Request) -> dict[str, object] | JSONResponse:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > _MAX_WEBHOOK_BODY_BYTES:
            return _error_response(
                status.HTTP_413_CONTENT_TOO_LARGE,
                tr("errors.request_body_too_large", _locale(request)),
            )
    malformed = False
    payload: object = None
    try:
        payload = json.loads(
            bytes(body),
            object_pairs_hook=_reject_duplicate_object_pairs,
            parse_constant=_reject_json_constant,
            parse_float=_finite_json_float,
        )
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError):
        malformed = True
    if malformed:
        return _error_response(
            status.HTTP_400_BAD_REQUEST,
            tr("errors.malformed_json_body", _locale(request)),
        )
    if not isinstance(payload, dict):
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            tr("errors.invalid_alert_payload", _locale(request)),
        )
    return cast(dict[str, object], payload)


def _error_response(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail})


def _reject_json_constant(value: str) -> Never:
    raise ValueError(f"non-standard JSON constant: {value}")


def _reject_duplicate_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    parsed: dict[str, object] = {}
    for key, value in pairs:
        if key in parsed:
            raise ValueError("duplicate JSON object key")
        parsed[key] = value
    return parsed


def _finite_json_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("JSON number is not finite")
    return parsed
