#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
STATE_DIR=${TIANJI_PILOT_STATE_DIR:-"$ROOT_DIR/data/pilot"}
STATE_FILE="$STATE_DIR/created-clusters"
CONTROL_IMAGE="tianji-ops-agent-control-plane:pilot"
EXECUTOR_IMAGE="tianji-ops-agent-executor:pilot"
SHELL_SANDBOX_IMAGE=${TIANJI_PILOT_SHELL_SANDBOX_IMAGE:-}
CLUSTERS=("tianji-pilot-cluster-a" "tianji-pilot-cluster-b")
CLUSTER_IDS=("cluster-a" "cluster-b")

require_command() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "required command is missing: $1" >&2
    exit 1
  }
}

kind_has_cluster() {
  local target=$1
  local cluster
  while IFS= read -r cluster; do
    [[ "$cluster" == "$target" ]] && return 0
  done < <(kind get clusters 2>/dev/null)
  return 1
}

context_for() {
  printf 'kind-%s' "$1"
}

executor_token_for() {
  case "$1" in
    cluster-a) printf '%s' "${TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_A:-}" ;;
    cluster-b) printf '%s' "${TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_B:-}" ;;
    *)
      echo "unknown pilot cluster identity: $1" >&2
      exit 2
      ;;
  esac
}

require_pilot_connection_settings() {
  [[ -n "${TIANJI_PILOT_CONTROL_PLANE_URL:-}" ]] || {
    echo "TIANJI_PILOT_CONTROL_PLANE_URL is required (for example wss://control-plane.example/v1/executors/connect)" >&2
    exit 1
  }
  [[ -n "$(executor_token_for cluster-a)" ]] || {
    echo "TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_A is required" >&2
    exit 1
  }
  [[ -n "$(executor_token_for cluster-b)" ]] || {
    echo "TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_B is required" >&2
    exit 1
  }
  [[ "$SHELL_SANDBOX_IMAGE" =~ ^[^[:space:]@]+@sha256:[0-9a-f]{64}$ ]] || {
    echo "TIANJI_PILOT_SHELL_SANDBOX_IMAGE must be an immutable sha256 image digest" >&2
    exit 1
  }
}

apply_executor() {
  local cluster_name=$1
  local cluster_id=$2
  local context token
  context=$(context_for "$cluster_name")
  token=$(executor_token_for "$cluster_id")

  kubectl --context "$context" create namespace tianji-system \
    --dry-run=client -o yaml | kubectl --context "$context" apply -f -
  kubectl --context "$context" create namespace payments \
    --dry-run=client -o yaml | kubectl --context "$context" apply -f -
  kubectl --context "$context" -n tianji-system create configmap tianji-executor-config \
    --from-literal=organization-id="${TIANJI_PILOT_ORGANIZATION_ID:-pilot-org}" \
    --from-literal=control-plane-url="$TIANJI_PILOT_CONTROL_PLANE_URL" \
    --dry-run=client -o yaml | kubectl --context "$context" apply -f -
  printf '%s' "$token" | kubectl --context "$context" -n tianji-system create secret generic \
    tianji-executor-secrets --from-file=bearer-token=/dev/stdin --dry-run=client -o yaml \
    | kubectl --context "$context" apply -f -
  kubectl --context "$context" apply -f "$ROOT_DIR/deploy/pilot/fixtures.yaml"
  kubectl --context "$context" apply -f "$ROOT_DIR/deploy/executor/rbac.yaml"
  kubectl --context "$context" apply \
    -f "$ROOT_DIR/deploy/executor/sandbox-network-policy.yaml"
  sed -e "s|__CLUSTER_ID__|$cluster_id|g" \
    -e "s|__SHELL_SANDBOX_IMAGE__|$SHELL_SANDBOX_IMAGE|g" \
    "$ROOT_DIR/deploy/executor/deployment.yaml" \
    | kubectl --context "$context" apply -f -
  kubectl --context "$context" -n tianji-system rollout status \
    deployment/tianji-executor --timeout=180s
  kubectl --context "$context" -n tianji-system rollout status \
    deployment/pilot-prometheus --timeout=180s
  kubectl --context "$context" -n tianji-system rollout status \
    deployment/pilot-loki --timeout=180s
}

create() {
  require_command docker
  require_command kubectl
  require_command kind

  if [[ -e "$STATE_FILE" ]]; then
    echo "pilot state already exists; run destroy before create" >&2
    exit 1
  fi
  for cluster in "${CLUSTERS[@]}"; do
    if kind_has_cluster "$cluster"; then
      echo "refusing to reuse pre-existing cluster: $cluster" >&2
      exit 1
    fi
  done
  require_pilot_connection_settings

  mkdir -p "$STATE_DIR"
  local created=()
  cleanup_failed_create() {
    local cluster
    for cluster in "${created[@]}"; do
      kind delete cluster --name "$cluster" || true
    done
    rm -f "$STATE_FILE"
  }
  trap cleanup_failed_create ERR INT TERM

  docker build -f "$ROOT_DIR/Dockerfile.control-plane" -t "$CONTROL_IMAGE" "$ROOT_DIR"
  docker build -f "$ROOT_DIR/Dockerfile.executor" -t "$EXECUTOR_IMAGE" "$ROOT_DIR"
  docker pull prom/prometheus:v3.5.0
  docker pull grafana/loki:3.5.3
  docker pull "$SHELL_SANDBOX_IMAGE"

  local index cluster cluster_id
  for index in "${!CLUSTERS[@]}"; do
    cluster=${CLUSTERS[$index]}
    cluster_id=${CLUSTER_IDS[$index]}
    kind create cluster --name "$cluster" --wait 120s
    created+=("$cluster")
    kind load docker-image "$EXECUTOR_IMAGE" --name "$cluster"
    kind load docker-image prom/prometheus:v3.5.0 --name "$cluster"
    kind load docker-image grafana/loki:3.5.3 --name "$cluster"
    kind load docker-image "$SHELL_SANDBOX_IMAGE" --name "$cluster"
    apply_executor "$cluster" "$cluster_id"
  done

  printf '%s\n' "${created[@]}" >"$STATE_FILE"
  trap - ERR INT TERM
  echo "Created clusters: ${CLUSTERS[*]}"
  echo "Executor identities: cluster-a, cluster-b"
  echo "Workbench URL (after starting the local control plane): http://127.0.0.1:8000/workspace"
}

test_pilot() {
  require_command kubectl
  require_command uv
  [[ -f "$STATE_FILE" ]] || {
    echo "pilot is not created" >&2
    exit 1
  }

  local index cluster cluster_id context configured_cluster_id configured_executor_id replicas
  for index in "${!CLUSTERS[@]}"; do
    cluster=${CLUSTERS[$index]}
    cluster_id=${CLUSTER_IDS[$index]}
    context=$(context_for "$cluster")
    configured_cluster_id=$(kubectl --context "$context" -n tianji-system get deployment \
      tianji-executor -o jsonpath='{.spec.template.spec.containers[0].env[0].value}')
    configured_executor_id=$(kubectl --context "$context" -n tianji-system get deployment \
      tianji-executor -o jsonpath='{.spec.template.spec.containers[0].env[1].value}')
    [[ "$configured_cluster_id" == "$cluster_id" \
      && "$configured_executor_id" == "executor-$cluster_id" ]] || {
      echo "Executor identity mismatch in $cluster; expected $cluster_id/executor-$cluster_id" >&2
      exit 1
    }
    replicas=$(kubectl --context "$context" -n payments get deployment payments \
      -o jsonpath='{.spec.replicas}')
    [[ "$replicas" == "0" ]] || {
      echo "fixture unexpectedly mutated in $cluster before the pilot test" >&2
      exit 1
    }
  done

  cd "$ROOT_DIR"
  uv run python -m tianji_ops_agent.pilot.acceptance

  local cluster_a_after cluster_b_after
  cluster_a_after=$(kubectl --context "$(context_for "${CLUSTERS[0]}")" \
    -n payments get deployment payments -o jsonpath='{.spec.replicas}')
  cluster_b_after=$(kubectl --context "$(context_for "${CLUSTERS[1]}")" \
    -n payments get deployment payments -o jsonpath='{.spec.replicas}')
  [[ "$cluster_a_after" == "1" ]] || {
    echo "cluster-a control-plane mutation was not observed independently" >&2
    exit 1
  }
  [[ "$cluster_b_after" == "0" ]] || {
    echo "cluster-b changed during a cluster-a recovery" >&2
    exit 1
  }
  echo "Live control-plane acceptance verified: cluster-a replicas=1, cluster-b replicas=0."
}

destroy() {
  require_command kind
  if [[ ! -f "$STATE_FILE" ]]; then
    echo "no pilot-owned clusters recorded; nothing to destroy"
    return
  fi

  local cluster recorded
  for cluster in "${CLUSTERS[@]}"; do
    recorded=false
    while IFS= read -r owned; do
      [[ "$owned" == "$cluster" ]] && recorded=true
    done <"$STATE_FILE"
    if [[ "$recorded" == true ]]; then
      kind delete cluster --name "$cluster"
    fi
  done
  rm -f "$STATE_FILE"
  rmdir "$STATE_DIR" 2>/dev/null || true
}

status() {
  require_command kind
  local cluster
  for cluster in "${CLUSTERS[@]}"; do
    if kind_has_cluster "$cluster"; then
      echo "$cluster: present"
    else
      echo "$cluster: absent"
    fi
  done
}

case "${1:-}" in
  create) create ;;
  test) test_pilot ;;
  destroy) destroy ;;
  status) status ;;
  *)
    echo "usage: $0 {create|test|destroy|status}" >&2
    exit 2
    ;;
esac
