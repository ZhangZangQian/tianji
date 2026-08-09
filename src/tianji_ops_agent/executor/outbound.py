"""Control-plane-side correlated sessions for outbound Cluster Executor connections."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ExecutorConnection
from tianji_ops_agent.executor.client import ExecutorDisconnected
from tianji_ops_agent.executor.protocol import (
    ExecuteRequest,
    ExecuteResult,
    ExecutorHeartbeat,
    ExecutorHello,
)

type JsonSender = Callable[[dict[str, object]], Awaitable[None]]


@dataclass(frozen=True)
class ExecutorIdentity:
    """Trusted Executor deployment identity; never derived from a task or CLI alias."""

    organization_id: str
    cluster_id: str
    executor_id: str

    def require_cluster(self, requested_cluster_id: str) -> None:
        if requested_cluster_id != self.cluster_id:
            raise ValueError("cluster identity mismatch")


class ExecutorControlPlaneSession:
    """Correlate one gateway request/result stream without retaining bearer credentials."""

    def __init__(
        self,
        *,
        gateway: ClusterGateway,
        socket: JsonSender,
        connection: ExecutorConnection,
    ) -> None:
        self._gateway = gateway
        self._socket = socket
        self.connection = connection
        self._pending: dict[str, asyncio.Future[ExecuteResult]] = {}
        self._closed = False
        self._send_lock = asyncio.Lock()

    @classmethod
    def connect(
        cls,
        gateway: ClusterGateway,
        *,
        socket: JsonSender,
        identity: ExecutorIdentity,
        bearer_token: str,
        started_at: datetime | None = None,
    ) -> ExecutorControlPlaneSession:
        hello = ExecutorHello(
            protocol_version="1",
            organization_id=identity.organization_id,
            cluster_id=identity.cluster_id,
            executor_id=identity.executor_id,
            started_at=started_at or datetime.now(UTC),
            capabilities=("discover", "resource_query", "resource_change"),
        )
        pending_connection: ExecutorConnection | None = None
        session = cls.__new__(cls)

        async def send(request: ExecuteRequest) -> ExecuteResult:
            return await session.send(request)

        pending_connection = gateway.connect(hello, bearer_token=bearer_token, transport=_SessionTransport(send))
        cls.__init__(session, gateway=gateway, socket=socket, connection=pending_connection)
        return session

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        if self._closed:
            raise ExecutorDisconnected("outbound Executor session is closed")
        future: asyncio.Future[ExecuteResult] = asyncio.get_running_loop().create_future()
        if request.call_id in self._pending:
            raise RuntimeError("duplicate pending Executor call ID")
        self._pending[request.call_id] = future
        try:
            async with self._send_lock:
                await self._socket({"type": "request", "payload": request.model_dump(mode="json")})
            return await future
        except BaseException:
            if not future.done():
                future.cancel()
            raise
        finally:
            self._pending.pop(request.call_id, None)

    def accept_result(self, result: ExecuteResult) -> None:
        future = self._pending.get(result.call_id)
        if future is None or future.done():
            return
        future.set_result(result)

    def record_heartbeat(self, heartbeat: ExecutorHeartbeat) -> None:
        self._gateway.record_heartbeat(heartbeat)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._gateway.disconnect(self.connection)
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ExecutorDisconnected("outbound Executor session disconnected"))
        self._pending.clear()


class _SessionTransport:
    def __init__(self, send: Callable[[ExecuteRequest], Awaitable[ExecuteResult]]) -> None:
        self._send = send

    async def send(self, request: ExecuteRequest) -> ExecuteResult:
        return await self._send(request)


class ExecutorRequestHandler(Protocol):
    async def handle(self, request: ExecuteRequest) -> ExecuteResult: ...


class ExecutorWireConnection(Protocol):
    async def send(self, message: str) -> None: ...

    async def recv(self) -> str: ...


class OutboundExecutorClient:
    """Execute only control-plane requests delivered to this trusted Executor identity."""

    def __init__(
        self,
        *,
        identity: ExecutorIdentity,
        handler: ExecutorRequestHandler,
        heartbeat_interval_seconds: float = 15,
        reconnect_delay_seconds: float = 1,
    ) -> None:
        if heartbeat_interval_seconds <= 0:
            raise ValueError("heartbeat interval must be positive")
        if reconnect_delay_seconds <= 0:
            raise ValueError("reconnect delay must be positive")
        self._identity = identity
        self._handler = handler
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        self._reconnect_delay_seconds = reconnect_delay_seconds

    async def run_connection(self, connection: ExecutorWireConnection) -> None:
        hello = ExecutorHello(
            protocol_version="1",
            organization_id=self._identity.organization_id,
            cluster_id=self._identity.cluster_id,
            executor_id=self._identity.executor_id,
            started_at=datetime.now(UTC),
            capabilities=("discover", "resource_query", "resource_change"),
        )
        await _send_wire(connection, "hello", hello.model_dump(mode="json"))
        accepted = _wire_mapping(await connection.recv(), "connected")
        if (
            accepted.get("organization_id") != self._identity.organization_id
            or accepted.get("cluster_id") != self._identity.cluster_id
            or accepted.get("executor_id") != self._identity.executor_id
            or not isinstance(accepted.get("generation"), str)
        ):
            raise ValueError("control-plane connection identity mismatch")
        generation = accepted["generation"]
        heartbeat_task = asyncio.create_task(
            self._heartbeat_loop(connection, generation), name="tianji-executor-heartbeat"
        )
        try:
            while True:
                message = _wire_mapping(await connection.recv(), "request")
                request = ExecuteRequest.model_validate(message)
                self._identity.require_cluster(request.cluster_id)
                if request.organization_id != self._identity.organization_id:
                    raise ValueError("organization identity mismatch")
                result = await self._handler.handle(request)
                await _send_wire(connection, "result", result.model_dump(mode="json"))
        except StopAsyncIteration:
            return
        finally:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass

    async def run_forever(self, control_plane_url: str, bearer_token: str) -> None:
        """Reconnect until cancellation; the bearer token stays in the HTTP handshake only."""
        from websockets.asyncio.client import connect, process_exception
        from websockets.exceptions import ConnectionClosed

        while True:
            try:
                connection = await connect(
                    control_plane_url,
                    additional_headers={"Authorization": f"Bearer {bearer_token}"},
                    max_size=1_048_576,
                )
            except Exception as exc:
                fatal = process_exception(exc)
                if fatal is exc:
                    raise
                if fatal is not None:
                    raise fatal from exc
                await asyncio.sleep(self._reconnect_delay_seconds)
                continue
            try:
                await self.run_connection(cast(ExecutorWireConnection, connection))
            except ConnectionClosed as exc:
                if exc.rcvd is not None and exc.rcvd.code == 1008:
                    raise
            finally:
                await connection.close()
            await asyncio.sleep(self._reconnect_delay_seconds)

    async def _heartbeat_loop(self, connection: ExecutorWireConnection, generation: object) -> None:
        while True:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            heartbeat = ExecutorHeartbeat(
                protocol_version="1",
                organization_id=self._identity.organization_id,
                cluster_id=self._identity.cluster_id,
                executor_id=self._identity.executor_id,
                connection_generation=str(generation),
                sent_at=datetime.now(UTC),
            )
            await _send_wire(connection, "heartbeat", heartbeat.model_dump(mode="json"))


async def _send_wire(
    connection: ExecutorWireConnection,
    message_type: str,
    payload: dict[str, object],
) -> None:
    await connection.send(json.dumps({"type": message_type, "payload": payload}, separators=(",", ":")))


def _wire_mapping(raw: str, expected_type: str) -> dict[str, object]:
    message = json.loads(raw)
    if not isinstance(message, dict) or message.get("type") != expected_type:
        raise ValueError("unexpected Executor wire message")
    payload = message.get("payload")
    if not isinstance(payload, dict):
        raise TypeError("Executor wire message payload must be an object")
    return payload
