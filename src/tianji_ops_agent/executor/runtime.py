"""Minimal production process for one in-cluster Executor identity and credential context."""

from __future__ import annotations

import inspect
import os
import urllib.request
from asyncio import CancelledError, Task, create_task
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Protocol, cast

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.responses import Response

from tianji_ops_agent.executor.client import KubernetesRequestHandler
from tianji_ops_agent.executor.kubernetes import (
    InClusterKubernetesFacade,
    KubernetesExecutor,
    KubernetesFacade,
)
from tianji_ops_agent.executor.outbound import ExecutorIdentity, OutboundExecutorClient
from tianji_ops_agent.executor.sandbox import ShellKubernetesFacade, ShellSandbox


class ExecutorSettings(BaseSettings):
    """Non-secret identity bound to one Executor deployment."""

    model_config = SettingsConfigDict(env_prefix="TIANJI_EXECUTOR_", extra="ignore")

    cluster_id: str = Field(min_length=1, max_length=128)
    executor_id: str = Field(min_length=1, max_length=128)
    organization_id: str = Field(default="pilot-org", min_length=1, max_length=128)
    control_plane_url: str | None = None
    token: SecretStr | None = None
    shell_sandbox_image: str | None = Field(
        default=None,
        pattern=r"^[^\s@]+@sha256:[0-9a-f]{64}$",
    )
    service_name: str = "tianji-ops-agent-executor"

    @model_validator(mode="after")
    def validate_connection_settings(self) -> ExecutorSettings:
        if self.control_plane_url is not None and self.token is None:
            raise ValueError("executor token is required with a control-plane URL")
        if self.token is not None and self.control_plane_url is None:
            raise ValueError("control-plane URL is required with an executor token")
        if self.control_plane_url is not None and self.shell_sandbox_image is None:
            raise ValueError("shell sandbox image is required with a control-plane URL")
        return self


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
        connection_task: Task[None] | None = None
        if resolved.control_plane_url is not None:
            handler = KubernetesRequestHandler(
                KubernetesExecutor(cast(KubernetesFacade, facade)),
                shell_sandbox=ShellSandbox(
                    cast(ShellKubernetesFacade, facade),
                    image=cast(str, resolved.shell_sandbox_image),
                ),
            )
            client = OutboundExecutorClient(
                identity=ExecutorIdentity(
                    resolved.organization_id,
                    resolved.cluster_id,
                    resolved.executor_id,
                ),
                handler=handler,
            )
            connection_task = create_task(
                client.run_forever(
                    resolved.control_plane_url,
                    cast(SecretStr, resolved.token).get_secret_value(),
                ),
                name=f"tianji-executor-connection:{resolved.cluster_id}",
            )
            connection_task.add_done_callback(lambda _: setattr(app.state, "ready", False))
            app.state.outbound_connection_task = connection_task
        app.state.ready = True
        try:
            yield
        finally:
            app.state.ready = False
            if connection_task is not None:
                if connection_task.done():
                    connection_task.exception()
                else:
                    connection_task.cancel()
                    try:
                        await connection_task
                    except CancelledError:
                        pass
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
