# Workspace Message Order Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Render multi-turn Workspace messages in `A1 -> B1 -> A2 -> B2` conversation order.

**Architecture:** Keep the reducer's existing user/agent placeholder insertion order as the canonical order for the simplified conversation renderer. Continue retaining server positions in state for replay, deduplication, and operational ordering, but do not use them to reorder visible messages.

**Tech Stack:** React 19, TypeScript 5.9, Vitest 4, Testing Library

## Global Constraints

- Do not change APIs, stream parsing, reducer state shape, or event deduplication.
- Do not change operational event sorting.
- Preserve streaming updates to the latest agent placeholder.
- Visible messages must render in reducer insertion order.

---

### Task 1: Preserve Multi-Turn Message Order

**Files:**
- Modify: `web/src/pages/workspace/ui/MessageTimeline.test.tsx`
- Modify: `web/src/pages/workspace/ui/MessageTimeline.tsx`

**Interfaces:**
- Consumes: `MessageTimeline({ items, onSuggestion })` with `WorkspaceTimelineItem[]`
- Produces: visible message articles in the same relative order as message entries in `items`

- [ ] **Step 1: Write the failing two-turn ordering test**

Add a test that supplies mixed client and server positions in correct insertion order, then reads the visible message bodies in DOM order:

```tsx
it('preserves turn order when user messages have no server position', () => {
  const { container } = render(
    <MessageTimeline
      items={[
        { kind: 'message', position: null, id: 'u1', author: 'user', text: 'A1' },
        { kind: 'message', position: 2, id: 'a1', author: 'agent', text: 'B1' },
        { kind: 'message', position: null, id: 'u2', author: 'user', text: 'A2' },
        { kind: 'message', position: 5, id: 'a2', author: 'agent', text: 'B2' },
      ]}
    />,
  )

  expect([...container.querySelectorAll('.tj-ev__txt')].map((message) => message.textContent)).toEqual([
    'A1',
    'B1',
    'A2',
    'B2',
  ])
})
```

- [ ] **Step 2: Run the focused test and verify RED**

Run: `npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx`

Expected: FAIL with actual order `A1, A2, B1, B2` because `sortTimeline` treats `null` as `-1`.

- [ ] **Step 3: Preserve insertion order in the renderer**

Remove the `sortTimeline` import from `MessageTimeline.tsx` and replace the sorted filter with a direct filter:

```tsx
const timeline = items.filter((item) => item.kind === 'message')
```

Do not change reducer logic or the exported `sortTimeline` helper.

- [ ] **Step 4: Run the focused test and verify GREEN**

Run: `npm test -- --run src/pages/workspace/ui/MessageTimeline.test.tsx`

Expected: all MessageTimeline tests pass.

- [ ] **Step 5: Run complete verification**

Run from `web/`:

```bash
npm run typecheck
npm run lint
npm test -- --run
npm run build
```

Expected: every command exits 0.

- [ ] **Step 6: Commit the fix**

```bash
git add web/src/pages/workspace/ui/MessageTimeline.test.tsx web/src/pages/workspace/ui/MessageTimeline.tsx
git commit -m "fix: preserve workspace message order"
```
