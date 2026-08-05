from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
import uvicorn
from fastapi import FastAPI
from websockets.exceptions import ConnectionClosedError

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.api.executor_connection import install_executor_connection_route
from tianji_ops_agent.executor.outbound import ExecutorIdentity, OutboundExecutorClient
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult


class _Handler:
    async def handle(self, request: ExecuteRequest) -> ExecuteResult:
        raise AssertionError(f"rejected Executor received request: {request.call_id}")


async def _wait_until(predicate: Callable[[], bool], *, timeout: float = 5) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def _start_server() -> tuple[uvicorn.Server, asyncio.Task[None], str]:
    app = FastAPI()
    app.state.cluster_gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a", "executor-a"),
        )
    )
    install_executor_connection_route(app)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="error")
    )
    task = asyncio.create_task(server.serve(), name="rejection-control-plane")
    await _wait_until(lambda: server.started and bool(server.servers))
    port = next(iter(server.servers)).sockets[0].getsockname()[1]
    return server, task, f"ws://127.0.0.1:{port}/v1/executors/connect"


async def _stop_server(server: uvicorn.Server, task: asyncio.Task[None]) -> None:
    server.should_exit = True
    await asyncio.wait_for(asyncio.shield(task), timeout=5)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("identity", "token"),
    [
        (ExecutorIdentity("org-1", "cluster-a", "executor-a"), "invalid-token"),
        (ExecutorIdentity("org-1", "cluster-b", "executor-b"), "token-a"),
    ],
    ids=["invalid-token", "bound-identity-mismatch"],
)
async def test_policy_close_ends_real_outbound_reconnect_loop(
    identity: ExecutorIdentity,
    token: str,
) -> None:
    """Would fail if a production 1008 rejection were retried as a transient disconnect."""
    server, server_task, url = await _start_server()
    client = OutboundExecutorClient(identity=identity, handler=_Handler())
    try:
        with pytest.raises(ConnectionClosedError) as raised:
            await asyncio.wait_for(client.run_forever(url, token), timeout=1)
        assert raised.value.rcvd is not None
        assert raised.value.rcvd.code == 1008
    finally:
        await _stop_server(server, server_task)
