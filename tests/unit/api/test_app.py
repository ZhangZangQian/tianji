from types import SimpleNamespace
from typing import Any, cast

from fastapi.testclient import TestClient

from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.config import Settings


def test_healthz_reports_service_identity() -> None:
    repositories = cast(Any, SimpleNamespace(webhook_credentials=object()))
    app = create_app(
        Settings(database_url="postgresql://unused"), repositories=repositories
    )
    response = TestClient(app).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "tianji-ops-agent"}
