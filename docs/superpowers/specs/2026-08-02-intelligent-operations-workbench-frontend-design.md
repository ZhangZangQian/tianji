# Intelligent Operations Workbench Frontend Design

**Status:** Approved by the user's standing instruction to apply the recommended option without further checkpoints.

**Date:** 2026-08-02

## 1. Objective

Build a production-shaped frontend foundation for the intelligent operations Agent. “Minimal” limits the first release's implemented business surface; it does not permit a temporary page, monolithic script, weak state boundaries, or throwaway styling.

Task 13 implements the Workspace route end to end and creates stable route/module boundaries for Sessions, Operations, Approvals, Incidents, and Administration. Later tasks extend those boundaries rather than replacing the frontend architecture.

## 2. Selected Direction

- React 19 + TypeScript + Vite.
- Ant Design with an Enterprise Blue light theme.
- Light theme in the first release; semantic design tokens must support a future dark algorithm without changing components.
- Balanced Agent workspace: persistent left navigation, Agent conversation as the primary surface, and a right-side Run/evidence/approval context rail.
- Lightweight Feature-Sliced boundaries: `app`, `pages`, `features`, `entities`, and `shared`.
- React Router for route ownership and lazy page modules.
- TanStack Query for server state and mutation/cache coordination.
- Zustand only for small client-only session state: in-memory bearer token, selected conversation/run, navigation collapse state, and transient stream status.
- Vitest, React Testing Library, and MSW for frontend tests.

Current documentation was verified through Context7 for React 19.2.7, Vite 8.0.10, Ant Design 6.5.0, React Router 7.x, and TanStack Query 5.90.3. Exact compatible package versions are locked in `web/package-lock.json` during implementation.

## 3. Repository and Build Boundary

```text
web/
  package.json
  package-lock.json
  vite.config.ts
  tsconfig.json
  tsconfig.app.json
  index.html
  src/
    main.tsx
    app/
    pages/
    features/
    entities/
    shared/
  tests/

src/tianji_ops_agent/web/
  dist/                 # Vite production output, generated rather than hand-edited
```

The Vite project is an independent frontend build. Production output is written to the Python package's `web/dist` directory so FastAPI can serve the SPA without Jinja rendering. Docker and release packaging run `npm ci` and `npm run build`; source code never depends on committed generated JavaScript.

The FastAPI application serves hashed assets under `/assets/` and returns `dist/index.html` for the workbench and recognized client routes. `/v1/*`, `/healthz`, and static asset misses never fall through to the SPA.

## 4. Module Architecture

```text
web/src/
  app/
    App.tsx
    router.tsx
    providers.tsx
    query-client.ts
    theme/
      tokens.ts
      theme.ts
    layout/
      AppShell.tsx
      PrimaryNavigation.tsx
      AppHeader.tsx
    errors/
      AppErrorBoundary.tsx
      RouteErrorPage.tsx

  pages/
    workspace/WorkspacePage.tsx
    sessions/SessionsPage.tsx
    operations/OperationsPage.tsx
    approvals/ApprovalsPage.tsx
    incidents/IncidentsPage.tsx
    admin/AdminPage.tsx

  features/
    auth-session/
    create-conversation/
    send-message/
    run-stream/
    cancel-run/
    approval-decision/

  entities/
    conversation/
    run/
    operation/
    approval/
    evidence/
    agent-event/

  shared/
    api/
    config/
    hooks/
    lib/
    ui/
    test/
    types/
```

Dependencies point downward only:

```text
app/pages -> features -> entities -> shared
```

Pages orchestrate features and entities. Features own user actions. Entities own domain types, query keys, and domain display components. Shared code contains transport, authentication, primitives, and test helpers. Entity modules do not import Ant Design when the code is a domain type or reducer.

## 5. Routing and Page Scope

The initial router defines:

```text
/                       redirect to /workspace
/workspace              fully implemented in Task 13
/sessions               route shell and purposeful empty state
/operations             route shell and purposeful empty state
/approvals              route shell and purposeful empty state
/incidents              route shell and purposeful empty state
/admin                  admin-guarded route shell and catalog links
```

Routes are lazy-loaded. Each route has a loading fallback and route-level error element. Placeholder routes are deliberate, navigable product shells—not blank pages or fake data—and state that functionality arrives in a later milestone.

## 6. Application Shell and Visual System

The selected layout is the balanced workspace:

- A 224 px light `Layout.Sider`, collapsible to 80 px and responsive below the Ant Design `lg` breakpoint.
- Enterprise Blue primary actions and selected navigation.
- A compact header with environment context, connection status, and authenticated subject summary.
- Main workspace content uses a two-column layout: flexible conversation surface and a 320 px context rail.
- Below tablet width, the context rail becomes an Ant Design Drawer; below mobile width, navigation collapses to a zero-width trigger.
- Spacing, colors, radii, typography, success/warning/error states, and surfaces use semantic tokens in `app/theme/tokens.ts`.
- Components consume semantic tokens through `ConfigProvider`; literal operational status colors are centralized.
- The provider order is `ConfigProvider -> Ant Design App -> ErrorBoundary -> QueryClientProvider -> RouterProvider` where provider dependencies require it.

The visual design remains bright and professional. Dark mode is not exposed in Task 13, but token naming and the theme factory accept a future `darkAlgorithm` without component rewrites.

## 7. Workspace Components

The Workspace page contains:

- `ConversationHeader`: title, environment/scope, Run connection state, and new-session action.
- `MessageTimeline`: user and Agent messages, incremental message deltas, loading and empty states.
- `ToolCallCard`: tool name, safe arguments, status, bounded result, and evidence references.
- `ApprovalCard`: immutable approval summary with Approve/Reject actions and disabled terminal state.
- `MessageComposer`: multiline input, send state, keyboard behavior, validation, and cancel action.
- `RunContextRail`: Run status, phase timeline, budget/elapsed summary, evidence list, pending approval count, and Operation outcome.
- `EvidenceLink`: allows only the `evidence:` scheme and never interprets returned content as HTML.
- `ConnectionBanner`: reconnecting, offline, authentication-expired, and terminal stream states.

All untrusted content is rendered as React text children or component props. No `dangerouslySetInnerHTML` is permitted.

## 8. State and Data Flow

### 8.1 Authentication

The bearer token exists only in a Zustand memory store. It is never copied to local storage, session storage, IndexedDB, URLs, logs, analytics, or error reports. Reload clears it. API requests receive the token through an explicit getter; Vite environment variables never contain credentials.

### 8.2 Server state

TanStack Query owns request/response state for conversations, runs, operations, approvals, and admin catalogs. Query keys are defined by entity modules. Mutations update or invalidate only their affected keys. One stable `QueryClient` is created outside React render functions.

### 8.3 SSE

`RunStreamClient` uses authenticated `fetch` and `ReadableStream`; native `EventSource` is prohibited because it cannot supply the Authorization header.

The client:

1. Records the greatest validated numeric event ID in memory.
2. Reconnects with `Last-Event-ID` after retryable network termination.
3. Uses bounded exponential backoff with jitter and resets backoff after receiving data.
4. Deduplicates replayed event positions.
5. Stops on `run_finished`, `run_failed`, or `run_cancelled`.
6. Aborts immediately on Run replacement, explicit cancellation, token replacement, or component unmount.
7. Treats 401/403 as terminal authentication/authorization failures rather than retry loops.
8. Parses bounded SSE blocks and rejects malformed JSON without executing it.

Normalized Agent events are applied to a Workspace view reducer. This reducer builds the presentation timeline but does not reimplement the backend Run or Operation state machine.

## 9. Error and Empty States

- The app-level error boundary provides a stable recovery page without exposing stack traces.
- Route errors distinguish authorization, not found, service unavailable, and unexpected failure.
- API errors use a typed `ApiError` containing status, safe detail, and request correlation where available.
- Failed message submission keeps the draft and supports retry.
- An interrupted SSE stream shows reconnect state without duplicating messages.
- Empty pages explain what will appear there and link back to Workspace.
- Cancellation is idempotent in the UI and disables conflicting actions while pending.

## 10. Security and Accessibility

- No browser persistence for bearer tokens.
- No `dangerouslySetInnerHTML`, raw log HTML, or unsanitized external URLs.
- Only same-origin API requests are allowed by the client configuration.
- Evidence links accept only `evidence:` URIs; other schemes render as inert text.
- Approval IDs and route parameters are URL-encoded.
- Cluster/admin metadata uses server-side allowlists; the frontend never displays arbitrary metadata objects.
- Interactive elements are keyboard reachable, have visible focus, and use semantic buttons/links.
- Streaming status changes use appropriate live-region announcements without reading every token aloud.
- Color is never the only status indicator.

## 11. Testing and Verification

Frontend gates:

```bash
npm --prefix web ci
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run test -- --run
npm --prefix web run build
```

Tests cover:

- Router shells and admin guard.
- Token remains memory-only and clears on store recreation.
- API Authorization headers and typed errors.
- SSE split chunks, multiple events per chunk, replay deduplication, `Last-Event-ID`, retry, terminal stop, 401 stop, Run replacement, cancellation, and unmount cleanup.
- Workspace empty/loading/error/active/approval/terminal states.
- Safe rendering of script-shaped tool output and non-evidence URLs.
- Responsive navigation/context rail behavior at component boundaries.
- Accessibility checks for primary interactions.

Backend gates remain mandatory:

```bash
uv run pytest -q
uv run mypy src
uv run ruff check .
uv run python -m compileall -q src tests
```

## 12. Non-Goals

- Microfrontends or runtime-loaded remote modules.
- A browser copy of the backend authorization policy or state reducers.
- Full Operations, Approval, Incident, and Admin business pages in Task 13.
- Persisted user preferences or dark-mode toggle in Task 13.
- WebSocket transport; persisted SSE remains the selected protocol.
- Rich log HTML, arbitrary Markdown HTML, or direct evidence content rendering.

