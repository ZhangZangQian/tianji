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


def test_load_model_profiles_rejects_nested_generation_credentials(tmp_path: Path) -> None:
    """Would fail if an adapter setting could retain a credential value."""
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "unsafe-generation",
                        "provider": "openai",
                        "model": "gpt-5",
                        "generation": {"adapter": {"apiKey": "must-not-be-here"}},
                        "credential_env_var": "OPENAI_API_KEY",
                    }
                ]
            }
        )
    )

    with pytest.raises(ValueError, match="credential values"):
        load_model_profiles(path)


def test_load_model_profiles_rejects_compact_nested_credential_key(tmp_path: Path) -> None:
    """Would fail if compact credential-bearing adapter keys bypassed validation."""
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "unsafe-compact-generation",
                        "provider": "openai",
                        "model": "gpt-5",
                        "generation": {"adapter": {"credentialBundle": "must-not-be-here"}},
                        "credential_env_var": "OPENAI_API_KEY",
                    }
                ]
            }
        )
    )

    with pytest.raises(ValueError, match="credential values"):
        load_model_profiles(path)


def test_load_model_profiles_deep_freezes_generation_settings(tmp_path: Path) -> None:
    """Would fail if nested generation structures could mutate after loading."""
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "safe",
                        "provider": "openai",
                        "model": "gpt-5",
                        "generation": {"adapter": {"labels": ["reliable"]}},
                        "credential_env_var": "OPENAI_API_KEY",
                    }
                ]
            }
        )
    )

    generation = load_model_profiles(path)["safe"].generation
    adapter = generation["adapter"]
    labels = adapter["labels"]

    with pytest.raises(TypeError):
        adapter["new_setting"] = "blocked"
    with pytest.raises(AttributeError):
        labels.append("blocked")


def test_load_model_profiles_accepts_safe_generation_key_substrings(tmp_path: Path) -> None:
    """Would fail if safe adapter option names were rejected as credentials."""
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "safe-substrings",
                        "provider": "openai",
                        "model": "gpt-5",
                        "generation": {
                            "tokenizer": "enabled",
                            "secretary": "enabled",
                            "passwordless": "enabled",
                        },
                        "credential_env_var": "OPENAI_API_KEY",
                    }
                ]
            }
        )
    )

    generation = load_model_profiles(path)["safe-substrings"].generation

    assert generation["tokenizer"] == "enabled"
    assert generation["secretary"] == "enabled"
    assert generation["passwordless"] == "enabled"
