"""Agent tool calls recover promptly after a control-plane restart."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime

import pytest
import uvicorn
from fastapi import FastAPI
from langchain_core.messages import ToolMessage
from pydantic import BaseModel

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.agent.tool_adapters import ToolAdapterContext, build_tool_adapters
from tianji_ops_agent.api.executor_connection import install_executor_connection_route
from tianji_ops_agent.domain.models import Actor, RiskLevel, Scope, ToolCall, ToolResult
from tianji_ops_agent.executor.outbound import ExecutorIdentity, OutboundExecutorClient
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult
from tianji_ops_agent.tools.builtins import ResourceQueryInput
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.policy import DefaultPolicyEngine
from tianji_ops_agent.tools.registry import ToolRegistry, ToolSpec


class _Handler:
    async def handle(self, request: ExecuteRequest) -> ExecuteResult:
        return ExecuteResult(
            protocol_version=request.protocol_version,
            call_id=request.call_id,
            completed_at=datetime(2026, 8, 9, tzinfo=UTC),
            result=ToolResult.succeeded(summary="pods listed after reconnect"),
        )


class _Audit:
    async def append(self, event: object) -> None:
        del event


async def _wait_until(predicate: Callable[[], bool], *, timeout: float = 5) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def _start_control_plane(
    gateway: ClusterGateway, port: int
) -> tuple[uvicorn.Server, asyncio.Task[None]]:
    app = FastAPI()
    app.state.cluster_gateway = gateway
    install_executor_connection_route(app)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="error")
    )
    task = asyncio.create_task(server.serve(), name="reconnect-control-plane")
    await _wait_until(lambda: server.started and bool(server.servers))
    return server, task


async def _stop_control_plane(server: uvicorn.Server, task: asyncio.Task[None]) -> None:
    server.should_exit = True
    await asyncio.wait_for(asyncio.shield(task), timeout=5)


async def _reject_first_handshake(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    del reader
    writer.close()
    await writer.wait_closed()


@pytest.mark.asyncio
async def test_agent_resource_query_recovers_promptly_after_control_plane_restart(
    unused_tcp_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail with the original no-authenticated-Executor error during reconnect backoff."""
    monkeypatch.setattr("websockets.client.random.random", lambda: 1.0)
    gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token(
                "org-1", "cluster-a", "token-a", "executor-cluster-a"
            ),
        ),
        read_only_tools=frozenset({"resource_query"}),
    )
    registry = ToolRegistry()

    async def resource_query(_: BaseModel, call: ToolCall) -> ToolResult:
        assert call.scope.cluster is not None
        return await gateway.execute(call.scope.cluster, call, locale="zh-CN")

    registry.register(
        ToolSpec(
            name="resource_query",
            input_model=ResourceQueryInput,
            capability="read",
            default_risk=RiskLevel.READ,
            reversible=True,
            supports_dry_run=False,
        ),
        contextual_implementation=resource_query,
    )
    tool_gateway = ToolGateway(registry, DefaultPolicyEngine(), _Audit())
    resource_query_tool = build_tool_adapters(
        tool_gateway,
        registry.specs(),
        ToolAdapterContext(
            actor=Actor(
                id="operator-1",
                organization_id="org-1",
                roles=frozenset(
                    {"operator", "environment:local", "cluster:cluster-a", "namespace:default"}
                ),
            ),
            scope=Scope(
                organization_id="org-1",
                environment="local",
                cluster="cluster-a",
                namespaces=("default",),
            ),
            locale="zh-CN",
        ),
    )[0]

    first_attempt = asyncio.Event()

    async def reject_and_record(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        first_attempt.set()
        await _reject_first_handshake(reader, writer)

    unavailable_server = await asyncio.start_server(
        reject_and_record, "127.0.0.1", unused_tcp_port
    )
    control_plane_url = f"ws://127.0.0.1:{unused_tcp_port}/v1/executors/connect"
    client_task = asyncio.create_task(
        OutboundExecutorClient(
            identity=ExecutorIdentity("org-1", "cluster-a", "executor-cluster-a"),
            handler=_Handler(),
            heartbeat_interval_seconds=60,
        ).run_forever(control_plane_url, "token-a"),
        name="recovering-executor",
    )
    server: uvicorn.Server | None = None
    server_task: asyncio.Task[None] | None = None
    try:
        await asyncio.wait_for(first_attempt.wait(), timeout=1)
        unavailable_server.close()
        await unavailable_server.wait_closed()
        server, server_task = await _start_control_plane(gateway, unused_tcp_port)
        await asyncio.sleep(1.5)

        response = await resource_query_tool.ainvoke(
            {
                "name": "resource_query",
                "args": {
                    "operation": "list",
                    "kind": "Pod",
                    "namespace": "default",
                },
                "id": "call-after-restart",
                "type": "tool_call",
            }
        )

        assert isinstance(response, ToolMessage)
        result = json.loads(response.content)
        assert result["summary"] != "没有可用的已认证 Executor 连接。"
        assert result["status"] == "success", result["summary"]
        assert gateway.connection_health("cluster-a").connected is True
    finally:
        unavailable_server.close()
        await unavailable_server.wait_closed()
        client_task.cancel()
        with suppress(asyncio.CancelledError):
            await client_task
        if server is not None and server_task is not None:
            await _stop_control_plane(server, server_task)
