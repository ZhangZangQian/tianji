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
    assert environment["TIANJI_EXECUTOR_SHELL_SANDBOX_IMAGE"]["value"] == (
        "__SHELL_SANDBOX_IMAGE__"
    )
    assert container["readinessProbe"]["httpGet"]["path"] == "/readyz"
    assert container["livenessProbe"]["httpGet"]["path"] == "/healthz"


def test_executor_rbac_supports_only_required_shell_lifecycle_resources() -> None:
    """Would fail if sandbox Jobs lacked permissions or gained credential access."""
    documents = list(
        yaml.safe_load_all((_ROOT / "deploy/executor/rbac.yaml").read_text(encoding="utf-8"))
    )
    role = next(document for document in documents if document["kind"] == "Role")
    permissions = {
        (tuple(rule["apiGroups"]), tuple(rule["resources"])): set(rule["verbs"])
        for rule in role["rules"]
    }

    assert permissions[(('batch',), ('jobs', 'jobs/status'))] >= {
        "create",
        "get",
        "list",
        "delete",
    }
    assert permissions[(('',), ('configmaps',))] >= {"create", "get", "delete"}
    assert permissions[(('',), ('pods', 'pods/log'))] >= {"get", "list"}
    assert all(
        "secrets" not in resources and "serviceaccounts/token" not in resources
        for _, resources in permissions
    )


def test_sandbox_network_policies_are_bound_to_the_executor_target_namespace() -> None:
    """Would fail if Kind applied the sandbox egress controls to the wrong namespace."""
    documents = list(
        yaml.safe_load_all(
            (_ROOT / "deploy/executor/sandbox-network-policy.yaml").read_text(
                encoding="utf-8"
            )
        )
    )

    assert {document["metadata"]["namespace"] for document in documents} == {"payments"}


def test_control_plane_receives_non_secret_shell_classification_rules() -> None:
    """Would fail if administrators could not configure exact shell policy in Kubernetes."""
    manifest = yaml.safe_load(
        (_ROOT / "deploy/control-plane/deployment.yaml").read_text(encoding="utf-8")
    )
    container = manifest["spec"]["template"]["spec"]["containers"][0]
    environment = {entry["name"]: entry for entry in container["env"]}

    assert environment["TIANJI_AGENT_SHELL_CLASSIFICATION_RULES"]["valueFrom"] == {
        "configMapKeyRef": {
            "name": "tianji-control-plane-config",
            "key": "shell-classification-rules",
        }
    }
