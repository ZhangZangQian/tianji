"""Unit tests for _RepositoryCapabilityCatalog.discover cluster filtering.

The conversation scope carries ``cluster`` as the cluster's *external_id*
(e.g. ``"k3d-test"``), not its database UUID.  ``discover`` must filter on
``external_id`` so that a scoped conversation sees its target cluster.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tianji_ops_agent.agent.composition import _RepositoryCapabilityCatalog
from tianji_ops_agent.domain.models import Actor, Scope
from tianji_ops_agent.storage.repositories import ClusterRecord


_ORG_ID = "00000000-0000-0000-0000-0000000000a1"


def _cluster(*, external_id: str, name: str) -> ClusterRecord:
    now = datetime.now(UTC)
    return ClusterRecord(
        id=f"uuid-for-{external_id}",
        organization_id=_ORG_ID,
        environment_id=None,
        external_id=external_id,
        name=name,
        metadata={},
        created_at=now,
        updated_at=now,
    )


class _FakeClusterRepo:
    def __init__(self, clusters: tuple[ClusterRecord, ...]) -> None:
        self._clusters = clusters

    async def list_for_organization(self, organization_id: str) -> tuple[ClusterRecord, ...]:
        return tuple(c for c in self._clusters if c.organization_id == organization_id)


class _FakeRepositories:
    def __init__(self, clusters: tuple[ClusterRecord, ...]) -> None:
        self.clusters = _FakeClusterRepo(clusters)


@pytest.fixture()
def actor() -> Actor:
    return Actor(id="operator-1", organization_id=_ORG_ID, roles=frozenset({"admin"}))


async def test_discover_with_scoped_external_id_returns_matching_cluster(actor: Actor) -> None:
    """scope.cluster carries external_id, not the UUID."""
    catalog = _RepositoryCapabilityCatalog(
        _FakeRepositories((_cluster(external_id="k3d-test", name="k3d 测试集群"),))
    )
    scope = Scope(organization_id=_ORG_ID, cluster="k3d-test")

    result = await catalog.discover(actor=actor, scope=scope)

    assert result.status == "success"
    clusters = result.data["clusters"]
    assert len(clusters) == 1
    assert clusters[0]["external_id"] == "k3d-test"


async def test_discover_without_cluster_scope_returns_all(actor: Actor) -> None:
    catalog = _RepositoryCapabilityCatalog(
        _FakeRepositories(
            (
                _cluster(external_id="k3d-test", name="k3d"),
                _cluster(external_id="prod", name="prod"),
            )
        )
    )
    scope = Scope(organization_id=_ORG_ID, cluster=None)

    result = await catalog.discover(actor=actor, scope=scope)

    assert result.status == "success"
    assert len(result.data["clusters"]) == 2


async def test_discover_with_nonexistent_external_id_returns_empty(actor: Actor) -> None:
    catalog = _RepositoryCapabilityCatalog(
        _FakeRepositories((_cluster(external_id="k3d-test", name="k3d"),))
    )
    scope = Scope(organization_id=_ORG_ID, cluster="nonexistent")

    result = await catalog.discover(actor=actor, scope=scope)

    assert result.status == "success"
    assert len(result.data["clusters"]) == 0
