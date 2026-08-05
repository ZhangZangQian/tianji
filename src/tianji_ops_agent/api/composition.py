"""Framework-free compatibility adapter for the production composition factory."""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from typing import Any, cast

from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway
from tianji_ops_agent.agent.composition_contracts import RuntimeComposition
from tianji_ops_agent.agent.model_profiles import ModelProfile
from tianji_ops_agent.config import Settings
from tianji_ops_agent.skills.registry import RepositorySkillResolver, SkillRegistry
from tianji_ops_agent.storage.postgres import PostgresDatabase
from tianji_ops_agent.storage.repositories import PostgresRepositories


class RuntimeCompositionFactory:
    """Preserve the configured API import path while delegating inside Agent ownership."""

    def __init__(self, **kwargs: object) -> None:
        module = importlib.import_module("tianji_ops_agent.agent.composition")
        factory_type = cast(Any, module.RuntimeCompositionFactory)
        self._delegate = factory_type(**kwargs)

    async def build(
        self,
        *,
        settings: Settings,
        database: PostgresDatabase,
        repositories: PostgresRepositories,
        model_profiles: Mapping[str, ModelProfile],
        skill_registry: SkillRegistry | RepositorySkillResolver,
    ) -> RuntimeComposition:
        result = await self._delegate.build(
            settings=settings,
            database=database,
            repositories=repositories,
            model_profiles=model_profiles,
            skill_registry=skill_registry,
        )
        return cast(RuntimeComposition, result)


def provider_factories_from_environment(
    profiles: Mapping[str, ModelProfile],
) -> dict[str, Any]:
    """Compatibility forwarding for callers using the original public module."""
    module = importlib.import_module("tianji_ops_agent.agent.composition")
    factory = cast(Any, module.provider_factories_from_environment)
    return cast(dict[str, Any], factory(profiles))


__all__ = ["ClusterGateway", "RuntimeCompositionFactory", "provider_factories_from_environment"]
