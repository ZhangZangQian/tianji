from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from tianji_ops_agent.pilot.acceptance import _alertmanager_fixture


def test_pilot_alert_fixture_contains_observational_annotations_only() -> None:
    """Would fail if an untrusted alert annotation became a remediation instruction."""
    payload = _alertmanager_fixture()
    alerts = cast(list[Mapping[str, object]], payload["alerts"])
    annotations = cast(Mapping[str, str], alerts[0]["annotations"])

    assert annotations == {"summary": "Payments workload unavailable"}
