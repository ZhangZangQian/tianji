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
    resource_query = next(tool for tool in tools if tool.name == "resource_query")
    assert resource_query.description == (
        "Query Kubernetes resources inside a selected cluster. Pass kind as the exact "
        "singular PascalCase Kubernetes Kind, for example Node rather than nodes. If the "
        "Kind is unknown, call this tool with operation='discover' first."
    )

    schema = resource_query.args_schema.model_json_schema()
    properties = schema["properties"]
    assert properties["kind"]["description"] == (
        "Exact singular PascalCase Kubernetes Kind, for example Node, Pod, or Deployment. "
        "Do not pass kubectl-style lowercase or plural resource names such as node or nodes."
    )
    assert properties["kind"]["examples"] == ["Node", "Pod", "Deployment"]
    kind_string_schema = next(
        member
        for member in properties["kind"]["anyOf"]
        if member.get("type") == "string"
    )
    assert kind_string_schema["minLength"] == 1
    assert kind_string_schema["maxLength"] == 128
    assert "discover" in properties["operation"]["description"]
    assert properties["api_version"]["examples"] == ["v1", "apps/v1"]
    assert "cluster-scoped" in properties["namespace"]["description"]
    assert "get and diff" in properties["name"]["description"]
