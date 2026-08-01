"""Transport seam for Executor-initiated TLS WebSocket connections."""

from __future__ import annotations

from typing import Protocol

from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecuteResult


class ExecutorDisconnected(ConnectionError):
    """The outbound Executor connection closed before a correlated result arrived."""


class ExecutorTransport(Protocol):
    """Connection-neutral request transport; TLS WebSockets remain an adapter detail."""

    async def send(self, request: ExecuteRequest) -> ExecuteResult: ...
