"""Model profile loading and provider-independent model selection."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from langchain_core.language_models.chat_models import BaseChatModel

from tianji_ops_agent.agent.model_profiles import ModelProfile, load_model_profiles

ProviderFactory = Callable[[ModelProfile], BaseChatModel]


class ModelGateway:
    """Select a model solely through a registered provider factory."""

    def __init__(
        self,
        profiles: Mapping[str, ModelProfile],
        factories: Mapping[str, ProviderFactory],
    ) -> None:
        self._profiles = profiles
        self._factories = factories

    def get_model(self, profile_id: str) -> BaseChatModel:
        profile = self._profiles[profile_id]
        return self._factories[profile.provider](profile)


__all__ = ["ModelGateway", "ModelProfile", "ProviderFactory", "load_model_profiles"]
