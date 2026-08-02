# Intelligent Operations Workbench Frontend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the provisional Jinja2/vanilla-JavaScript page with a production-shaped React workbench foundation while retaining the Task 13 authenticated API and persisted SSE contract.

**Architecture:** A standalone Vite frontend uses lightweight Feature-Sliced boundaries. React Router owns lazy page modules, TanStack Query owns server state, Zustand owns only memory-only client session state, and a dedicated authenticated SSE client feeds a presentation reducer. FastAPI serves the built SPA and remains the sole API/authentication boundary.

**Tech Stack:** React 19.2.x, TypeScript, Vite 8.0.x, Ant Design 6.5.x, React Router 7.x, TanStack Query 5.90.x, Zustand, Vitest, React Testing Library, MSW, Node.js compatible with Vite 8, npm lockfile, Python 3.12, FastAPI, pytest.

## Global Constraints

- Use the approved balanced layout, Enterprise Blue light theme, and dark-ready semantic tokens.
- The bearer token is memory-only and must never use localStorage, sessionStorage, IndexedDB, URLs, or Vite environment variables.
- Streaming uses authenticated `fetch`, supports persisted `Last-Event-ID` replay, and stops on terminal Run events.
- Untrusted text is rendered as text; `dangerouslySetInnerHTML` is forbidden.
- Only `evidence:` links are active; every other returned URI is inert text.
- Frontend modules depend downward only: `app/pages -> features -> entities -> shared`.
- TanStack Query owns server state. Zustand is limited to client-only authentication, selection, navigation, and transient connection state.
- Do not introduce microfrontends, fake backend data, a duplicated authorization engine, or a browser copy of backend state machines.
- Preserve all Task 13 backend review fixes already present in the worktree.
- Use TDD for every behavior change and run both frontend and Python verification gates.

---

### Task 1: Scaffold the typed Vite application and test harness

**Files:**
- Create: `web/package.json`
- Create: `web/package-lock.json`
- Create: `web/vite.config.ts`
- Create: `web/tsconfig.json`
- Create: `web/tsconfig.app.json`
- Create: `web/index.html`
- Create: `web/src/main.tsx`
- Create: `web/src/vite-env.d.ts`
- Create: `web/src/shared/test/setup.ts`
- Create: `web/src/app/App.test.tsx`

**Interfaces:**
- Produces: `npm run dev`, `npm run build`, `npm run typecheck`, `npm run lint`, and `npm run test`.
- Produces: a React root that renders `AppProviders` and `RouterProvider`.

- [ ] **Step 1: Write the failing application smoke test**

```tsx
import { render, screen } from '@testing-library/react'
import { App } from './App'

it('renders the operations workbench shell', () => {
  render(<App />)
  expect(screen.getByRole('navigation', { name: /primary/i })).toBeInTheDocument()
  expect(screen.getByRole('main')).toBeInTheDocument()
})
```

- [ ] **Step 2: Run the smoke test and verify RED**

Run: `npm --prefix web run test -- --run web/src/app/App.test.tsx`

Expected: FAIL because the Vite application and `App` do not exist.

- [ ] **Step 3: Scaffold with exact production dependencies**

Create an npm project locked to compatible current versions of React 19.2.x, Vite 8.0.x, Ant Design 6.5.x, React Router 7.x, TanStack Query 5.90.x, Zustand, Vitest, React Testing Library, user-event, jest-dom, MSW, TypeScript, ESLint, and the React ESLint plugins. Use the `react-ts` Vite shape; do not retain demo assets or counters.

Required scripts:

```json
{
  "dev": "vite",
  "build": "tsc -b && vite build",
  "typecheck": "tsc -b --pretty false",
  "lint": "eslint . --max-warnings 0",
  "test": "vitest"
}
```

Configure Vite output:

```ts
build: {
  outDir: '../src/tianji_ops_agent/web/dist',
  emptyOutDir: true,
}
```

- [ ] **Step 4: Implement the minimal root and test providers**

`main.tsx` must create one React root under `StrictMode`. Test setup imports `@testing-library/jest-dom/vitest`, starts an MSW server, and resets handlers after each test.

- [ ] **Step 5: Run the frontend foundation gate**

Run:

```bash
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run test -- --run
npm --prefix web run build
```

Expected: all commands exit `0` with no warnings.

### Task 2: Implement providers, authentication, API transport, and SSE transport

**Files:**
- Create: `web/src/app/providers.tsx`
- Create: `web/src/app/query-client.ts`
- Create: `web/src/app/errors/AppErrorBoundary.tsx`
- Create: `web/src/shared/api/ApiError.ts`
- Create: `web/src/shared/api/api-client.ts`
- Create: `web/src/shared/config/runtime-config.ts`
- Create: `web/src/features/auth-session/model/auth-store.ts`
- Create: `web/src/features/run-stream/api/parse-sse.ts`
- Create: `web/src/features/run-stream/api/RunStreamClient.ts`
- Test: `web/src/shared/api/api-client.test.ts`
- Test: `web/src/features/auth-session/model/auth-store.test.ts`
- Test: `web/src/features/run-stream/api/RunStreamClient.test.ts`

**Interfaces:**
- Produces: `useAuthStore`, `apiRequest<T>()`, `ApiError`, `RunStreamClient.subscribe`, and `AppProviders`.
- `RunStreamClient.subscribe` accepts `{ runId, token, lastEventId, signal, onEvent, onState }` and returns a cleanup function.

- [ ] **Step 1: Write RED transport tests**

Cover these exact cases before implementation:

```ts
it('adds the bearer token without persisting it')
it('reconnects with Last-Event-ID and deduplicates replayed positions')
it('stops reconnecting after run_finished')
it('does not retry 401 or 403')
it('aborts the old stream when the selected run changes')
it('parses events split across ReadableStream chunks')
```

Assert that `localStorage`, `sessionStorage`, and IndexedDB are never called.

- [ ] **Step 2: Run focused tests and verify RED**

Run: `npm --prefix web run test -- --run src/shared/api src/features/auth-session src/features/run-stream`

Expected: FAIL because the stores and transports do not exist.

- [ ] **Step 3: Implement memory-only authentication and typed API errors**

The auth store contains only:

```ts
type AuthState = {
  token: string | null
  setToken(token: string): void
  clearToken(): void
}
```

`apiRequest<T>` accepts an `AbortSignal`, sets `Authorization`, uses same-origin relative paths, parses safe `{detail}` failures, and throws `ApiError(status, detail)`.

- [ ] **Step 4: Implement the bounded SSE client**

The parser accepts `id`, `event`, and multi-line `data` fields. Event IDs must be non-negative safe integers. Reconnect uses bounded exponential backoff plus jitter, sends `Last-Event-ID`, resets after data, deduplicates positions, stops on terminal event types, and aborts on caller signal. Malformed events surface a safe stream error and never execute content.

- [ ] **Step 5: Make transport tests GREEN**

Run: `npm --prefix web run test -- --run src/shared/api src/features/auth-session src/features/run-stream`

Expected: all focused transport tests pass with fake timers restored and no open handles.

### Task 3: Build the application shell, routing, and design token system

**Files:**
- Create: `web/src/app/App.tsx`
- Create: `web/src/app/router.tsx`
- Create: `web/src/app/layout/AppShell.tsx`
- Create: `web/src/app/layout/PrimaryNavigation.tsx`
- Create: `web/src/app/layout/AppHeader.tsx`
- Create: `web/src/app/theme/tokens.ts`
- Create: `web/src/app/theme/theme.ts`
- Create: `web/src/app/errors/RouteErrorPage.tsx`
- Create: `web/src/pages/sessions/SessionsPage.tsx`
- Create: `web/src/pages/operations/OperationsPage.tsx`
- Create: `web/src/pages/approvals/ApprovalsPage.tsx`
- Create: `web/src/pages/incidents/IncidentsPage.tsx`
- Create: `web/src/pages/admin/AdminPage.tsx`
- Test: `web/src/app/router.test.tsx`
- Test: `web/src/app/layout/AppShell.test.tsx`

**Interfaces:**
- Produces: the stable routes `/workspace`, `/sessions`, `/operations`, `/approvals`, `/incidents`, and `/admin`.
- Produces: `createWorkbenchTheme(mode)` with light mode used now and a dark-ready semantic token map.

- [ ] **Step 1: Write RED routing and shell tests**

Tests must assert the six routes exist, `/` redirects to `/workspace`, navigation has accessible labels, the Sider collapses at the selected breakpoint, and placeholder pages show purposeful empty states rather than fake rows.

- [ ] **Step 2: Run route tests and verify RED**

Run: `npm --prefix web run test -- --run src/app`

Expected: FAIL because router, providers, shell, and theme do not exist.

- [ ] **Step 3: Implement provider order and lazy routes**

Use the documented Ant Design provider relationship:

```tsx
<ConfigProvider theme={theme}>
  <AntApp>
    <AppErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </AppErrorBoundary>
  </AntApp>
</ConfigProvider>
```

Create the stable `QueryClient` outside render. Routes use lazy page modules and a route error element.

- [ ] **Step 4: Implement Enterprise Blue and responsive shell**

Centralize primary, surface, border, text, success, warning, error, and operational-state tokens. Use a 224 px light Sider, 80 px collapsed width, and responsive collapse at `lg`. The right context rail behavior is implemented by the Workspace task.

- [ ] **Step 5: Make route and shell tests GREEN**

Run: `npm --prefix web run test -- --run src/app src/pages`

Expected: all shell and routing tests pass.

### Task 4: Implement the Workspace entities and features

**Files:**
- Create: `web/src/entities/agent-event/model/types.ts`
- Create: `web/src/entities/agent-event/model/workspace-reducer.ts`
- Create: `web/src/entities/conversation/api/conversations.ts`
- Create: `web/src/entities/run/api/runs.ts`
- Create: `web/src/entities/operation/api/operations.ts`
- Create: `web/src/entities/evidence/ui/EvidenceLink.tsx`
- Create: `web/src/entities/approval/ui/ApprovalCard.tsx`
- Create: `web/src/features/create-conversation/api/useCreateConversation.ts`
- Create: `web/src/features/send-message/api/useSendMessage.ts`
- Create: `web/src/features/cancel-run/api/useCancelRun.ts`
- Create: `web/src/features/approval-decision/api/useApprovalDecision.ts`
- Create: `web/src/pages/workspace/WorkspacePage.tsx`
- Create: `web/src/pages/workspace/ui/ConversationHeader.tsx`
- Create: `web/src/pages/workspace/ui/MessageTimeline.tsx`
- Create: `web/src/pages/workspace/ui/ToolCallCard.tsx`
- Create: `web/src/pages/workspace/ui/MessageComposer.tsx`
- Create: `web/src/pages/workspace/ui/RunContextRail.tsx`
- Create: `web/src/pages/workspace/ui/ConnectionBanner.tsx`
- Test: `web/src/entities/agent-event/model/workspace-reducer.test.ts`
- Test: `web/src/pages/workspace/WorkspacePage.test.tsx`
- Test: `web/src/pages/workspace/workspace-security.test.tsx`

**Interfaces:**
- Consumes: the existing Task 13 endpoints and persisted AgentEvent SSE schema.
- Produces: the complete Task 13 Workspace route and safe approval/cancellation interactions.

- [ ] **Step 1: Write RED reducer and Workspace tests**

Cover empty, unauthenticated, creating-conversation, queued, streaming, reconnecting, waiting-approval, operation-terminal, cancelled, failed, and completed states. Include script-shaped tool output, `javascript:` and `https:` evidence references, duplicate SSE positions, and an approval mutation failure.

- [ ] **Step 2: Run Workspace tests and verify RED**

Run: `npm --prefix web run test -- --run src/entities src/features src/pages/workspace`

Expected: FAIL because the Workspace modules do not exist.

- [ ] **Step 3: Implement domain types and presentation reducer**

Use discriminated event types. Unknown event types remain visible as safe generic activity entries. The reducer may assemble a presentation timeline but must not authorize actions or derive backend Run transitions independently.

- [ ] **Step 4: Implement queries, mutations, and Workspace UI**

Use entity query keys. Mutations update returned records or invalidate the narrow affected key. The Run stream feeds the reducer and query cache. The message draft survives submission failure. Cancellation disables send/approve conflicts while pending. Evidence links activate only `evidence:` URIs.

- [ ] **Step 5: Implement responsive context rail**

At desktop width the rail is a 320 px column. Below tablet width it becomes an Ant Design Drawer opened by a visible “Run details” control. Status changes use text/icons in addition to color.

- [ ] **Step 6: Make Workspace tests GREEN**

Run: `npm --prefix web run test -- --run src/entities src/features src/pages/workspace`

Expected: all Workspace, reducer, security, and accessibility tests pass.

### Task 5: Integrate Vite assets with FastAPI and remove the provisional page

**Files:**
- Modify: `src/tianji_ops_agent/api/app.py`
- Delete: `src/tianji_ops_agent/web/templates/index.html`
- Delete: `src/tianji_ops_agent/web/static/app.js`
- Delete: `src/tianji_ops_agent/web/static/app.css`
- Modify: `tests/unit/api/test_app.py`
- Modify: `tests/integration/api/test_chat_api.py`
- Create: `tests/integration/api/test_workbench_assets.py`
- Modify: `.gitignore`

**Interfaces:**
- Produces: FastAPI workbench routes backed by the built Vite SPA.
- Preserves: `/v1/*`, `/healthz`, alert, approval, chat, admin, and production composition behavior from the current Task 13 fix worktree.

- [ ] **Step 1: Write RED asset-boundary tests**

Tests must prove:

```python
def test_workbench_serves_built_vite_index()
def test_hashed_asset_is_served_with_correct_content_type()
def test_client_route_falls_back_to_spa_index()
def test_unknown_v1_route_never_falls_back_to_html()
def test_missing_asset_returns_404_instead_of_index()
```

- [ ] **Step 2: Run asset tests and verify RED**

Run: `uv run pytest tests/unit/api/test_app.py tests/integration/api/test_workbench_assets.py -v`

Expected: FAIL because FastAPI still serves Jinja/static provisional files.

- [ ] **Step 3: Serve Vite output safely**

Mount the built `assets` directory and serve `dist/index.html` for `/`, `/workspace`, and recognized client routes. API and missing asset paths retain JSON/404 behavior. Missing build output fails with a clear service-unavailable workbench response without weakening API startup.

- [ ] **Step 4: Remove the provisional frontend and update ignore rules**

Delete the hand-written Jinja/vanilla assets. Ignore `web/node_modules`, frontend coverage, and generated `src/tianji_ops_agent/web/dist`; never ignore source or `package-lock.json`.

- [ ] **Step 5: Run the complete Task 13 gate**

Run:

```bash
npm --prefix web ci
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run test -- --run
npm --prefix web run build
node --check src/tianji_ops_agent/web/dist/assets/*.js
uv run pytest tests/integration/api/test_chat_api.py tests/integration/api/test_sse.py tests/integration/api/test_workbench_assets.py -v
uv run pytest -q
uv run mypy src
uv run ruff check .
uv run python -m compileall -q src tests
uv lock --check
docker compose config -q
git diff --check
```

Expected: every command exits `0`; test output contains no warnings; the worktree contains no tracked generated frontend bundle.

- [ ] **Step 6: Commit**

```bash
git add web src/tianji_ops_agent/api/app.py src/tianji_ops_agent/web tests .gitignore docs/superpowers
git commit -m "feat: establish operations workbench frontend"
```

