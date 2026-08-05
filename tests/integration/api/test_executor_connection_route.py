from __future__ import annotations

from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.api.executor_connection import install_executor_connection_route


def test_executor_connection_route_authenticates_hello_and_records_disconnect() -> None:
    """Would fail if the production route did not create a real authenticated gateway session."""
    app = FastAPI()
    app.state.cluster_gateway = ClusterGateway(
        token_bindings=(
            ClusterTokenBinding.from_token("org-1", "cluster-a", "token-a", "executor-a"),
        )
    )
    install_executor_connection_route(app)

    with TestClient(app) as client, client.websocket_connect(
        "/v1/executors/connect", headers={"Authorization": "Bearer token-a"}
    ) as socket:
        socket.send_json(
            {
                "type": "hello",
                "payload": {
                    "protocol_version": "1",
                    "organization_id": "org-1",
                    "cluster_id": "cluster-a",
                    "executor_id": "executor-a",
                    "started_at": datetime(2026, 8, 5, tzinfo=UTC).isoformat(),
                    "capabilities": ["resource_query"],
                },
            }
        )
        accepted = socket.receive_json()
        assert accepted["type"] == "connected"
        assert accepted["payload"]["cluster_id"] == "cluster-a"
        assert "token" not in str(accepted).lower()
        assert app.state.cluster_gateway.connection_health("cluster-a").connected is True

    assert app.state.cluster_gateway.connection_health("cluster-a").connected is False
