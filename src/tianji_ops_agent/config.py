from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TIANJI_AGENT_", env_file=".env")

    database_url: str
    service_name: str = "tianji-ops-agent"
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


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
