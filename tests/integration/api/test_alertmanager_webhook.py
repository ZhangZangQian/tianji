from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.api.routes_alerts import _authenticated_json
from tianji_ops_agent.config import Settings
from tianji_ops_agent.incidents.service import IncidentIngestionConfig
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import (
    ClusterRecord,
    PostgresRepositories,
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
        iterations=2_000,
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


def _request(body: bytes) -> Request:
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
            "headers": [],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
        },
        receive,
    )


def _exception_tree_text(error: BaseException) -> str:
    pending: list[BaseException] = [error]
    seen: set[int] = set()
    surfaces: list[str] = []
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        surfaces.extend((str(current), repr(current), repr(current.args), repr(vars(current))))
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)
    return "\n".join(surfaces)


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


async def test_malformed_json_exception_tree_does_not_retain_raw_body() -> None:
    """Would fail if logging the sanitized HTTP error could still expose its parse cause."""
    secret = "raw-body-secret-marker"

    with pytest.raises(HTTPException) as caught:
        await _authenticated_json(_request(f'{{"secret":"{secret}"'.encode()))

    assert caught.value.status_code == 400
    assert secret not in _exception_tree_text(caught.value)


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
