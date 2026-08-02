"""Thin LangChain adapters for the framework-neutral ToolGateway."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

from langchain_core.tools import BaseTool, InjectedToolCallId, StructuredTool
from pydantic import BaseModel, create_model

from tianji_ops_agent.agent.middleware import current_approval_grant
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
    async def invoke(
        tool_call_id: Annotated[str, InjectedToolCallId],
        **arguments: object,
    ) -> dict[str, object]:
        result = await gateway.execute(
            ToolCall(
                id=tool_call_id,
                name=spec.name,
                arguments=arguments,
                actor=context.actor,
                scope=context.scope,
                source=context.source,
                policy_profile=context.policy_profile,
            ),
            approval_grant=current_approval_grant(),
        )
        return result.model_dump(mode="json")

    return StructuredTool.from_function(
        coroutine=invoke,
        name=spec.name,
        description=f"Execute governed operations tool '{spec.name}'.",
        args_schema=_injected_input_model(spec),
        infer_schema=False,
    )


def _injected_input_model(spec: ToolSpec) -> type[BaseModel]:
    return create_model(
        f"{spec.input_model.__name__}WithToolCallId",
        __base__=spec.input_model,
        tool_call_id=(Annotated[str, InjectedToolCallId], ...),
    )
