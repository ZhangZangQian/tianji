from __future__ import annotations

import importlib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import pytest

from tianji_ops_agent.agent.model_gateway import ModelGateway, ModelProfile
from tianji_ops_agent.agent.runtime import DeepAgentRuntime
from tianji_ops_agent.api.app import RuntimeCompositionFactory, _load_runtime_composition_factory
from tianji_ops_agent.config import Settings
from tianji_ops_agent.skills.registry import SkillRegistry
from tianji_ops_agent.tools.gateway import ToolGateway


def _profile(*, profile_id: str, provider: str, credential_env_var: str) -> ModelProfile:
    return ModelProfile(
        id=profile_id,
        provider=provider,
        model="provider-model",
        generation={"temperature": 0},
        credential_env_var=credential_env_var,
    )


def test_default_runtime_factory_is_the_in_repository_production_factory() -> None:
    """Would fail if default startup still required an out-of-repository factory hook."""
    factory = _load_runtime_composition_factory(Settings(database_url="postgresql://unused"))

    assert isinstance(factory, RuntimeCompositionFactory)


def test_provider_factories_build_configured_models_from_external_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if profile selection ignored providers or embedded API keys in metadata."""
    monkeypatch.setenv("PRODUCTION_OPENAI_KEY", "openai-secret-marker")
    monkeypatch.setenv("PRODUCTION_ANTHROPIC_KEY", "anthropic-secret-marker")
    profiles = {
        "openai": _profile(
            profile_id="openai",
            provider="openai",
            credential_env_var="PRODUCTION_OPENAI_KEY",
        ),
        "anthropic": _profile(
            profile_id="anthropic",
            provider="anthropic",
            credential_env_var="PRODUCTION_ANTHROPIC_KEY",
        ),
    }
    try:
        composition = importlib.import_module("tianji_ops_agent.api.composition")
        openai_module = importlib.import_module("langchain_openai")
    except ModuleNotFoundError as error:
        raise AssertionError("production model provider composition is unavailable") from error
    gateway = ModelGateway(
        profiles,
        composition.provider_factories_from_environment(profiles),
    )

    openai_model = gateway.get_model("openai")
    anthropic_model = gateway.get_model("anthropic")

    assert isinstance(openai_model, openai_module.ChatOpenAI)
    assert type(anthropic_model).__name__ == "ChatAnthropic"
    assert "openai-secret-marker" not in repr(openai_model)
    assert "anthropic-secret-marker" not in repr(anthropic_model)


def test_provider_factory_rejects_a_missing_external_credential() -> None:
    """Would fail if production silently constructed a provider without its credential."""
    profiles = {
        "anthropic": _profile(
            profile_id="anthropic",
            provider="anthropic",
            credential_env_var="DEFINITELY_NOT_CONFIGURED_PROVIDER_KEY",
        )
    }
    try:
        composition = importlib.import_module("tianji_ops_agent.api.composition")
    except ModuleNotFoundError as error:
        raise AssertionError("production model provider composition is unavailable") from error
    gateway = ModelGateway(
        profiles,
        composition.provider_factories_from_environment(profiles),
    )

    try:
        gateway.get_model("anthropic")
    except RuntimeError as error:
        assert str(error) == "model credential environment variable is not configured"
    else:
        raise AssertionError("missing provider credential was accepted")


def test_migrations_directory_defaults_to_the_packaged_repository_path() -> None:
    settings = Settings(database_url="postgresql://unused")

    assert settings.migrations_path == Path("migrations")


def test_executor_binding_credentials_are_secret_settings() -> None:
    """Would fail if Executor bearer credentials were retained as printable configuration."""
    settings = Settings(
        database_url="postgresql://unused",
        executor_token_bindings=(
            {
                    "organization_id": "org-1",
                    "cluster_id": "cluster-a",
                    "executor_id": "executor-cluster-a",
                    "token": "executor-secret-marker",
            },
        ),
    )

    assert settings.executor_token_bindings[0].token.get_secret_value() == "executor-secret-marker"
    assert "executor-secret-marker" not in repr(settings)


class _Checkpointer:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    async def setup(self) -> None:
        self._events.append("checkpointer:setup")


class _Database:
    def __init__(self, events: list[str]) -> None:
        self.pool = cast(Any, object())
        self._events = events

    @asynccontextmanager
    async def migration_lock(self) -> Any:
        self._events.append("migration:locked")
        try:
            yield cast(Any, object())
        finally:
            self._events.append("migration:unlocked")


class _HttpClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _Clusters:
    async def list_for_organization(self, organization_id: str) -> tuple[object, ...]:
        del organization_id
        return ()


class _Audit:
    async def append(self, event: object) -> None:
        del event


class _Repositories:
    def __init__(self) -> None:
        self.clusters = _Clusters()
        self.audit = _Audit()
        self.evidence = cast(Any, object())


@pytest.mark.asyncio
async def test_production_factory_composes_persistent_runtime_and_shared_gateways(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if production composition left runtime dependencies as deployment stubs."""
    try:
        composition_module = importlib.import_module("tianji_ops_agent.api.composition")
    except ModuleNotFoundError as error:
        raise AssertionError("production runtime composition is unavailable") from error
    events: list[str] = []
    client = _HttpClient()
    checkpointer = _Checkpointer(events)
    database = _Database(events)
    repositories = _Repositories()
    monkeypatch.setenv("PRODUCTION_ANTHROPIC_KEY", "anthropic-secret-marker")
    factory = RuntimeCompositionFactory(
        checkpointer_factory=lambda pool: checkpointer,
        http_client_factory=lambda: client,
    )
    runtime = await factory.build(
        settings=Settings(
            database_url="postgresql://unused",
            data_root=tmp_path / "data",
            prometheus_url="http://prometheus.example",
            loki_url="http://loki.example",
        ),
        database=cast(Any, database),
        repositories=cast(Any, repositories),
        model_profiles={
            "anthropic": _profile(
                profile_id="anthropic",
                provider="anthropic",
                credential_env_var="PRODUCTION_ANTHROPIC_KEY",
            )
        },
        skill_registry=SkillRegistry(tmp_path / "skills"),
    )

    assert isinstance(runtime.runtime, DeepAgentRuntime)
    assert runtime.approvals.repositories is repositories
    assert isinstance(runtime.tool_gateway, ToolGateway)
    assert isinstance(runtime.cluster_gateway, composition_module.ClusterGateway)
    assert runtime.tool_names == (
        "discover",
        "resource_query",
        "telemetry_query",
        "change_query",
        "resource_change",
        "shell_run",
    )
    assert events == ["migration:locked", "checkpointer:setup", "migration:unlocked"]
    assert "anthropic-secret-marker" not in repr(runtime)

    await runtime.close()

    assert client.closed is True
