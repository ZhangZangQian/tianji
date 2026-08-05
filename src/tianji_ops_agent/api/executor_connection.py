"""Authenticated inbound endpoint for Executor-initiated control-plane sessions."""

from __future__ import annotations

from collections.abc import Mapping

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, status
from starlette.websockets import WebSocketState

from tianji_ops_agent.adapters.cluster_gateway import (
    ClusterGateway,
    ExecutorAuthenticationError,
    ExecutorProtocolError,
)
from tianji_ops_agent.executor.outbound import ExecutorControlPlaneSession, ExecutorIdentity
from tianji_ops_agent.executor.protocol import ExecuteResult, ExecutorHeartbeat, ExecutorHello


def install_executor_connection_route(app: FastAPI) -> None:
    """Install the only network adapter for credential-free Executor protocol messages."""

    @app.websocket("/v1/executors/connect")
    async def executor_connection(websocket: WebSocket) -> None:
        token = _bearer_token(websocket.headers.get("authorization"))
        if token is None:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        gateway = getattr(app.state, "cluster_gateway", None)
        if not isinstance(gateway, ClusterGateway):
            await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
            return
        await websocket.accept()
        session: ExecutorControlPlaneSession | None = None
        try:
            first = await websocket.receive_json()
            hello = _hello(first)
            session = ExecutorControlPlaneSession.connect(
                gateway,
                socket=websocket.send_json,
                identity=ExecutorIdentity(
                    hello.organization_id,
                    hello.cluster_id,
                    hello.executor_id,
                ),
                bearer_token=token,
                started_at=hello.started_at,
            )
            await websocket.send_json(
                {"type": "connected", "payload": session.connection.model_dump(mode="json")}
            )
            while True:
                message = await websocket.receive_json()
                _receive(session, message)
        except (ExecutorAuthenticationError, ExecutorProtocolError, ValueError, TypeError):
            if websocket.application_state is WebSocketState.CONNECTED:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        except WebSocketDisconnect:
            pass
        finally:
            if session is not None:
                session.close()


def _bearer_token(value: str | None) -> str | None:
    if value is None:
        return None
    scheme, separator, token = value.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token:
        return None
    return token


def _hello(message: object) -> ExecutorHello:
    if not isinstance(message, Mapping) or message.get("type") != "hello":
        raise ValueError("Executor connection must begin with hello")
    return ExecutorHello.model_validate(message.get("payload"))


def _receive(session: ExecutorControlPlaneSession, message: object) -> None:
    if not isinstance(message, Mapping):
        raise TypeError("invalid Executor protocol message")
    payload = message.get("payload")
    if message.get("type") == "heartbeat":
        session.record_heartbeat(ExecutorHeartbeat.model_validate(payload))
        return
    if message.get("type") == "result":
        session.accept_result(ExecuteResult.model_validate(payload))
        return
    raise ValueError("unsupported Executor protocol message")
