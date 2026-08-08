from __future__ import annotations

from tianji_ops_agent.agent.tool_adapters import ToolAdapterContext, build_tool_adapters
from tianji_ops_agent.domain.models import Actor, Scope
from tianji_ops_agent.tools.builtins import BuiltInToolSet
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.policy import DefaultPolicyEngine
from tianji_ops_agent.tools.registry import ToolRegistry


class UnusedDependency:
    """Dependency stub: adapter construction must not call built-in implementations."""


class MemoryAuditSink:
    async def append(self, event: object) -> None:
        del event


def test_builtin_adapters_expose_cluster_discovery_semantics() -> None:
    """Would fail if built-in descriptions fall back to generic governed-tool text."""
    registry = ToolRegistry()
    BuiltInToolSet(
        capability_catalog=UnusedDependency(),  # type: ignore[arg-type]
        cluster_gateway=UnusedDependency(),  # type: ignore[arg-type]
        prometheus=UnusedDependency(),  # type: ignore[arg-type]
        loki=UnusedDependency(),  # type: ignore[arg-type]
        change_evidence=UnusedDependency(),  # type: ignore[arg-type]
        shell_classifier=UnusedDependency(),  # type: ignore[arg-type]
    ).register(registry)
    gateway = ToolGateway(registry, DefaultPolicyEngine(), MemoryAuditSink())
    context = ToolAdapterContext(
        actor=Actor(id="operator-1", organization_id="org-1", roles=frozenset()),
        scope=Scope(organization_id="org-1", environment="production"),
    )

    tools = build_tool_adapters(gateway, registry.specs(), context)

    descriptions = {tool.name: tool.description for tool in tools}
    assert descriptions["discover"] == (
        "List configured Kubernetes clusters visible to the current organization. "
        "Use this tool to answer which clusters are available."
    )
    assert descriptions["resource_query"] == (
        "Query Kubernetes resources inside a selected cluster. The discover operation "
        "lists API resource kinds within that cluster; it does not list configured clusters."
    )
