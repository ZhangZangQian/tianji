from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tianji_ops_agent.api.routes_alerts import AlertRouteServices
from tianji_ops_agent.api.routes_alerts import router as alerts_router
from tianji_ops_agent.api.routes_approvals import ApprovalRouteServices
from tianji_ops_agent.api.routes_approvals import router as approvals_router
from tianji_ops_agent.config import Settings, get_settings
from tianji_ops_agent.incidents.service import (
    IncidentIngestionConfig,
    IncidentService,
    WebhookAuthenticator,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import PostgresRepositories, RepositoryBundle


def create_app(
    settings: Settings | None = None,
    *,
    repositories: RepositoryBundle | None = None,
    incident_config: IncidentIngestionConfig | None = None,
    approval_services: ApprovalRouteServices | None = None,
) -> FastAPI:
    resolved = settings or get_settings()
    resolved_incident_config = incident_config or IncidentIngestionConfig(
        cluster_label_keys=resolved.alertmanager_cluster_label_keys,
        volatile_label_keys=resolved.alertmanager_volatile_label_keys,
        alert_name_label=resolved.alertmanager_alert_name_label,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if repositories is not None:
            yield
            return
        database = PostgresDatabase.from_dsn(resolved.database_url)
        await database.open()
        try:
            _bind_alert_services(
                app,
                PostgresRepositories(database),
                config=resolved_incident_config,
            )
            yield
        finally:
            await database.close()

    app = FastAPI(title="Tianji Operations Agent", lifespan=lifespan)
    if approval_services is not None:
        app.state.approval_route_services = approval_services
    if repositories is not None:
        _bind_alert_services(app, repositories, config=resolved_incident_config)
    app.include_router(alerts_router)
    app.include_router(approvals_router)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": resolved.service_name}

    return app


def _bind_alert_services(
    app: FastAPI,
    repositories: RepositoryBundle,
    *,
    config: IncidentIngestionConfig | None,
) -> None:
    sessions = SessionService(repositories)
    app.state.alert_route_services = AlertRouteServices(
        authenticator=WebhookAuthenticator(repositories.webhook_credentials),
        incidents=IncidentService(
            repositories,
            sessions,
            config=config,
        ),
    )
