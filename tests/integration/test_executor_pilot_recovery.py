import pytest

from tianji_ops_agent.executor import pilot_recovery
from tianji_ops_agent.executor.pilot_recovery import recover_workload
from tianji_ops_agent.pilot.harness import _ClusterFacade


async def test_in_cluster_recovery_uses_governed_mutation_and_post_action_query() -> None:
    """Would fail if the packaged recovery path bypassed governance or verification."""
    facade = _ClusterFacade("cluster-a")

    report = await recover_workload(
        cluster_id="cluster-a",
        namespace="payments",
        deployment="payments",
        facade=facade,
    )

    assert report.cluster_id == "cluster-a"
    assert report.outcome == "verified"
    assert report.ready_replicas == 1
    assert report.evidence_source == "resource_query"
    assert await facade.mutation_count() == 1


@pytest.mark.asyncio
async def test_pilot_recovery_rejects_cluster_alias_that_disagrees_with_executor_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if a CLI caller could retarget an Executor to another cluster."""
    monkeypatch.setenv("TIANJI_EXECUTOR_CLUSTER_ID", "cluster-a")
    monkeypatch.setenv("TIANJI_EXECUTOR_EXECUTOR_ID", "executor-cluster-a")

    async def facade_must_not_load() -> None:
        raise AssertionError("credentials must not load for an untrusted cluster alias")

    monkeypatch.setattr(
        pilot_recovery.InClusterKubernetesFacade,
        "create",
        facade_must_not_load,
    )

    with pytest.raises(ValueError, match="cluster identity mismatch"):
        await pilot_recovery._main(["--cluster-id", "cluster-b"])
