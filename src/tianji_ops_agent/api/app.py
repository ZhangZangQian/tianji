from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from tianji_ops_agent.api.dependencies import JwtActorResolver
from tianji_ops_agent.api.routes_admin import AdminRouteServices
from tianji_ops_agent.api.routes_admin import router as admin_router
from tianji_ops_agent.api.routes_alerts import AlertRouteServices
from tianji_ops_agent.api.routes_alerts import router as alerts_router
from tianji_ops_agent.api.routes_approvals import ApprovalRouteServices
from tianji_ops_agent.api.routes_approvals import router as approvals_router
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.api.routes_chat import router as chat_router
from tianji_ops_agent.config import Settings, get_settings
from tianji_ops_agent.incidents.service import (
    IncidentIngestionConfig,
    IncidentService,
    WebhookAuthenticator,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import PostgresRepositories, RepositoryBundle

_WEB_ROOT = Path(__file__).resolve().parent.parent / "web"
_templates = Jinja2Templates(directory=_WEB_ROOT / "templates")


def create_app(
    settings: Settings | None = None,
    *,
    repositories: RepositoryBundle | None = None,
    incident_config: IncidentIngestionConfig | None = None,
    approval_services: ApprovalRouteServices | None = None,
    chat_services: ChatRouteServices | None = None,
    admin_services: AdminRouteServices | None = None,
    actor_resolver: JwtActorResolver | None = None,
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
    if chat_services is not None:
        app.state.chat_route_services = chat_services
    if admin_services is not None:
        app.state.admin_route_services = admin_services
    if actor_resolver is not None:
        app.state.actor_resolver = actor_resolver
    if repositories is not None:
        _bind_alert_services(app, repositories, config=resolved_incident_config)
    app.mount("/static", StaticFiles(directory=_WEB_ROOT / "static"), name="static")
    app.include_router(alerts_router)
    app.include_router(approvals_router)
    app.include_router(chat_router)
    app.include_router(admin_router)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def workbench(request: Request) -> HTMLResponse:
        return _templates.TemplateResponse(request=request, name="index.html")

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
