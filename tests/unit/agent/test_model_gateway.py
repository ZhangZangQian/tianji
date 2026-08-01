import json
from pathlib import Path
from typing import cast

import pytest
from langchain_core.language_models.chat_models import BaseChatModel

from tianji_ops_agent.agent.model_gateway import (
    ModelGateway,
    ModelProfile,
    load_model_profiles,
)


def test_gateway_returns_model_built_by_selected_provider_factory() -> None:
    """Would fail if profile selection used the wrong provider factory or model."""
    expected_model = cast(BaseChatModel, object())
    profile = ModelProfile(
        id="fast-triage",
        provider="example-provider",
        model="example-model",
        generation={"temperature": 0},
        credential_env_var="EXAMPLE_PROVIDER_API_KEY",
    )

    gateway = ModelGateway(
        profiles={profile.id: profile},
        factories={"example-provider": lambda selected_profile: expected_model},
    )

    assert gateway.get_model("fast-triage") is expected_model


def test_load_model_profiles_rejects_credential_values(tmp_path: Path) -> None:
    """Would fail if a profile file could silently persist a credential value."""
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "unsafe",
                        "provider": "openai",
                        "model": "gpt-5",
                        "generation": {},
                        "credential_env_var": "OPENAI_API_KEY",
                        "api_key": "must-not-be-here",
                    }
                ]
            }
        )
    )

    with pytest.raises(ValueError, match="credential values"):
        load_model_profiles(path)
