"""Thin LangChain adapters for the framework-neutral ToolGateway."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, cast

from langchain_core.tools import BaseTool, InjectedToolCallId, StructuredTool
from pydantic import BaseModel, create_model

from tianji_ops_agent.agent.middleware import current_approval_grant
from tianji_ops_agent.domain.models import Actor, Scope, ToolCall
from tianji_ops_agent.tools.gateway import ToolGateway
from tianji_ops_agent.tools.registry import ToolSpec


@dataclass(frozen=True, init=False)
class ToolAdapterContext:
    """Identity and every authorized target scope bound to Agent-visible tools."""

    actor: Actor
    target_scopes: tuple[Scope, ...]
    source: Literal["interactive", "automation", "skill"] = "interactive"
    policy_profile: str = "default"
    locale: str = "en-US"

    def __init__(
        self,
        *,
        actor: Actor,
        target_scopes: tuple[Scope, ...] = (),
        scope: Scope | None = None,
        source: Literal["interactive", "automation", "skill"] = "interactive",
        policy_profile: str = "default",
        locale: str = "en-US",
    ) -> None:
        """Bind all scopes, accepting the old single-scope keyword during migration."""
        if scope is not None:
            if target_scopes:
                raise ValueError("provide target_scopes or scope, not both")
            target_scopes = (scope,)
        object.__setattr__(self, "actor", actor)
        object.__setattr__(self, "target_scopes", target_scopes)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "policy_profile", policy_profile)
        object.__setattr__(self, "locale", locale)
        self.__post_init__()

    def __post_init__(self) -> None:
        if not self.target_scopes:
            raise ValueError("tool adapters require at least one authorized target scope")
        if any(
            scope.organization_id != self.actor.organization_id
            for scope in self.target_scopes
        ):
            raise ValueError("tool adapter scopes must match the Actor organization")
        if len(self.target_scopes) > 1:
            cluster_ids = tuple(scope.cluster for scope in self.target_scopes)
            if any(cluster_id is None for cluster_id in cluster_ids):
                raise ValueError("multi-cluster tool scopes must identify every cluster")
            if len(set(cluster_ids)) != len(cluster_ids):
                raise ValueError("multi-cluster tool scopes must identify unique clusters")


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
        scope, governed_arguments = _select_scope(context, arguments)
        result = await gateway.execute(
            ToolCall(
                id=tool_call_id,
                name=spec.name,
                arguments=governed_arguments,
                actor=context.actor,
                scope=scope,
                source=context.source,
                policy_profile=context.policy_profile,
            ),
            approval_grant=current_approval_grant(),
            locale=context.locale,
        )
        return result.model_dump(mode="json")

    return StructuredTool.from_function(
        coroutine=invoke,
        name=spec.name,
        description=(
            spec.description
            or f"Execute governed operations tool '{spec.name}'."
        ),
        args_schema=_injected_input_model(spec, context),
        infer_schema=False,
    )


def _injected_input_model(
    spec: ToolSpec,
    context: ToolAdapterContext,
) -> type[BaseModel]:
    fields: dict[str, Any] = {
        "tool_call_id": (Annotated[str, InjectedToolCallId], ...),
    }
    if len(context.target_scopes) > 1:
        cluster_ids = tuple(
            scope.cluster for scope in context.target_scopes if scope.cluster is not None
        )
        cluster_selector = Literal[*cluster_ids]  # type: ignore[valid-type]
        fields["cluster_id"] = (cluster_selector, ...)
    return cast(
        type[BaseModel],
        create_model(
            f"{spec.input_model.__name__}WithToolCallId",
            __base__=spec.input_model,
            **fields,
        ),
    )


def _select_scope(
    context: ToolAdapterContext,
    arguments: dict[str, object],
) -> tuple[Scope, dict[str, object]]:
    if len(context.target_scopes) == 1:
        return context.target_scopes[0], arguments
    cluster_id = arguments.pop("cluster_id", None)
    if not isinstance(cluster_id, str):
        raise TypeError("multi-cluster tool call requires a cluster selector")
    for scope in context.target_scopes:
        if scope.cluster == cluster_id:
            return scope, arguments
    raise ValueError("tool cluster selector is outside the authorized target scopes")
