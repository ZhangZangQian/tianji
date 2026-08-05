from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from types import FrameType, TracebackType
from typing import cast
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import Response

from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.api.routes_alerts import (
    AlertRouteServices,
    _authenticated_json,
    alertmanager_webhook,
)
from tianji_ops_agent.config import Settings
from tianji_ops_agent.incidents.service import (
    AlertBatch,
    IncidentIngestionConfig,
    IncidentService,
    WebhookAuthenticationError,
    WebhookAuthenticator,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import (
    ClusterRecord,
    IncidentRecord,
    IncidentRepository,
    PostgresRepositories,
    RepositoryBundle,
    WebhookCredentialRecord,
)

DATABASE_URL = os.environ.get(
    "TIANJI_AGENT_TEST_DATABASE_URL",
    "postgresql://tianji@localhost:55432/tianji_ops_agent",
)
PROJECT_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
async def database() -> AsyncIterator[PostgresDatabase]:
    database = PostgresDatabase.from_dsn(DATABASE_URL, min_size=4, max_size=8)
    try:
        await database.open()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL integration database is unavailable: {exc}")
    await database.apply_migrations(PROJECT_ROOT / "migrations")
    yield database
    await database.close()


@pytest.fixture
def repositories(database: PostgresDatabase) -> PostgresRepositories:
    return PostgresRepositories(database)


async def _organization_cluster_and_token(
    repositories: PostgresRepositories,
    *,
    cluster_external_id: str | None = None,
) -> tuple[str, str, str, WebhookCredentialRecord]:
    organization = await repositories.organizations.create(
        slug=f"alerts-{uuid4().hex}", name="Alert API Organization"
    )
    external_id = cluster_external_id or f"cluster-{uuid4().hex}"
    cluster = ClusterRecord.new(
        organization_id=organization.id,
        external_id=external_id,
        name="Alert API Cluster",
    )
    await repositories.clusters.add(cluster)
    token_id = f"tok_{uuid4().hex}"
    secret = f"secret_{uuid4().hex}{uuid4().hex}"
    credential = WebhookCredentialRecord.from_secret(
        organization_id=organization.id,
        token_id=token_id,
        secret=secret,
        iterations=600_000,
    )
    await repositories.webhook_credentials.add(credential)
    return organization.id, external_id, f"v1.{token_id}.{secret}", credential


def _payload(
    cluster: str,
    *,
    status: str = "firing",
    starts_at: str = "2026-08-01T00:00:00Z",
    annotations: Mapping[str, object] | None = None,
    labels: Mapping[str, object] | None = None,
) -> dict[str, object]:
    alert_labels = dict(
        labels
        or {
            "alertname": "HighLatency",
            "cluster": cluster,
            "service": "checkout",
            "severity": "critical",
        }
    )
    return {
        "version": "4",
        "groupKey": '{}:{alertname="HighLatency"}',
        "truncatedAlerts": 0,
        "status": status,
        "receiver": "tianji",
        "groupLabels": {"alertname": "HighLatency"},
        "commonLabels": {"service": "checkout"},
        "commonAnnotations": {"summary": "Checkout is slow"},
        "externalURL": "https://alertmanager.example.test",
        "notification_reason": "firing" if status == "firing" else "resolved",
        "alerts": [
            {
                "status": status,
                "labels": alert_labels,
                "annotations": dict(annotations or {"summary": "Checkout is slow"}),
                "startsAt": starts_at,
                "endsAt": (
                    "0001-01-01T00:00:00Z" if status == "firing" else "2026-08-01T00:05:00Z"
                ),
                "generatorURL": "https://prometheus.example.test/graph?g0.expr=up",
                "fingerprint": "do-not-trust-this-fingerprint",
            }
        ],
    }


def _client(repositories: PostgresRepositories) -> httpx.AsyncClient:
    app = create_app(
        Settings(database_url=DATABASE_URL),
        repositories=repositories,
        incident_config=IncidentIngestionConfig(
            cluster_label_keys=("cluster",),
            volatile_label_keys=frozenset({"pod", "instance"}),
        ),
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


def _request(
    body: bytes,
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
    app: FastAPI | None = None,
) -> Request:
    sent = False

    async def receive() -> dict[str, object]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/v1/alerts/alertmanager",
            "raw_path": b"/v1/alerts/alertmanager",
            "query_string": b"",
            "headers": headers or [],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
            "app": app,
        },
        receive,
    )


def _exception_reaches_marker(error: BaseException, marker: str) -> bool:
    pending: list[object] = [error]
    seen: set[int] = set()
    visited = 0
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        visited += 1
        if visited > 10_000:
            raise AssertionError("exception reachability traversal exceeded its safety bound")
        if isinstance(current, str):
            if marker in current:
                return True
            continue
        if isinstance(current, (bytes, bytearray)):
            if marker.encode() in current:
                return True
            continue
        if isinstance(current, BaseException):
            pending.extend(current.args)
            pending.extend(vars(current).values())
            if current.__cause__ is not None:
                pending.append(current.__cause__)
            if current.__context__ is not None:
                pending.append(current.__context__)
            if current.__traceback__ is not None:
                pending.append(current.__traceback__)
            continue
        if isinstance(current, TracebackType):
            pending.append(current.tb_frame)
            if current.tb_next is not None:
                pending.append(current.tb_next)
            continue
        if isinstance(current, FrameType):
            pending.extend(current.f_locals.values())
            continue
        if isinstance(current, Request):
            pending.append(current.scope)
            pending.extend(vars(current).values())
            continue
        if isinstance(current, Mapping):
            for key, value in current.items():
                pending.extend((key, value))
            continue
        if isinstance(current, (list, tuple, set, frozenset)):
            pending.extend(current)
    return False


class _RejectingAuthenticator:
    async def authenticate(self, presented_token: str | None) -> str:
        raise WebhookAuthenticationError("unauthorized")


class _ExplodingAuthenticator:
    async def authenticate(self, presented_token: str | None) -> str:
        raise RuntimeError("authentication backend failed")


class _AcceptingAuthenticator:
    async def authenticate(self, presented_token: str | None) -> str:
        return "org-1"


class _ExplodingIncidentService:
    async def ingest(self, alert_batch: AlertBatch) -> list[object]:
        raise RuntimeError("incident backend failed")


class _FirstLockCoordinator:
    def __init__(self) -> None:
        self._guard = asyncio.Lock()
        self._release = asyncio.Event()
        self._seen_tasks: set[asyncio.Task[object]] = set()
        self._first_fingerprints: set[str] = set()

    async def after_lock(self, fingerprint: str) -> None:
        task = asyncio.current_task()
        if task is None or task in self._seen_tasks:
            return
        async with self._guard:
            self._seen_tasks.add(task)
            self._first_fingerprints.add(fingerprint)
            if len(self._first_fingerprints) > 1:
                self._release.set()
            elif len(self._seen_tasks) == 1:
                asyncio.get_running_loop().call_later(0.05, self._release.set)
        await self._release.wait()


class _CoordinatedIncidentRepository:
    def __init__(
        self,
        delegate: IncidentRepository,
        coordinator: _FirstLockCoordinator,
    ) -> None:
        self._delegate = delegate
        self._coordinator = coordinator

    def __getattr__(self, name: str) -> object:
        return getattr(self._delegate, name)

    async def find_active_by_fingerprint_for_update(
        self, organization_id: str, fingerprint: str
    ) -> IncidentRecord | None:
        incident = await self._delegate.find_active_by_fingerprint_for_update(
            organization_id, fingerprint
        )
        await self._coordinator.after_lock(fingerprint)
        return incident


class _CoordinatedRepositories:
    def __init__(
        self,
        delegate: PostgresRepositories,
        coordinator: _FirstLockCoordinator,
    ) -> None:
        self._delegate = delegate
        self._coordinator = coordinator

    def __getattr__(self, name: str) -> object:
        return getattr(self._delegate, name)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[RepositoryBundle]:
        async with self._delegate.transaction() as repositories:
            repositories.incidents = cast(
                IncidentRepository,
                _CoordinatedIncidentRepository(repositories.incidents, self._coordinator),
            )
            yield repositories


async def test_missing_token_is_rejected_before_body_parsing(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if body parsing or tenant discovery preceded authentication."""
    async with _client(repositories) as client:
        response = await client.post(
            "/v1/alerts/alertmanager",
            content=b"{not-json",
            headers={"content-type": "application/json"},
        )

    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


async def test_invalid_token_and_malformed_json_returns_generic_unauthorized(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if invalid credentials exposed parse details or token lookup state."""
    async with _client(repositories) as client:
        response = await client.post(
            "/v1/alerts/alertmanager",
            content=b"{not-json",
            headers={
                "content-type": "application/json",
                "X-Tianji-Webhook-Token": "v1.unknown_token_id.definitely-wrong-secret",
            },
        )

    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


async def test_valid_token_with_malformed_json_is_bad_request(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if authenticated malformed input escaped deterministic JSON handling."""
    _, _, token, _ = await _organization_cluster_and_token(repositories)

    async with _client(repositories) as client:
        response = await client.post(
            "/v1/alerts/alertmanager",
            content=b"{not-json",
            headers={
                "content-type": "application/json",
                "X-Tianji-Webhook-Token": token,
            },
        )

    assert response.status_code == 400
    assert response.json() == {"detail": "Malformed JSON body"}


async def test_unauthorized_response_does_not_raise_with_token_in_traceback_frames() -> None:
    """Would fail if a sanitized 401 retained the presented token through route locals."""
    secret = "traceback-token-secret-marker"
    app = FastAPI()
    app.state.alert_route_services = AlertRouteServices(
        authenticator=cast(WebhookAuthenticator, _RejectingAuthenticator()),
        incidents=cast(IncidentService, object()),
    )
    request = _request(
        b"body-must-not-be-read",
        headers=[(b"x-tianji-webhook-token", f"v1.valid_id.{secret}".encode())],
        app=app,
    )

    try:
        response = await alertmanager_webhook(request)
    except BaseException as exc:
        assert not _exception_reaches_marker(exc, secret)
        raise

    assert isinstance(response, Response)
    assert response.status_code == 401
    assert json.loads(response.body) == {"detail": "Unauthorized"}


async def test_unexpected_authentication_failure_returns_sanitized_unavailable() -> None:
    """Would fail if an infrastructure 5xx retained the token in traceback locals."""
    secret = "unexpected-auth-token-marker"
    app = FastAPI()
    app.state.alert_route_services = AlertRouteServices(
        authenticator=cast(WebhookAuthenticator, _ExplodingAuthenticator()),
        incidents=cast(IncidentService, object()),
    )
    request = _request(
        b"body-must-not-be-read",
        headers=[(b"x-tianji-webhook-token", f"v1.valid_id.{secret}".encode())],
        app=app,
    )

    try:
        response = await alertmanager_webhook(request)
    except BaseException as exc:
        assert not _exception_reaches_marker(exc, secret)
        raise

    assert isinstance(response, Response)
    assert response.status_code == 503
    assert json.loads(response.body) == {"detail": "Alert ingestion unavailable"}


async def test_unexpected_ingestion_failure_returns_sanitized_internal_error() -> None:
    """Would fail if an infrastructure 5xx retained parsed alert secrets in traceback locals."""
    secret = "unexpected-ingestion-payload-marker"
    app = FastAPI()
    app.state.alert_route_services = AlertRouteServices(
        authenticator=cast(WebhookAuthenticator, _AcceptingAuthenticator()),
        incidents=cast(IncidentService, _ExplodingIncidentService()),
    )
    request = _request(json.dumps({"secret": secret}).encode(), app=app)

    try:
        response = await alertmanager_webhook(request)
    except BaseException as exc:
        assert not _exception_reaches_marker(exc, secret)
        raise

    assert isinstance(response, Response)
    assert response.status_code == 500
    assert json.loads(response.body) == {"detail": "Internal server error"}


async def test_malformed_json_response_does_not_raise_with_body_in_traceback_frames() -> None:
    """Would fail if a sanitized 400 retained the raw body through parser locals."""
    secret = "raw-body-secret-marker"

    try:
        response = await _authenticated_json(_request(f'{{"secret":"{secret}"'.encode()))
    except BaseException as exc:
        assert not _exception_reaches_marker(exc, secret)
        raise

    assert isinstance(response, Response)
    assert response.status_code == 400
    assert json.loads(response.body) == {"detail": "Malformed JSON body"}


async def test_json_parser_recursion_error_returns_sanitized_bad_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if a deeply nested JSON document escaped as a parser RecursionError."""

    def raise_recursion_error(*args: object, **kwargs: object) -> object:
        raise RecursionError("parser recursion limit")

    with monkeypatch.context() as patch:
        patch.setattr(json, "loads", raise_recursion_error)
        response = await _authenticated_json(_request(b"{}"))

    assert isinstance(response, Response)
    assert response.status_code == 400
    assert json.loads(response.body) == {"detail": "Malformed JSON body"}


@pytest.mark.parametrize(
    "body",
    [
        b'{"version":"4","version":"4"}',
        b'{"outer":{"duplicate":"first","duplicate":"second"}}',
        b'{"outer":[{"duplicate":1,"duplicate":2}]}',
    ],
)
async def test_duplicate_json_keys_are_rejected_at_every_object_depth(body: bytes) -> None:
    """Would fail if JSON decoding silently applied last-value-wins semantics."""
    response = await _authenticated_json(_request(body))

    assert isinstance(response, Response)
    assert response.status_code == 400
    assert json.loads(response.body) == {"detail": "Malformed JSON body"}


async def test_non_standard_json_number_is_rejected_as_malformed_body(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if NaN crossed into PostgreSQL JSONB and surfaced as a 500."""
    _, cluster, token, _ = await _organization_cluster_and_token(repositories)
    payload = _payload(cluster)
    alert = payload["alerts"][0]
    assert isinstance(alert, dict)
    alert["annotations"] = {"value": float("nan")}

    async with _client(repositories) as client:
        response = await client.post(
            "/v1/alerts/alertmanager",
            content=json.dumps(payload).encode(),
            headers={
                "content-type": "application/json",
                "X-Tianji-Webhook-Token": token,
            },
        )

    assert response.status_code == 400
    assert response.json() == {"detail": "Malformed JSON body"}


async def test_valid_v4_firing_repeated_and_resolved_payloads_deduplicate(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if the API duplicated incidents/runs or lost resolved history."""
    organization_id, cluster, token, _ = await _organization_cluster_and_token(repositories)
    headers = {"X-Tianji-Webhook-Token": token}

    async with _client(repositories) as client:
        first = await client.post(
            "/v1/alerts/alertmanager", json=_payload(cluster), headers=headers
        )
        repeated = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, starts_at="2026-08-01T00:01:00Z"),
            headers=headers,
        )
        resolved = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, status="resolved"),
            headers=headers,
        )

    assert first.status_code == repeated.status_code == resolved.status_code == 202
    first_result = first.json()["results"][0]
    repeated_result = repeated.json()["results"][0]
    resolved_result = resolved.json()["results"][0]
    assert first_result["created_new_run"] is True
    assert repeated_result["created_new_run"] is False
    assert resolved_result["created_new_run"] is False
    assert {
        first_result["incident_id"],
        repeated_result["incident_id"],
        resolved_result["incident_id"],
    } == {first_result["incident_id"]}

    incidents = await repositories._database.fetch_all(  # type: ignore[attr-defined]
        "SELECT * FROM incidents WHERE organization_id = %s", (organization_id,)
    )
    runs = await repositories._database.fetch_all(  # type: ignore[attr-defined]
        """
        SELECT r.* FROM agent_runs r
        JOIN conversations c ON c.id = r.conversation_id
        WHERE c.organization_id = %s
        """,
        (organization_id,),
    )
    events = await repositories.application_events.for_aggregate(first_result["incident_id"])
    assert len(incidents) == 1 and incidents[0]["status"] == "resolved"
    assert len(runs) == 1
    assert [event.event_type for event in events] == [
        "alert_firing_received",
        "alert_firing_received",
        "alert_resolved_received",
    ]
    assert [event.position for event in events] == sorted(
        event.position for event in events if event.position is not None
    )


async def test_new_alert_run_is_scheduled_once_for_the_general_runtime_entrypoint(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if Alertmanager created a run but never entered the configured AgentRuntime path."""
    _, cluster, token, _ = await _organization_cluster_and_token(repositories)
    started: list[str] = []
    scheduled = asyncio.Event()

    async def start_run(run_id: str) -> None:
        started.append(run_id)
        scheduled.set()

    app = create_app(
        Settings(database_url=DATABASE_URL),
        repositories=repositories,
        incident_config=IncidentIngestionConfig(
            cluster_label_keys=("cluster",),
            volatile_label_keys=frozenset({"pod", "instance"}),
        ),
    )
    base_services = app.state.alert_route_services
    assert isinstance(base_services, AlertRouteServices)
    app.state.alert_route_services = AlertRouteServices(
        authenticator=base_services.authenticator,
        incidents=base_services.incidents,
        start_run=start_run,
    )
    headers = {"X-Tianji-Webhook-Token": token}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        first = await client.post("/v1/alerts/alertmanager", json=_payload(cluster), headers=headers)
        await asyncio.wait_for(scheduled.wait(), timeout=1)
        repeated = await client.post("/v1/alerts/alertmanager", json=_payload(cluster), headers=headers)
        await asyncio.sleep(0)

    assert first.status_code == repeated.status_code == 202
    assert first.json()["results"][0]["created_new_run"] is True
    assert repeated.json()["results"][0]["created_new_run"] is False
    assert started == [first.json()["results"][0]["run_id"]]


async def test_stale_resolution_targets_historical_lifecycle_through_postgres(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if PostgreSQL ordering let old resolved evidence close a fresh refire."""
    organization_id, cluster, token, _ = await _organization_cluster_and_token(repositories)
    headers = {"X-Tianji-Webhook-Token": token}

    async with _client(repositories) as client:
        first = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, status="firing", starts_at="2026-08-01T00:00:00Z"),
            headers=headers,
        )
        resolved = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, status="resolved", starts_at="2026-08-01T00:00:00Z"),
            headers=headers,
        )
        refired = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, status="firing", starts_at="2026-08-01T00:06:00Z"),
            headers=headers,
        )
        stale = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, status="resolved", starts_at="2026-08-01T00:00:00Z"),
            headers=headers,
        )

    assert {first.status_code, resolved.status_code, refired.status_code, stale.status_code} == {
        202
    }
    first_id = first.json()["results"][0]["incident_id"]
    refired_id = refired.json()["results"][0]["incident_id"]
    assert resolved.json()["results"][0]["incident_id"] == first_id
    assert stale.json()["results"][0]["incident_id"] == first_id
    assert refired_id != first_id

    rows = await repositories._database.fetch_all(  # type: ignore[attr-defined]
        "SELECT id::text AS id, status FROM incidents WHERE organization_id = %s",
        (organization_id,),
    )
    assert {row["id"]: row["status"] for row in rows} == {
        first_id: "resolved",
        refired_id: "active",
    }
    historical_events = await repositories.application_events.for_aggregate(first_id)
    active_events = await repositories.application_events.for_aggregate(refired_id)
    assert [event.event_type for event in historical_events] == [
        "alert_firing_received",
        "alert_resolved_received",
        "alert_resolved_received",
    ]
    assert [event.event_type for event in active_events] == ["alert_firing_received"]


async def test_reverse_order_multi_alert_batches_do_not_deadlock_postgres(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if concurrent batches held Incident locks in submitted order."""
    organization_id, cluster, _, _ = await _organization_cluster_and_token(repositories)
    config = IncidentIngestionConfig(cluster_label_keys=("cluster",))
    seed_service = IncidentService(
        repositories,
        SessionService(repositories),
        config=config,
    )

    def batch(alert_names: tuple[str, str]) -> AlertBatch:
        payload = _payload(cluster)
        template = payload["alerts"][0]
        assert isinstance(template, dict)
        alerts: list[dict[str, object]] = []
        for alert_name in alert_names:
            alert = dict(template)
            labels = dict(cast(dict[str, object], template["labels"]))
            labels["alertname"] = alert_name
            alert["labels"] = labels
            alerts.append(alert)
        payload["alerts"] = alerts
        return AlertBatch(organization_id=organization_id, payload=payload)

    await seed_service.ingest(batch(("AlertA", "AlertB")))
    coordinator = _FirstLockCoordinator()
    coordinated = cast(RepositoryBundle, _CoordinatedRepositories(repositories, coordinator))
    service = IncidentService(
        coordinated,
        SessionService(coordinated),
        config=config,
    )

    first, second = await asyncio.wait_for(
        asyncio.gather(
            service.ingest(batch(("AlertA", "AlertB"))),
            service.ingest(batch(("AlertB", "AlertA"))),
        ),
        timeout=5,
    )

    assert len(first) == len(second) == 2
    assert [result.incident_id for result in first] == list(
        reversed([result.incident_id for result in second])
    )


async def test_concurrent_duplicate_firing_creates_one_incident_and_one_run(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if the read-before-write race bypassed database uniqueness."""
    organization_id, cluster, token, _ = await _organization_cluster_and_token(repositories)
    headers = {"X-Tianji-Webhook-Token": token}

    async with _client(repositories) as client:
        first, second = await asyncio.gather(
            client.post("/v1/alerts/alertmanager", json=_payload(cluster), headers=headers),
            client.post("/v1/alerts/alertmanager", json=_payload(cluster), headers=headers),
        )

    assert first.status_code == second.status_code == 202
    results = [first.json()["results"][0], second.json()["results"][0]]
    assert results[0]["incident_id"] == results[1]["incident_id"]
    assert sorted(result["created_new_run"] for result in results) == [False, True]
    counts = await repositories._database.fetch_all(  # type: ignore[attr-defined]
        """
        SELECT
            (SELECT count(*) FROM incidents WHERE organization_id = %s) AS incidents,
            (
                SELECT count(*) FROM agent_runs r
                JOIN conversations c ON c.id = r.conversation_id
                WHERE c.organization_id = %s
            ) AS runs
        """,
        (organization_id, organization_id),
    )
    assert counts[0]["incidents"] == 1
    assert counts[0]["runs"] == 1


async def test_volatile_labels_and_order_deduplicate_through_api(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if configured exclusions or canonical sorting were ignored."""
    _, cluster, token, _ = await _organization_cluster_and_token(repositories)
    headers = {"X-Tianji-Webhook-Token": token}
    first_labels = {
        "alertname": "HighLatency",
        "cluster": cluster,
        "service": "checkout",
        "pod": "checkout-abc",
    }
    second_labels = {
        "pod": "checkout-def",
        "service": "checkout",
        "cluster": cluster,
        "alertname": "HighLatency",
    }

    async with _client(repositories) as client:
        first = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, labels=first_labels),
            headers=headers,
        )
        second = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, labels=second_labels),
            headers=headers,
        )

    assert first.status_code == second.status_code == 202
    assert first.json()["results"][0]["incident_id"] == second.json()["results"][0]["incident_id"]


async def test_production_settings_configure_cluster_and_volatile_identity_labels(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if administrators could configure identity labels only in test code."""
    _, cluster, token, _ = await _organization_cluster_and_token(repositories)
    settings = Settings(
        database_url=DATABASE_URL,
        alertmanager_cluster_label_keys=("cluster_id",),
        alertmanager_volatile_label_keys=frozenset({"pod"}),
    )
    app = create_app(settings, repositories=repositories)
    first_labels = {
        "alertname": "HighLatency",
        "cluster_id": cluster,
        "service": "checkout",
        "pod": "checkout-abc",
    }
    second_labels = {
        "pod": "checkout-def",
        "service": "checkout",
        "cluster_id": cluster,
        "alertname": "HighLatency",
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        first = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, labels=first_labels),
            headers={"X-Tianji-Webhook-Token": token},
        )
        second = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster, labels=second_labels),
            headers={"X-Tianji-Webhook-Token": token},
        )

    assert first.status_code == second.status_code == 202
    assert first.json()["results"][0]["incident_id"] == second.json()["results"][0]["incident_id"]


async def test_cross_organization_cluster_is_rejected_without_incident(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if the token's organization scope was not enforced at cluster lookup."""
    organization_id, _, token, _ = await _organization_cluster_and_token(repositories)
    foreign = await repositories.organizations.create(
        slug=f"foreign-{uuid4().hex}", name="Foreign Organization"
    )
    cluster = ClusterRecord.new(
        organization_id=foreign.id,
        external_id=f"foreign-cluster-{uuid4().hex}",
        name="Foreign Cluster",
    )
    await repositories.clusters.add(cluster)

    async with _client(repositories) as client:
        response = await client.post(
            "/v1/alerts/alertmanager",
            json=_payload(cluster.external_id),
            headers={"X-Tianji-Webhook-Token": token},
        )

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid alert payload"}
    incidents = await repositories._database.fetch_all(  # type: ignore[attr-defined]
        "SELECT id FROM incidents WHERE organization_id = %s", (organization_id,)
    )
    assert incidents == []


@pytest.mark.parametrize(
    "payload_change",
    [
        {"startsAt": "not-a-timestamp"},
        {"status": "unknown"},
        {"labels": {"cluster": "placeholder"}},
    ],
)
async def test_malformed_alert_returns_sanitized_unprocessable_response(
    repositories: PostgresRepositories,
    payload_change: Mapping[str, object],
) -> None:
    """Would fail if untrusted validation details were reflected by the public API."""
    organization_id, cluster, token, _ = await _organization_cluster_and_token(repositories)
    payload = _payload(cluster)
    alert = payload["alerts"][0]
    assert isinstance(alert, dict)
    alert.update(payload_change)
    if payload_change.get("labels") == {"cluster": "placeholder"}:
        alert["labels"] = {"cluster": cluster}

    async with _client(repositories) as client:
        response = await client.post(
            "/v1/alerts/alertmanager",
            json=payload,
            headers={"X-Tianji-Webhook-Token": token},
        )

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid alert payload"}
    incidents = await repositories._database.fetch_all(  # type: ignore[attr-defined]
        "SELECT id FROM incidents WHERE organization_id = %s", (organization_id,)
    )
    assert incidents == []


async def test_plaintext_credential_secret_is_never_persisted(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if webhook credentials stored recoverable presented tokens."""
    _, _, presented_token, credential = await _organization_cluster_and_token(repositories)
    secret = presented_token.rsplit(".", 1)[1]

    rows = await repositories._database.fetch_all(  # type: ignore[attr-defined]
        "SELECT * FROM webhook_credentials WHERE id = %s", (credential.id,)
    )
    serialized = json.dumps(rows[0], default=str, sort_keys=True)
    assert secret not in serialized
    assert presented_token not in serialized
    assert rows[0]["token_id"] == credential.token_id
    assert rows[0]["secret_hash"] != secret.encode()


async def test_persisted_webhook_data_is_redacted_and_bounded(
    repositories: PostgresRepositories,
) -> None:
    """Would fail if snapshots or incident events retained raw secrets or huge annotations."""
    organization_id, cluster, token, _ = await _organization_cluster_and_token(repositories)
    secret = f"raw-secret-{uuid4().hex}"
    payload = _payload(
        cluster,
        labels={
            "alertname": "HighLatency",
            "cluster": cluster,
            "service": "checkout",
            "api_key": secret,
        },
        annotations={
            "authorization": f"Bearer {secret}",
            "description": "x" * 20_000,
        },
    )

    async with _client(repositories) as client:
        response = await client.post(
            "/v1/alerts/alertmanager",
            json=payload,
            headers={"X-Tianji-Webhook-Token": token},
        )

    assert response.status_code == 202
    incident_id = response.json()["results"][0]["incident_id"]
    rows = await repositories._database.fetch_all(  # type: ignore[attr-defined]
        """
        SELECT payload::text AS payload FROM incidents WHERE id = %s
        UNION ALL
        SELECT payload::text AS payload FROM application_events WHERE aggregate_id = %s
        UNION ALL
        SELECT context::text AS payload FROM conversations WHERE organization_id = %s
        UNION ALL
        SELECT snapshot::text AS payload FROM agent_runs r
        JOIN conversations c ON c.id = r.conversation_id
        WHERE c.organization_id = %s
        """,
        (incident_id, incident_id, organization_id, organization_id),
    )
    persisted = "\n".join(row["payload"] for row in rows)
    assert secret not in persisted
    assert "[REDACTED]" in persisted
    assert max(len(row["payload"].encode("utf-8")) for row in rows) < 40_000
