# Agent Turn Tool Order and Default Token Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Render each Agent turn with the `Tianji` label before its reasoning, tool calls, and response text, and initialize frontend authentication with the operator-supplied token.

**Architecture:** Keep the event reducer and semantic event sequence unchanged. Add a presentation-level turn grouping helper inside `MessageTimeline`, then render one author container per turn. Configure the shared in-memory Zustand store with a source-level default token while preserving explicit replacement and clearing.

**Tech Stack:** React 19, TypeScript 5.9, Ant Design 6, Zustand 5, Vitest 4, Testing Library.

## Global Constraints

- Preserve the reducer's event ordering, evidence ownership, completion updates, replay protection, and placeholder behavior.
- Preserve the insertion order of reasoning, tool-call, and message events within each Agent turn.
- Approval items remain excluded from `MessageTimeline`.
- The default token is intentionally hard-coded in frontend source and is not persisted to browser storage.
- Do not modify the user's unrelated `.gitignore` change.

---

### Task 1: Group semantic events into Agent turns

**Files:**
- Modify: `web/src/pages/workspace/ui/MessageTimeline.tsx`
- Test: `web/src/pages/workspace/ui/MessageTimeline.test.tsx`
- Test: `web/src/pages/workspace/ui/SemanticTimeline.layout.test.tsx`
- Modify if required for grouped spacing: `web/src/app/theme/workbench.css`

**Interfaces:**
- Consumes: `WorkspaceTimelineItem[]` in reducer insertion order.
- Produces: a local `TimelineTurn` representation whose user turns contain one user message and whose Agent turns contain ordered reasoning, tool-call, and Agent-message items.

- [ ] **Step 1: Write the failing tool-first Agent turn test**

Add a test that renders a user message followed directly by a completed tool call and an Agent response. Locate the elements containing `Tianji` and `discover`, then assert with `compareDocumentPosition` that the Agent label precedes the tool card. Also assert only one `Tianji` label represents that Agent turn.

```tsx
it('renders the Agent label before a tool-first Agent turn', () => {
  render(
    <MessageTimeline
      items={[
        { kind: 'message', position: null, id: 'u1', author: 'user', text: 'Check clusters', evidence: [] },
        {
          kind: 'tool-call',
          position: 1,
          callId: 'call-1',
          toolName: 'discover',
          status: 'completed',
          arguments: {},
          result: { summary: '0 clusters' },
          evidence: [],
        },
        { kind: 'message', position: 2, id: 'a1', author: 'agent', text: 'No clusters.', evidence: [] },
      ]}
    />,
  )

  const agentLabel = screen.getByText('Tianji')
  const toolName = screen.getByText('discover')
  expect(agentLabel.compareDocumentPosition(toolName) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(screen.getAllByText('Tianji')).toHaveLength(1)
})
```

- [ ] **Step 2: Run the test to verify it fails for the reported reason**

Run:

```bash
cd web && npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx
```

Expected: FAIL because the existing Agent label is rendered after the tool card.

- [ ] **Step 3: Implement minimal presentation-level turn grouping**

In `MessageTimeline.tsx`, define a discriminated local type and a pure grouping function:

```ts
type TimelineTurn =
  | { kind: 'user'; item: Extract<WorkspaceTimelineItem, { kind: 'message' }> }
  | { kind: 'agent'; key: string; items: WorkspaceTimelineItem[] }

function groupTimelineIntoTurns(items: WorkspaceTimelineItem[]): TimelineTurn[]
```

The function filters approvals, starts a user turn for every user message, and appends every reasoning, tool-call, or Agent message to the current Agent turn. If no Agent turn is open, it creates one using the first item's stable id, call id, or position for the React key.

Render user turns with the existing `MessageRow`. Render Agent turns with one `MessageRow author="agent"`, placing all child semantic items in order inside its body. Extract the existing message contents into a small `MessageContent` component so Agent messages can render without nesting another author row.

- [ ] **Step 4: Run focused timeline tests**

Run:

```bash
cd web && npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx src/pages/workspace/ui/SemanticTimeline.layout.test.tsx
```

Expected: PASS with semantic item order unchanged and the tool-first label ordering fixed.

- [ ] **Step 5: Commit the Agent-turn rendering change**

```bash
git add web/src/pages/workspace/ui/MessageTimeline.tsx web/src/pages/workspace/ui/MessageTimeline.test.tsx web/src/pages/workspace/ui/SemanticTimeline.layout.test.tsx web/src/app/theme/workbench.css
git commit -m "fix: render tool calls inside agent turns"
```

### Task 2: Initialize the in-memory authentication store with the default token

**Files:**
- Modify: `web/src/shared/auth/auth-store.ts`
- Test: `web/src/features/auth-session/model/auth-store.test.ts`
- Test: `web/src/app/layout/AppHeader.test.tsx`

**Interfaces:**
- Produces: `useAuthStore.getState().token` initialized with the exact JWT supplied in the user request.
- Preserves: `setToken(token: string): void` and `clearToken(): void`.

- [ ] **Step 1: Write failing default-authentication behavior tests**

Change the fresh-module authentication test to assert that a newly imported store has a non-empty default token, that setting a replacement token remains memory-only, and that a second fresh module import restores the configured default rather than the replacement. Add an `AppHeader` test asserting its initial UI state is `Authenticated` without user input.

```ts
const { useAuthStore } = await import('./auth-store')
const defaultToken = useAuthStore.getState().token
expect(defaultToken).toBeTruthy()

useAuthStore.getState().setToken('replacement-token')
expect(useAuthStore.getState().token).toBe('replacement-token')

vi.resetModules()
const reloaded = await import('./auth-store')
expect(reloaded.useAuthStore.getState().token).toBe(defaultToken)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd web && npm test -- --run src/features/auth-session/model/auth-store.test.ts src/app/layout/AppHeader.test.tsx
```

Expected: FAIL because a fresh store currently initializes `token` to `null` and the header starts unauthenticated.

- [ ] **Step 3: Add the hard-coded default token**

In `web/src/shared/auth/auth-store.ts`, add a module-private `DEFAULT_BEARER_TOKEN` string containing the exact JWT supplied by the operator and initialize the store with it. The credential literal is intentionally not duplicated in this plan; copy it from the approved user request directly into this one production constant.

```ts
export const useAuthStore = create<AuthState>((set) => ({
  token: DEFAULT_BEARER_TOKEN,
  // existing actions unchanged
}))
```

Do not add localStorage, sessionStorage, IndexedDB, cookies, or URL persistence.

- [ ] **Step 4: Run focused authentication tests**

Run:

```bash
cd web && npm test -- --run src/features/auth-session/model/auth-store.test.ts src/app/layout/AppHeader.test.tsx src/shared/api/api-client.test.ts
```

Expected: PASS; explicit clear still produces `null`, replacement remains memory-only, and initial UI is authenticated.

- [ ] **Step 5: Commit the default-token change**

```bash
git add web/src/shared/auth/auth-store.ts web/src/features/auth-session/model/auth-store.test.ts web/src/app/layout/AppHeader.test.tsx
git commit -m "feat: configure default frontend bearer token"
```

### Task 3: Verify the complete frontend

**Files:**
- Verify only; do not edit generated `src/tianji_ops_agent/web/dist` artifacts because the directory is ignored.

**Interfaces:**
- Consumes: completed Agent-turn renderer and default authentication configuration.
- Produces: fresh evidence that tests, types, lint, and production build are valid together.

- [ ] **Step 1: Run all frontend tests**

```bash
cd web && npm test -- --run
```

Expected: all Vitest suites pass with zero failures.

- [ ] **Step 2: Run type checking and linting**

```bash
cd web && npm run typecheck
cd web && npm run lint
```

Expected: both commands exit 0 with no errors or warnings.

- [ ] **Step 3: Build the production frontend**

```bash
cd web && npm run build
```

Expected: TypeScript and Vite complete successfully and emit the ignored workbench build to `src/tianji_ops_agent/web/dist`.

- [ ] **Step 4: Inspect the final diff and repository status**

```bash
git diff --check
git status --short
```

Expected: no whitespace errors; only the planned files and the pre-existing user-owned `.gitignore` modification are present.
