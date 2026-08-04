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
