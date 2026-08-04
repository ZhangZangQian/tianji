from __future__ import annotations

from fastapi.testclient import TestClient

from tianji_ops_agent.executor.runtime import ExecutorSettings, create_app


class ClosingFacade:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def test_executor_health_identifies_its_cluster_and_readiness() -> None:
    """Would fail if a deployed Executor could appear ready before credentials load."""
    facade = ClosingFacade()
    app = create_app(
        ExecutorSettings(cluster_id="cluster-a", executor_id="executor-cluster-a"),
        facade_factory=lambda: facade,
    )

    with TestClient(app) as client:
        health = client.get("/healthz")
        ready = client.get("/readyz")

        assert health.json() == {
            "status": "ok",
            "service": "tianji-ops-agent-executor",
            "cluster_id": "cluster-a",
            "executor_id": "executor-cluster-a",
        }
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "cluster_id": "cluster-a"}

    assert facade.closed is True
