# Resource Query Kind Guidance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Teach the Agent to send canonical Kubernetes Kinds and return conservative, discovery-backed `Do you mean` suggestions when an invalid Kind is supplied.

**Architecture:** Keep Kubernetes resolution strict. Enrich the Agent-visible Pydantic/LangChain schema, add a pure suggestion function over discovered `ResourceDescriptor` values, and invoke it only after exact resolution returns `kubernetes_resource_not_found`. Suggestion discovery is secondary and must never obscure the original error.

**Tech Stack:** Python 3.12+, Pydantic, LangChain structured tools, `kubernetes_asyncio`, pytest, `difflib.SequenceMatcher`.

## Global Constraints

- Invalid plural, lowercase, short-name, or misspelled values remain invalid `kind` inputs; never silently correct or retry them.
- Suggestions use only discovered canonical Kinds and plurals plus conservative string similarity; do not implement handcrafted singularization.
- Preserve `error_code="kubernetes_resource_not_found"` and `retryable=false` for invalid Kinds.
- Exact valid Kind calls must not perform an additional discovery request.
- Fuzzy suggestions require a score of at least `0.75` and no second candidate within `0.10` of the best score.
- A failed secondary discovery attempt must return the original resource-not-found result.
- Do not include the pre-existing `.gitignore` change in feature commits; commit it separately after feature verification.

---

## File Structure

- `src/tianji_ops_agent/tools/builtins.py`: owns Agent-visible input schema metadata and the top-level `resource_query` description.
- `src/tianji_ops_agent/executor/kubernetes.py`: owns exact resource resolution, suggestion selection, and Kubernetes failure normalization.
- `tests/unit/agent/test_tool_adapters.py`: verifies the final LangChain structured-tool schema actually shown to the model.
- `tests/unit/executor/test_kubernetes.py`: verifies suggestion selection and Executor failure behavior through the Kubernetes facade seam.
- `.gitignore`: retains the user-authored `.qoder/` ignore rule in a separate housekeeping commit.

---

### Task 1: Expose the canonical Kind contract to the Agent

**Files:**
- Modify: `tests/unit/agent/test_tool_adapters.py`
- Modify: `src/tianji_ops_agent/tools/builtins.py:58-67`
- Modify: `src/tianji_ops_agent/tools/builtins.py:274-287`

**Interfaces:**
- Consumes: `ResourceQueryInput`, `BuiltInToolSet.register`, and `build_tool_adapters`.
- Produces: Agent-visible JSON Schema descriptions/examples and discover-first tool guidance; no runtime execution behavior changes.

- [ ] **Step 1: Write the failing Agent-visible schema test**

Extend `test_builtin_adapters_expose_cluster_discovery_semantics` so it locates the final `resource_query` tool, verifies the revised top-level description, and asserts metadata from `tool.args_schema.model_json_schema()`:

```python
    resource_query = next(tool for tool in tools if tool.name == "resource_query")
    assert resource_query.description == (
        "Query Kubernetes resources inside a selected cluster. Pass kind as the exact "
        "singular PascalCase Kubernetes Kind, for example Node rather than nodes. If the "
        "Kind is unknown, call this tool with operation='discover' first."
    )

    schema = resource_query.args_schema.model_json_schema()
    properties = schema["properties"]
    assert properties["kind"]["description"] == (
        "Exact singular PascalCase Kubernetes Kind, for example Node, Pod, or Deployment. "
        "Do not pass kubectl-style lowercase or plural resource names such as node or nodes."
    )
    assert properties["kind"]["examples"] == ["Node", "Pod", "Deployment"]
    kind_string_schema = next(
        member
        for member in properties["kind"]["anyOf"]
        if member.get("type") == "string"
    )
    assert kind_string_schema["minLength"] == 1
    assert kind_string_schema["maxLength"] == 128
    assert "discover" in properties["operation"]["description"]
    assert properties["api_version"]["examples"] == ["v1", "apps/v1"]
    assert "cluster-scoped" in properties["namespace"]["description"]
    assert "get and diff" in properties["name"]["description"]
```

- [ ] **Step 2: Run the test and verify RED**

Run:

```bash
uv run pytest tests/unit/agent/test_tool_adapters.py::test_builtin_adapters_expose_cluster_discovery_semantics -q
```

Expected: FAIL because the current tool description is unchanged and the generated fields have no `description`, `examples`, `minLength`, or `maxLength` metadata.

- [ ] **Step 3: Add Pydantic field metadata and revised tool guidance**

Replace the bare `ResourceQueryInput` fields with explicit `Field` declarations. Use these exact contracts:

```python
class ResourceQueryInput(StrictToolInput):
    operation: Literal["discover", "get", "list", "events", "diff"] = Field(
        default="get",
        description=(
            "Kubernetes read operation: discover lists available API resource Kinds; get "
            "retrieves one named resource; list returns matching resources; events returns "
            "Kubernetes Events; diff compares a named resource with baseline."
        ),
    )
    kind: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description=(
            "Exact singular PascalCase Kubernetes Kind, for example Node, Pod, or Deployment. "
            "Do not pass kubectl-style lowercase or plural resource names such as node or nodes."
        ),
        examples=["Node", "Pod", "Deployment"],
    )
    api_version: str | None = Field(
        default=None,
        description="Kubernetes API version used to disambiguate a Kind.",
        examples=["v1", "apps/v1"],
    )
    namespace: str | None = Field(
        default=None,
        description=(
            "Namespace for namespaced resources. Omit it for cluster-scoped resources such as Node."
        ),
    )
    name: str | None = Field(
        default=None,
        description="Resource name required by get and diff operations.",
    )
    label_selector: str | None = Field(
        default=None,
        description="Kubernetes label selector used by list, for example app=api.",
    )
    field_selector: str | None = Field(
        default=None,
        description="Kubernetes field selector used by list.",
    )
    limit: int = Field(
        default=100,
        ge=1,
        le=1_000,
        description="Maximum number of list or event results to return.",
    )
    baseline: Mapping[str, object] | None = Field(
        default=None,
        description="Baseline Kubernetes resource snapshot required by diff.",
    )
```

Change the `resource_query` ToolSpec description to the exact string asserted by the test.

- [ ] **Step 4: Run the schema test and verify GREEN**

Run:

```bash
uv run pytest tests/unit/agent/test_tool_adapters.py -q
```

Expected: PASS with the final LangChain schema retaining every description and example.

- [ ] **Step 5: Commit the schema guidance**

```bash
git add src/tianji_ops_agent/tools/builtins.py tests/unit/agent/test_tool_adapters.py
git commit -m "fix: document resource query kind input"
```

---

### Task 2: Select conservative suggestions from discovery facts

**Files:**
- Modify: `tests/unit/executor/test_kubernetes.py`
- Modify: `src/tianji_ops_agent/executor/kubernetes.py:1-20`
- Modify: `src/tianji_ops_agent/executor/kubernetes.py` near the result helpers after `_changed_paths`

**Interfaces:**
- Consumes: `ResourceDescriptor`, requested Kind string, and optional `api_version`.
- Produces: `_suggest_resource_kind(requested_kind: str, api_version: str | None, resources: Sequence[ResourceDescriptor]) -> str | None`.

- [ ] **Step 1: Write failing pure-function tests**

Import the Kubernetes module without importing the not-yet-created private helper:

```python
from tianji_ops_agent.executor import kubernetes as kubernetes_module
```

Add this test-only invocation seam followed by the behavior tests:

```python
def _invoke_kind_suggestion(
    requested_kind: str,
    api_version: str | None,
    resources: tuple[ResourceDescriptor, ...],
) -> str | None:
    suggestion_function = getattr(
        kubernetes_module,
        "_suggest_resource_kind",
        None,
    )
    assert callable(suggestion_function)
    return suggestion_function(requested_kind, api_version, resources)


@pytest.mark.parametrize(
    ("requested_kind", "expected"),
    [
        ("nodes", "Node"),
        ("node", "Node"),
        ("Ndoe", "Node"),
        ("Node", None),
        ("totally-unrelated", None),
    ],
)
def test_resource_kind_suggestions_are_conservative(
    requested_kind: str,
    expected: str | None,
) -> None:
    resources = (
        ResourceDescriptor(
            api_version="v1",
            kind="Node",
            plural="nodes",
            namespaced=False,
        ),
        ResourceDescriptor(
            api_version="v1",
            kind="Pod",
            plural="pods",
            namespaced=True,
        ),
    )

    assert _invoke_kind_suggestion(requested_kind, None, resources) == expected


def test_resource_kind_suggestion_rejects_near_equal_candidates() -> None:
    resources = (
        ResourceDescriptor(
            api_version="example.io/v1",
            kind="NodePool",
            plural="nodepools",
            namespaced=False,
        ),
        ResourceDescriptor(
            api_version="example.io/v1",
            kind="NodePoll",
            plural="nodepolls",
            namespaced=False,
        ),
    )

    assert _invoke_kind_suggestion("NodePol", None, resources) is None


def test_resource_kind_suggestion_respects_api_version() -> None:
    resources = (
        ResourceDescriptor(
            api_version="example.io/v1",
            kind="Widget",
            plural="widgets",
            namespaced=True,
        ),
        ResourceDescriptor(
            api_version="other.io/v1",
            kind="WidgetSet",
            plural="widgets",
            namespaced=True,
        ),
    )

    assert (
        _invoke_kind_suggestion("widgets", "example.io/v1", resources)
        == "Widget"
    )
```

- [ ] **Step 2: Run the pure-function tests and verify RED**

Run:

```bash
uv run pytest tests/unit/executor/test_kubernetes.py -q -k resource_kind_suggestion
```

Expected: FAIL at `assert callable(suggestion_function)` because `_suggest_resource_kind`
does not exist. This is a clean behavior-test failure rather than an import/collection error.

- [ ] **Step 3: Implement the minimal deterministic matcher**

Import `SequenceMatcher` from `difflib`. Implement the helper with these rules:

```python
def _suggest_resource_kind(
    requested_kind: str,
    api_version: str | None,
    resources: Sequence[ResourceDescriptor],
) -> str | None:
    normalized = requested_kind.casefold()
    aliases_by_kind: dict[str, set[str]] = {}
    for resource in resources:
        if api_version is not None and resource.api_version != api_version:
            continue
        aliases_by_kind.setdefault(resource.kind, set()).update(
            {resource.kind.casefold(), resource.plural.casefold()}
        )

    exact = sorted(
        kind for kind, aliases in aliases_by_kind.items() if normalized in aliases
    )
    if len(exact) == 1:
        return exact[0] if exact[0] != requested_kind else None
    if exact:
        return None

    scores = sorted(
        (
            max(
                SequenceMatcher(None, normalized, alias).ratio()
                for alias in aliases
            ),
            kind,
        )
        for kind, aliases in aliases_by_kind.items()
        if aliases
    )
    if not scores:
        return None
    best_score, best_kind = scores[-1]
    if best_score < 0.75:
        return None
    if len(scores) > 1 and best_score - scores[-2][0] <= 0.10:
        return None
    return best_kind
```

Keep it pure: no facade calls, logging, mutation, or exception handling.

- [ ] **Step 4: Run the matcher tests and verify GREEN**

Run:

```bash
uv run pytest tests/unit/executor/test_kubernetes.py -q -k resource_kind_suggestion
```

Expected: all suggestion-selection tests PASS.

- [ ] **Step 5: Commit the matcher**

```bash
git add src/tianji_ops_agent/executor/kubernetes.py tests/unit/executor/test_kubernetes.py
git commit -m "feat: suggest canonical Kubernetes kinds"
```

---

### Task 3: Return actionable resource-not-found failures

**Files:**
- Modify: `tests/unit/executor/test_kubernetes.py`
- Modify: `src/tianji_ops_agent/executor/kubernetes.py:625-704`
- Modify: `src/tianji_ops_agent/executor/kubernetes.py` inside `KubernetesExecutor`

**Interfaces:**
- Consumes: `_suggest_resource_kind`, `KubernetesFacade.resolve`, and `KubernetesFacade.discover`.
- Produces: `ToolResult.failed` responses containing `requested_kind` and optional `suggested_kind` without changing the stable error code.

- [ ] **Step 1: Give the fake facade independent resolve/discover failures**

Extend `FakeKubernetesFacade.__init__` with:

```python
        self.resolve_error: KubernetesApiError | None = None
        self.discover_error: KubernetesApiError | None = None
```

At the start of `discover`, raise `discover_error` when present. At the start of `resolve`,
raise `resolve_error` when present. Keep the existing shared `error` behavior for mutation
tests.

```python
    async def discover(self) -> tuple[ResourceDescriptor, ...]:
        if self.discover_error is not None:
            raise self.discover_error
        self._raise_error()
        self.calls.append(("discover", {}))
        return tuple(self.resources.values())

    async def resolve(
        self,
        kind: str,
        *,
        api_version: str | None = None,
    ) -> ResourceDescriptor:
        if self.resolve_error is not None:
            raise self.resolve_error
        self._raise_error()
        resource = self.resources[kind]
        if api_version is not None and resource.api_version != api_version:
            raise KubernetesApiError(status=404, reason="resource not found")
        return resource
```

- [ ] **Step 2: Write failing Executor behavior tests**

Add a `Node` descriptor to the fake facade inside the relevant tests, then cover the full error contract:

```python
async def test_invalid_plural_kind_returns_canonical_suggestion(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    facade.resources["Node"] = ResourceDescriptor(
        api_version="v1",
        kind="Node",
        plural="nodes",
        namespaced=False,
    )
    facade.resolve_error = KubernetesApiError(
        status=404,
        reason="resource type not found",
        error_code="kubernetes_resource_not_found",
    )

    result = await kubernetes_executor.query(operation="list", kind="nodes")

    assert result.status == "failed"
    assert result.error_code == "kubernetes_resource_not_found"
    assert result.retryable is False
    assert result.summary == (
        "Kubernetes resource kind 'nodes' was not found. Do you mean 'Node'?"
    )
    assert result.data == {
        "requested_kind": "nodes",
        "suggested_kind": "Node",
    }
    assert facade.calls == [("discover", {})]


async def test_unknown_kind_prompts_resource_discovery_without_guessing(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    facade.resolve_error = KubernetesApiError(
        status=404,
        reason="resource type not found",
        error_code="kubernetes_resource_not_found",
    )

    result = await kubernetes_executor.query(
        operation="list",
        kind="totally-unrelated",
    )

    assert result.summary == (
        "Kubernetes resource kind 'totally-unrelated' was not found. Use resource_query "
        "with operation='discover' to list available kinds."
    )
    assert result.data == {"requested_kind": "totally-unrelated"}


async def test_suggestion_discovery_failure_preserves_original_failure(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    original = KubernetesApiError(
        status=404,
        reason="resource type not found",
        error_code="kubernetes_resource_not_found",
    )
    facade.resolve_error = original
    facade.discover_error = KubernetesApiError(
        status=503,
        reason="discovery unavailable",
    )

    result = await kubernetes_executor.query(operation="list", kind="nodes")

    assert result.status == "failed"
    assert result.error_code == "kubernetes_resource_not_found"
    assert result.retryable is False
    assert result.summary == "Kubernetes resource discovery failed."
    assert result.data == {}


async def test_canonical_kind_does_not_trigger_suggestion_discovery(
    kubernetes_executor: KubernetesExecutor,
    facade: FakeKubernetesFacade,
) -> None:
    result = await kubernetes_executor.query(
        operation="list",
        kind="Deployment",
        namespace="payments",
    )

    assert result.status == "success"
    assert ("discover", {}) not in facade.calls
```

- [ ] **Step 3: Run the behavior tests and verify RED**

Run:

```bash
uv run pytest tests/unit/executor/test_kubernetes.py -q -k 'invalid_plural_kind or unknown_kind or suggestion_discovery_failure or canonical_kind'
```

Expected: FAIL because `query` currently normalizes the original exception directly and never performs secondary discovery.

- [ ] **Step 4: Implement resource-not-found interception**

Wrap only the exact `resolve` call:

```python
            try:
                resource = await self._facade.resolve(kind, api_version=api_version)
            except KubernetesApiError as exc:
                if exc.error_code != "kubernetes_resource_not_found":
                    raise
                return await self._resource_kind_not_found(
                    kind,
                    api_version=api_version,
                    original=exc,
                )
```

Add the private method to `KubernetesExecutor`:

```python
    async def _resource_kind_not_found(
        self,
        requested_kind: str,
        *,
        api_version: str | None,
        original: KubernetesApiError,
    ) -> ToolResult:
        try:
            resources = await self._facade.discover()
        except Exception:  # noqa: BLE001 - suggestion lookup is best-effort only
            return _api_failure(original, mutation=False)
        suggested_kind = _suggest_resource_kind(
            requested_kind,
            api_version,
            resources,
        )
        data: dict[str, object] = {"requested_kind": requested_kind}
        if suggested_kind is not None:
            data["suggested_kind"] = suggested_kind
            summary = (
                f"Kubernetes resource kind '{requested_kind}' was not found. "
                f"Do you mean '{suggested_kind}'?"
            )
        else:
            summary = (
                f"Kubernetes resource kind '{requested_kind}' was not found. "
                "Use resource_query with operation='discover' to list available kinds."
            )
        return ToolResult.failed(
            error_code="kubernetes_resource_not_found",
            retryable=False,
            summary=summary,
            data=data,
        )
```

Do not catch `ResourceNotUniqueError`, authorization failures, or general API failures in this branch.

- [ ] **Step 5: Run the Kubernetes Executor tests and verify GREEN**

Run:

```bash
uv run pytest tests/unit/executor/test_kubernetes.py -q
```

Expected: all Kubernetes unit tests PASS, including the existing ambiguity and namespace tests.

- [ ] **Step 6: Commit actionable failures**

```bash
git add src/tianji_ops_agent/executor/kubernetes.py tests/unit/executor/test_kubernetes.py
git commit -m "fix: explain invalid Kubernetes resource kinds"
```

---

### Task 4: Verify the feature and commit the authorized ignore rule

**Files:**
- Verify: `src/tianji_ops_agent/tools/builtins.py`
- Verify: `src/tianji_ops_agent/executor/kubernetes.py`
- Verify: `tests/unit/agent/test_tool_adapters.py`
- Verify: `tests/unit/executor/test_kubernetes.py`
- Modify: `.gitignore`

**Interfaces:**
- Consumes: all completed feature tasks and the user-authored `.qoder/` ignore entry.
- Produces: fresh full-unit verification evidence and a separate housekeeping commit for `.gitignore`.

- [ ] **Step 1: Run focused regression tests**

```bash
uv run pytest tests/unit/agent/test_tool_adapters.py tests/unit/executor/test_kubernetes.py -q
```

Expected: all focused tests PASS with zero warnings or failures.

- [ ] **Step 2: Run the complete backend unit suite**

```bash
uv run pytest tests/unit/ -q
```

Expected: the complete backend unit suite exits 0.

- [ ] **Step 3: Check formatting and repository state**

```bash
git diff --check
git status --short
```

Expected: no whitespace errors; only the already-authorized `.gitignore` change remains unstaged after the feature commits.

- [ ] **Step 4: Normalize and commit the `.qoder/` ignore entry**

Use `apply_patch` to ensure `.gitignore` ends with:

```gitignore
data/
.qoder/
```

including a final newline. Then run:

```bash
git diff --check -- .gitignore
git add .gitignore
git commit -m "chore: ignore Qoder workspace files"
```

- [ ] **Step 5: Perform final verification after all commits**

```bash
uv run pytest tests/unit/agent/test_tool_adapters.py tests/unit/executor/test_kubernetes.py -q
git status --short
git log -5 --oneline
```

Expected: focused tests exit 0, the worktree is clean, and the log contains the schema,
suggestion, actionable-error, and `.gitignore` commits after the approved design commit.
