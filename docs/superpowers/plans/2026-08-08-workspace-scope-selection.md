# Workspace Scope Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let workspace users choose a required environment and one or more clusters, optionally choose namespaces, and lock that scope after conversation creation.

**Architecture:** Add an authenticated, authorization-filtered target catalog to the chat API, backed by organization-scoped Environment and Cluster repositories. Add a controlled React scope-selection feature that loads this catalog, submits the selected scope with conversation creation, and switches to a read-only summary after the first successful send.

**Tech Stack:** Python 3.12/3.13, FastAPI, Pydantic, PostgreSQL repositories, React 19, TypeScript 5.9, Ant Design 6, TanStack Query 5, Vitest, Testing Library, pytest.

## Global Constraints

- Environment is required and single-select.
- At least one cluster is required; clusters are multi-select.
- Namespaces are optional and multi-select; empty means cluster-wide / all authorized namespaces.
- Scope is editable until conversation creation succeeds and read-only afterward.
- New session clears and unlocks scope.
- Bearer tokens remain memory-only and are sent only through the Authorization header.
- Backend authorization is authoritative; cluster metadata and secrets are never returned.

---

### Task 1: Organization-scoped Environment listing

**Files:**
- Modify: `src/tianji_ops_agent/storage/repositories.py`
- Modify: `tests/integration/test_postgres_repositories.py`

**Interfaces:**
- Consumes: `EnvironmentRecord`, `_PostgresRepository._fetch_all()`.
- Produces: `EnvironmentRepository.list_for_organization(organization_id: str) -> tuple[EnvironmentRecord, ...]`.

- [ ] **Step 1: Write the failing repository integration test**

Add a test that creates two environments in one organization and one in another, then asserts the method returns only the first organization's two records ordered by `(name, id)`:

```python
async def test_environment_repository_lists_only_one_organization(
    repositories: PostgresRepositories,
) -> None:
    organization_id = await _organization(repositories)
    other_organization_id = await _organization(repositories)
    production = EnvironmentRecord.new(organization_id=organization_id, name="production")
    staging = EnvironmentRecord.new(organization_id=organization_id, name="staging")
    foreign = EnvironmentRecord.new(organization_id=other_organization_id, name="foreign")
    for environment in (staging, production, foreign):
        await repositories.environments.add(environment)

    stored = await repositories.environments.list_for_organization(organization_id)

    assert stored == (production, staging)
```

- [ ] **Step 2: Run the test and verify RED**

Run: `uv run pytest tests/integration/test_postgres_repositories.py::test_environment_repository_lists_only_one_organization -q`

Expected: FAIL because `list_for_organization` is absent.

- [ ] **Step 3: Implement the repository contract and query**

Add the Protocol method and implementation:

```python
async def list_for_organization(
    self, organization_id: str
) -> tuple[EnvironmentRecord, ...]:
    rows = await self._fetch_all(
        """
        SELECT * FROM environments
        WHERE organization_id = %s
        ORDER BY name, id
        """,
        (_uuid(organization_id),),
    )
    return tuple(_environment(row) for row in rows)
```

- [ ] **Step 4: Run repository tests and verify GREEN**

Run: `uv run pytest tests/integration/test_postgres_repositories.py::test_environment_repository_lists_only_one_organization tests/integration/test_postgres_repositories.py::test_environment_and_cluster_repositories_round_trip_metadata -q`

Expected: both tests PASS, or database-dependent tests SKIP only when the configured PostgreSQL test database is unavailable.

- [ ] **Step 5: Commit the repository change**

```bash
git add src/tianji_ops_agent/storage/repositories.py tests/integration/test_postgres_repositories.py
git commit -m "feat: list workspace environments by organization"
```

### Task 2: Authorized workspace target catalog and required conversation scope

**Files:**
- Modify: `src/tianji_ops_agent/api/routes_chat.py`
- Modify: `tests/integration/api/test_chat_api.py`

**Interfaces:**
- Consumes: `ChatRouteServices.sessions.repositories.environments`, `.clusters`, authenticated `Actor.roles`.
- Produces: `GET /v1/workspace/targets` and required `ConversationScopeInput.environment` plus non-empty `cluster_ids` validation.

- [ ] **Step 1: Write failing catalog tests**

Extend the in-memory API repositories with Environment records and add tests for exact and wildcard claims. Assert literal safe response bodies, including authorization flags:

```python
assert response.json() == {
    "environments": [{"name": "prod"}],
    "clusters": [
        {"external_id": "cluster-a", "name": "Primary", "environment": "prod"}
    ],
    "namespaces": ["payments"],
    "allow_custom_environment": False,
    "allow_custom_namespaces": False,
}
```

The wildcard/admin case must return every persisted Environment and Cluster, set both custom flags to `True`, and omit all metadata fields.

- [ ] **Step 2: Run catalog tests and verify RED**

Run: `uv run pytest tests/integration/api/test_chat_api.py -k 'workspace_target_catalog' -q`

Expected: FAIL with HTTP 404 for `/v1/workspace/targets`.

- [ ] **Step 3: Implement target catalog helpers and route**

Implement helpers that extract exact non-wildcard claims, test wildcard/admin visibility, map `environment_id` to Environment names, sort every response list, and return only the allowlisted fields. Load Environment and Cluster repository calls with `asyncio.gather()`.

- [ ] **Step 4: Write failing required-scope tests**

Add two request tests:

```python
@pytest.mark.parametrize(
    "scope",
    (
        {"cluster_ids": ["cluster-a"], "namespaces": []},
        {"environment": "prod", "cluster_ids": [], "namespaces": []},
    ),
)
async def test_conversation_requires_environment_and_cluster(scope: dict[str, object]) -> None:
    # POST and assert 422.
```

Keep a successful literal scope fixture with `environment="prod"`, `cluster_ids=["cluster-a"]`, and optional namespaces.

- [ ] **Step 5: Run required-scope tests and verify RED**

Run: `uv run pytest tests/integration/api/test_chat_api.py -k 'conversation_requires_environment_and_cluster' -q`

Expected: FAIL because both incomplete requests are currently accepted.

- [ ] **Step 6: Implement required input validation and update existing test fixtures**

Use Pydantic constraints/validators so environment is a normalized non-empty `str` and `cluster_ids` contains at least one normalized unique value. Replace unrelated API tests' empty-scope requests with this literal valid scope:

```python
{"scope": {"environment": "prod", "cluster_ids": ["cluster-a"], "namespaces": ["payments"]}}
```

- [ ] **Step 7: Run the full chat API suite and verify GREEN**

Run: `uv run pytest tests/integration/api/test_chat_api.py -q`

Expected: all tests PASS.

- [ ] **Step 8: Commit the API change**

```bash
git add src/tianji_ops_agent/api/routes_chat.py tests/integration/api/test_chat_api.py
git commit -m "feat: expose authorized workspace targets"
```

### Task 3: Target catalog client and scope selector behavior

**Files:**
- Create: `web/src/entities/conversation/api/workspace-targets.ts`
- Create: `web/src/entities/conversation/api/workspace-targets.test.ts`
- Create: `web/src/features/select-conversation-scope/api/useWorkspaceTargets.ts`
- Create: `web/src/features/select-conversation-scope/ui/WorkspaceScopeSelector.tsx`
- Create: `web/src/features/select-conversation-scope/ui/WorkspaceScopeSelector.test.tsx`
- Delete: `web/src/pages/workspace/ui/WorkspaceContext.tsx`
- Modify: `web/src/shared/i18n/locales/en-US.json`
- Modify: `web/src/shared/i18n/locales/zh-CN.json`
- Modify: `web/src/app/theme/workbench.css`

**Interfaces:**
- Consumes: `ConversationScope`, `apiRequest`, in-memory bearer token, Ant Design `AutoComplete`/`Select`.
- Produces: `WorkspaceTargetCatalog`, `getWorkspaceTargets(token)`, `useWorkspaceTargets()`, and controlled `WorkspaceScopeSelector` props `{scope, locked, disabled, onChange}`.

- [ ] **Step 1: Write the failing target catalog client test**

Assert that `getWorkspaceTargets("memory-token")` requests `/v1/workspace/targets` with `Bearer memory-token` and returns the complete response shape.

- [ ] **Step 2: Run the client test and verify RED**

Run: `npm test -- --run src/entities/conversation/api/workspace-targets.test.ts`

Expected: FAIL because the module does not exist.

- [ ] **Step 3: Implement the catalog types, request, and query hook**

Define literal types for environments, clusters, namespaces, and custom flags. Use a stable query key `['workspace-targets']`; enable only with a token and read the current token inside the query function.

- [ ] **Step 4: Write failing selector behavior tests**

Render the real selector inside `AppProviders` and assert:

- selecting `prod` shows `Primary` but not a `staging`-only cluster;
- changing to `staging` removes the selected `prod` cluster from `onChange`;
- exact namespace claims are selectable but do not permit arbitrary tags;
- wildcard namespace mode accepts a typed namespace;
- locked mode renders `prod`, cluster names/values, and the cluster-wide fallback without comboboxes.

- [ ] **Step 5: Run selector tests and verify RED**

Run: `npm test -- --run src/features/select-conversation-scope/ui/WorkspaceScopeSelector.test.tsx`

Expected: FAIL because the selector does not exist.

- [ ] **Step 6: Implement the controlled selector and styles**

Use Ant Design controls with visible labels and localized hints. Filter cluster options by selected Environment while including `environment: null` legacy clusters. When Environment changes, intersect selected clusters with the new option set before calling `onChange`. In locked mode render semantic description-list values. Add responsive one-column CSS under the existing mobile media query.

- [ ] **Step 7: Run selector and client tests and verify GREEN**

Run: `npm test -- --run src/entities/conversation/api/workspace-targets.test.ts src/features/select-conversation-scope/ui/WorkspaceScopeSelector.test.tsx`

Expected: all tests PASS without React act warnings.

- [ ] **Step 8: Commit the selector feature**

```bash
git add web/src/entities/conversation/api web/src/features/select-conversation-scope web/src/pages/workspace/ui/WorkspaceContext.tsx web/src/shared/i18n/locales web/src/app/theme/workbench.css
git commit -m "feat: add workspace scope selector"
```

### Task 4: Workspace integration, locking, and reset

**Files:**
- Modify: `web/src/entities/conversation/api/conversations.ts`
- Modify: `web/src/features/create-conversation/api/useCreateConversation.ts`
- Modify: `web/src/pages/workspace/WorkspacePage.tsx`
- Modify: `web/src/pages/workspace/WorkspacePage.test.tsx`
- Modify: `web/src/pages/workspace/WorkspacePage.layout.test.tsx`

**Interfaces:**
- Consumes: `WorkspaceScopeSelector`, `ConversationScope`, `createConversation(token, scope)`.
- Produces: exact first-send scope payload, target validity gating, successful lock, failure preservation, new-session reset.

- [ ] **Step 1: Write failing workspace integration tests**

Update fetch fixtures to serve `/v1/workspace/targets`. Add tests that:

- keep Send disabled until Environment and a Cluster are selected;
- POST the literal selected scope to `/v1/conversations`;
- lock selectors after the successful 201 response;
- keep scope editable and selected after a failed create request;
- clear and unlock scope after New session.

Assert the POST body independently:

```typescript
expect(JSON.parse(String(init?.body))).toEqual({
  scope: {
    environment: 'prod',
    cluster_ids: ['cluster-a'],
    namespaces: ['payments'],
  },
})
```

- [ ] **Step 2: Run workspace tests and verify RED**

Run: `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx`

Expected: FAIL because scope controls and payload forwarding are absent.

- [ ] **Step 3: Implement scope-aware conversation creation and page state**

Change `createConversation(token, scope)` and `useCreateConversation().mutateAsync(scope)`. Render `WorkspaceScopeSelector` with `locked={conversationId !== null}`. Gate submit and `MessageComposer.disabled` on `Boolean(scope.environment && scope.cluster_ids.length)`. Pass the selected scope into the first create call, then replace it with `created.scope`.

- [ ] **Step 4: Run workspace tests and verify GREEN**

Run: `npm test -- --run src/pages/workspace/WorkspacePage.test.tsx src/pages/workspace/WorkspacePage.layout.test.tsx`

Expected: all tests PASS.

- [ ] **Step 5: Run frontend static and production validation**

Run:

```bash
npm run typecheck
npm run lint
npm test -- --run
npm run build
```

Expected: all commands exit 0 and the build refreshes `src/tianji_ops_agent/web/dist`.

- [ ] **Step 6: Run backend validation**

Run:

```bash
uv run pytest tests/unit/ -q
uv run pytest tests/integration/api/test_chat_api.py -q
uv run ruff check src tests
uv run mypy src
```

Expected: all commands exit 0; PostgreSQL-only tests may skip only because the configured test database is unavailable.

- [ ] **Step 7: Commit the integrated feature and generated workbench build**

```bash
git add web/src src/tianji_ops_agent/web/dist
git commit -m "feat: submit and lock workspace scope"
```

- [ ] **Step 8: Review the complete branch diff**

Run: `git diff --check && git status --short && git log --oneline main..HEAD && git diff --stat main...HEAD`

Expected: no whitespace errors, only intended files changed, and all feature commits present.
