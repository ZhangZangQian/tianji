from collections.abc import AsyncIterator

import pytest
import pytest_asyncio

from tianji_ops_agent.pilot.harness import PilotHarness


@pytest_asyncio.fixture
async def pilot() -> AsyncIterator[PilotHarness]:
    async with PilotHarness.two_cluster() as running:
        yield running


@pytest.mark.asyncio
async def test_two_cluster_alert_to_verified_operation(pilot: PilotHarness) -> None:
    """Would fail if alert routing, mutation isolation, or post-action verification regressed."""
    cluster_b_before = await pilot.cluster("cluster-b").workload("payments")

    incident = await pilot.fire_alert(cluster="cluster-a", alert="WorkloadUnavailable")
    operation = await pilot.wait_for_operation(incident.id)

    assert operation.cluster_id == "cluster-a"
    assert operation.outcome == "verified"
    assert operation.transitions == (
        "investigating",
        "executing",
        "verifying",
        "verified",
    )
    assert await pilot.cluster("cluster-a").mutation_count() == 1
    assert await pilot.cluster("cluster-b").mutation_count() == 0
    assert await pilot.cluster("cluster-b").workload("payments") == cluster_b_before
    assert operation.verification_evidence.source == "resource_query"
    assert operation.verification_evidence.ready_replicas == 1
    assert operation.verification_evidence.captured_at > operation.mutation_completed_at
