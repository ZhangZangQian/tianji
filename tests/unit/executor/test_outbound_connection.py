from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.domain.models import Actor, Scope, ToolCall, ToolResult
from tianji_ops_agent.executor.outbound import (
    ExecutorControlPlaneSession,
    ExecutorIdentity,
    OutboundExecutorClient,
)
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult, ExecutorHeartbeat


class _Socket:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    async def send_json(self, message: dict[str, object]) -> None:
        self.messages.append(message)


class _Connection:
    def __init__(self, incoming: list[dict[str, object]]) -> None:
        self._incoming = [json.dumps(item) for item in incoming]
        self.sent: list[dict[str, object]] = []

    async def send(self, message: str) -> None:
        self.sent.append(json.loads(message))

    async def recv(self) -> str:
        if not self._incoming:
            raise StopAsyncIteration
        return self._incoming.pop(0)


class _Handler:
    async def handle(self, request: ExecuteRequest) -> ExecuteResult:
        return ExecuteResult(
            protocol_version=request.protocol_version,
            call_id=request.call_id,
            completed_at="2026-08-05T00:00:01Z",
            result=ToolResult.succeeded(summary="handled"),
        )


def _gateway(now: datetime) -> ClusterGateway:
    return ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a", "executor-a"),
            ClusterTokenBinding.from_token("org-1", "cluster-b", "token-b", "executor-b"),
        ),
        read_only_tools=frozenset({"resource_query"}),
        clock=lambda: now,
    )


def _call(cluster_id: str) -> ToolCall:
    return ToolCall(
        id=f"call-{cluster_id}",
        name="resource_query",
        arguments={"operation": "get", "kind": "Deployment", "namespace": "payments", "name": "payments"},
        actor=Actor(id="operator-1", organization_id="org-1", roles=frozenset({"operator", "environment:staging", f"cluster:{cluster_id}", "namespace:payments"})),
        scope=Scope(organization_id="org-1", environment="staging", cluster=cluster_id, namespaces=("payments",)),
    )


@pytest.mark.asyncio
async def test_two_authenticated_executor_sessions_correlate_requests_and_heartbeats() -> None:
    """Would fail if a production outbound session could not connect two Executors concurrently."""
    now = datetime(2026, 8, 5, tzinfo=UTC)
    gateway = _gateway(now)
    socket_a, socket_b = _Socket(), _Socket()
    session_a = ExecutorControlPlaneSession.connect(
        gateway,
        socket=socket_a.send_json,
        identity=ExecutorIdentity("org-1", "cluster-a", "executor-a"),
        bearer_token="token-a",
        started_at=now,
    )
    session_b = ExecutorControlPlaneSession.connect(
        gateway,
        socket=socket_b.send_json,
        identity=ExecutorIdentity("org-1", "cluster-b", "executor-b"),
        bearer_token="token-b",
        started_at=now,
    )

    task_a = asyncio.create_task(gateway.execute("cluster-a", _call("cluster-a")))
    task_b = asyncio.create_task(gateway.execute("cluster-b", _call("cluster-b")))
    await asyncio.sleep(0.01)
    assert not task_a.done(), task_a.result() if task_a.done() else None
    assert not task_b.done(), task_b.result() if task_b.done() else None
    request_a = ExecuteRequest.model_validate(socket_a.messages[-1]["payload"])
    request_b = ExecuteRequest.model_validate(socket_b.messages[-1]["payload"])
    assert request_a.cluster_id == "cluster-a"
    assert request_b.cluster_id == "cluster-b"

    session_a.record_heartbeat(
        ExecutorHeartbeat(
            protocol_version="1", organization_id="org-1", cluster_id="cluster-a",
            executor_id="executor-a", connection_generation=session_a.connection.generation,
            sent_at=now + timedelta(seconds=1),
        )
    )
    session_a.accept_result(
        ExecuteResult(protocol_version="1", call_id=request_a.call_id, completed_at=now + timedelta(seconds=1), result=ToolResult.succeeded(summary="a"))
    )
    session_b.accept_result(
        ExecuteResult(protocol_version="1", call_id=request_b.call_id, completed_at=now + timedelta(seconds=1), result=ToolResult.succeeded(summary="b"))
    )
    assert (await task_a).summary == "a"
    assert (await task_b).summary == "b"
    assert gateway.connection_health("cluster-a").last_heartbeat_at == now + timedelta(seconds=1)


def test_executor_identity_rejects_caller_cluster_alias() -> None:
    """Would fail if a pilot CLI argument could claim a cluster other than its trusted deployment identity."""
    identity = ExecutorIdentity("org-1", "cluster-a", "executor-a")
    with pytest.raises(ValueError, match="cluster identity mismatch"):
        identity.require_cluster("cluster-b")


@pytest.mark.asyncio
async def test_outbound_executor_client_sends_trusted_hello_and_handles_only_its_cluster() -> None:
    """Would fail if an Executor accepted a caller-controlled target rather than its deployment identity."""
    identity = ExecutorIdentity("org-1", "cluster-a", "executor-a")
    request = ExecuteRequest(
        protocol_version="1", call_id="call-a", organization_id="org-1", cluster_id="cluster-a",
        tool="resource_query", arguments={"operation": "get"}, deadline="2026-08-05T00:01:00Z",
    )
    connection = _Connection(
        [
            {"type": "connected", "payload": {"organization_id": "org-1", "cluster_id": "cluster-a", "executor_id": "executor-a", "generation": "generation-a"}},
            {"type": "request", "payload": request.model_dump(mode="json")},
        ]
    )
    client = OutboundExecutorClient(identity=identity, handler=_Handler(), heartbeat_interval_seconds=60)
    await client.run_connection(connection)

    assert connection.sent[0]["type"] == "hello"
    assert connection.sent[0]["payload"]["cluster_id"] == "cluster-a"
    assert connection.sent[-1]["type"] == "result"
    assert connection.sent[-1]["payload"]["result"]["summary"] == "handled"


@pytest.mark.asyncio
async def test_permanent_control_plane_identity_rejection_ends_real_reconnect_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if a permanent identity rejection were retried forever as a transient close."""
    connection = _Connection(
        [
            {
                "type": "connected",
                "payload": {
                    "organization_id": "org-1",
                    "cluster_id": "cluster-b",
                    "executor_id": "executor-b",
                    "generation": "wrong-identity",
                },
            }
        ]
    )

    class _Connections:
        def __init__(self) -> None:
            self.used = False

        def __aiter__(self) -> _Connections:
            return self

        async def __anext__(self) -> _Connection:
            if self.used:
                raise StopAsyncIteration
            self.used = True
            return connection

    monkeypatch.setattr("websockets.asyncio.client.connect", lambda *args, **kwargs: _Connections())
    client = OutboundExecutorClient(
        identity=ExecutorIdentity("org-1", "cluster-a", "executor-a"), handler=_Handler()
    )

    with pytest.raises(ValueError, match="identity mismatch"):
        await client.run_forever("wss://control-plane.example/connect", "token-a")


@pytest.mark.asyncio
async def test_transient_connection_close_reconnects() -> None:
    """Would fail if a non-policy WebSocket close stopped the Executor reconnect loop."""
    connections = (_Connection([]), _Connection([]))

    class _Connections:
        def __init__(self) -> None:
            self.index = 0

        def __aiter__(self) -> _Connections:
            return self

        async def __anext__(self) -> _Connection:
            if self.index == len(connections):
                raise StopAsyncIteration
            connection = connections[self.index]
            self.index += 1
            return connection

    client = OutboundExecutorClient(
        identity=ExecutorIdentity("org-1", "cluster-a", "executor-a"), handler=_Handler()
    )
    attempts: list[int] = []

    async def run_connection(connection: _Connection) -> None:
        del connection
        attempts.append(len(attempts))
        if len(attempts) == 1:
            raise ConnectionClosedError(Close(1011, "transient"), Close(1011, "transient"), True)

    client.run_connection = run_connection  # type: ignore[method-assign]

    from unittest.mock import patch

    with patch("websockets.asyncio.client.connect", return_value=_Connections()):
        await client.run_forever("wss://control-plane.example/connect", "token-a")

    assert attempts == [0, 1]
