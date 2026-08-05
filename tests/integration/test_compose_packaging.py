from __future__ import annotations

import os
import subprocess
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[2]


def test_postgres_only_compose_command_does_not_require_control_plane_secrets() -> None:
    """Would fail if disabled profile interpolation broke the approved postgres command."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {
            "TIANJI_AGENT_JWT_SIGNING_KEY",
            "TIANJI_AGENT_RUNTIME_COMPOSITION_FACTORY",
        }
    }

    result = subprocess.run(
        ["docker", "compose", "config", "--services"],
        cwd=_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["postgres"]


def test_control_plane_compose_forwards_administrator_shell_rules() -> None:
    """Would fail if local production composition could not receive exact-match rules."""
    compose = yaml.safe_load((_ROOT / "compose.yaml").read_text(encoding="utf-8"))
    environment = compose["services"]["control-plane"]["environment"]

    assert environment["TIANJI_AGENT_SHELL_CLASSIFICATION_RULES"] == (
        "${TIANJI_AGENT_SHELL_CLASSIFICATION_RULES:-[]}"
    )
