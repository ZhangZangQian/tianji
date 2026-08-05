from __future__ import annotations

from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[2]


def test_executor_manifest_uses_connection_readiness_and_canonical_pilot_identities() -> None:
    """Would fail if Kubernetes marked a disconnected Executor ready or changed pilot identities."""
    manifest = yaml.safe_load(
        (_ROOT / "deploy/executor/deployment.yaml").read_text(encoding="utf-8")
    )
    container = manifest["spec"]["template"]["spec"]["containers"][0]
    environment = {entry["name"]: entry for entry in container["env"]}

    assert environment["TIANJI_EXECUTOR_CLUSTER_ID"]["value"] == "__CLUSTER_ID__"
    assert environment["TIANJI_EXECUTOR_EXECUTOR_ID"]["value"] == "executor-__CLUSTER_ID__"
    assert container["readinessProbe"]["httpGet"]["path"] == "/readyz"
    assert container["livenessProbe"]["httpGet"]["path"] == "/healthz"
