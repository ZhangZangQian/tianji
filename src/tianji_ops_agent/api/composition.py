"""In-repository production composition for the control-plane runtime."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Protocol, cast

import httpx
from deepagents.backends import FilesystemBackend
from langchain.chat_models import init_chat_model
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import SecretStr

from tianji_ops_agent.adapters.change_evidence import ChangeEvidenceAdapter
from tianji_ops_agent.adapters.cluster_gateway import ClusterGateway, ClusterTokenBinding
from tianji_ops_agent.adapters.loki import LokiAdapter
from tianji_ops_agent.adapters.prometheus import PrometheusAdapter
from tianji_ops_agent.agent.checkpoint import create_async_postgres_checkpointer
from tianji_ops_agent.agent.middleware import DeepAgentCheckpointResumer
from tianji_ops_agent.agent.model_gateway import ModelGateway, ModelProfile, ProviderFactory
from tianji_ops_agent.agent.runtime import DeepAgentRuntime, RunContext
from tianji_ops_agent.agent.tool_adapters import ToolAdapterContext, build_tool_adapters
from tianji_ops_agent.approvals.service import ApprovalService, CheckpointBinding
from tianji_ops_agent.config import Settings
from tianji_ops_agent.domain.models import Actor, Scope, ToolResult
from tianji_ops_agent.evidence.redaction import Redactor
from tianji_ops_agent.evidence.store import AsyncEvidenceStore
from tianji_ops_agent.skills.registry import RepositorySkillResolver, SkillRegistry
from tianji_ops_agent.storage.postgres import DictConnectionPool, PostgresDatabase
from tianji_ops_agent.storage.repositories import PostgresRepositories
from tianji_ops_agent.tools.builtins import BuiltInToolSet, ShellClassification
from tianji_ops_agent.tools.gateway import AuditSink, ToolGateway
from tianji_ops_agent.tools.policy import DefaultPolicyEngine
from tianji_ops_agent.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from tianji_ops_agent.api.app import RuntimeComposition

_SUPPORTED_MODEL_PROVIDERS = frozenset({"anthropic", "openai"})
_READ_ONLY_EXECUTOR_TOOLS = frozenset({"discover", "resource_query"})


class _Checkpointer(Protocol):
    async def setup(self) -> None: ...


CheckpointerFactory = Callable[[DictConnectionPool], _Checkpointer]
HttpClientFactory = Callable[[], httpx.AsyncClient]


def provider_factories_from_environment(
    profiles: Mapping[str, ModelProfile],
) -> dict[str, ProviderFactory]:
    """Build provider adapters that resolve credential values only at model construction."""
    providers = {profile.provider for profile in profiles.values()}
    unsupported = providers - _SUPPORTED_MODEL_PROVIDERS
    if unsupported:
        raise RuntimeError(f"unsupported model providers: {', '.join(sorted(unsupported))}")
    return {provider: _environment_provider(provider) for provider in providers}


def _environment_provider(provider: str) -> ProviderFactory:
    def build(profile: ModelProfile) -> BaseChatModel:
        credential = os.environ.get(profile.credential_env_var)
        if credential is None:
            raise RuntimeError("model credential environment variable is not configured")
        generation = {key: _plain_value(value) for key, value in profile.generation.items()}
        initializer = cast(Any, init_chat_model)
        model = initializer(
            profile.model,
            model_provider=provider,
            api_key=SecretStr(credential),
            **generation,
        )
        return cast(BaseChatModel, model)

    return build


def _plain_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _plain_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain_value(item) for item in value]
    return value


class RuntimeCompositionFactory:
    """Compose all production-owned runtime integrations after PostgreSQL opens."""

    def __init__(
        self,
        *,
        checkpointer_factory: CheckpointerFactory = create_async_postgres_checkpointer,
        http_client_factory: HttpClientFactory = httpx.AsyncClient,
    ) -> None:
        self._checkpointer_factory = checkpointer_factory
        self._http_client_factory = http_client_factory

    async def build(
        self,
        *,
        settings: Settings,
        database: PostgresDatabase,
        repositories: PostgresRepositories,
        model_profiles: Mapping[str, ModelProfile],
        skill_registry: SkillRegistry | RepositorySkillResolver,
    ) -> RuntimeComposition:
        from tianji_ops_agent.api.app import RuntimeComposition

        checkpointer = self._checkpointer_factory(database.pool)
        async with database.migration_lock():
            await checkpointer.setup()

        redactor = Redactor()
        client = self._http_client_factory()
        evidence_store = AsyncEvidenceStore(
            repositories.evidence,
            redactor,
        )
        cluster_gateway = ClusterGateway(
            token_bindings=tuple(
                ClusterTokenBinding.from_token(
                    binding.organization_id,
                    binding.cluster_id,
                    binding.token.get_secret_value(),
                    binding.executor_id,
                )
                for binding in settings.executor_token_bindings
            ),
            read_only_tools=_READ_ONLY_EXECUTOR_TOOLS,
        )
        registry = ToolRegistry()
        BuiltInToolSet(
            capability_catalog=_RepositoryCapabilityCatalog(repositories),
            cluster_gateway=cluster_gateway,
            prometheus=PrometheusAdapter(
                client=client,
                base_url=settings.prometheus_url,
                auth_headers=_bearer_headers(settings.prometheus_bearer_token),
                timeout=settings.observability_timeout_seconds,
                evidence_store=evidence_store,
            ),
            loki=LokiAdapter(
                client=client,
                base_url=settings.loki_url,
                auth_headers=_bearer_headers(settings.loki_bearer_token),
                timeout=settings.observability_timeout_seconds,
                evidence_store=evidence_store,
            ),
            change_evidence=ChangeEvidenceAdapter(fixtures=(), evidence_store=evidence_store),
            shell_classifier=_FailClosedShellClassifier(),
        ).register(registry)
        gateway = ToolGateway(
            registry,
            DefaultPolicyEngine(),
            cast(AuditSink, repositories.audit),
        )
        approvals = ApprovalService(
            repositories,
            DeepAgentCheckpointResumer(_missing_active_graph),
            redactor=redactor,
        )
        runtime = DeepAgentRuntime(
            model_gateway=ModelGateway(
                model_profiles,
                provider_factories_from_environment(model_profiles),
            ),
            skill_registry=skill_registry,
            tool_provider=lambda context: _tools_for_context(context, registry, gateway),
            checkpointer=cast(BaseCheckpointSaver[Any], checkpointer),
            workspace_factory=lambda context: FilesystemBackend(
                root_dir=settings.data_root / "workspaces" / context.org_id / context.run_id,
                virtual_mode=True,
            ),
            redactor=redactor,
            approval_service=approvals,
        )

        async def close() -> None:
            await client.aclose()

        return RuntimeComposition(
            runtime=runtime,
            approvals=approvals,
            close=close,
            cluster_gateway=cluster_gateway,
            tool_gateway=gateway,
            tool_names=registry.names(),
        )


def _bearer_headers(token: SecretStr | None) -> dict[str, str]:
    return {} if token is None else {"Authorization": f"Bearer {token.get_secret_value()}"}


def _tools_for_context(
    context: RunContext,
    registry: ToolRegistry,
    gateway: ToolGateway,
) -> Sequence[BaseTool]:
    if context.actor is None or len(context.target_scopes) != 1:
        return ()
    return build_tool_adapters(
        gateway,
        registry.specs(),
        ToolAdapterContext(actor=context.actor, scope=context.target_scopes[0]),
    )


def _missing_active_graph(binding: CheckpointBinding) -> Any:
    del binding
    raise RuntimeError("approval checkpoint graph is not active in this process")


class _FailClosedShellClassifier:
    def classify(
        self,
        *,
        command: tuple[str, ...],
        script_sha256: str | None,
    ) -> ShellClassification:
        del command, script_sha256
        return ShellClassification.UNKNOWN


class _RepositoryCapabilityCatalog:
    def __init__(self, repositories: PostgresRepositories) -> None:
        self._repositories = repositories

    async def discover(self, *, actor: Actor, scope: Scope) -> ToolResult:
        if actor.organization_id != scope.organization_id:
            return ToolResult.failed(
                error_code="organization_scope_mismatch",
                retryable=False,
                summary="Capability discovery scope is not authorized.",
            )
        clusters = await self._repositories.clusters.list_for_organization(actor.organization_id)
        visible = [cluster for cluster in clusters if scope.cluster in {None, cluster.id}]
        return ToolResult.succeeded(
            summary=f"Discovered {len(visible)} configured clusters.",
            data={
                "clusters": [
                    {"id": cluster.id, "external_id": cluster.external_id, "name": cluster.name}
                    for cluster in visible
                ]
            },
        )


__all__ = ["ClusterGateway", "RuntimeCompositionFactory", "provider_factories_from_environment"]
