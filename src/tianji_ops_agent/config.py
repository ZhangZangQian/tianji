from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TIANJI_AGENT_", env_file=".env")

    database_url: str
    service_name: str = "tianji-ops-agent"
    model_profiles_path: Path = Path("config/model_profiles.json")
    alertmanager_cluster_label_keys: tuple[str, ...] = ("cluster",)
    alertmanager_volatile_label_keys: frozenset[str] = frozenset()
    alertmanager_alert_name_label: str = "alertname"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
