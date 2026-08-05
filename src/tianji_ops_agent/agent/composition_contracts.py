"""Framework-neutral production composition contracts for the API boundary."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway
from tianji_ops_agent.agent.contracts import AgentRuntime
from tianji_ops_agent.agent.model_profiles import ModelProfile
from tianji_ops_agent.approvals.service import ApprovalService
from tianji_ops_agent.config import Settings
from tianji_ops_agent.skills.registry import RepositorySkillResolver, SkillRegistry
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import PostgresRepositories
from tianji_ops_agent.tools.gateway import ToolGateway


@dataclass(frozen=True)
class RuntimeComposition:
    """Runtime and governed services supplied by deployment composition."""

    runtime: AgentRuntime
    approvals: ApprovalService
    close: Callable[[], Awaitable[None]]
    cluster_gateway: ClusterGateway | None = None
    tool_gateway: ToolGateway | None = None
    tool_names: tuple[str, ...] = ()


class RuntimeCompositionBuilder(Protocol):
    """Build provider/tool/checkpoint integrations after PostgreSQL is open."""

    async def build(
        self,
        *,
        settings: Settings,
        database: PostgresDatabase,
        repositories: PostgresRepositories,
        model_profiles: Mapping[str, ModelProfile],
        skill_registry: SkillRegistry | RepositorySkillResolver,
    ) -> RuntimeComposition: ...


__all__ = ["RuntimeComposition", "RuntimeCompositionBuilder"]
