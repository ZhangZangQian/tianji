from __future__ import annotations

import importlib
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import SecretStr

from tianji_ops_agent.agent.composition_contracts import (
    RuntimeComposition,
    RuntimeCompositionBuilder,
)
from tianji_ops_agent.agent.model_profiles import load_model_profiles
from tianji_ops_agent.api.composition import RuntimeCompositionFactory
from tianji_ops_agent.api.dependencies import JwtActorResolver
from tianji_ops_agent.api.executor_connection import install_executor_connection_route
from tianji_ops_agent.api.routes_admin import AdminRouteServices
from tianji_ops_agent.api.routes_admin import router as admin_router
from tianji_ops_agent.api.routes_alerts import AlertRouteServices
from tianji_ops_agent.api.routes_alerts import router as alerts_router
from tianji_ops_agent.api.routes_approvals import ApprovalRouteServices
from tianji_ops_agent.api.routes_approvals import router as approvals_router
from tianji_ops_agent.api.routes_chat import ChatRouteServices
from tianji_ops_agent.api.routes_chat import router as chat_router
from tianji_ops_agent.config import Settings, get_settings
from tianji_ops_agent.i18n import tr
from tianji_ops_agent.i18n.catalog import CATALOG
from tianji_ops_agent.i18n.locale import normalize_locale
from tianji_ops_agent.incidents.service import (
    IncidentIngestionConfig,
    IncidentService,
    WebhookAuthenticator,
)
from tianji_ops_agent.sessions.service import SessionService
from tianji_ops_agent.skills.registry import (
    RepositorySkillResolver,
    SkillRegistry,
    SkillRepositoryReader,
)
from tianji_ops_agent.skills.service import SkillService
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import PostgresRepositories, RepositoryBundle

_WEB_ROOT = Path(__file__).resolve().parent.parent / "web"
_CLIENT_ROUTES = ("/", "/workspace", "/sessions", "/operations", "/approvals", "/incidents", "/admin")


def create_app(
    settings: Settings | None = None,
    *,
    repositories: RepositoryBundle | None = None,
    incident_config: IncidentIngestionConfig | None = None,
    approval_services: ApprovalRouteServices | None = None,
    chat_services: ChatRouteServices | None = None,
    admin_services: AdminRouteServices | None = None,
    actor_resolver: JwtActorResolver | None = None,
    runtime_composition_factory: RuntimeCompositionBuilder | None = None,
    web_dist: Path | None = None,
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
            try:
                yield
            finally:
                await _shutdown_app_services(app)
            return
        database = PostgresDatabase.from_dsn(resolved.database_url)
        await database.open()
        try:
            await database.apply_migrations(resolved.migrations_path)
            production_repositories = PostgresRepositories(database)
            _bind_alert_services(app, production_repositories, config=resolved_incident_config)
            factory = runtime_composition_factory or _load_runtime_composition_factory(resolved)
            await _bind_production_services(
                app,
                settings=resolved,
                database=database,
                repositories=production_repositories,
                factory=factory,
            )
            try:
                yield
            finally:
                await _shutdown_app_services(app)
        finally:
            await database.close()

    app = FastAPI(title="Tianji Operations Agent", lifespan=lifespan)

    @app.middleware("http")
    async def _set_request_locale(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.locale = normalize_locale(request.headers.get("Accept-Language"))
        return await call_next(request)

    install_executor_connection_route(app)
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
    app.include_router(alerts_router)
    app.include_router(approvals_router)
    app.include_router(chat_router)
    app.include_router(admin_router)

    @app.exception_handler(RequestValidationError)
    async def _localized_validation_errors(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        locale = getattr(request.state, "locale", "en-US")
        translated = []
        for error in exc.errors():
            raw_msg = error.get("msg", "")
            candidate = raw_msg.removeprefix("Value error, ")
            translated.append(
                {**error, "msg": tr(candidate, locale) if candidate in CATALOG else raw_msg}
            )
        return JSONResponse(status_code=422, content={"detail": jsonable_encoder(translated)})

    _bind_workbench_assets(app, web_dist or _WEB_ROOT / "dist")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": resolved.service_name}

    return app


def _bind_workbench_assets(app: FastAPI, dist: Path) -> None:
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="workbench-assets")

    async def workbench() -> Response:
        index = dist / "index.html"
        if not index.is_file():
            return JSONResponse(
                status_code=503,
                content={"detail": "Workbench build unavailable"},
            )
        return FileResponse(index, media_type="text/html")

    for path in _CLIENT_ROUTES:
        app.add_api_route(path, workbench, methods=["GET"], include_in_schema=False)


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


async def _bind_production_services(
    app: FastAPI,
    *,
    settings: Settings,
    database: PostgresDatabase,
    repositories: PostgresRepositories,
    factory: RuntimeCompositionBuilder,
) -> None:
    actor_resolver = _configured_actor_resolver(settings)
    model_profiles = load_model_profiles(settings.model_profiles_path)
    if settings.default_model_profile not in model_profiles:
        raise RuntimeError(
            f"default model profile is not configured: {settings.default_model_profile}"
        )
    trusted_skill_registry = SkillRegistry(settings.skills_root)
    skill_registry = RepositorySkillResolver(
        trusted_registry=trusted_skill_registry,
        installed_root=settings.data_root / "skills",
        repositories=cast(SkillRepositoryReader, repositories),
    )
    composition = await factory.build(
        settings=settings,
        database=database,
        repositories=repositories,
        model_profiles=model_profiles,
        skill_registry=skill_registry,
    )
    sessions = SessionService(repositories)
    app.state.actor_resolver = actor_resolver
    app.state.runtime_composition = composition
    if composition.cluster_gateway is not None:
        app.state.cluster_gateway = composition.cluster_gateway
    app.state.chat_route_services = ChatRouteServices(
        sessions=sessions,
        runtime=composition.runtime,
        agent_profile=settings.default_agent_profile,
        model_profile=settings.default_model_profile,
    )
    alert_services = getattr(app.state, "alert_route_services", None)
    if isinstance(alert_services, AlertRouteServices):
        app.state.alert_route_services = AlertRouteServices(
            authenticator=alert_services.authenticator,
            incidents=alert_services.incidents,
            start_run=app.state.chat_route_services.start_alert_run,
        )
    app.state.admin_route_services = AdminRouteServices(
        repositories=repositories,
        model_profiles=dict(model_profiles),
        skill_registry=trusted_skill_registry,
        skill_service=SkillService(data_root=settings.data_root, repositories=repositories),
        cluster_gateway=composition.cluster_gateway,
    )
    app.state.approval_route_services = ApprovalRouteServices(
        approvals=composition.approvals,
        actor_resolver=actor_resolver,
    )


def _configured_actor_resolver(settings: Settings) -> JwtActorResolver:
    missing = [
        name
        for name, value in (
            ("jwt_signing_key", settings.jwt_signing_key),
            ("jwt_issuer", settings.jwt_issuer),
            ("jwt_audience", settings.jwt_audience),
        )
        if value is None
    ]
    if missing:
        raise RuntimeError(f"production authentication settings are missing: {', '.join(missing)}")
    key = cast(SecretStr, settings.jwt_signing_key)
    issuer = cast(str, settings.jwt_issuer)
    audience = cast(str, settings.jwt_audience)
    return JwtActorResolver(
        key=key.get_secret_value(),
        issuer=issuer,
        audience=audience,
        algorithms=settings.jwt_algorithms,
    )


def _load_runtime_composition_factory(settings: Settings) -> RuntimeCompositionBuilder:
    reference = settings.runtime_composition_factory
    if reference is None:
        return RuntimeCompositionFactory()
    module_name, separator, attribute = reference.partition(":")
    if not separator or not module_name or not attribute:
        raise RuntimeError("runtime composition factory must use 'module:attribute' syntax")
    try:
        candidate = getattr(importlib.import_module(module_name), attribute)
    except (ImportError, AttributeError) as exc:
        raise RuntimeError(f"cannot load runtime composition factory: {reference}") from exc
    if isinstance(candidate, type):
        candidate = candidate()
    if not hasattr(candidate, "build"):
        raise RuntimeError("runtime composition factory must expose async build()")
    return cast(RuntimeCompositionBuilder, candidate)


async def _shutdown_app_services(app: FastAPI) -> None:
    chat_services = getattr(app.state, "chat_route_services", None)
    composition = getattr(app.state, "runtime_composition", None)
    try:
        if isinstance(chat_services, ChatRouteServices):
            await chat_services.shutdown()
    finally:
        if isinstance(composition, RuntimeComposition):
            await composition.close()
