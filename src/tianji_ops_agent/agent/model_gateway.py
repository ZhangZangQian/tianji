"""Model profile loading and provider-independent model selection."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from langchain_core.language_models.chat_models import BaseChatModel

_PROFILE_FIELDS = frozenset({"id", "provider", "model", "generation", "credential_env_var"})
_CREDENTIAL_FIELD = re.compile(r"(?:api[_-]?key|credential|token|secret|password|cookie)", re.IGNORECASE)
_ENVIRONMENT_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


@dataclass(frozen=True)
class ModelProfile:
    """Provider-neutral model configuration containing a credential variable name only."""

    id: str
    provider: str
    model: str
    generation: Mapping[str, object]
    credential_env_var: str


ProviderFactory = Callable[[ModelProfile], BaseChatModel]


def load_model_profiles(path: str | Path) -> dict[str, ModelProfile]:
    """Load profile metadata while rejecting embedded credential values."""
    source = Path(path)
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid model profile JSON: {source}") from exc

    if not isinstance(document, dict) or set(document) != {"profiles"}:
        raise ValueError("model profile file must contain only a profiles list")
    raw_profiles = document["profiles"]
    if not isinstance(raw_profiles, list):
        raise TypeError("model profiles must be a list")

    profiles: dict[str, ModelProfile] = {}
    for raw_profile in raw_profiles:
        profile = _parse_profile(raw_profile)
        if profile.id in profiles:
            raise ValueError(f"duplicate model profile id: {profile.id}")
        profiles[profile.id] = profile
    return profiles


def _parse_profile(raw_profile: object) -> ModelProfile:
    if not isinstance(raw_profile, dict):
        raise TypeError("each model profile must be an object")

    fields = set(raw_profile)
    if any(_CREDENTIAL_FIELD.search(field) for field in fields - {"credential_env_var"}):
        raise ValueError("model profiles must not contain credential values")
    unexpected_fields = fields - _PROFILE_FIELDS
    if unexpected_fields:
        raise ValueError(f"unexpected model profile fields: {sorted(unexpected_fields)}")
    missing_fields = _PROFILE_FIELDS - fields
    if missing_fields:
        raise ValueError(f"missing model profile fields: {sorted(missing_fields)}")

    profile_id = _required_string(raw_profile["id"], "id")
    provider = _required_string(raw_profile["provider"], "provider")
    model = _required_string(raw_profile["model"], "model")
    credential_env_var = _required_string(raw_profile["credential_env_var"], "credential_env_var")
    if not _ENVIRONMENT_VARIABLE.fullmatch(credential_env_var):
        raise ValueError("credential_env_var must be an environment variable name")
    generation = raw_profile["generation"]
    if not isinstance(generation, dict):
        raise TypeError("generation must be an object")
    return ModelProfile(
        id=profile_id,
        provider=provider,
        model=model,
        generation=MappingProxyType(dict(generation)),
        credential_env_var=credential_env_var,
    )


def _required_string(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"model profile {field} must be a non-empty string")
    return value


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
