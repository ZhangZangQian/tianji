"""Framework-neutral tool metadata and implementation registry."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from tianji_ops_agent.domain.models import ImpactAssessment, RiskLevel, ToolCall, ToolResult


class ToolSpec(BaseModel):
    """Security-relevant metadata declared for every registered tool."""

    model_config = ConfigDict(frozen=True)

    name: str
    input_model: type[BaseModel]
    capability: Literal["read", "change", "shell"]
    default_risk: RiskLevel
    reversible: bool
    supports_dry_run: bool
    description: str | None = None


ToolImplementation = Callable[[BaseModel], Awaitable[ToolResult | object]]
ContextualToolImplementation = Callable[
    [BaseModel, ToolCall],
    Awaitable[ToolResult | object],
]
ImpactAnalyzer = Callable[[ToolSpec, ToolCall, Mapping[str, object]], ImpactAssessment]


@dataclass(frozen=True)
class RegisteredTool:
    spec: ToolSpec
    implementation: ToolImplementation | None
    contextual_implementation: ContextualToolImplementation | None
    impact_analyzer: ImpactAnalyzer | None


class ToolRegistry:
    """Register unique tool names with their metadata and implementation."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        spec: ToolSpec,
        implementation: ToolImplementation | None = None,
        *,
        contextual_implementation: ContextualToolImplementation | None = None,
        impact_analyzer: ImpactAnalyzer | None = None,
    ) -> None:
        if spec.name in self._tools:
            raise ValueError(f"duplicate tool name: {spec.name}")
        if (implementation is None) == (contextual_implementation is None):
            raise ValueError("register exactly one tool implementation")
        self._tools[spec.name] = RegisteredTool(
            spec=spec,
            implementation=implementation,
            contextual_implementation=contextual_implementation,
            impact_analyzer=impact_analyzer,
        )

    def lookup(self, name: str) -> RegisteredTool | None:
        return self._tools.get(name)

    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(tool.spec for tool in self._tools.values())

    def names(self) -> tuple[str, ...]:
        """Return the Agent-visible tool names for Skill package validation."""
        return tuple(self._tools)
