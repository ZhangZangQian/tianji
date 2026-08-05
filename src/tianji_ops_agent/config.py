from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from tianji_ops_agent.tools.shell_classifier import ShellClassificationRule


class ExecutorTokenBindingSettings(BaseModel):
    """One externally supplied Executor credential; only its hash enters the gateway."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    organization_id: str = Field(min_length=1, max_length=128)
    cluster_id: str = Field(min_length=1, max_length=128)
    executor_id: str = Field(min_length=1, max_length=128)
    token: SecretStr


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TIANJI_AGENT_",
        env_file=".env",
        dotenv_filtering="match_prefix",
    )

    database_url: str
    service_name: str = "tianji-ops-agent"
    migrations_path: Path = Path("migrations")
    data_root: Path = Path("data")
    model_profiles_path: Path = Path("config/model_profiles.json")
    skills_root: Path = Path("skills")
    runtime_composition_factory: str | None = None
    default_agent_profile: str = "default"
    default_model_profile: str = "openai-triage"
    jwt_signing_key: SecretStr | None = None
    jwt_issuer: str | None = None
    jwt_audience: str | None = None
    jwt_algorithms: tuple[str, ...] = ("RS256",)
    alertmanager_cluster_label_keys: tuple[str, ...] = ("cluster",)
    alertmanager_volatile_label_keys: frozenset[str] = frozenset()
    alertmanager_alert_name_label: str = "alertname"
    prometheus_url: str = "http://prometheus:9090"
    prometheus_bearer_token: SecretStr | None = None
    loki_url: str = "http://loki:3100"
    loki_bearer_token: SecretStr | None = None
    observability_timeout_seconds: float = Field(default=10.0, gt=0)
    executor_token_bindings: tuple[ExecutorTokenBindingSettings, ...] = ()
    shell_classification_rules: tuple[ShellClassificationRule, ...] = ()


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
