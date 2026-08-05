from __future__ import annotations

import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def _executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def test_live_pilot_acceptance_posts_to_control_plane_and_preserves_cluster_isolation(
    tmp_path: Path,
) -> None:
    """Would fail if `test` bypassed the control plane or leaked either bearer value."""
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
    received: list[tuple[str, dict[str, str], dict[str, object] | None]] = []

    class _ControlPlaneHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            content_length = int(self.headers["Content-Length"])
            received.append(
                (
                    self.path,
                    dict(self.headers.items()),
                    json.loads(self.rfile.read(content_length)),
                )
            )
            mutated.touch()
            body = json.dumps(
                {
                    "results": [
                        {
                            "created_new_run": True,
                            "run_id": "run-live-acceptance",
                        }
                    ]
                }
            ).encode()
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            received.append((self.path, dict(self.headers.items()), None))
            if self.path == "/v1/admin/executors":
                body = json.dumps(
                    [
                        {
                            "cluster_id": "cluster-a",
                            "executor_id": "executor-cluster-a",
                            "connected": True,
                            "connected_at": "2026-08-05T00:00:00+00:00",
                            "last_heartbeat_at": None,
                        },
                        {
                            "cluster_id": "cluster-b",
                            "executor_id": "executor-cluster-b",
                            "connected": True,
                            "connected_at": "2026-08-05T00:00:00+00:00",
                            "last_heartbeat_at": None,
                        },
                    ]
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            body = (
                b'id: 1\n'
                b'event: run_finished\n'
                b'data: {"type":"run_finished","outcome":"completed",'
                b'"operation":{"outcome":"verified",'
                b'"evidence_references":["evidence://kubernetes/payments"]}}\n\n'
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    control_plane = ThreadingHTTPServer(("127.0.0.1", 0), _ControlPlaneHandler)
    control_plane_thread = threading.Thread(target=control_plane.serve_forever)
    control_plane_thread.start()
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
  if [[ "$*" == *'env[0].value'* ]]; then
    [[ "$context" == "kind-tianji-pilot-cluster-a" ]] && printf cluster-a || printf cluster-b
  elif [[ "$*" == *'env[1].value'* ]]; then
    [[ "$context" == "kind-tianji-pilot-cluster-a" ]] && printf executor-cluster-a || printf executor-cluster-b
  else
    echo "unexpected executor identity query: $*" >&2
    exit 90
  fi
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
    environment = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "TIANJI_PILOT_STATE_DIR": str(state_dir),
        "PILOT_TEST_LOG": str(log),
        "PILOT_TEST_MUTATED": str(mutated),
    }

    try:
        result = subprocess.run(
            [str(_ROOT / "scripts/kind-pilot.sh"), "test"],
            cwd=_ROOT,
            env={
                **environment,
                "TIANJI_PILOT_CONTROL_PLANE_HTTP_URL": (
                    f"http://127.0.0.1:{control_plane.server_port}"
                ),
                "TIANJI_PILOT_ALERTMANAGER_WEBHOOK_TOKEN": "webhook-secret-value",
                "TIANJI_PILOT_RUNS_BEARER_TOKEN": "jwt-secret-value",
            },
            check=False,
            capture_output=True,
            text=True,
        )
    finally:
        control_plane.shutdown()
        control_plane.server_close()
        control_plane_thread.join()

    assert result.returncode == 0, result.stderr
    calls = log.read_text(encoding="utf-8")
    assert calls.count("get deployment payments") == 4
    assert "pilot_recovery" not in calls
    assert "exec deployment/tianji-executor" not in calls
    assert "--context kind-tianji-pilot-cluster-b -n payments get deployment payments" in calls
    admin_path, admin_headers, admin_payload = received[0]
    assert admin_path == "/v1/admin/executors"
    assert admin_headers["Authorization"] == "Bearer jwt-secret-value"
    assert admin_payload is None
    post_path, post_headers, post_payload = received[1]
    assert post_path == "/v1/alerts/alertmanager"
    assert post_headers["X-Tianji-Webhook-Token"] == "webhook-secret-value"
    assert "Authorization" not in post_headers
    assert post_payload == {
        "alerts": [
            {
                "annotations": {"summary": "Payments workload unavailable"},
                "endsAt": "0001-01-01T00:00:00Z",
                "fingerprint": "kind-pilot-cluster-a-payments-unavailable",
                "generatorURL": "https://prometheus.example.test/graph?g0.expr=up",
                "labels": {
                    "alertname": "PilotWorkloadUnavailable",
                    "cluster": "cluster-a",
                    "namespace": "payments",
                    "service": "payments",
                    "severity": "critical",
                },
                "startsAt": "2026-08-01T00:00:00Z",
                "status": "firing",
            }
        ],
        "commonAnnotations": {"summary": "Payments workload unavailable"},
        "commonLabels": {
            "alertname": "PilotWorkloadUnavailable",
            "cluster": "cluster-a",
            "namespace": "payments",
            "service": "payments",
            "severity": "critical",
        },
        "externalURL": "https://alertmanager.example.test",
        "groupKey": '{}:{alertname="PilotWorkloadUnavailable"}',
        "groupLabels": {"alertname": "PilotWorkloadUnavailable"},
        "notification_reason": "firing",
        "receiver": "tianji",
        "status": "firing",
        "truncatedAlerts": 0,
        "version": "4",
    }
    get_path, get_headers, get_payload = received[2]
    assert get_path == "/v1/runs/run-live-acceptance/events"
    assert get_headers["Authorization"] == "Bearer jwt-secret-value"
    assert get_payload is None
    assert "webhook-secret-value" not in result.stdout + result.stderr + calls
    assert "jwt-secret-value" not in result.stdout + result.stderr + calls
    assert "Live control-plane acceptance verified: cluster-a replicas=1, cluster-b replicas=0." in result.stdout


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


def test_create_installs_pinned_shell_image_and_sandbox_network_policy(tmp_path: Path) -> None:
    """Would fail if the reproducible Kind path omitted shell image or egress policy wiring."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    _executable(
        bin_dir / "kind",
        """#!/usr/bin/env bash
set -euo pipefail
echo "kind $*" >>"$PILOT_TEST_LOG"
if [[ "$*" == "get clusters" ]]; then exit 0; fi
""",
    )
    _executable(
        bin_dir / "docker",
        """#!/usr/bin/env bash
set -euo pipefail
echo "docker $*" >>"$PILOT_TEST_LOG"
""",
    )
    _executable(
        bin_dir / "kubectl",
        """#!/usr/bin/env bash
set -euo pipefail
echo "kubectl $*" >>"$PILOT_TEST_LOG"
if [[ "$*" == *"apply -f -"* ]]; then
  payload=$(cat)
  printf 'stdin %s\n' "${payload//$'\n'/|}" >>"$PILOT_TEST_LOG"
fi
""",
    )
    sandbox_image="registry.example/ops-shell@sha256:" + "a" * 64

    result = subprocess.run(
        [str(_ROOT / "scripts/kind-pilot.sh"), "create"],
        cwd=_ROOT,
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TIANJI_PILOT_STATE_DIR": str(tmp_path / "state"),
            "PILOT_TEST_LOG": str(log),
            "TIANJI_PILOT_CONTROL_PLANE_URL": (
                "ws://control-plane.test/v1/executors/connect"
            ),
            "TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_A": "token-cluster-a",
            "TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_B": "token-cluster-b",
            "TIANJI_PILOT_SHELL_SANDBOX_IMAGE": sandbox_image,
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    calls = log.read_text(encoding="utf-8")
    assert f"docker pull {sandbox_image}" in calls
    assert calls.count(f"kind load docker-image {sandbox_image}") == 2
    assert calls.count("sandbox-network-policy.yaml") == 2
    assert calls.count("TIANJI_EXECUTOR_SHELL_SANDBOX_IMAGE") == 2
    assert calls.count(sandbox_image) >= 5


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
            "TIANJI_PILOT_SHELL_SANDBOX_IMAGE": (
                "registry.example/ops-shell@sha256:" + "a" * 64
            ),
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
