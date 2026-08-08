from __future__ import annotations

import hashlib
import importlib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import pytest

from tianji_ops_agent.agent.model_gateway import ModelGateway, ModelProfile
from tianji_ops_agent.agent.runtime import DeepAgentRuntime, RunContext
from tianji_ops_agent.api.app import RuntimeCompositionFactory, _load_runtime_composition_factory
from tianji_ops_agent.config import Settings
from tianji_ops_agent.domain.models import (
    Actor,
    ApprovalRequest,
    PolicyDenied,
    Scope,
    ToolCall,
    ToolResult,
)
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
    monkeypatch.setenv("PRODUCTION_DEEPSEEK_KEY", "deepseek-secret-marker")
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
        "deepseek": _profile(
            profile_id="deepseek",
            provider="deepseek",
            credential_env_var="PRODUCTION_DEEPSEEK_KEY",
        ),
    }
    try:
        composition = importlib.import_module("tianji_ops_agent.api.composition")
        openai_module = importlib.import_module("langchain_openai")
        deepseek_module = importlib.import_module("langchain_deepseek")
    except ModuleNotFoundError as error:
        raise AssertionError("production model provider composition is unavailable") from error
    gateway = ModelGateway(
        profiles,
        composition.provider_factories_from_environment(profiles),
    )

    openai_model = gateway.get_model("openai")
    anthropic_model = gateway.get_model("anthropic")
    deepseek_model = gateway.get_model("deepseek")

    assert isinstance(openai_model, openai_module.ChatOpenAI)
    assert type(anthropic_model).__name__ == "ChatAnthropic"
    assert isinstance(deepseek_model, deepseek_module.ChatDeepSeek)
    assert "openai-secret-marker" not in repr(openai_model)
    assert "anthropic-secret-marker" not in repr(anthropic_model)
    assert "deepseek-secret-marker" not in repr(deepseek_model)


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

    actor = Actor(
        id="operator-1",
        organization_id="org-1",
        roles=frozenset(
            {
                "operator",
                "environment:prod",
                "cluster:cluster-a",
                "cluster:cluster-b",
                "namespace:payments",
            }
        ),
    )
    tools = runtime.runtime._tool_provider(  # type: ignore[attr-defined]
        RunContext(
            run_id="run-multi-cluster",
            org_id="org-1",
            agent_profile="default",
            model_profile="anthropic",
            actor=actor,
            target_scopes=(
                Scope(
                    organization_id="org-1",
                    environment="prod",
                    cluster="cluster-a",
                    namespaces=("payments",),
                ),
                Scope(
                    organization_id="org-1",
                    environment="prod",
                    cluster="cluster-b",
                    namespaces=("payments",),
                ),
            ),
        )
    )

    assert tuple(tool.name for tool in tools) == runtime.tool_names
    assert all("cluster_id" in tool.args_schema.model_fields for tool in tools)

    await runtime.close()

    assert client.closed is True


@pytest.mark.asyncio
async def test_production_factory_wires_exact_match_shell_rules_into_governance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Would fail if production retained the always-UNKNOWN shell classifier."""
    events: list[str] = []
    client = _HttpClient()
    repositories = _Repositories()
    monkeypatch.setenv("PRODUCTION_ANTHROPIC_KEY", "anthropic-secret-marker")
    script = "#!/bin/sh\nkubectl scale deployment/api --replicas=2\n"
    script_sha256 = hashlib.sha256(script.encode()).hexdigest()
    settings = Settings(
        database_url="postgresql://unused",
        data_root=tmp_path / "data",
        shell_classification_rules=(
            {
                "command": ["kubectl", "get", "pods"],
                "classification": "read_only",
            },
            {
                "command": ["sh", "/tianji/script/script"],
                "script_sha256": script_sha256,
                "classification": "mutation",
            },
        ),
    )
    factory = RuntimeCompositionFactory(
        checkpointer_factory=lambda pool: _Checkpointer(events),
        http_client_factory=lambda: client,
    )
    runtime = await factory.build(
        settings=settings,
        database=cast(Any, _Database(events)),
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
    actor = Actor(
        id="operator-1",
        organization_id="org-1",
        roles=frozenset(
            {"operator", "environment:dev", "cluster:cluster-a", "namespace:payments"}
        ),
    )
    scope = Scope(
        organization_id="org-1",
        environment="dev",
        cluster="cluster-a",
        namespaces=("payments",),
    )
    assert runtime.tool_gateway is not None

    read_only = await runtime.tool_gateway.execute(
        ToolCall(
            id="call-shell-read",
            name="shell_run",
            arguments={
                "command": ["kubectl", "get", "pods"],
                "namespace": "payments",
                "classification": "mutation",
            },
            actor=actor,
            scope=scope,
        )
    )
    mutation = await runtime.tool_gateway.execute(
        ToolCall(
            id="call-shell-mutation",
            name="shell_run",
            arguments={
                "command": ["sh", "/tianji/script/script"],
                "namespace": "payments",
                "classification": "read_only",
                "script": script,
                "script_sha256": script_sha256,
            },
            actor=actor,
            scope=scope,
        )
    )
    wrong_digest_script = "#!/bin/sh\nkubectl get pods\n"
    unmatched = await runtime.tool_gateway.execute(
        ToolCall(
            id="call-shell-unmatched",
            name="shell_run",
            arguments={
                "command": ["sh", "/tianji/script/script"],
                "namespace": "payments",
                "classification": "read_only",
                "script": wrong_digest_script,
                "script_sha256": hashlib.sha256(wrong_digest_script.encode()).hexdigest(),
            },
            actor=actor,
            scope=scope,
        )
    )

    assert isinstance(read_only, ToolResult)
    assert not isinstance(read_only, PolicyDenied)
    assert isinstance(mutation, ApprovalRequest)
    assert isinstance(unmatched, PolicyDenied)
    await runtime.close()
