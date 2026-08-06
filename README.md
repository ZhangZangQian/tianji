# Tianji Intelligent Operations Agent MVP

Tianji packages a Python control plane with the built React workbench and a separate Python-only in-cluster Executor. Kubernetes credentials are loaded only by each Executor. Production alert-created runs enter the same `AgentRuntime` and `ToolGateway` path as chat; the Kind pilot is a live acceptance of that route through the two packaged outbound WebSocket Executors.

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
( cd web && npm ci --no-audit --no-fund && npm run build )
uv run --env-file .env uvicorn tianji_ops_agent.api.app:create_app --factory --host 0.0.0.0 --port 8000 --loop tianji_ops_agent.asyncio_windows:selector_loop_factory
./scripts/kind-pilot.sh test
uv run pytest
./scripts/kind-pilot.sh destroy
```

The workbench build step emits `src/tianji_ops_agent/web/dist` (see `web/vite.config.ts`), which uvicorn serves at `/`, `/workspace`, and the other client routes. Rebuild it after changing `web/` sources; the `dist` directory is not committed, and running uvicorn without it returns `{"detail":"Workbench build unavailable"}`.

On Windows, uvicorn defaults to the `ProactorEventLoop`, which psycopg's async mode does not support; the `--loop tianji_ops_agent.asyncio_windows:selector_loop_factory` flag selects a selector-based loop instead. The flag is harmless on Linux/macOS and may be omitted there. Startup takes roughly 20-30 seconds: the two connection pools each complete a bounded `connect_timeout` handshake and the database migrations then run.

`uv run --env-file .env` loads the `.env` file into the process environment. This is required because model credentials and pilot settings are read from environment variables (for example `DEEPSEEK_API_KEY` for the default `deepseek` profile, resolved by `RuntimeCompositionFactory`), not through pydantic-settings; without the flag, the server starts but model construction fails with `model credential environment variable is not configured`.

Copy `.env.example` to `.env` and replace every `replace-...` value before starting the control plane. Before `create`, export `TIANJI_PILOT_CONTROL_PLANE_URL`, `TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_A`, `TIANJI_PILOT_EXECUTOR_TOKEN_CLUSTER_B`, and `TIANJI_PILOT_SHELL_SANDBOX_IMAGE`; `TIANJI_PILOT_ORGANIZATION_ID` defaults to `pilot-org`. The two unique bearer values must also be represented in `TIANJI_AGENT_EXECUTOR_TOKEN_BINDINGS` with the canonical pairs `cluster-a`/`executor-cluster-a` and `cluster-b`/`executor-cluster-b`. The sandbox image must be an administrator-reviewed, credential-free image referenced by an immutable `@sha256:` digest; the pilot pulls and loads that exact image into both clusters.

`TIANJI_AGENT_SHELL_CLASSIFICATION_RULES` is a JSON array of exact-match rules. Each rule contains the complete `command` argv, an optional `script_sha256`, and `classification` set to `read_only` or `mutation`. Unmatched commands fail closed. A model's `classification` argument is accepted for compatibility but is ignored by policy: only these administrator rules can allow automatic read-only execution or route mutation-capable commands to approval. Sandbox Jobs disable service-account token mounting, receive no credentials, use bounded logs and resources, and are deleted after completion; the shipped NetworkPolicy permits only scoped DNS egress.

Before `test`, export the non-secret HTTP base URL `TIANJI_PILOT_CONTROL_PLANE_HTTP_URL`, `TIANJI_PILOT_ALERTMANAGER_WEBHOOK_TOKEN`, and `TIANJI_PILOT_RUNS_BEARER_TOKEN`. The HTTP value may be omitted only when `TIANJI_PILOT_CONTROL_PLANE_URL` is a non-secret `ws://` or `wss://` URL exactly ending in `/v1/executors/connect`; the acceptance client then safely derives its HTTP(S) origin. URLs with credentials, query strings, or fragments are rejected. Both secret values stay in request headers only and are never placed in a URL or printed. The JWT must be an administrator token for `pilot-org`, authorize the alert-created run's `cluster-a`/`payments` scope, and read `/v1/admin/executors`; acceptance refuses to fire the alert unless that shared gateway reports exactly the connected `cluster-a`/`executor-cluster-a` and `cluster-b`/`executor-cluster-b` sessions. It succeeds only after the run stream reports a persisted `verified` Operation with evidence references. `TIANJI_PILOT_RUN_TIMEOUT_SECONDS` defaults to 180 seconds.

The workbench is served at [http://127.0.0.1:8000/workspace](http://127.0.0.1:8000/workspace); there is intentionally no eval-results UI page.

## Pilot evidence

`tests/unit/api/test_alert_runtime_scheduling.py` and `tests/integration/api/test_alertmanager_webhook.py` prove that a newly created Alertmanager run is scheduled once through the general `AgentRuntime` entrypoint with environment, cluster, and namespace roles, and remains managed through shutdown or a lookup failure. `tests/integration/test_alert_agent_executor_flow.py` runs the real `DeepAgentRuntime` with generic tool adapters and one shared authenticated `ClusterGateway`, registers cluster-a and cluster-b Executors simultaneously, and proves an alert-scoped model tool call mutates only cluster-a. `tests/integration/test_pilot_flow.py` remains a deterministic lower-level Executor boundary; it is diagnostic coverage, not the Kind acceptance gate.

`./scripts/kind-pilot.sh create` is the real environment script. It refuses to reuse clusters, creates the explicit clusters `tianji-pilot-cluster-a` and `tianji-pilot-cluster-b`, loads the Executor image, installs distinct `cluster-a`/`cluster-b` Executor identities, deterministic workload fixtures, Prometheus, and Loki, and waits for all deployments.

After create and control-plane startup, run `./scripts/kind-pilot.sh test` for the live acceptance. Before firing its fixed Alertmanager v4 `cluster-a`/`payments` fixture, the script checks both packaged Deployment identities (`cluster-a`/`executor-cluster-a` and `cluster-b`/`executor-cluster-b`) and requires both fixture replicas to be `0`. Its stdlib client POSTs to `/v1/alerts/alertmanager`, obtains the returned `run_id`, and waits on the authenticated `/v1/runs/{run_id}/events` stream for successful terminal completion. The script then independently queries both Kind APIs and requires cluster-a replicas to be `1` while cluster-b remains `0`. It does not invoke `pilot_recovery` or the deterministic lower-level flow.

This is an acceptance gate for a configured pilot, not a claim that a general model is deterministic. The bundled `workload-health`, `resource-usage`, and `change-correlation` Skills are diagnosis-only and explicitly prohibit remediation. To make the fixture finish successfully, configure `TIANJI_AGENT_DEFAULT_MODEL_PROFILE` with a model/provider that is allowed to choose the scoped scale action, and install and enable a dedicated, reviewed remediation Skill for `TIANJI_AGENT_DEFAULT_AGENT_PROFILE` in `pilot-org`; it must authorize only the intended `cluster-a`/`payments` `resource_change` under the normal policy/approval rules. This repository did not run the live Kind acceptance locally, so the test suite validates its HTTP/SSE contract with a fake control plane rather than claiming a local end-to-end run. `destroy` removes only cluster names recorded by the script after successful creation.

## Troubleshooting

- `{"detail":"Workbench build unavailable"}` on a client route such as `/` or `/workspace`: the workbench has not been built. Run `( cd web && npm ci --no-audit --no-fund && npm run build )` from the repository root to produce `src/tianji_ops_agent/web/dist`; this is a required step of the local workflow above, while container deployments build it inside the image.
- `error connecting in 'pool-1': Psycopg cannot use the 'ProactorEventLoop'...` on Windows: uvicorn's default event loop on win32 is the Proactor loop, which psycopg async mode rejects. Start uvicorn with the extra flag `--loop tianji_ops_agent.asyncio_windows:selector_loop_factory` as shown in the workflow above. If startup then hangs at `Waiting for application startup.` and times out in the pool, confirm `docker compose up -d postgres` is running and healthy; the pools bound each connect with a 10-second `connect_timeout` (see `storage/postgres.py`), so startup completes within about 30 seconds.
- `required command is missing: kind`: install Kind using its official release instructions or place a verified binary on `PATH`; the script will not install it globally.
- Docker pull errors such as `unexpected EOF`: retry the failed pull after checking Docker Desktop networking and available disk space. Image builds require the Python, Node, Prometheus, and Loki base images.
- Control plane startup reports missing authentication or model settings: populate `.env` with a real JWT signing key, issuer/audience, provider credentials, and matching `TIANJI_AGENT_EXECUTOR_TOKEN_BINDINGS`. The shipped runtime composition factory is the default.
- Executor readiness fails: inspect `kubectl --context kind-<cluster-name> -n tianji-system logs deployment/tianji-executor`; it becomes ready only after in-cluster Kubernetes credentials load and a valid immutable shell sandbox image is configured.
- Interrupted create: the script traps failures and deletes only clusters created during that invocation. If a successful create completed, run `./scripts/kind-pilot.sh destroy`.
