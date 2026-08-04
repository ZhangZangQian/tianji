"""Minimal production process for one in-cluster Executor identity and credential context."""

from __future__ import annotations

import inspect
import os
import urllib.request
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Protocol

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.responses import Response

from tianji_ops_agent.executor.kubernetes import InClusterKubernetesFacade


class ExecutorSettings(BaseSettings):
    """Non-secret identity bound to one Executor deployment."""

    model_config = SettingsConfigDict(env_prefix="TIANJI_EXECUTOR_", extra="ignore")

    cluster_id: str = Field(min_length=1, max_length=128)
    executor_id: str = Field(min_length=1, max_length=128)
    service_name: str = "tianji-ops-agent-executor"


class ClosableFacade(Protocol):
    async def close(self) -> None: ...


type FacadeFactory = Callable[[], ClosableFacade | Awaitable[ClosableFacade]]


def create_app(
    settings: ExecutorSettings | None = None,
    *,
    facade_factory: FacadeFactory | None = None,
) -> FastAPI:
    """Load only in-cluster Kubernetes credentials and expose process probes."""
    resolved = settings or ExecutorSettings()  # type: ignore[call-arg]
    factory = facade_factory or InClusterKubernetesFacade.create

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        created = factory()
        facade = await created if inspect.isawaitable(created) else created
        app.state.kubernetes_facade = facade
        app.state.ready = True
        try:
            yield
        finally:
            app.state.ready = False
            await facade.close()

    app = FastAPI(title="Tianji Cluster Executor", lifespan=lifespan)
    app.state.ready = False

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {
            "status": "ok",
            "service": resolved.service_name,
            "cluster_id": resolved.cluster_id,
            "executor_id": resolved.executor_id,
        }

    @app.get("/readyz")
    async def readyz() -> Response:
        if not app.state.ready:
            return JSONResponse(status_code=503, content={"status": "not_ready"})
        return JSONResponse(content={"status": "ready", "cluster_id": resolved.cluster_id})

    return app


def healthcheck() -> None:
    """Container HEALTHCHECK client without adding curl to the runtime image."""
    url = os.environ.get("TIANJI_EXECUTOR_HEALTH_URL", "http://127.0.0.1:8081/healthz")
    with urllib.request.urlopen(url, timeout=3) as response:
        if response.status != 200:
            raise SystemExit(1)


if __name__ == "__main__":
    healthcheck()
