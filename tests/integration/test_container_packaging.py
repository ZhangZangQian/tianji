from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
def _docker(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *arguments],
        cwd=_ROOT,
        check=check,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="module")
def packaged_images() -> Iterator[tuple[str, str]]:
    control_image = os.environ.get("TIANJI_TEST_CONTROL_IMAGE")
    executor_image = os.environ.get("TIANJI_TEST_EXECUTOR_IMAGE")
    if control_image is None or executor_image is None:
        pytest.skip("set TIANJI_TEST_CONTROL_IMAGE and TIANJI_TEST_EXECUTOR_IMAGE")
    if shutil.which("docker") is None:
        pytest.skip("Docker CLI is unavailable")
    if _docker("info", check=False).returncode != 0:
        pytest.skip("Docker server is unavailable")
    if _docker("image", "inspect", control_image, check=False).returncode != 0:
        pytest.fail(f"control-plane image is unavailable: {control_image}")
    if _docker("image", "inspect", executor_image, check=False).returncode != 0:
        pytest.fail(f"Executor image is unavailable: {executor_image}")
    yield control_image, executor_image


def _inspect(image: str) -> dict[str, object]:
    result = _docker("image", "inspect", image)
    return json.loads(result.stdout)[0]


def test_control_plane_image_contains_the_built_react_workbench(
    packaged_images: tuple[str, str],
) -> None:
    """Would fail if the production image copied source or a placeholder instead of Vite output."""
    control_image, _ = packaged_images
    script = """
from pathlib import Path
import shutil

dist = Path('/app/src/tianji_ops_agent/web/dist')
index = (dist / 'index.html').read_text(encoding='utf-8')
assets = tuple((dist / 'assets').glob('*'))
assert '<div id="root"></div>' in index
assert '/assets/' in index
assert len(assets) >= 5
assert sum(path.stat().st_size for path in assets) > 100_000
assert shutil.which('node') is None
"""

    result = _docker("run", "--rm", "--entrypoint", "python", control_image, "-c", script)

    assert result.returncode == 0


@pytest.mark.parametrize("position", [0, 1], ids=["control-plane", "executor"])
def test_images_have_non_root_runtime_healthchecks_and_no_baked_secrets(
    packaged_images: tuple[str, str],
    position: int,
) -> None:
    """Would fail if either runtime regressed to root, lost its probe, or baked credentials."""
    image = packaged_images[position]
    metadata = _inspect(image)
    config = metadata["Config"]
    assert isinstance(config, dict)
    assert config["User"] not in {"", "0", "root", "0:0"}
    assert isinstance(config["Healthcheck"], dict)
    environment = config.get("Env") or []
    assert all(
        not entry.startswith(("TIANJI_AGENT_JWT_SIGNING_KEY=", "TIANJI_EXECUTOR_TOKEN="))
        for entry in environment
    )


def test_executor_image_is_python_only_and_excludes_workbench_assets(
    packaged_images: tuple[str, str],
) -> None:
    """Would fail if frontend build tooling or control-plane assets leaked into Executor."""
    _, executor_image = packaged_images
    script = """
from pathlib import Path
import shutil

assert shutil.which('node') is None
web_root = Path('/app/src/tianji_ops_agent/web')
assert not any(path.is_file() for path in web_root.rglob('*'))
"""

    result = _docker("run", "--rm", "--entrypoint", "python", executor_image, "-c", script)

    assert result.returncode == 0
