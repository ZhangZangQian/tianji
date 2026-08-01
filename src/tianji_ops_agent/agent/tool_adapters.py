"""Thin LangChain adapters for the framework-neutral ToolGateway."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from langchain_core.tools import BaseTool, StructuredTool

from tianji_ops_agent.domain.models import Actor, Scope, ToolCall
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.registry import ToolSpec


@dataclass(frozen=True)
class ToolAdapterContext:
    """Identity and target scope bound to Agent-visible tool wrappers."""

    actor: Actor
    scope: Scope
    source: Literal["interactive", "automation", "skill"] = "interactive"
    policy_profile: str = "default"


def build_tool_adapters(
    gateway: ToolGateway,
    specs: Sequence[ToolSpec],
    context: ToolAdapterContext,
) -> list[BaseTool]:
    """Expose registered schemas while delegating all decisions to ToolGateway."""
    return [_build_tool_adapter(gateway, spec, context) for spec in specs]


def _build_tool_adapter(
    gateway: ToolGateway,
    spec: ToolSpec,
    context: ToolAdapterContext,
) -> StructuredTool:
    async def invoke(**arguments: object) -> dict[str, object]:
        result = await gateway.execute(
            ToolCall(
                id=str(uuid4()),
                name=spec.name,
                arguments=arguments,
                actor=context.actor,
                scope=context.scope,
                source=context.source,
                policy_profile=context.policy_profile,
            )
        )
        return result.model_dump(mode="json")

    return StructuredTool.from_function(
        coroutine=invoke,
        name=spec.name,
        description=f"Execute governed operations tool '{spec.name}'.",
        args_schema=spec.input_model,
        infer_schema=False,
    )
