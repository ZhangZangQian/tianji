from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from tianji_ops_agent.executor import runtime as executor_runtime
from tianji_ops_agent.executor.outbound import OutboundExecutorClient
from tianji_ops_agent.executor.runtime import ExecutorSettings, create_app
from tianji_ops_agent.executor.sandbox import ShellSandbox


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


def test_executor_settings_require_a_secret_token_for_a_configured_control_plane() -> None:
    """Would fail if an Executor could attempt production registration without a trusted Secret."""
    with pytest.raises(ValueError, match="executor token"):
        ExecutorSettings(
            cluster_id="cluster-a",
            executor_id="executor-cluster-a",
            organization_id="org-1",
            control_plane_url="wss://control-plane.example/v1/executors/connect",
        )


def test_executor_settings_require_an_immutable_shell_image_for_control_plane() -> None:
    """Would fail if a connected production Executor could advertise unusable shell_run."""
    with pytest.raises(ValueError, match="shell sandbox image"):
        ExecutorSettings(
            cluster_id="cluster-a",
            executor_id="executor-cluster-a",
            control_plane_url="wss://control-plane.example/v1/executors/connect",
            token="token-a",
        )


def test_executor_runtime_wires_real_shell_sandbox_into_outbound_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if production request dispatch retained shell_sandbox=None."""
    facade = ClosingFacade()
    captured: dict[str, object] = {}

    class CapturingHandler:
        def __init__(self, kubernetes: object, *, shell_sandbox: object = None) -> None:
            captured["kubernetes"] = kubernetes
            captured["shell_sandbox"] = shell_sandbox

        async def handle(self, request: object) -> object:
            raise AssertionError(f"unexpected request: {request!r}")

    async def hold_connection(
        self: OutboundExecutorClient,
        url: str,
        token: str,
    ) -> None:
        del self, url, token
        await asyncio.Event().wait()

    monkeypatch.setattr(executor_runtime, "KubernetesRequestHandler", CapturingHandler)
    monkeypatch.setattr(OutboundExecutorClient, "run_forever", hold_connection)
    app = create_app(
        ExecutorSettings(
            cluster_id="cluster-a",
            executor_id="executor-cluster-a",
            control_plane_url="wss://control-plane.example/v1/executors/connect",
            token="token-a",
            shell_sandbox_image="registry.example/ops-shell@sha256:" + "a" * 64,
        ),
        facade_factory=lambda: facade,
    )

    with TestClient(app) as client:
        assert client.get("/readyz").status_code == 200

    assert isinstance(captured["shell_sandbox"], ShellSandbox)


def test_executor_readiness_turns_false_when_outbound_task_ends_and_shutdown_cancels_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if a dead outbound control-plane task left the Executor ready."""
    facade = ClosingFacade()

    async def fatal_connection(self: OutboundExecutorClient, url: str, token: str) -> None:
        del self, url, token
        raise RuntimeError("protocol identity mismatch")

    monkeypatch.setattr(OutboundExecutorClient, "run_forever", fatal_connection)
    app = create_app(
        ExecutorSettings(
            cluster_id="cluster-a",
            executor_id="executor-cluster-a",
            control_plane_url="wss://control-plane.example/v1/executors/connect",
            token="token-a",
            shell_sandbox_image="registry.example/ops-shell@sha256:" + "a" * 64,
        ),
        facade_factory=lambda: facade,
    )

    with TestClient(app) as client:
        for _ in range(20):
            if client.get("/readyz").status_code == 503:
                break
            asyncio.run(asyncio.sleep(0))
        assert client.get("/readyz").status_code == 503

    assert facade.closed is True
