from __future__ import annotations

import os
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def _executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def test_real_pilot_test_mutates_only_cluster_a_and_queries_both_clusters(tmp_path: Path) -> None:
    """Would fail if the real script stopped executing in-cluster or checking isolation."""
    bin_dir = tmp_path / "bin"
    state_dir = tmp_path / "state"
    bin_dir.mkdir()
    state_dir.mkdir()
    (state_dir / "created-clusters").write_text(
        "tianji-pilot-cluster-a\ntianji-pilot-cluster-b\n",
        encoding="utf-8",
    )
    log = tmp_path / "calls.log"
    mutated = tmp_path / "mutated"
    _executable(
        bin_dir / "kubectl",
        """#!/usr/bin/env bash
set -euo pipefail
echo "$*" >>"$PILOT_TEST_LOG"
context=""
for ((index=1; index<=$#; index++)); do
  if [[ "${!index}" == "--context" ]]; then
    next=$((index + 1)); context="${!next}"
  fi
done
if [[ "$*" == *"get deployment tianji-executor"* ]]; then
  [[ "$context" == "kind-tianji-pilot-cluster-a" ]] && printf cluster-a || printf cluster-b
elif [[ "$*" == *"exec deployment/tianji-executor"* ]]; then
  [[ "$context" == "kind-tianji-pilot-cluster-a" ]]
  touch "$PILOT_TEST_MUTATED"
  printf '{"cluster_id":"cluster-a","outcome":"verified","ready_replicas":1,"evidence_source":"resource_query"}'
elif [[ "$*" == *"get deployment payments"* ]]; then
  if [[ "$context" == "kind-tianji-pilot-cluster-a" && -f "$PILOT_TEST_MUTATED" ]]; then
    printf 1
  else
    printf 0
  fi
else
  echo "unexpected kubectl call: $*" >&2
  exit 90
fi
""",
    )
    _executable(
        bin_dir / "uv",
        """#!/usr/bin/env bash
set -euo pipefail
echo "uv $*" >>"$PILOT_TEST_LOG"
""",
    )
    environment = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "TIANJI_PILOT_STATE_DIR": str(state_dir),
        "PILOT_TEST_LOG": str(log),
        "PILOT_TEST_MUTATED": str(mutated),
    }

    result = subprocess.run(
        [str(_ROOT / "scripts/kind-pilot.sh"), "test"],
        cwd=_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    calls = log.read_text(encoding="utf-8")
    assert calls.count("get deployment payments") == 4
    assert (
        "--context kind-tianji-pilot-cluster-a -n tianji-system exec "
        "deployment/tianji-executor -- python -m "
        "tianji_ops_agent.executor.pilot_recovery"
    ) in calls
    assert "--context kind-tianji-pilot-cluster-b -n payments get deployment payments" in calls
    assert "Real cluster recovery verified: cluster-a ready=1, cluster-b ready=0." in result.stdout


def test_create_refuses_a_preexisting_pilot_cluster_before_building_or_deleting(tmp_path: Path) -> None:
    """Would fail if create could adopt or destroy an unrelated cluster with a pilot-shaped name."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    _executable(
        bin_dir / "kind",
        """#!/usr/bin/env bash
set -euo pipefail
echo "kind $*" >>"$PILOT_TEST_LOG"
if [[ "$*" == "get clusters" ]]; then
  printf 'tianji-pilot-cluster-a\\n'
fi
""",
    )
    _executable(bin_dir / "docker", "#!/usr/bin/env bash\necho docker >>\"$PILOT_TEST_LOG\"\n")
    _executable(bin_dir / "kubectl", "#!/usr/bin/env bash\necho kubectl >>\"$PILOT_TEST_LOG\"\n")

    result = subprocess.run(
        [str(_ROOT / "scripts/kind-pilot.sh"), "create"],
        cwd=_ROOT,
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TIANJI_PILOT_STATE_DIR": str(tmp_path / "state"),
            "PILOT_TEST_LOG": str(log),
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "refusing to reuse pre-existing cluster: tianji-pilot-cluster-a" in result.stderr
    assert log.read_text(encoding="utf-8") == "kind get clusters\n"


def test_failed_create_deletes_only_cluster_created_during_this_invocation(tmp_path: Path) -> None:
    """Would fail if a failed second creation leaked, or cleanup touched a pre-existing cluster."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    _executable(
        bin_dir / "kind",
        """#!/usr/bin/env bash
set -euo pipefail
echo "kind $*" >>"$PILOT_TEST_LOG"
case "$*" in
  "get clusters") exit 0 ;;
  "create cluster --name tianji-pilot-cluster-a --wait 120s") exit 0 ;;
  "load docker-image"*) exit 41 ;;
  "delete cluster --name tianji-pilot-cluster-a") exit 0 ;;
  *) echo "unexpected kind call: $*" >&2; exit 90 ;;
esac
""",
    )
    _executable(bin_dir / "docker", "#!/usr/bin/env bash\nexit 0\n")
    _executable(bin_dir / "kubectl", "#!/usr/bin/env bash\nexit 0\n")
    state_dir = tmp_path / "state"

    result = subprocess.run(
        [str(_ROOT / "scripts/kind-pilot.sh"), "create"],
        cwd=_ROOT,
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TIANJI_PILOT_STATE_DIR": str(state_dir),
            "PILOT_TEST_LOG": str(log),
            "TIANJI_PILOT_CONTROL_PLANE_URL": "ws://control-plane.test/v1/executors/connect",
            "TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_A": "token-cluster-a",
            "TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_B": "token-cluster-b",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    calls = log.read_text(encoding="utf-8")
    assert "kind delete cluster --name tianji-pilot-cluster-a" in calls
    assert "kind delete cluster --name tianji-pilot-cluster-b" not in calls
    assert not (state_dir / "created-clusters").exists()


def test_destroy_deletes_only_exact_names_recorded_as_pilot_owned(tmp_path: Path) -> None:
    """Would fail if destroy inferred ownership from a name rather than the state record."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    _executable(
        bin_dir / "kind",
        """#!/usr/bin/env bash
set -euo pipefail
echo "kind $*" >>"$PILOT_TEST_LOG"
""",
    )
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "created-clusters").write_text(
        "tianji-pilot-cluster-a\nunrelated-cluster\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [str(_ROOT / "scripts/kind-pilot.sh"), "destroy"],
        cwd=_ROOT,
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TIANJI_PILOT_STATE_DIR": str(state_dir),
            "PILOT_TEST_LOG": str(log),
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert log.read_text(encoding="utf-8") == "kind delete cluster --name tianji-pilot-cluster-a\n"
