from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from fastapi.testclient import TestClient

from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.config import Settings


def _client(dist: Path) -> TestClient:
    repositories = cast(Any, SimpleNamespace(webhook_credentials=object()))
    app = create_app(
        Settings(database_url="postgresql://unused"),
        repositories=repositories,
        web_dist=dist,
    )
    return TestClient(app)


def _built_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text(
        '<!doctype html><div id="root"></div><script src="/assets/app-abc123.js"></script>',
        encoding="utf-8",
    )
    (assets / "app-abc123.js").write_text("globalThis.workbenchLoaded = true;", encoding="utf-8")
    return dist


def test_workbench_serves_built_vite_index(tmp_path: Path) -> None:
    response = _client(_built_dist(tmp_path)).get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert '<div id="root"></div>' in response.text


def test_hashed_asset_is_served_with_correct_content_type(tmp_path: Path) -> None:
    response = _client(_built_dist(tmp_path)).get("/assets/app-abc123.js")

    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    assert response.text == "globalThis.workbenchLoaded = true;"


def test_client_route_falls_back_to_spa_index(tmp_path: Path) -> None:
    response = _client(_built_dist(tmp_path)).get("/operations")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert '<div id="root"></div>' in response.text


def test_unknown_v1_route_never_falls_back_to_html(tmp_path: Path) -> None:
    response = _client(_built_dist(tmp_path)).get("/v1/not-a-route")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Not Found"}


def test_missing_asset_returns_404_instead_of_index(tmp_path: Path) -> None:
    response = _client(_built_dist(tmp_path)).get("/assets/missing.js")

    assert response.status_code == 404
    assert '<div id="root"></div>' not in response.text


def test_missing_frontend_build_reports_service_unavailable(tmp_path: Path) -> None:
    response = _client(tmp_path / "missing-dist").get("/workspace")

    assert response.status_code == 503
    assert response.json() == {"detail": "Workbench build unavailable"}
