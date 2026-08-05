"""Framework-neutral Agent runtime contracts consumed outside the Agent package."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

from tianji_ops_agent.agent.budget import RunBudget
from tianji_ops_agent.agent.events import AgentEvent
from tianji_ops_agent.domain.models import Actor, Scope
from tianji_ops_agent.domain.states import OperationSnapshot


@dataclass(frozen=True)
class RunContext:
    """Framework-neutral inputs required to assemble one Agent run."""

    run_id: str
    org_id: str
    agent_profile: str
    model_profile: str
    operation: OperationSnapshot | None = None
    operation_id: str | None = None
    budget: RunBudget = field(default_factory=RunBudget)
    actor: Actor | None = None
    target_scopes: tuple[Scope, ...] = ()
    locale: str = "en-US"

    def __post_init__(self) -> None:
        if self.actor is not None and self.actor.organization_id != self.org_id:
            raise ValueError("run Actor organization must match RunContext organization")
        if any(scope.organization_id != self.org_id for scope in self.target_scopes):
            raise ValueError("run target scopes must match RunContext organization")


@dataclass(frozen=True)
class TextInput:
    """A text-only input accepted without requiring an Operation."""

    text: str


class AgentRuntime(Protocol):
    """Framework-neutral runtime interface consumed by session/API layers."""

    def run(self, context: RunContext, input: TextInput) -> AsyncIterator[AgentEvent]: ...


__all__ = ["AgentRuntime", "RunContext", "TextInput"]
