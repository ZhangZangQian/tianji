from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Self, cast

import pytest

from tianji_ops_agent.pilot import acceptance
from tianji_ops_agent.pilot.acceptance import (
    AcceptanceError,
    AcceptanceSettings,
    _alertmanager_fixture,
    _consume_event,
)


def test_pilot_alert_fixture_is_observational_in_every_user_controlled_field() -> None:
    """Would fail if untrusted alert metadata encoded a remediation instruction."""
    payload = _alertmanager_fixture()
    alerts = cast(list[Mapping[str, object]], payload["alerts"])
    alert = alerts[0]
    annotations = cast(Mapping[str, str], alerts[0]["annotations"])

    assert annotations == {"summary": "Payments workload unavailable"}
    assert alert["fingerprint"] == "kind-pilot-cluster-a-payments-unavailable"
    assert cast(Mapping[str, str], alert["labels"])["alertname"] == "PilotWorkloadUnavailable"
    assert payload["groupKey"] == '{}:{alertname="PilotWorkloadUnavailable"}'
    assert cast(Mapping[str, str], payload["groupLabels"])["alertname"] == "PilotWorkloadUnavailable"
    assert cast(Mapping[str, str], payload["commonLabels"])["alertname"] == "PilotWorkloadUnavailable"
    assert cast(Mapping[str, str], payload["commonAnnotations"]) == annotations


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "run_finished", "outcome": "completed"},
        {
            "type": "run_finished",
            "outcome": "completed",
            "operation": {"outcome": "inconclusive", "evidence_references": ["evidence://prometheus/x"]},
        },
        {
            "type": "run_finished",
            "outcome": "completed",
            "operation": {"outcome": "verified", "evidence_references": []},
        },
    ],
)
def test_pilot_success_requires_a_verified_operation_with_evidence(
    payload: dict[str, object],
) -> None:
    """Would fail if a completed run could satisfy acceptance without verified evidence."""
    with pytest.raises(AcceptanceError):
        _consume_event([json.dumps(payload)])


@pytest.mark.parametrize(
    "payload",
    [
        [
            {
                "cluster_id": "cluster-a",
                "executor_id": "executor-cluster-a",
                "connected": True,
            }
        ],
        [
            {
                "cluster_id": "cluster-a",
                "executor_id": "executor-cluster-a",
                "connected": True,
            },
            {
                "cluster_id": "cluster-b",
                "executor_id": "executor-cluster-b",
                "connected": False,
            },
        ],
        [
            {
                "cluster_id": "cluster-a",
                "executor_id": "executor-cluster-a",
                "connected": True,
            },
            {
                "cluster_id": "cluster-a",
                "executor_id": "executor-cluster-a",
                "connected": True,
            },
        ],
    ],
)
def test_pilot_refuses_missing_disconnected_or_duplicate_executor_readiness(
    monkeypatch: pytest.MonkeyPatch,
    payload: list[dict[str, object]],
) -> None:
    """Would fail if acceptance could continue without both unique connected Executors."""

    class _Response:
        status = 200

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self, _: int) -> bytes:
            return json.dumps(payload).encode()

    monkeypatch.setattr(acceptance, "urlopen", lambda *_args, **_kwargs: _Response())
    settings = AcceptanceSettings(
        control_plane_base_url="https://control-plane.example",
        webhook_token="webhook-token",
        runs_bearer_token="admin-token",
        timeout_seconds=1,
    )

    with pytest.raises(AcceptanceError, match="Required Executors"):
        acceptance._require_connected_executors(settings)
