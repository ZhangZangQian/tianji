# Final-review executor, multi-scope, and framework fix report

## Scope

This slice resolves final-review findings 3–6:

- production `shell_run` is governed by administrator-owned exact argv and
  optional script-SHA rules, and the connected Executor now composes a real
  digest-pinned Kubernetes shell sandbox;
- the production Kubernetes facade implements the Job/ConfigMap lifecycle,
  bounded split log capture, exit-code collection, and idempotent cleanup;
- Agent tool adapters preserve every authorized cluster scope and add one
  schema-validated `cluster_id` selector only when multiple scopes are present;
- framework-dependent production composition is owned by `agent`, while API
  modules consume framework-neutral contracts and preserve the configured
  `tianji_ops_agent.api.composition:RuntimeCompositionFactory` import path;
- the two reported trailing blank EOF lines were removed.

Current Kubernetes client behavior was checked with Context7 against
`/tomplus/kubernetes_asyncio`, including namespaced Job lifecycle methods and
pod-log `stream`, `limit_bytes`, and `follow=False` parameters.

## RED evidence

### Authorized multi-cluster adapters

```text
uv run pytest tests/unit/tools/test_gateway.py -k 'multi_cluster or single_cluster_tool_adapter' -v
4 failed
```

The regressions failed because `ToolAdapterContext` did not accept
`target_scopes`, production tools could not expose an authorized cluster
selector, and invalid selectors had no pre-gateway rejection path.

### Framework containment and production multi-scope tools

```text
uv run pytest tests/unit/api/test_framework_containment.py tests/unit/api/test_runtime_composition.py -k 'framework_neutral or multi_cluster or production_factory_composes' -v
2 failed
```

The API production composition module imported framework-bound Agent modules,
and production composition returned no tools for a two-cluster run.

The API context regression itself already passed, confirming that the existing
conversation/workbench request path preserved both authorized cluster IDs; the
loss occurred later during production tool composition.

### Trusted shell classification

```text
uv run pytest tests/unit/tools/test_policy.py -k 'model_shell_classification' -v
1 failed, 1 passed
```

The failing case showed that an untrusted model mutation claim could escalate a
trusted administrator read-only result to approval.

```text
uv run pytest tests/unit/api/test_runtime_composition.py -k 'exact_match_shell_rules' -v
1 failed
```

Production settings rejected `shell_classification_rules` and composition still
used an always-UNKNOWN classifier.

### Executor and Kubernetes sandbox lifecycle

```text
uv run pytest tests/unit/executor/test_runtime.py -k 'shell_image or shell_sandbox' -v
2 failed
```

A connected Executor did not require an immutable sandbox image and constructed
its outbound request handler with `shell_sandbox=None`.

```text
uv run pytest tests/unit/executor/test_sandbox.py -k 'always_deletes_script_config_map' -v
1 failed
```

A successfully completed sandbox Job was not deleted.

```text
uv run pytest tests/unit/executor/test_kubernetes.py -k 'production_facade' -v
3 failed
```

The production facade lacked injectable Batch/Core APIs and the required
Job/ConfigMap creation, terminal polling, bounded log, exit-code, and cleanup
seams.

### Deployment and configuration packaging

Focused packaging regressions initially reported three failures for missing
Executor RBAC, sandbox NetworkPolicy namespace/image wiring, and Kind sandbox
image loading. Two additional control-plane packaging regressions failed because
Compose and the deployment did not forward administrator shell rules.

### Extended API architecture gate

```text
uv run pytest tests/unit/api/test_framework_containment.py -v
1 failed
```

After extending the architecture assertion to forbid the framework-bound
`agent.model_gateway` module, it reported three direct API imports.

## GREEN evidence

The focused behavior loops passed after implementation:

- multi-scope adapter selector and single-scope compatibility: 4 passed;
- framework-neutral production composition and multi-cluster tools: 3 passed;
- API two-cluster context propagation: 1 passed;
- trusted shell policy behavior: 2 passed;
- production exact-match classifier composition: 1 passed;
- Executor immutable-image and real-sandbox composition: 2 passed;
- successful sandbox cleanup: 1 passed;
- Kubernetes lifecycle/log capture: 3 passed;
- shell/sandbox deployment packaging: 5 passed;
- neutral model-profile extraction and API framework containment: 14 passed.

A broad affected suite during implementation completed with:

```text
295 passed, 3 skipped in 5.40s
```

The final focused slice rerun was:

```text
uv run pytest tests/unit/tools/test_gateway.py tests/unit/api/test_framework_containment.py tests/unit/api/test_runtime_composition.py tests/integration/api/test_chat_api.py tests/unit/tools/test_policy.py tests/unit/executor/test_runtime.py tests/unit/executor/test_sandbox.py tests/unit/executor/test_kubernetes.py tests/integration/test_compose_packaging.py tests/integration/test_executor_deployment_manifest.py tests/integration/test_kind_pilot_script.py -q
221 passed, 3 skipped in 4.17s
```

## Exact final verification

```text
uv run pytest tests/unit tests/contract -q
572 passed, 3 skipped in 5.52s
```

```text
uv run pytest tests/integration -q
138 passed, 4 skipped in 10.27s
```

```text
uv run pytest -q
718 passed, 7 skipped in 13.94s
```

```text
uv run ruff check .
All checks passed!
```

```text
uv run mypy --strict src/tianji_ops_agent tests/evals/runner.py
Success: no issues found in 70 source files
```

```text
uv run python -m compileall -q src tests
exit 0, no output
```

```text
git diff --check
exit 0, no output

git diff --check c08d7bf...HEAD
exit 0, no output
```

## Changed files

Configuration, documentation, and deployment:

- `.env.example`
- `README.md`
- `compose.yaml`
- `deploy/control-plane/deployment.yaml`
- `deploy/executor/deployment.yaml`
- `deploy/executor/rbac.yaml`
- `deploy/executor/sandbox-network-policy.yaml`
- `docs/superpowers/plans/2026-08-02-intelligent-operations-workbench-frontend.md`
- `docs/superpowers/specs/2026-08-02-intelligent-operations-workbench-frontend-design.md`
- `scripts/kind-pilot.sh`

Agent/API composition and multi-scope tools:

- `src/tianji_ops_agent/agent/composition.py`
- `src/tianji_ops_agent/agent/composition_contracts.py`
- `src/tianji_ops_agent/agent/contracts.py`
- `src/tianji_ops_agent/agent/model_gateway.py`
- `src/tianji_ops_agent/agent/model_profiles.py`
- `src/tianji_ops_agent/agent/runtime.py`
- `src/tianji_ops_agent/agent/tool_adapters.py`
- `src/tianji_ops_agent/api/app.py`
- `src/tianji_ops_agent/api/composition.py`
- `src/tianji_ops_agent/api/routes_admin.py`
- `src/tianji_ops_agent/api/routes_chat.py`

Governed shell and Executor implementation:

- `src/tianji_ops_agent/config.py`
- `src/tianji_ops_agent/executor/kubernetes.py`
- `src/tianji_ops_agent/executor/runtime.py`
- `src/tianji_ops_agent/executor/sandbox.py`
- `src/tianji_ops_agent/tools/policy.py`
- `src/tianji_ops_agent/tools/shell_classifier.py`

Regression tests:

- `tests/integration/api/test_chat_api.py`
- `tests/integration/test_compose_packaging.py`
- `tests/integration/test_executor_deployment_manifest.py`
- `tests/integration/test_kind_pilot_script.py`
- `tests/unit/api/test_framework_containment.py`
- `tests/unit/api/test_runtime_composition.py`
- `tests/unit/executor/test_kubernetes.py`
- `tests/unit/executor/test_runtime.py`
- `tests/unit/executor/test_sandbox.py`
- `tests/unit/tools/test_gateway.py`
- `tests/unit/tools/test_policy.py`

## Commits

- `f8e1224` — `fix: govern multi-scope executor composition`
- `3922ef4` — `docs: record executor scope framework fixes`
- `d909fbe` — `fix: support default Kubernetes pod logs`

## Behavior and design notes

- Multi-cluster tools retain the stable six names. Their dynamically composed
  schema requires `cluster_id` from an enum of authorized scopes; Pydantic
  validation and adapter selection occur before `ToolGateway`, and the selector
  is removed from governed tool arguments. Single-cluster schemas remain
  selector-free.
- Shell rules are exact administrator-owned argv/checksum matches. The model's
  `classification` field is compatibility-only and cannot raise or lower the
  trusted impact. Unknown commands remain denied; read-only commands can run
  automatically; mutation-capable commands use the existing approval path.
- Connected Executors require an image reference pinned to a lowercase sha256
  digest. Sandbox Jobs retain the existing no-token/no-credential security
  invariants, bounded resources/output, namespace restriction, NetworkPolicy,
  and cleanup on success, failure, timeout, and cancellation.
- API modules import only neutral contracts. The legacy configured factory path
  is a lazy compatibility adapter; all Deep Agents/LangChain/LangGraph imports
  and concrete composition remain inside `tianji_ops_agent.agent`.
- No React code changed: the existing workbench already submitted multiple
  cluster IDs, and the API integration regression confirms they reach the new
  production multi-scope composition path.

## Remaining concerns

- Operators must replace the example sandbox image placeholder with an
  administrator-reviewed credential-free immutable digest and must configure
  explicit shell classification rules; empty or unmatched configuration
  intentionally leaves shell execution fail-closed.
- Unit and packaging tests characterize the Kubernetes lifecycle. A real pilot
  acceptance still depends on the selected cluster version supporting the
  documented split pod-log stream parameter and on the chosen sandbox image
  containing the reviewed command tooling.
- The user-owned untracked `.idea/` directory was preserved and excluded from
  all scoped commits.

## Fix round 1: default-cluster pod-log compatibility

### Reviewer finding and root cause

The fixed-diff review identified an Important production compatibility gap:
`InClusterKubernetesFacade` always requested `stream=Stdout` and
`stream=Stderr`. Current Kubernetes documentation states that split container
log streams are alpha and require the `PodLogsQuerySplitStreams` feature gate.
The shipped Kind pilot creates ordinary default clusters and does not enable
that gate, so a completed sandbox Job could be converted into
`shell_execution_failed` solely because log retrieval returned HTTP 400.

Context7 verification used:

```text
npx ctx7@latest docs /tomplus/kubernetes_asyncio "read_namespaced_pod_log stream query parameter Stdout Stderr Kubernetes PodLogsQuerySplitStreams feature gate compatibility and server requirements"

npx ctx7@latest library Kubernetes "PodLogsQuerySplitStreams feature gate stream Stdout Stderr pod log API compatibility"
Selected: /kubernetes/website

npx ctx7@latest docs /kubernetes/website "PodLogsQuerySplitStreams feature gate alpha default status stream query Stdout Stderr pod logs Kubernetes API"
```

The official Kubernetes result explicitly says that fetching a specific
`Stdout` or `Stderr` stream requires `PodLogsQuerySplitStreams`.

### RED evidence

```text
uv run pytest tests/unit/executor/test_kubernetes.py -k 'falls_back_when_split_log_streams_are_disabled' -v
1 failed, 30 deselected
```

The fake API returned the feature-gate HTTP 400 on the first split-stream call;
the production facade raised `KubernetesApiError` and never attempted an
ordinary combined log read.

### Fix and GREEN evidence

The facade still requests separately bounded stdout/stderr streams when the
cluster supports them. If that API returns HTTP 400, it retries once without the
alpha `stream` parameter, applies the full combined-byte bound, returns the
interleaved result as stdout, and leaves stderr empty. Authorization failures,
missing resources, and other status codes still fail closed without fallback.

```text
uv run pytest tests/unit/executor/test_kubernetes.py -k 'falls_back_when_split_log_streams_are_disabled or production_facade_polls_terminal_condition_and_bounds_pod_logs' -v
3 passed, 28 deselected in 0.25s
```

Fresh final gates after the fallback:

```text
uv run pytest -q
719 passed, 7 skipped in 13.77s

uv run ruff check .
All checks passed!

uv run mypy --strict src/tianji_ops_agent tests/evals/runner.py
Success: no issues found in 70 source files

uv run python -m compileall -q src tests
exit 0, no output

git diff --check
exit 0, no output
```

Fix commit:

- `d909fbe` — `fix: support default Kubernetes pod logs`
