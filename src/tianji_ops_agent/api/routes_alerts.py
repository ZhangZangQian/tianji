"""Thin HTTP boundary for authenticated Alertmanager webhooks."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from typing import Never, cast

from fastapi import APIRouter, HTTPException, Request, status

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


router = APIRouter(prefix="/v1/alerts", tags=["alerts"])


@router.post("/alertmanager", status_code=status.HTTP_202_ACCEPTED)
async def alertmanager_webhook(request: Request) -> dict[str, object]:
    services = _services(request)
    unauthorized = False
    try:
        organization_id = await services.authenticator.authenticate(
            request.headers.get("X-Tianji-Webhook-Token")
        )
    except WebhookAuthenticationError:
        unauthorized = True
    if unauthorized:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )

    payload = await _authenticated_json(request)
    invalid_alert = False
    try:
        results = await services.incidents.ingest(
            AlertBatch(organization_id=organization_id, payload=payload)
        )
    except AlertValidationError:
        invalid_alert = True
        results = []
    if invalid_alert:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid alert payload",
        )
    return {"results": [asdict(result) for result in results]}


def _services(request: Request) -> AlertRouteServices:
    services = getattr(request.app.state, "alert_route_services", None)
    if not isinstance(services, AlertRouteServices):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Alert ingestion unavailable",
        )
    return services


async def _authenticated_json(request: Request) -> dict[str, object]:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > _MAX_WEBHOOK_BODY_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Request body too large",
            )
    malformed = False
    payload: object = None
    try:
        payload = json.loads(
            bytes(body),
            parse_constant=_reject_json_constant,
            parse_float=_finite_json_float,
        )
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        malformed = True
    if malformed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed JSON body",
        )
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid alert payload",
        )
    return cast(dict[str, object], payload)


def _reject_json_constant(value: str) -> Never:
    raise ValueError(f"non-standard JSON constant: {value}")


def _finite_json_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("JSON number is not finite")
    return parsed
