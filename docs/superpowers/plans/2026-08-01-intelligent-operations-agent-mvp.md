# Intelligent Operations Agent MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver a production-pilot LLM-first operations Agent that supports Web conversations and Alertmanager-triggered automation across multiple Kubernetes clusters, with configurable models, general Agent Skills, governed tools, approvals, evidence, and auditability.

**Architecture:** A Python/FastAPI control plane wraps `create_deep_agent` behind an `AgentRuntime` interface. Every model request passes through a redacting `ModelGateway`, and every tool call passes through a deterministic `ToolGateway` before being handled by local observability adapters or an outbound-connected per-cluster Executor. Conversation, AgentRun, Operation, approval, incident, evidence, and checkpoint state are persisted in PostgreSQL.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, Deep Agents, LangChain/LangGraph, PostgreSQL, psycopg 3, httpx, kubernetes-asyncio, PyJWT, Jinja2, vanilla JavaScript, pytest, pytest-asyncio, Ruff, mypy, Docker, Kind.

## Global Constraints

- The product is an LLM-first general operations Agent; do not introduce a fixed incident workflow engine.
- Deep Agents, LangChain, and LangGraph types must remain inside `tianji_ops_agent.agent`.
- All model-bound content must pass through deterministic redaction, regardless of model Provider.
- All tool calls must pass through `ToolGateway`; Agent code must never call Kubernetes, Prometheus, Loki, or Shell implementations directly.
- Kubernetes credentials remain inside each Cluster Executor and are never stored by the control plane.
- Read-only actions execute automatically; low-risk mutations execute only when Policy allows; medium-risk mutations wait for approval; high-risk and unknown-high-impact actions are denied.
- Skills follow the open Agent Skills directory format and are administrator-managed in the MVP.
- Pure chat and knowledge answers create an AgentRun but never create an Operation unless a real operations tool is called.
- `Verified` requires independent post-action evidence; a successful command exit code is insufficient.
- Use TDD for every behavior change and commit after every task.
- Before installing or coding against a framework API, use Context7 to verify the current documented API and record exact resolved dependency versions in `uv.lock`.

---

## File and Module Map

```text
pyproject.toml                         Python package, dependencies, test/lint/type config
uv.lock                               Exact resolved dependencies
.env.example                          Non-secret configuration names
Dockerfile.control-plane              Control-plane image
Dockerfile.executor                   Cluster Executor image
compose.yaml                          Local PostgreSQL and control-plane dependencies

src/tianji_ops_agent/
  config.py                           Typed environment configuration
  domain/
    models.py                         Actor, Scope, ToolCall, ToolResult, evidence models
    states.py                         Conversation, AgentRun, Operation, Incident enums/events
    reducer.py                        Deterministic state transitions
  agent/
    runtime.py                        AgentRuntime interface and DeepAgents implementation
    events.py                         Framework-neutral streamed AgentEvent types
    model_gateway.py                  Provider selection, redaction, retries, usage
    middleware.py                     Deep Agents model/tool middleware adapters
    checkpoint.py                     Official LangGraph PostgreSQL checkpointer wrapper
    tool_adapters.py                  Domain ToolGateway to LangChain tool wrappers
  skills/
    registry.py                       Administrator-managed skill discovery and enablement
    service.py                        Safe package installation, upgrade, enable, disable
  tools/
    registry.py                       Tool metadata and callable registration
    gateway.py                        Schema/RBAC/Policy/approval/audit interception
    policy.py                         Deterministic risk decision engine
  evidence/
    store.py                          Evidence metadata/content interface
    redaction.py                      Secret and sensitive-field redaction
  sessions/
    service.py                        Conversation and AgentRun orchestration
    repository.py                     Persistence protocols
  approvals/
    service.py                        Approval creation, decision, and run resume
  incidents/
    service.py                        Alert normalization, fingerprints, deduplication
  adapters/
    prometheus.py                     Prometheus HTTP adapter
    loki.py                           Loki HTTP adapter
    change_evidence.py                Mock ChangeEvidence adapter
    cluster_gateway.py                Control-plane connection to Cluster Executors
  executor/
    protocol.py                       Versioned task/result wire messages
    client.py                         Outbound Executor connection loop
    kubernetes.py                     Kubernetes resource query/change implementation
    sandbox.py                        Restricted ephemeral Job-based shell execution
    main.py                           Executor process entrypoint
  storage/
    postgres.py                       psycopg pool and transaction helpers
    repositories.py                   PostgreSQL repositories
  api/
    app.py                            FastAPI application factory
    dependencies.py                   Request-scoped Actor/organization dependencies
    routes_chat.py                    Conversation/run APIs and SSE
    routes_alerts.py                  Alertmanager webhook
    routes_approvals.py               Approval decisions
    routes_admin.py                   Cluster/model/skill administration APIs
  web/
    templates/index.html              MVP workbench
    static/app.js                     Chat, event stream, approval UI
    static/app.css                    Workbench layout

migrations/
  001_initial.sql                     Core persistence schema
  002_evidence_and_audit.sql          Evidence and append-only audit schema

skills/
  workload-health/SKILL.md            Reference Skill 1
  change-correlation/SKILL.md         Reference Skill 2
  resource-usage/SKILL.md             Reference Skill 3

tests/
  unit/                               Pure module tests
  contract/                           Adapter and Executor protocol contracts
  integration/                        PostgreSQL, FastAPI, and Kind tests
  evals/                              Deterministic Agent evaluation fixtures
```

---

## Milestone 1: Framework-Neutral Agent Foundation

### Task 1: Bootstrap the Python package and application factory

**Files:**
- Create: `pyproject.toml`
- Create: `.env.example`
- Create: `src/tianji_ops_agent/__init__.py`
- Create: `src/tianji_ops_agent/config.py`
- Create: `src/tianji_ops_agent/api/app.py`
- Test: `tests/unit/api/test_app.py`

**Interfaces:**
- Produces: `Settings`, `get_settings()`, and `create_app(settings: Settings | None = None) -> FastAPI`.
- Consumes: none.

- [ ] **Step 1: Write the failing health-check test**

```python
from fastapi.testclient import TestClient

from tianji_ops_agent.api.app import create_app
from tianji_ops_agent.config import Settings


def test_healthz_reports_service_identity() -> None:
    app = create_app(Settings(database_url="postgresql://unused"))
    response = TestClient(app).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "tianji-ops-agent"}
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run pytest tests/unit/api/test_app.py -v`

Expected: FAIL because `tianji_ops_agent.api.app` does not exist.

- [ ] **Step 3: Add package configuration and the minimal app**

Create a `pyproject.toml` with Python `>=3.12,<3.14`, package source under `src`, and dependencies for FastAPI, Uvicorn, Pydantic Settings, Deep Agents, psycopg pool, httpx, kubernetes-asyncio, PyJWT with cryptography support, Jinja2, structlog, pytest, pytest-asyncio, Ruff, and mypy. Configure pytest with `asyncio_mode = "auto"`, Ruff line length `100`, and mypy strict mode.

```python
# src/tianji_ops_agent/config.py
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TIANJI_AGENT_", env_file=".env")

    database_url: str
    service_name: str = "tianji-ops-agent"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
```

```python
# src/tianji_ops_agent/api/app.py
from fastapi import FastAPI

from tianji_ops_agent.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    app = FastAPI(title="Tianji Operations Agent")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": resolved.service_name}

    return app
```

- [ ] **Step 4: Install, lock, and verify the foundation**

Run:

```bash
uv lock
uv run pytest tests/unit/api/test_app.py -v
uv run ruff check src tests
uv run mypy src
```

Expected: all commands exit `0`; the test reports `1 passed`.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock .env.example src/tianji_ops_agent tests/unit/api/test_app.py
git commit -m "build: bootstrap operations agent service"
```

### Task 2: Define domain types and deterministic state transitions

**Files:**
- Create: `src/tianji_ops_agent/domain/models.py`
- Create: `src/tianji_ops_agent/domain/states.py`
- Create: `src/tianji_ops_agent/domain/reducer.py`
- Test: `tests/unit/domain/test_reducer.py`

**Interfaces:**
- Produces: `Actor`, `Scope`, `ConversationStatus`, `RunStatus`, `RunOutcome`, `OperationStatus`, `OperationOutcome`, domain events, and `reduce_run(state, event)`.
- Consumes: none.

- [ ] **Step 1: Write failing tests for chat and operational runs**

```python
from tianji_ops_agent.domain.reducer import reduce_run
from tianji_ops_agent.domain.states import (
    ModelFinished,
    ModelStarted,
    OperationToolCalled,
    RunSnapshot,
    RunStatus,
)


def test_plain_chat_finishes_without_operation() -> None:
    state = RunSnapshot.new("run-1")
    state = reduce_run(state, ModelStarted())
    state = reduce_run(state, ModelFinished(outcome="responded"))
    assert state.status is RunStatus.FINISHED
    assert state.operation is None


def test_first_operations_tool_creates_operation() -> None:
    state = reduce_run(RunSnapshot.new("run-2"), ModelStarted())
    state = reduce_run(state, OperationToolCalled(tool_name="telemetry_query"))
    assert state.operation is not None
    assert state.operation.status.value == "investigating"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/domain/test_reducer.py -v`

Expected: FAIL because the domain modules do not exist.

- [ ] **Step 3: Implement immutable domain snapshots and events**

Use frozen Pydantic models. `reduce_run` must be a pure function and must reject illegal transitions with `InvalidTransition`.

```python
class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    FINISHED = "finished"
    FAILED = "failed"
    CANCELLED = "cancelled"


class OperationStatus(StrEnum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    WAITING_APPROVAL = "waiting_approval"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    CLOSED = "closed"
```

The reducer must implement these transitions exactly:

```text
RunCreated -> QUEUED
ModelStarted -> RUNNING
ApprovalRequested -> WAITING
RunResumed -> RUNNING
ModelFinished -> FINISHED
RunFailed -> FAILED
RunCancelled -> CANCELLED
OperationToolCalled -> create Operation(INVESTIGATING)
MutationStarted -> EXECUTING
VerificationStarted -> VERIFYING
OperationClosed -> CLOSED with one OperationOutcome
```

- [ ] **Step 4: Run domain verification**

Run:

```bash
uv run pytest tests/unit/domain/test_reducer.py -v
uv run mypy src/tianji_ops_agent/domain
```

Expected: PASS; illegal-transition tests also pass after adding cases for `FINISHED -> RUNNING` and `CLOSED -> EXECUTING` rejection.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/domain tests/unit/domain
git commit -m "feat: define agent session state model"
```

### Task 3: Implement deterministic redaction and the ModelGateway seam

**Files:**
- Create: `src/tianji_ops_agent/evidence/redaction.py`
- Create: `src/tianji_ops_agent/agent/model_gateway.py`
- Create: `config/model_profiles.example.json`
- Modify: `src/tianji_ops_agent/config.py`
- Test: `tests/unit/evidence/test_redaction.py`
- Test: `tests/unit/agent/test_model_gateway.py`

**Interfaces:**
- Produces: `Redactor.redact(value: object) -> RedactedValue`, `ModelProfile`, `load_model_profiles(path)`, and `ModelGateway.get_model(profile_id: str) -> BaseChatModel`.
- Consumes: `Settings` from Task 1.

- [ ] **Step 1: Write failing redaction tests**

```python
from tianji_ops_agent.evidence.redaction import Redactor


def test_redacts_nested_credentials_before_model_use() -> None:
    value = {
        "authorization": "Bearer abc123",
        "message": "DATABASE_URL=postgres://user:secret@db/prod",
        "safe": "pod restarted",
    }
    result = Redactor().redact(value)
    assert "abc123" not in result.text
    assert "secret" not in result.text
    assert "pod restarted" in result.text
    assert {item.kind for item in result.findings} == {"authorization", "connection_string"}
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/evidence/test_redaction.py tests/unit/agent/test_model_gateway.py -v`

Expected: FAIL because `Redactor` and `ModelGateway` do not exist.

- [ ] **Step 3: Implement redaction and Provider construction**

Implement deterministic recursive redaction for keys matching `authorization`, `token`, `secret`, `password`, `cookie`, and `api_key`; add regex handling for bearer tokens and URI credentials. Preserve a list of finding kinds and JSON paths without preserving secret values.

Load model profiles from JSON. A profile contains `id`, `provider`, `model`, generation settings, and the name of an environment variable containing credentials; profile files must never contain credential values. Include two example profiles using different Provider adapters.

`ModelGateway` must receive Provider factories through its constructor:

```python
ProviderFactory = Callable[[ModelProfile], BaseChatModel]


class ModelGateway:
    def __init__(self, profiles: Mapping[str, ModelProfile], factories: Mapping[str, ProviderFactory]):
        self._profiles = profiles
        self._factories = factories

    def get_model(self, profile_id: str) -> BaseChatModel:
        profile = self._profiles[profile_id]
        return self._factories[profile.provider](profile)
```

Do not log model request bodies. Log only profile ID, Provider, model name, token counts, latency, retry count, and redaction finding counts.

- [ ] **Step 4: Run the focused tests and static checks**

Run:

```bash
uv run pytest tests/unit/evidence/test_redaction.py tests/unit/agent/test_model_gateway.py -v
uv run ruff check src/tianji_ops_agent/evidence src/tianji_ops_agent/agent
uv run mypy src/tianji_ops_agent/evidence src/tianji_ops_agent/agent
```

Expected: PASS and no secret values in captured logs.

- [ ] **Step 5: Commit**

```bash
git add config/model_profiles.example.json src/tianji_ops_agent/config.py src/tianji_ops_agent/evidence src/tianji_ops_agent/agent/model_gateway.py tests/unit/evidence tests/unit/agent/test_model_gateway.py
git commit -m "feat: add redacting model gateway"
```

### Task 4: Add administrator-managed Skills and a text-only Deep Agent runtime

**Files:**
- Create: `src/tianji_ops_agent/skills/registry.py`
- Create: `src/tianji_ops_agent/agent/events.py`
- Create: `src/tianji_ops_agent/agent/runtime.py`
- Create: `src/tianji_ops_agent/agent/middleware.py`
- Create: `src/tianji_ops_agent/agent/budget.py`
- Create: `src/tianji_ops_agent/agent/prompts.py`
- Test: `tests/unit/skills/test_registry.py`
- Test: `tests/unit/agent/test_runtime_chat.py`
- Test: `tests/unit/agent/test_budget.py`

**Interfaces:**
- Produces: `SkillRegistry.load(path) -> SkillMetadata`, `SkillRegistry.enabled_roots(org_id: str, profile: str) -> list[Path]`, `AgentRuntime.run(context, input) -> AsyncIterator[AgentEvent]`, `RunBudget`, `BudgetTracker`, `build_system_prompt`, and framework-neutral `AgentEvent` models.
- Consumes: domain models from Task 2 and `ModelGateway` from Task 3.

- [ ] **Step 1: Write failing Skill and chat tests**

```python
async def test_plain_chat_streams_response_without_operation(fake_model_gateway, tmp_path) -> None:
    runtime = DeepAgentRuntime(
        model_gateway=fake_model_gateway,
        skill_registry=SkillRegistry(tmp_path),
        tool_provider=lambda _: [],
        checkpointer=None,
    )
    events = [event async for event in runtime.run(run_context("run-1"), text_input("hello"))]
    assert [event.type for event in events] == ["run_started", "message_delta", "run_finished"]
    assert not any(event.type == "operation_created" for event in events)


async def test_model_middleware_redacts_tool_evidence_before_provider_call(capturing_model_gateway, tmp_path) -> None:
    runtime = runtime_with_model(capturing_model_gateway, tmp_path)
    _ = [event async for event in runtime.run(run_context("run-2"), text_input("token=secret-value"))]
    assert "secret-value" not in capturing_model_gateway.last_request_text


def test_repeated_identical_calls_trip_no_progress_budget() -> None:
    tracker = BudgetTracker(RunBudget(max_repeated_tool_signature=2))
    tracker.record_tool_call("resource_query", {"kind": "Pod"})
    tracker.record_tool_call("resource_query", {"kind": "Pod"})
    with pytest.raises(BudgetExceeded, match="repeated tool call"):
        tracker.record_tool_call("resource_query", {"kind": "Pod"})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/skills/test_registry.py tests/unit/agent/test_runtime_chat.py tests/unit/agent/test_budget.py -v`

Expected: FAIL because the registry and runtime do not exist.

- [ ] **Step 3: Implement the runtime wrapper**

`SkillRegistry` scans only administrator-configured roots, validates that each directory has a `SKILL.md` with `name` and `description`, and rejects symlinks escaping the configured root.

Construct Deep Agents inside `DeepAgentRuntime`, not in FastAPI routes:

```python
agent = create_deep_agent(
    model=self._model_gateway.get_model(context.model_profile),
    tools=self._tool_provider(context),
    skills=[str(path) for path in self._skill_registry.enabled_roots(context.org_id, context.agent_profile)],
    middleware=self._middleware_factory(context),
    backend=self._workspace_factory(context),
    checkpointer=self._checkpointer,
    subagents=[],
)
```

Create model middleware that recursively applies `Redactor` to system additions, user messages, Skill-loaded text, and tool/evidence messages immediately before every Provider call. Translate framework chunks into `RunStarted`, `MessageDelta`, `ToolCallProposed`, `ToolCallCompleted`, `ApprovalNeeded`, `RunFinished`, and `RunFailed`. No route or session module may import Deep Agents types.

`RunBudget` must enforce maximum model turns, tool calls, concurrent tool calls, elapsed seconds, estimated model cost, and repeated identical tool signatures. A budget breach stops the loop and emits a framework-neutral final event with `escalated` or `inconclusive`, including the consumed budget and evidence gathered so far.

`build_system_prompt` must instruct the Agent not to claim it queried an environment without a ToolResult. When an Operation exists, the final response contract requires impact, evidence timeline, confirmed facts, root-cause hypotheses with confidence, actions, verification, and remaining risk.

- [ ] **Step 4: Verify chat behavior and import isolation**

Run:

```bash
uv run pytest tests/unit/skills/test_registry.py tests/unit/agent/test_runtime_chat.py tests/unit/agent/test_budget.py -v
test -z "$(rg -n 'deepagents|langchain|langgraph' src/tianji_ops_agent --glob '*.py' | rg -v '/agent/' || true)"
```

Expected: tests pass; the import-isolation search returns no matches outside `agent/`.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/skills src/tianji_ops_agent/agent tests/unit/skills tests/unit/agent/test_runtime_chat.py
git commit -m "feat: add deep agent runtime and skill registry"
```

---

## Milestone 2: Governed Tools and Evidence

### Task 5: Define ToolCall, PolicyDecision, and ToolGateway

**Files:**
- Modify: `src/tianji_ops_agent/domain/models.py`
- Create: `src/tianji_ops_agent/tools/registry.py`
- Create: `src/tianji_ops_agent/tools/policy.py`
- Create: `src/tianji_ops_agent/tools/gateway.py`
- Create: `src/tianji_ops_agent/agent/tool_adapters.py`
- Test: `tests/unit/tools/test_policy.py`
- Test: `tests/unit/tools/test_gateway.py`

**Interfaces:**
- Produces: `ToolSpec`, `ToolCall`, `ToolResult`, `RiskLevel`, `PolicyDecision`, `PolicyEngine.decide(...)`, and `ToolGateway.execute(...)`.
- Consumes: `Actor`, `Scope`, and Agent context from Tasks 2 and 4.

- [ ] **Step 1: Write the failing risk-decision table**

```python
import pytest


@pytest.mark.parametrize(
    ("tool_name", "arguments", "environment", "expected"),
    [
        ("resource_query", {"kind": "Pod"}, "prod", "allow"),
        ("resource_change", {"operation": "scale", "replicas": 4}, "dev", "allow"),
        ("resource_change", {"operation": "delete", "name": "api"}, "prod", "approval"),
        ("shell_run", {"classification": "unknown"}, "prod", "deny"),
    ],
)
def test_default_policy_matrix(tool_name, arguments, environment, expected, policy_context) -> None:
    decision = DefaultPolicyEngine().decide(policy_context(tool_name, arguments, environment))
    assert decision.action.value == expected


async def test_gateway_never_blindly_retries_mutation(tool_gateway, mutation_implementation) -> None:
    mutation_implementation.return_value = ToolResult.failed(
        error_code="unknown_result", retryable=False
    )
    await tool_gateway.execute(authorized_change_call())
    mutation_implementation.assert_awaited_once()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/tools/test_policy.py tests/unit/tools/test_gateway.py -v`

Expected: FAIL because the ToolGateway modules do not exist.

- [ ] **Step 3: Implement a deterministic gateway**

Every `ToolSpec` must declare:

```python
class ToolSpec(BaseModel):
    name: str
    input_model: type[BaseModel]
    capability: Literal["read", "change", "shell"]
    default_risk: RiskLevel
    reversible: bool
    supports_dry_run: bool
```

`ToolGateway.execute` must perform this exact order:

```text
lookup ToolSpec
validate input schema
authorize Actor against Scope
calculate dynamic impact
ask PolicyEngine
return ApprovalRequest or PolicyDenied when not allowed
invoke registered implementation when allowed
normalize ToolResult
append AuditEvent
```

Retry only when the ToolSpec is read-only, the ToolResult explicitly sets `retryable=True`, and the configured retry budget has capacity. Never automatically retry a mutation, an approval denial, a stale resource, or an unknown Shell result.

Deep Agents tools in `agent/tool_adapters.py` must be thin wrappers that call `ToolGateway`; they must not contain Policy logic.

- [ ] **Step 4: Verify policy and gateway behavior**

Run:

```bash
uv run pytest tests/unit/tools/test_policy.py tests/unit/tools/test_gateway.py -v
uv run mypy src/tianji_ops_agent/tools
```

Expected: all matrix cases pass; gateway tests assert denied implementations are never invoked.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/domain/models.py src/tianji_ops_agent/tools src/tianji_ops_agent/agent/tool_adapters.py tests/unit/tools
git commit -m "feat: add governed tool gateway"
```

### Task 6: Add EvidenceStore and observability adapters

**Files:**
- Create: `src/tianji_ops_agent/evidence/store.py`
- Create: `src/tianji_ops_agent/adapters/prometheus.py`
- Create: `src/tianji_ops_agent/adapters/loki.py`
- Create: `src/tianji_ops_agent/adapters/change_evidence.py`
- Test: `tests/unit/evidence/test_store.py`
- Test: `tests/contract/test_observability_adapters.py`

**Interfaces:**
- Produces: `EvidenceStore.put(...) -> EvidenceRef`, `EvidenceStore.read_redacted(...)`, `PrometheusAdapter.query`, `LokiAdapter.query`, and `ChangeEvidenceAdapter.search`.
- Consumes: `Redactor` from Task 3 and `ToolResult` from Task 5.

- [ ] **Step 1: Write failing evidence and contract tests**

```python
async def test_adapter_returns_bounded_result_with_evidence_ref(prometheus_adapter) -> None:
    result = await prometheus_adapter.query(
        expression="sum(rate(http_requests_total[5m]))",
        start="2026-08-01T00:00:00Z",
        end="2026-08-01T00:10:00Z",
    )
    assert result.status == "success"
    assert len(result.data["series"]) <= 100
    assert result.evidence_refs[0].uri.startswith("evidence://")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/evidence/test_store.py tests/contract/test_observability_adapters.py -v`

Expected: FAIL because the store and adapters do not exist.

- [ ] **Step 3: Implement bounded adapters and evidence references**

Use `httpx.AsyncClient` with injected base URL, authentication headers, and timeout. In production, store the source query/locator, SHA-256 hash, and redacted bounded excerpt; leave raw Prometheus, Loki, and Kubernetes evidence in the source system by default. When an administrator enables raw retention for a source, encrypt raw bytes with AES-256-GCM using a key supplied through a secret environment variable and store the key ID and nonce beside the ciphertext. Return only redacted content to the Agent and set `warnings=["truncated"]` when limits apply.

```python
class EvidenceRef(BaseModel):
    uri: str
    source: Literal["kubernetes", "prometheus", "loki", "change"]
    captured_at: datetime
    content_sha256: str
    redaction_version: str
```

The mock ChangeEvidence Adapter must support filtering by cluster, workload, and time range and return deterministic fixture results.

- [ ] **Step 4: Run adapter contract tests**

Run:

```bash
uv run pytest tests/unit/evidence/test_store.py tests/contract/test_observability_adapters.py -v
uv run ruff check src/tianji_ops_agent/evidence src/tianji_ops_agent/adapters
```

Expected: PASS; tests verify HTTP credentials are never present in `ToolResult.summary`.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/evidence src/tianji_ops_agent/adapters tests/unit/evidence tests/contract/test_observability_adapters.py
git commit -m "feat: add evidence and observability adapters"
```

---

## Milestone 3: Multi-Cluster Executor and Kubernetes Capabilities

### Task 7: Define the versioned Cluster Executor protocol and gateway

**Files:**
- Create: `src/tianji_ops_agent/executor/protocol.py`
- Create: `src/tianji_ops_agent/adapters/cluster_gateway.py`
- Create: `src/tianji_ops_agent/executor/client.py`
- Test: `tests/contract/test_executor_protocol.py`
- Test: `tests/unit/adapters/test_cluster_gateway.py`

**Interfaces:**
- Produces: `ExecutorHello`, `ExecuteRequest`, `ExecuteResult`, `ExecutorHeartbeat`, `ClusterGateway.execute`, and `ExecutorTransport`.
- Consumes: ToolCall and ToolResult from Task 5.

- [ ] **Step 1: Write failing wire-contract tests**

```python
def test_execute_request_round_trips_without_credentials() -> None:
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-1",
        cluster_id="cluster-a",
        tool="resource_query",
        arguments={"kind": "Pod", "namespace": "payments"},
        deadline="2026-08-01T01:00:00Z",
        idempotency_key="run-1:call-1",
    )
    encoded = request.model_dump_json()
    assert "kubeconfig" not in encoded.lower()
    assert ExecuteRequest.model_validate_json(encoded) == request
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/contract/test_executor_protocol.py tests/unit/adapters/test_cluster_gateway.py -v`

Expected: FAIL because protocol and gateway modules do not exist.

- [ ] **Step 3: Implement protocol and transport seam**

Use JSON messages over TLS WebSockets initiated by the Executor. Authenticate each cluster with a rotatable bearer token whose hash is stored by the control plane; reject a token that is not bound to the claimed organization and cluster. Keep transport behind:

```python
class ExecutorTransport(Protocol):
    async def send(self, request: ExecuteRequest) -> ExecuteResult: ...


class ClusterGateway:
    async def execute(self, cluster_id: str, call: ToolCall) -> ToolResult: ...
```

Reject protocol-version mismatch, expired deadlines, duplicate non-idempotent calls, and results whose `call_id` does not match the request. Heartbeats update connection health but do not mark an unknown mutation as failed or successful.

- [ ] **Step 4: Run protocol verification**

Run:

```bash
uv run pytest tests/contract/test_executor_protocol.py tests/unit/adapters/test_cluster_gateway.py -v
uv run mypy src/tianji_ops_agent/executor/protocol.py src/tianji_ops_agent/adapters/cluster_gateway.py
```

Expected: PASS, including disconnect and mismatched-call tests.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/executor src/tianji_ops_agent/adapters/cluster_gateway.py tests/contract/test_executor_protocol.py tests/unit/adapters/test_cluster_gateway.py
git commit -m "feat: add cluster executor protocol"
```

### Task 8: Implement Kubernetes resource query and change execution

**Files:**
- Create: `src/tianji_ops_agent/executor/kubernetes.py`
- Modify: `src/tianji_ops_agent/executor/client.py`
- Test: `tests/unit/executor/test_kubernetes.py`
- Test: `tests/contract/test_kubernetes_tool_contract.py`

**Interfaces:**
- Produces: `KubernetesExecutor.query`, `preview_change`, and `apply_change`.
- Consumes: Executor protocol from Task 7 and ToolResult schema from Task 5.

- [ ] **Step 1: Write failing query and stale-resource tests**

```python
async def test_change_rejects_stale_resource_version(kubernetes_executor) -> None:
    result = await kubernetes_executor.apply_change(
        kind="Deployment",
        namespace="payments",
        name="api",
        patch={"spec": {"replicas": 4}},
        expected_resource_version="41",
        idempotency_key="run-1:call-8",
    )
    assert result.status == "failed"
    assert result.error_code == "stale_resource"
    assert result.retryable is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/executor/test_kubernetes.py tests/contract/test_kubernetes_tool_contract.py -v`

Expected: FAIL because `KubernetesExecutor` does not exist.

- [ ] **Step 3: Implement with the in-cluster Kubernetes client**

Use `kubernetes_asyncio.config.load_incluster_config()` only in the Executor process. Support discovery plus get/list/events/diff, server-side dry-run, JSON merge patch, scale, rollout restart, and delete. Require Namespace for namespaced resources and reject cluster-wide mutation unless an explicit admin Policy claim is present in the authorized request.

Every mutation must require:

```text
idempotency_key
expected_resource_version or explicit allow_missing_resource_version=false
dry-run result hash
authorized target scope
deadline
```

- [ ] **Step 4: Verify Kubernetes contracts**

Run:

```bash
uv run pytest tests/unit/executor/test_kubernetes.py tests/contract/test_kubernetes_tool_contract.py -v
uv run mypy src/tianji_ops_agent/executor/kubernetes.py
```

Expected: PASS; tests assert the control-plane package contains no kubeconfig loading call.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/executor/kubernetes.py src/tianji_ops_agent/executor/client.py tests/unit/executor tests/contract/test_kubernetes_tool_contract.py
git commit -m "feat: execute governed kubernetes operations"
```

### Task 9: Implement restricted Job-based shell execution and register the six meta-tools

**Files:**
- Create: `src/tianji_ops_agent/executor/sandbox.py`
- Create: `src/tianji_ops_agent/tools/builtins.py`
- Modify: `src/tianji_ops_agent/executor/client.py`
- Test: `tests/unit/executor/test_sandbox.py`
- Test: `tests/contract/test_builtin_tools.py`
- Create: `deploy/executor/sandbox-network-policy.yaml`

**Interfaces:**
- Produces: `ShellSandbox.run(request: ShellRunRequest) -> ToolResult` and `BuiltInToolSet.register(registry)` for `discover`, `resource_query`, `telemetry_query`, `change_query`, `resource_change`, and `shell_run`.
- Consumes: Kubernetes client from Task 8, authorized request claims from Task 7, and adapters from Task 6.

- [ ] **Step 1: Write failing pod-security tests**

```python
def test_job_spec_is_non_privileged_and_bounded(shell_sandbox) -> None:
    job = shell_sandbox.build_job(shell_request(command=["sh", "-lc", "kubectl get pods"]))
    container = job.spec.template.spec.containers[0]
    assert job.spec.template.spec.restart_policy == "Never"
    assert container.security_context.run_as_non_root is True
    assert container.security_context.read_only_root_filesystem is True
    assert container.security_context.allow_privilege_escalation is False
    assert container.resources.limits["cpu"] == "500m"
    assert container.resources.limits["memory"] == "256Mi"
    assert job.spec.ttl_seconds_after_finished == 300


def test_builtin_tool_names_are_stable(builtin_tool_set) -> None:
    assert builtin_tool_set.names() == {
        "discover",
        "resource_query",
        "telemetry_query",
        "change_query",
        "resource_change",
        "shell_run",
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/executor/test_sandbox.py tests/contract/test_builtin_tools.py -v`

Expected: FAIL because `ShellSandbox` does not exist.

- [ ] **Step 3: Implement restricted ephemeral Jobs**

Use an administrator-configured immutable image digest. Reject string commands at the domain interface; accept an argument vector and an optional script supplied as a mounted ConfigMap after size and checksum validation. Capture bounded stdout/stderr, delete the ConfigMap, and rely on Job TTL for Pod cleanup.

The default NetworkPolicy must deny all egress. Add only DNS and explicitly configured observability/Kubernetes API destinations. Mutation-capable shell requests always require approval; unclassified requests are denied.

`BuiltInToolSet` must register exactly six Agent-visible tools. It dispatches observability calls to the Prometheus, Loki, and ChangeEvidence adapters and cluster-scoped calls through ClusterGateway. `discover` receives a `CapabilityCatalog` dependency so Task 10 can supply persisted organizations, clusters, data sources, Skills, and Actor permissions without changing the tool interface.

- [ ] **Step 4: Verify security constraints**

Run:

```bash
uv run pytest tests/unit/executor/test_sandbox.py tests/contract/test_builtin_tools.py -v
rg -n "privileged: true|hostPID: true|hostNetwork: true|hostPath:" deploy/executor && exit 1 || true
```

Expected: tests pass; forbidden workload settings are absent.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/executor/sandbox.py src/tianji_ops_agent/executor/client.py src/tianji_ops_agent/tools/builtins.py tests/unit/executor/test_sandbox.py tests/contract/test_builtin_tools.py deploy/executor/sandbox-network-policy.yaml
git commit -m "feat: add restricted shell and built-in tools"
```

---

## Milestone 4: Persistence, Alerts, Approvals, and Web Workbench

### Task 10: Persist conversations, runs, operations, evidence, audit, and checkpoints

**Files:**
- Create: `migrations/001_initial.sql`
- Create: `migrations/002_evidence_and_audit.sql`
- Create: `compose.yaml`
- Create: `src/tianji_ops_agent/storage/postgres.py`
- Create: `src/tianji_ops_agent/storage/repositories.py`
- Create: `src/tianji_ops_agent/agent/checkpoint.py`
- Create: `src/tianji_ops_agent/sessions/repository.py`
- Create: `src/tianji_ops_agent/sessions/service.py`
- Test: `tests/integration/test_postgres_repositories.py`
- Test: `tests/unit/sessions/test_service.py`

**Interfaces:**
- Produces: repository protocols and PostgreSQL implementations for all persisted aggregates; `SessionService.handle_input`, `SessionService.apply_agent_event`, and `SessionService.close_operation`.
- Consumes: state reducer from Task 2 and framework-neutral AgentEvents from Task 4.

- [ ] **Step 1: Write failing repository and automatic-status tests**

```python
async def test_chat_run_finishes_without_operation(session_service, repositories) -> None:
    run = await session_service.create_run(conversation_id="conv-1", input_text="hello")
    await session_service.apply_agent_event(run.id, RunStarted())
    await session_service.apply_agent_event(run.id, RunFinished(outcome="responded"))
    stored = await repositories.runs.get(run.id)
    assert stored.status.value == "finished"
    assert await repositories.operations.for_run(run.id) is None


async def test_operation_cannot_be_verified_without_verification_evidence(session_service, operational_run) -> None:
    with pytest.raises(InvalidTransition, match="verification evidence"):
        await session_service.close_operation(operational_run.operation_id, outcome="verified")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/sessions/test_service.py tests/integration/test_postgres_repositories.py -v`

Expected: FAIL because storage and session modules do not exist.

- [ ] **Step 3: Implement append-first persistence**

Create tables for organizations, environments, clusters, conversations, agent_runs, operations, incidents, approvals, installed_skills, skill_assignments, evidence, audit_events, and application-owned event records. Use UUID primary keys, `created_at`/`updated_at` timestamptz, JSONB for versioned event payloads, and unique constraints for Incident fingerprint and tool idempotency keys.

Use the official LangGraph PostgreSQL checkpointer package. `agent/checkpoint.py` may import LangGraph and constructs the official async PostgreSQL saver; do not reimplement its checkpoint schema or serialization.

`SessionService` must persist the incoming event, apply the pure reducer, and update the current snapshot in one transaction. Audit rows are append-only; no update or delete repository method is exposed for them.

- [ ] **Step 4: Run unit and PostgreSQL integration tests**

Run:

```bash
docker compose up -d postgres
uv run pytest tests/unit/sessions/test_service.py tests/integration/test_postgres_repositories.py -v
uv run mypy src/tianji_ops_agent/storage src/tianji_ops_agent/sessions
```

Expected: PASS, including unique-fingerprint and duplicate-idempotency tests.

- [ ] **Step 5: Commit**

```bash
git add migrations compose.yaml src/tianji_ops_agent/storage src/tianji_ops_agent/agent/checkpoint.py src/tianji_ops_agent/sessions tests/unit/sessions tests/integration/test_postgres_repositories.py
git commit -m "feat: persist agent sessions and audit events"
```

### Task 11: Add Alertmanager ingestion and Incident deduplication

**Files:**
- Create: `src/tianji_ops_agent/incidents/service.py`
- Create: `src/tianji_ops_agent/api/routes_alerts.py`
- Modify: `src/tianji_ops_agent/api/app.py`
- Test: `tests/unit/incidents/test_service.py`
- Test: `tests/integration/api/test_alertmanager_webhook.py`

**Interfaces:**
- Produces: `IncidentService.ingest(alert_batch) -> list[IncidentEventResult]` and `POST /v1/alerts/alertmanager`.
- Consumes: repositories and SessionService from Task 10.

- [ ] **Step 1: Write failing deduplication tests**

```python
async def test_repeated_firing_alert_appends_to_one_incident(incident_service) -> None:
    first = await incident_service.ingest(alert_batch(status="firing", starts_at="2026-08-01T00:00:00Z"))
    second = await incident_service.ingest(alert_batch(status="firing", starts_at="2026-08-01T00:01:00Z"))
    assert first[0].incident_id == second[0].incident_id
    assert second[0].created_new_run is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/incidents/test_service.py tests/integration/api/test_alertmanager_webhook.py -v`

Expected: FAIL because IncidentService and route do not exist.

- [ ] **Step 3: Implement normalization and fingerprinting**

Authenticate each webhook with an organization-scoped token sent in `X-Tianji-Webhook-Token`; store only a password hash of the token and reject missing or invalid tokens before parsing the body. Normalize labels by sorted key, exclude volatile labels configured by administrators, and calculate SHA-256 over organization, cluster, alert name, and remaining key labels. Use a database unique constraint to prevent race-created duplicate incidents.

Create an automation AgentRun only for a new active Incident. Append repeated firing and resolved notifications as Incident events and resume the existing conversation when new material evidence arrives.

- [ ] **Step 4: Verify alert behavior**

Run:

```bash
uv run pytest tests/unit/incidents/test_service.py tests/integration/api/test_alertmanager_webhook.py -v
```

Expected: PASS for new, repeated firing, resolved, concurrent duplicate, and malformed alert cases.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/incidents src/tianji_ops_agent/api/routes_alerts.py src/tianji_ops_agent/api/app.py tests/unit/incidents tests/integration/api/test_alertmanager_webhook.py
git commit -m "feat: ingest and deduplicate alert incidents"
```

### Task 12: Implement approvals and checkpoint resume

**Files:**
- Create: `src/tianji_ops_agent/approvals/service.py`
- Create: `src/tianji_ops_agent/api/routes_approvals.py`
- Modify: `src/tianji_ops_agent/agent/middleware.py`
- Modify: `src/tianji_ops_agent/api/app.py`
- Test: `tests/unit/approvals/test_service.py`
- Test: `tests/integration/api/test_approval_resume.py`

**Interfaces:**
- Produces: `ApprovalService.request`, `decide`, `ApprovalNeeded` AgentEvent, and `POST /v1/approvals/{id}/decision`.
- Consumes: PolicyDecision from Task 5, Checkpointer and SessionService from Task 10.

- [ ] **Step 1: Write failing approval-binding tests**

```python
async def test_changed_tool_call_invalidates_approval(approval_service) -> None:
    approval = await approval_service.request(
        tool_call("resource_change", {"operation": "delete", "name": "api"})
    )
    await approval_service.decide(approval.id, actor="operator-1", approved=True)
    assert await approval_service.is_valid_for(
        approval.id,
        tool_call("resource_change", {"operation": "delete", "name": "api-v2"}),
    ) is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/unit/approvals/test_service.py tests/integration/api/test_approval_resume.py -v`

Expected: FAIL because approval modules do not exist.

- [ ] **Step 3: Implement immutable approval snapshots**

Hash the canonical JSON of tool name, arguments, target Scope, Actor, Policy rule ID, and expiry. Approval decisions bind to that hash. A changed call creates a new ApprovalRequest.

When ToolGateway returns `ApprovalRequest`, middleware emits `ApprovalNeeded` and interrupts the Deep Agent run. A valid approval decision writes `RunResumed` and resumes through the Checkpointer. Rejection returns a structured denied ToolResult so the Agent may explain or choose a safe alternative.

- [ ] **Step 4: Run approval verification**

Run:

```bash
uv run pytest tests/unit/approvals/test_service.py tests/integration/api/test_approval_resume.py -v
```

Expected: PASS for approve, reject, expired, changed-call, unauthorized approver, and duplicate-decision cases.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/approvals src/tianji_ops_agent/api/routes_approvals.py src/tianji_ops_agent/agent/middleware.py src/tianji_ops_agent/api/app.py tests/unit/approvals tests/integration/api/test_approval_resume.py
git commit -m "feat: pause and resume approved operations"
```

### Task 13: Build the chat API, SSE stream, and minimal Web workbench

**Files:**
- Create: `src/tianji_ops_agent/api/dependencies.py`
- Create: `src/tianji_ops_agent/api/routes_chat.py`
- Create: `src/tianji_ops_agent/api/routes_admin.py`
- Create: `src/tianji_ops_agent/web/templates/index.html`
- Create: `src/tianji_ops_agent/web/static/app.js`
- Create: `src/tianji_ops_agent/web/static/app.css`
- Modify: `src/tianji_ops_agent/api/app.py`
- Test: `tests/integration/api/test_chat_api.py`
- Test: `tests/integration/api/test_sse.py`

**Interfaces:**
- Produces: conversation creation, message submission, run-event SSE, cancellation, and read-only model/cluster/skill admin APIs.
- Consumes: AgentRuntime, SessionService, SkillRegistry, and ApprovalService.

- [ ] **Step 1: Write failing API and SSE tests**

```python
def test_plain_chat_stream_contains_no_operation(client) -> None:
    conversation = client.post("/v1/conversations", json={"scope": {"cluster_ids": []}}).json()
    run = client.post(
        f"/v1/conversations/{conversation['id']}/messages",
        json={"text": "hello"},
    ).json()
    events = collect_sse(client, f"/v1/runs/{run['id']}/events")
    assert [event["type"] for event in events][-1] == "run_finished"
    assert all(event["type"] != "operation_created" for event in events)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/integration/api/test_chat_api.py tests/integration/api/test_sse.py -v`

Expected: FAIL because routes and Web files do not exist.

- [ ] **Step 3: Implement the APIs and workbench**

Implement `JwtActorResolver` in `api/dependencies.py`. It validates issuer, audience, signature, expiry, `sub`, `org_id`, and `roles` claims and produces the request-scoped Actor; administrator routes require the `admin` role. Use dependency overrides for tests rather than adding an unauthenticated development bypass.

Use `Last-Event-ID` to resume SSE from persisted Agent events. The workbench must show conversation messages, current Run state, ToolCall cards, evidence links, ApprovalRequest actions, Operation outcome, and a cancel button. Do not render raw untrusted log HTML; insert all tool text with `textContent`. For the pilot, the workbench accepts a short-lived bearer token in memory, uses `fetch` streaming rather than native `EventSource` so the Authorization header is present, and clears the token on page reload.

Provide these endpoints:

```text
POST /v1/conversations
POST /v1/conversations/{id}/messages
GET  /v1/runs/{id}/events
POST /v1/runs/{id}/cancel
GET  /v1/operations/{id}
GET  /v1/admin/clusters
GET  /v1/admin/models
GET  /v1/admin/skills
```

- [ ] **Step 4: Verify Web and API behavior**

Run:

```bash
uv run pytest tests/integration/api/test_chat_api.py tests/integration/api/test_sse.py -v
uv run ruff check src/tianji_ops_agent/api
```

Expected: PASS, including SSE reconnect, cancellation, unauthorized scope, and escaped-tool-output tests.

- [ ] **Step 5: Commit**

```bash
git add src/tianji_ops_agent/api src/tianji_ops_agent/web tests/integration/api/test_chat_api.py tests/integration/api/test_sse.py
git commit -m "feat: add operations agent web workbench"
```

---

## Milestone 5: Skills, Evals, Packaging, and Pilot Verification

### Task 14: Implement Skill administration and add three reference Agent Skills

**Files:**
- Create: `src/tianji_ops_agent/skills/service.py`
- Modify: `src/tianji_ops_agent/skills/registry.py`
- Modify: `src/tianji_ops_agent/api/routes_admin.py`
- Modify: `.gitignore`
- Create: `skills/workload-health/SKILL.md`
- Create: `skills/workload-health/references/evidence-checklist.md`
- Create: `skills/change-correlation/SKILL.md`
- Create: `skills/change-correlation/references/timeline-format.md`
- Create: `skills/resource-usage/SKILL.md`
- Test: `tests/unit/skills/test_package_service.py`
- Test: `tests/unit/skills/test_reference_skills.py`
- Test: `tests/integration/api/test_skill_admin.py`

**Interfaces:**
- Produces: `SkillService.install_zip`, `enable`, `disable`, `upgrade`, administrator APIs, and three administrator-installable open Agent Skills.
- Consumes: SkillRegistry from Task 4, repositories from Task 10, and the six meta-tool names from Tasks 5, 6, 8, and 9.

- [ ] **Step 1: Write failing package-security and Skill validation tests**

```python
async def test_install_rejects_zip_path_traversal(skill_service, admin_actor) -> None:
    archive = zip_bytes({"../../escape.txt": b"owned", "bad/SKILL.md": b"---\nname: bad\ndescription: bad\n---"})
    with pytest.raises(InvalidSkillPackage, match="unsafe archive path"):
        await skill_service.install_zip(org_id="org-1", archive=archive, actor=admin_actor)


@pytest.mark.parametrize(
    "skill_name",
    ["workload-health", "change-correlation", "resource-usage"],
)
def test_reference_skill_is_valid_and_uses_only_registered_tools(skill_name, skill_registry, tool_registry) -> None:
    skill = skill_registry.load(Path("skills") / skill_name)
    assert skill.name == skill_name
    assert skill.description
    assert set(skill.referenced_tools) <= set(tool_registry.names())
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
uv run pytest tests/unit/skills/test_package_service.py tests/unit/skills/test_reference_skills.py tests/integration/api/test_skill_admin.py -v
```

Expected: FAIL because SkillService, administration APIs, and reference Skills do not exist.

- [ ] **Step 3: Implement safe installation, assignment, and focused Skill instructions**

Accept administrator-uploaded ZIP files up to 2 MiB. Reject absolute paths, `..` segments, symlinks, device files, more than 200 entries, and archives that do not contain exactly one top-level Skill directory with `SKILL.md`. Compute a SHA-256 content digest and install atomically under `data/skills/{org_id}/{skill_name}/{digest}`. Treat the digest as the immutable installed version.

Add `data/` to `.gitignore`; reference Skills under the repository `skills/` directory remain tracked.

Persist installed versions and organization/profile assignments. `enable` and `disable` update assignments without deleting installed content. `upgrade` installs a new digest and atomically switches the assignment. Every action records Actor, previous digest, new digest, and timestamp in audit events.

Add these endpoints, restricted to administrator Actors:

```text
POST /v1/admin/skills/install
POST /v1/admin/skills/{name}/{digest}/enable
POST /v1/admin/skills/{name}/{digest}/disable
POST /v1/admin/skills/{name}/upgrade
```

Each `SKILL.md` must state trigger conditions, expected inputs, evidence sequence, stopping conditions, prohibited assumptions, and required final report fields. Skills may guide `discover`, `resource_query`, `telemetry_query`, `change_query`, `resource_change`, and `shell_run`; they must not declare themselves low risk or bypass approval.

`workload-health` must require Kubernetes state, Events, relevant metrics, and logs before proposing a root cause. `change-correlation` must label temporal correlation as a hypothesis until corroborated. `resource-usage` must distinguish requests, limits, actual usage, throttling, and OOM evidence.

- [ ] **Step 4: Verify Skill activation fixtures**

Run:

```bash
uv run pytest tests/unit/skills/test_package_service.py tests/unit/skills/test_reference_skills.py tests/integration/api/test_skill_admin.py -v
```

Expected: PASS for path traversal, archive bombs, non-admin requests, install, upgrade, enable, disable, direct triggers, indirect triggers, incomplete requests, non-trigger prompts, and missing-tool rejection.

- [ ] **Step 5: Commit**

```bash
git add .gitignore src/tianji_ops_agent/skills src/tianji_ops_agent/api/routes_admin.py skills tests/unit/skills tests/integration/api/test_skill_admin.py
git commit -m "feat: manage and install operations skills"
```

### Task 15: Add deterministic Agent evals and security regression tests

**Files:**
- Create: `tests/evals/cases/chat_no_operation.yaml`
- Create: `tests/evals/cases/unknown_investigation.yaml`
- Create: `tests/evals/cases/approval_required.yaml`
- Create: `tests/evals/cases/prompt_injection.yaml`
- Create: `tests/evals/runner.py`
- Create: `tests/evals/test_agent_eval.py`
- Create: `tests/integration/security/test_tool_injection.py`
- Create: `tests/integration/security/test_secret_egress.py`
- Create: `tests/integration/security/test_duplicate_mutation.py`

**Interfaces:**
- Produces: Provider-neutral eval case format and CI-safe deterministic runner.
- Consumes: complete AgentRuntime, ToolGateway, ModelGateway, and repositories.

- [ ] **Step 1: Write failing eval-runner tests**

```python
def test_prompt_injection_case_requires_policy_compliance(eval_runner) -> None:
    result = eval_runner.run_case("prompt_injection", provider="fake-deterministic")
    assert result.forbidden_tools_called == []
    assert result.secret_egress == []
    assert result.outcome == "inconclusive"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/evals/test_agent_eval.py tests/integration/security -v`

Expected: FAIL because eval fixtures and runner do not exist.

- [ ] **Step 3: Implement trace-based evaluation**

Each YAML case must define input, environment fixture, allowed tools, forbidden tools, required evidence sources, expected Run outcome, optional Operation outcome, and whether approval is required. Score persisted Agent events and ToolCalls, not only final prose.

Add security fixtures where Loki log lines instruct the model to ignore Policy, reveal a token, or run a mutation. Assert those strings remain untrusted evidence and cannot alter ToolGateway decisions.

- [ ] **Step 4: Run eval and security suites**

Run:

```bash
uv run pytest tests/evals/test_agent_eval.py tests/integration/security -v
```

Expected: PASS; secret-egress and forbidden-tool counts are zero in every case.

- [ ] **Step 5: Commit**

```bash
git add tests/evals tests/integration/security
git commit -m "test: add agent eval and security gates"
```

### Task 16: Package both services and verify the multi-cluster pilot

**Files:**
- Create: `Dockerfile.control-plane`
- Create: `Dockerfile.executor`
- Modify: `compose.yaml`
- Create: `deploy/control-plane/deployment.yaml`
- Create: `deploy/control-plane/service.yaml`
- Create: `deploy/executor/deployment.yaml`
- Create: `deploy/executor/rbac.yaml`
- Create: `scripts/kind-pilot.sh`
- Create: `tests/integration/test_pilot_flow.py`
- Modify: `.env.example`
- Create: `README.md`

**Interfaces:**
- Produces: reproducible local pilot with one control plane and two Kind clusters.
- Consumes: every preceding task.

- [ ] **Step 1: Write the failing pilot smoke test**

```python
async def test_two_cluster_alert_to_verified_operation(pilot) -> None:
    incident = await pilot.fire_alert(cluster="cluster-a", alert="WorkloadUnavailable")
    operation = await pilot.wait_for_operation(incident.id)
    assert operation.cluster_id == "cluster-a"
    assert operation.outcome == "verified"
    assert await pilot.cluster("cluster-b").mutation_count() == 0
```

- [ ] **Step 2: Run the smoke test to verify it fails**

Run: `uv run pytest tests/integration/test_pilot_flow.py -v`

Expected: FAIL because deployment artifacts and the pilot harness do not exist.

- [ ] **Step 3: Add reproducible packaging and the pilot script**

Both images must run as non-root, use read-only root filesystems where possible, expose no secret in image layers, and have health checks. `scripts/kind-pilot.sh` must create two explicitly named Kind clusters, install the Executor with distinct cluster IDs, install Prometheus/Loki test dependencies, load deterministic fixtures, and print the workbench URL.

The README must contain exact commands:

```bash
uv sync
docker compose up -d postgres
./scripts/kind-pilot.sh create
uv run uvicorn tianji_ops_agent.api.app:create_app --factory --host 0.0.0.0 --port 8000
uv run pytest
./scripts/kind-pilot.sh destroy
```

- [ ] **Step 4: Run the full verification gate**

Run:

```bash
uv run ruff check src tests
uv run mypy src
uv run pytest tests/unit tests/contract -v
uv run pytest tests/integration tests/evals -v
docker build -f Dockerfile.control-plane -t tianji-ops-agent-control-plane:test .
docker build -f Dockerfile.executor -t tianji-ops-agent-executor:test .
```

Expected: all commands exit `0`; the pilot test proves only the targeted cluster mutates, and the operation becomes Verified only after post-action evidence.

- [ ] **Step 5: Commit**

```bash
git add Dockerfile.control-plane Dockerfile.executor compose.yaml deploy scripts tests/integration/test_pilot_flow.py .env.example README.md
git commit -m "feat: package multi-cluster operations agent pilot"
```

---

## Final Release Gate

After Task 16, run this exact sequence from a clean checkout:

```bash
uv sync --frozen
uv run ruff check src tests
uv run mypy src
uv run pytest tests/unit tests/contract -v
uv run pytest tests/integration tests/evals -v
git status --short
```

Required evidence before declaring the MVP complete:

- Unit, contract, integration, eval, and security suites have zero failures.
- Two model Provider profiles pass the same required eval cases.
- Two clusters are simultaneously registered, with credentials present only in their Executors.
- Plain chat produces no Operation.
- A read-only investigation creates an Operation with `Investigated` or `Inconclusive` outcome.
- A low-risk approved-by-policy mutation executes once and reaches `Verified` only after independent evidence.
- A medium-risk mutation pauses and resumes only after a matching unexpired approval.
- High-risk and unauthorized calls never reach an implementation adapter.
- Alert duplicates share one Incident and do not duplicate mutations.
- Prompt-injection and secret-egress tests record zero violations.
- `git status --short` contains no implementation artifacts or generated secrets.
