# Tianji Intelligent Operations Agent MVP

Tianji packages a Python control plane with the built React workbench and a separate Python-only in-cluster Executor. Kubernetes credentials are loaded only by each Executor. Production alert-created runs enter the same `AgentRuntime` and `ToolGateway` path as chat; the deterministic Executor pilot separately verifies cluster routing, policy execution, mutation isolation, and independent post-action evidence.

## Prerequisites

- Python 3.12 or 3.13, `uv`, and Node.js/npm for local development.
- Docker with a running server. The final local pre-flight used Docker Server 29.6.1.
- `kubectl` (the final local pre-flight used 1.36.1).
- `kind` on `PATH` for the real two-cluster create/destroy workflow. The repository does not install or modify a system-wide Kind binary.
- A PostgreSQL-compatible database, model provider credentials, JWT configuration, and executor token bindings before starting the full control plane. The in-repository default production composition factory is used unless explicitly overridden.

## Approved local workflow

Run these commands from the repository root:

```bash
uv sync
docker compose up -d postgres
./scripts/kind-pilot.sh create
uv run uvicorn tianji_ops_agent.api.app:create_app --factory --host 0.0.0.0 --port 8000
uv run pytest
./scripts/kind-pilot.sh destroy
```

Copy `.env.example` to `.env` and replace every `replace-...` value before starting the control plane. Export the three required pilot connection values—`TIANJI_PILOT_CONTROL_PLANE_URL`, `TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_A`, and `TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_B`—before `create`; `TIANJI_PILOT_ORGANIZATION_ID` defaults to `pilot-org`. The two unique bearer values must also be represented in `TIANJI_AGENT_EXECUTOR_TOKEN_BINDINGS` for the same organization and cluster IDs. The script creates each Executor ConfigMap and Secret without printing either token. The workbench is served at [http://127.0.0.1:8000/workspace](http://127.0.0.1:8000/workspace); there is intentionally no eval-results UI page.

## Pilot evidence

`tests/unit/api/test_alert_runtime_scheduling.py` and `tests/integration/api/test_alertmanager_webhook.py` prove that a newly created Alertmanager run is scheduled once through the general `AgentRuntime` entrypoint with environment, cluster, and namespace roles, and remains managed through shutdown or a lookup failure. `tests/integration/test_alert_agent_executor_flow.py` then runs the real `DeepAgentRuntime` with generic tool adapters and one shared authenticated `ClusterGateway`, registers cluster-a and cluster-b Executors simultaneously, and proves an alert-scoped model tool call mutates only cluster-a. `tests/integration/test_pilot_flow.py` is a deterministic lower-level Executor boundary: it exercises the real `ToolGateway`, authenticated `ClusterGateway`, Executor request handler, and Kubernetes executor, then proves that only cluster-a mutates and that `Verified` follows a separate resource query captured after the mutation.

`./scripts/kind-pilot.sh create` is the real environment script. It refuses to reuse clusters, creates the explicit clusters `tianji-pilot-cluster-a` and `tianji-pilot-cluster-b`, loads the Executor image, installs distinct `cluster-a`/`cluster-b` Executor identities, deterministic workload fixtures, Prometheus, and Loki, and waits for all deployments.

After create, run `./scripts/kind-pilot.sh test` for the Executor-local evidence layer. It executes `pilot_recovery` inside cluster-a's packaged Executor pod, so Kubernetes credentials never leave that cluster. The recovery CLI rejects a `--cluster-id` that differs from `TIANJI_EXECUTOR_CLUSTER_ID`. It constructs `ToolGateway`, an authenticated cluster gateway, the Executor request handler, and `KubernetesExecutor`; it performs dry-run-bound apply and a fresh post-action resource query. The host script then independently queries both Kubernetes APIs and requires cluster-a replicas to be `1` while cluster-b remains `0`.

These layers do not claim a live Kind deployment of the full Alertmanager-to-control-plane-to-remote-Executor workflow: the production HTTP/runtime tests prove alert scheduling and the outbound transport protocol, while the real-cluster phase proves the packaged in-cluster governed mutation, verification, and isolation boundary. `destroy` removes only cluster names recorded by the script after successful creation.

## Troubleshooting

- `required command is missing: kind`: install Kind using its official release instructions or place a verified binary on `PATH`; the script will not install it globally.
- Docker pull errors such as `unexpected EOF`: retry the failed pull after checking Docker Desktop networking and available disk space. Image builds require the Python, Node, Prometheus, and Loki base images.
- Control plane startup reports missing authentication or model settings: populate `.env` with a real JWT signing key, issuer/audience, provider credentials, and matching `TIANJI_AGENT_EXECUTOR_TOKEN_BINDINGS`. The shipped runtime composition factory is the default.
- Executor readiness fails: inspect `kubectl --context kind-<cluster-name> -n tianji-system logs deployment/tianji-executor`; it becomes ready only after in-cluster Kubernetes credentials load.
- Interrupted create: the script traps failures and deletes only clusters created during that invocation. If a successful create completed, run `./scripts/kind-pilot.sh destroy`.
