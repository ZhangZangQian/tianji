from pathlib import Path

from tianji_ops_agent.config import Settings


def test_settings_ignore_dotenv_entries_outside_agent_prefix(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        """POSTGRES_PASSWORD=local-only
TIANJI_AGENT_DATABASE_URL=postgresql://user:pass@localhost:5432/app
TIANJI_PILOT_ORGANIZATION_ID=pilot-org
""",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]

    assert settings.database_url == "postgresql://user:pass@localhost:5432/app"
